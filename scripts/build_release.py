#!/usr/bin/env python3
"""从指定提交构建公开候选包，或从当前工作树预验相同的包结构。"""
import argparse
import ast
import hashlib
from importlib.util import resolve_name
import json
import os
from pathlib import Path, PurePosixPath
import posixpath
import re
import subprocess
import sys
import symtable
import tempfile
import tomllib
import unicodedata
from urllib.parse import unquote, urlsplit
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / ".githooks"))
from muxia_secret_checks import secret_reason

SKILL = ".agents/skills/muxia"
LIST = "packaging/release.toml"
METADATA = "RELEASE.json"
BLOCKED = {".git", ".env", "__pycache__", "private", "personal", "local", "制作项目", "私人资料", "私密",
           "build", "dist"}
REMOTE_URL = re.compile(r"""(?i)\b(?!file:)[a-z][a-z0-9+.-]*://[^\s<>"'\x60)\]，。；、]+""")
HOME_DIRECTORY = re.compile(
    r"(?i)(?<![\w./\\~%})\]-])(?:file://(?:localhost)?)?"
    r"(?:(?:/(?:Users|home)/|/?[a-z]:[\\/]+Users[\\/]+)(?P<account>[\w-][\w.-]*)"
    r"|/root(?=[/\\]))"
)
PLACEHOLDER_ACCOUNTS = {"username", "your_username", "your-username", "用户名", "你的用户名"}


def safe_path(name):
    """使用在 ZIP、POSIX 和 Windows 上含义一致的相对文件名。"""
    if not isinstance(name, str) or not name or "\\" in name or ":" in name:
        raise ValueError(f"非法包内路径：{name!r}")
    parts = name.split("/")
    for part in parts:
        if (part in {"", ".", ".."} or part.casefold() in BLOCKED or part.endswith((".", " "))
                or any(ord(c) < 32 or c in '<>?"|*' for c in part)
                or re.fullmatch(r"(con|prn|aux|nul|com[1-9]|lpt[1-9])(\..*)?", part, re.IGNORECASE)):
            raise ValueError(f"不允许的包内路径：{name!r}")
    return name


def key(name):
    return unicodedata.normalize("NFC", safe_path(name)).casefold()


def check_content(name, data):
    reason = secret_reason(data)
    if not reason:
        # 网页地址可以包含 /home/ 等路由。保留本地 file: URI 参与检查。
        text = REMOTE_URL.sub(" ", data.decode("utf-8-sig", errors="replace"))
        for match in HOME_DIRECTORY.finditer(text):
            account = match["account"]
            if account is None or account.casefold() not in PLACEHOLDER_ACCOUNTS:
                reason = "开发机家目录绝对路径"
                break
    if reason:
        raise ValueError(f"发行内容检查未通过：{name}（{reason}）")


class Source:
    def __init__(self, root, ref=None):
        self.root = Path(root).resolve()
        self.commit = None
        if ref is None:
            return
        if Path(self.git("rev-parse", "--show-toplevel").decode().strip()).resolve() != self.root:
            raise ValueError("请在本仓库的源码副本中构建指定提交")
        self.commit = self.git("rev-parse", "--verify", "--end-of-options", ref + "^{commit}").decode().strip()
        self.objects = {}
        for entry in self.git("ls-tree", "-r", "-z", self.commit).split(b"\0"):
            if entry:
                meta, path = entry.split(b"\t", 1)
                mode, kind, oid = meta.split()
                if kind == b"blob" and mode in {b"100644", b"100755"}:
                    self.objects[path.decode("utf-8", "surrogateescape")] = oid.decode()

    def git(self, *args):
        result = subprocess.run(["git", "--no-replace-objects", "-C", str(self.root), *args], capture_output=True)
        if result.returncode:
            raise ValueError(result.stderr.decode("utf-8", "replace").strip() or "Git 操作失败")
        return result.stdout

    def read(self, name):
        safe_path(name)
        if self.commit:
            if name not in self.objects:
                raise ValueError(f"指定提交缺少常规文件：{name}")
            return self.git("cat-file", "blob", self.objects[name])
        path = self.root
        for part in name.split("/"):
            path = path / part
            if path.is_symlink():
                raise ValueError(f"工作树预验拒绝符号链接：{name}")
        if not path.is_file():
            raise ValueError(f"工作树缺少常规文件：{name}")
        return path.read_bytes()


def check_python_imports(public):
    """从实际入包的源码检查内部 import，包括函数体内按命令才会执行的导入。"""
    def paths(module):
        stem = "src/" + module.replace(".", "/")
        return (stem + ".py", stem + "/__init__.py")

    # from pkg import name 可引用子模块，也可引用 __init__.py 中已定义的名称。
    exports = {}
    for name, data in public.items():
        if name.endswith("/__init__.py"):
            table = symtable.symtable(data.decode("utf-8-sig"), name, "exec")
            exports[name] = {s.get_name() for s in table.get_symbols() if s.is_assigned() or s.is_imported()}

    for name, data in public.items():
        if not name.endswith(".py"):
            continue
        package = ".".join(PurePosixPath(name).parts[1:-1])
        try:
            tree = ast.parse(data, filename=name)
        except SyntaxError as exc:
            raise ValueError(f"{name}:{exc.lineno} 的 Python 源码无法解析：{exc.msg}") from exc
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                modules = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                try:
                    base = resolve_name("." * node.level + (node.module or ""), package)
                except ImportError as exc:
                    raise ValueError(f"{name}:{node.lineno} 相对导入越出包范围") from exc
                modules = [base]
                init = paths(base)[1]
                if init in exports:
                    for alias in node.names:
                        if alias.name != "*" and alias.name not in exports[init]:
                            modules.append(base + "." + alias.name)
            else:
                continue
            for module in modules:
                if module.partition(".")[0] != "muxia":
                    continue
                if not any(p in public for p in paths(module)):
                    raise ValueError(f"{name}:{node.lineno} 导入的 {module} 不在公开发行清单")


def package_contents(source):
    import yaml

    plan = tomllib.loads(source.read(LIST).decode("utf-8"))
    project_data = source.read("pyproject.toml")
    version = tomllib.loads(project_data.decode())["project"]["version"]
    if not isinstance(version, str) or not re.fullmatch(r"[0-9][0-9A-Za-z.+_-]*", version):
        raise ValueError("pyproject.toml 的 project.version 不能用于发行文件名")
    public, skill = {}, {}

    def put(contents, dest, data):
        check_content(dest, data)
        if key(dest) in {key(p) for p in [*contents, METADATA]}:
            raise ValueError(f"包内文件重名：{dest}")
        contents[dest] = data

    if plan["public"]["readme"] != "packaging/README.release.md":
        raise ValueError("公开包必须使用独立发行首页")
    put(public, "README.md", source.read(plan["public"]["readme"]))
    notices = plan["shared"].get("notices", [])
    if set(notices) != {"LICENSE.md", "PROJECT-RIGHTS.md", "DISTRIBUTION.md"}:
        raise ValueError("发行清单须同时列出许可全文、项目权利声明和授权补充")
    for name in notices:
        data = source.read(name)
        if not data.strip():
            raise ValueError(f"许可文件为空：{name}")
        put(public, name, data)
        put(skill, name, data)
    for name in plan["public"]["files"]:
        safe_path(name)
        if not (name in {"pyproject.toml", "scripts/muxia_cli.py"}
                or (name.startswith("src/muxia/") and name.endswith(".py"))):
            raise ValueError(f"文件不属于公开运行环境：{name}")
        put(public, name, source.read(name))
    for name in plan["shared"]["skill_files"]:
        safe_path(name)
        if not (name in {"SKILL.md", "agents/openai.yaml"} or
                (name.startswith("references/") and name.endswith(".md"))):
            raise ValueError(f"文件不属于主 Skill：{name}")
        data = source.read(f"{SKILL}/{name}")
        put(public, f"{SKILL}/{name}", data)
        put(skill, name, data)
    for name in plan["shared"]["resources"]:
        safe_path(name)
        if (not name.startswith(("templates/", "rules/"))
                or PurePosixPath(name).suffix not in {".yaml", ".json", ".md", ".fountain"}):
            raise ValueError(f"文件不属于公开母本或规则：{name}")
        data = source.read(name)
        put(public, name, data)
        put(skill, f"assets/{name}", data)
    if public.get("pyproject.toml") != project_data or "scripts/muxia_cli.py" not in public or "SKILL.md" not in skill:
        raise ValueError("发行清单缺少版本、CLI 或主 Skill 入口")
    check_python_imports(public)
    guide = skill["SKILL.md"].decode("utf-8-sig")
    header = re.match(r"\A---\r?\n(.*?)\r?\n---(?:\r?\n|\Z)", guide, re.S)
    try:
        metadata = yaml.safe_load(header[1]) if header else None
    except yaml.YAMLError as exc:
        raise ValueError("主 Skill 的 frontmatter 不是有效 YAML") from exc
    if (not isinstance(metadata, dict) or metadata.get("name") != "muxia"
            or not isinstance(metadata.get("description"), str) or not metadata["description"].strip()):
        raise ValueError("主 Skill 的 frontmatter 须包含 name: muxia 及非空 description")
    for name in re.findall(r"`((?:assets|rules|templates|scripts)/[^`\s]*)(?:\s[^`]*)?`", guide):
        files = skill if name.startswith("assets/") else public
        if name not in files and not (name.endswith("/") and any(p.startswith(name) for p in files)):
            raise ValueError(f"主 Skill 指向缺失的包内资源：{name}")
    return version, public, skill


def check_links(files, target_exists=None):
    """核对 Markdown 源文件中的本地链接；网页可访问性与宿主导入另行验收。"""
    for name, data in files.items():
        if not name.endswith(".md"):
            continue
        fenced = None
        for num, line in enumerate(data.decode("utf-8-sig").splitlines(), 1):
            fence = re.match(r"^\s*(`{3,}|~{3,})", line)
            if fence:
                if not fenced:
                    fenced = fence[1][0]
                elif fence[1][0] == fenced:
                    fenced = None
                continue
            if fenced:
                continue
            for match in re.finditer(r"\]\((?:<([^>]+)>|([^\s)]+))(?:\s+[\x22'][^)]*[\x22'])?\)", line):
                target = urlsplit(match[1] or match[2])
                if not target.path or target.scheme in {"http", "https", "mailto"}:
                    continue
                ref = unquote(target.path)
                dest = posixpath.normpath(posixpath.join(posixpath.dirname(name), ref))
                inside = (not target.scheme and not target.netloc and dest != ".."
                          and not dest.startswith(("/", "../")) and "\\" not in dest)
                if target_exists is None:
                    exists = dest == "." or dest in files or any(p.startswith(dest + "/") for p in files)
                else:
                    exists = inside and target_exists(dest)
                if not inside or not exists:
                    raise ValueError(f"{name}:{num} 本地链接缺少目标：{ref}")


def zip_payload(kind, version, commit, files):
    check_links(files)
    receipt = {
        "kind": kind, "version": version,
        "source": {"commit": commit} if commit else {"worktree_preview": True},
        "sha256": {name: hashlib.sha256(data).hexdigest() for name, data in sorted(files.items())},
    }
    return {**files, METADATA: (json.dumps(receipt, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode()}


def write_zip(path, folder, payload):
    with ZipFile(path, "w") as archive:
        for name, data in sorted(payload.items()):
            entry = ZipInfo(folder + "/" + safe_path(name), (1980, 1, 1, 0, 0, 0))
            entry.create_system = 3
            entry.external_attr = 0o100644 << 16
            entry.compress_type = ZIP_DEFLATED
            archive.writestr(entry, data)


def verify_zip(path, folder, payload):
    expected = {folder + "/" + name: data for name, data in payload.items()}
    with ZipFile(path) as archive:
        names = archive.namelist()
        if len({key(name) for name in names}) != len(names):
            raise ValueError(f"{path.name} 包含重名条目")
        if set(names) != expected.keys():
            raise ValueError(f"{path.name} 实际文件与发行清单不符")
        for entry in archive.infolist():
            data = archive.read(entry)
            check_content(entry.filename, data)
            if entry.external_attr >> 16 != 0o100644 or data != expected[entry.filename]:
                raise ValueError(f"{path.name} 文件类型或内容不符：{entry.filename}")


def check_output(root, output):
    root = Path(root).resolve()
    output = Path(output).resolve()
    if output.is_relative_to(root) and not output.is_relative_to(root / "dist"):
        raise ValueError("在源码目录内只允许写入 dist/。也可使用仓库外的构建目录")
    return output


def smoke_public_archive(path, folder):
    """从无 Git 的解压件和另一个工作目录调用真正的用户入口。"""
    with tempfile.TemporaryDirectory() as temp:
        base = Path(temp)
        with ZipFile(path) as archive:
            archive.extractall(base / "解压")
            original = {entry.filename: archive.read(entry) for entry in archive.infolist()}
        checkout = base / "解压" / folder
        cwd = base / "终端"
        cwd.mkdir()
        home = base / "临时用户"
        home.mkdir()
        env = dict(os.environ, HOME=str(home), USERPROFILE=str(home))
        project = "../作品/旧站 ' 01"
        launcher = checkout / "scripts/muxia_cli.py"
        def run(*args):
            result = subprocess.run([sys.executable, "-IB", "-X", "utf8", str(launcher), *args, "--json"],
                                    cwd=cwd, env=env, capture_output=True, encoding="utf-8")
            if result.returncode:
                raise ValueError(f"解压后运行 {args[0]} 失败：{result.stderr.strip()} {result.stdout.strip()}")
            response = json.loads(result.stdout)
            if response.get("api_version") != 1 or response.get("status") != "ok" or "data" not in response:
                raise ValueError(f"解压后运行 {args[0]} 没有返回有效的机读结果")
            return response["data"]

        run("init", project, "--kind", "series")
        if run("special", "defaults").get("mode") != "unset":
            raise ValueError("解压件预验未隔离个人默认")
        run("episode", "add", project, "--episode", "EP01")
        if run("status", project, "--episode", "EP01").get("episode") != "EP01":
            raise ValueError("解压件未能读回刚建立的 EP01")
        episode = cwd / project / "分集/EP01"
        (episode / "剧本.fountain").write_text("[[line:L01]]\n@梅\n车来了。\n", encoding="utf-8")
        (episode / "提示词").mkdir()
        (episode / "提示词/语音任务.yaml").write_text(
            "tasks: [{id: A01, target: {mode: manual}, lines: [{line: L01}]}]\n", encoding="utf-8")
        (episode / "分镜.yaml").write_text(
            "shots: [{id: SH01, scene: SC01, picture: {method: composite, intent: 站台写着东站}}]\n", encoding="utf-8")
        (episode / "提示词/创作任务.yaml").write_text(
            "tasks: [{id: I01, kind: image, target: {mode: generic}, shot_ids: [SH01], exact_text: [东站]}]\n",
            encoding="utf-8")
        voice_run = run("stage", "open", project, "--episode", "EP01", "--stage", "04")["run_id"]
        scope = ("--episode", "EP01", "--run", voice_run)
        run("stage", "answer", project, *scope, "--mode", "human", "--reply", "由我定本轮录音台本和首帧提示词")
        sheet = run("export", project, *scope, "--kind", "voice", "--task", "A01")
        run("voice", "adopt", project, *scope, "--task", "A01", "--sha256", sheet["sha256"], "--decided-by", "human")
        frame = run("export", project, *scope, "--kind", "creative", "--task", "I01")
        run("creative", "adopt", project, *scope, "--task", "I01", "--sha256", frame["sha256"], "--decided-by", "human")
        run("check", project)
        receipt = run("record", "pack", project)
        archive_path = cwd / project / safe_path(receipt["path"])
        if hashlib.sha256(archive_path.read_bytes()).hexdigest() != receipt["sha256"]:
            raise ValueError("作品记录包与入口返回的校验值不符")
        copy = "../续作/旧站"
        run("record", "restore", copy, "--archive", str(archive_path))
        if hashlib.sha256((cwd / copy / safe_path(frame["path"])).read_bytes()).hexdigest() != frame["sha256"]:
            raise ValueError("跨设备恢复后，图像工单与采用稿不同")
        history = run("status", copy, "--episode", "EP01").get("voice_adoptions", [])
        restored_sheet = cwd / copy / safe_path(sheet["path"])
        if (not history or history[-1]["sha256"] != sheet["sha256"]
                or hashlib.sha256(restored_sheet.read_bytes()).hexdigest() != sheet["sha256"]):
            raise ValueError("作品记录包还原后，EP01 的已采用台本与导出原稿不一致")
        forbidden = checkout / "templates/错误写入"
        result = subprocess.run([sys.executable, "-IB", "-X", "utf8", str(launcher), "init", str(forbidden), "--json"],
                                cwd=cwd, env=env, capture_output=True, encoding="utf-8")
        if not result.returncode or forbidden.exists():
            raise ValueError("无 Git 解压件未能阻止作品写入母本目录")
        after = {p.relative_to(checkout.parent).as_posix(): p.read_bytes()
                 for p in checkout.rglob("*") if p.is_file()}
        if after != original:
            raise ValueError("运行解压版 CLI 后，发行目录中的文件发生变化")


def publish_bundle(pending, target, names):
    """一个文件夹包含两份附件和校验表。并发产生同一套附件时复用已完成的目录。"""
    if not target.exists() and not target.is_symlink():
        try:
            pending.rename(target)
            return
        except OSError:
            if not target.exists():
                raise
    if (target.is_symlink() or not target.is_dir() or {p.name for p in target.iterdir()} != set(names)
            or any((target / n).is_symlink() or not (target / n).is_file()
                   or (target / n).read_bytes() != (pending / n).read_bytes() for n in names)):
        raise ValueError(f"目标已有不同内容，保留原附件：{target}")


def build(root, output, ref=None):
    output = check_output(root, output)
    source = Source(root, ref)
    version, public, skill = package_contents(source)
    suffix = "" if source.commit else "-preview"
    specs = [
        ("public", f"MuXia-{version}", f"MuXia-{version}{suffix}.zip", public),
        ("skill", "muxia", f"muxia-skill-{version}{suffix}.zip", skill),
    ]
    family = output / ("releases" if source.commit else "previews")
    parent = family if source.commit else family / version
    if family.is_symlink() or parent.is_symlink():
        raise ValueError(f"发行目录不能经由符号链接：{parent}")
    parent.mkdir(parents=True, exist_ok=True)
    published = []
    with tempfile.TemporaryDirectory(dir=parent) as work:
        pending = Path(work) / "bundle"
        pending.mkdir()
        for kind, folder, name, files in specs:
            payload = zip_payload(kind, version, source.commit, files)
            write_zip(pending / name, folder, payload)
            verify_zip(pending / name, folder, payload)
            if kind == "public":
                smoke_public_archive(pending / name, folder)
            published.append(name)
        sums = "SHA256SUMS" + suffix + ".txt"
        checksums = "".join(
            f"{hashlib.sha256((pending / name).read_bytes()).hexdigest()}  {name}\n" for name in published
        ).encode()
        (pending / sums).write_bytes(checksums)
        target = parent / (version if source.commit else hashlib.sha256(checksums).hexdigest())
        publish_bundle(pending, target, [*published, sums])
        if not source.commit:
            pointer = Path(work) / "latest.txt"
            pointer.write_bytes((target.name + "\n").encode("ascii"))
            os.replace(pointer, parent / "latest.txt")
    return [target / name for name in published]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sources = parser.add_mutually_exclusive_group(required=True)
    sources.add_argument("--ref", help="从该 Git 提交或标签读取发行清单和所有包内容")
    sources.add_argument("--worktree", action="store_true", help="预验工作树，包含尚未提交的清单内文件")
    parser.add_argument("--output", type=Path, default=ROOT / "dist",
                        help="输出根（默认 dist）：固定候选在 releases/版本，预览由 previews/版本/latest.txt 指向")
    args = parser.parse_args()
    try:
        for path in build(ROOT, args.output, args.ref):
            print(path)
    except (OSError, KeyError, ValueError) as exc:
        print(f"构建失败：{exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
