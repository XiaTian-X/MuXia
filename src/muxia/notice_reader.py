"""只读接入已核准的完整内容提示 Skill。仅 record 可随专项记录保存。"""
from contextlib import nullcontext
from hashlib import sha256
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile

from .storage import RecordError, file_stamp, matches_open_file


EDITION = "0.1.0"
SOURCE = "4b68cc247ec06abc25009bd3e49f8cfd67349d5527de214c77e54cbc04550f1a"
BUNDLE = "84ef146fcbe2edbff9b23edfc1ea375a2cdff77042d5d37f6eda5c285e27e24d"
SKILL_MANIFEST = "df9afb8b14f68fbc43fc8351ac07dbcf525670aa0adc6ef3d02fc50c840612c8"
STANDARD = {
    "id": "video-notice", "version": EDITION,
    "source_commit": "41e0b034c66816241d8df79305bc080adb7d7ad0",
    "manifest_sha256": "9050c9d350cc392958fe5474933fcd4aafdfee9678dbd2bb81ab24dd957604b9",
}
_STAGES = {"02": "script", "03": "board", "04": "produce", "05": "produce",
           "06": "edit", "07": "final", "08": "publish", "09": "publish"}
_FILES = (
    "SKILL.md", "agents/openai.yaml", "references/continuity.md", "references/materials.md",
    "references/reading.md", "references/review.md", "references/standard/reader.py",
    "references/standard/standard.json", "references/standard/standard.md",
    "scripts/map_insertions.py", "scripts/read_notice.py", "scripts/verify_files.py",
)
_FOLDERS = (".", "agents", "references", "references/standard", "scripts")


def _digest(data):
    return sha256(json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _tree(root):
    # 只枚举固定的五个目录。未知子目录、链接和共用文件不进入读取范围。
    if root.resolve(strict=True) != root:
        raise RecordError("请指定正式 Skill 的实际目录，不经链接")
    stamps = {}
    for name in _FOLDERS + _FILES:
        path = root / name
        info = path.lstat()
        folder = name in _FOLDERS
        if (not (stat.S_ISDIR(info.st_mode) if folder else stat.S_ISREG(info.st_mode) and info.st_nlink == 1)
                or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            raise RecordError("正式 Skill 只可使用独立文件和实际目录")
        if folder:
            expected = {Path(p).name for p in _FOLDERS[1:] + _FILES if Path(p).parent == Path(name)}
            if set(os.listdir(path)) != expected:
                raise RecordError("正式 Skill 目录不完整或含额外文件")
        stamps[name] = file_stamp(info)
    return stamps


def _opener(name, flags):
    return os.open(name, flags | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))


def _bundle(directory):
    root = Path(directory).absolute()
    try:
        root_stat = root.lstat()
        before = _tree(root)
        files = {}
        for name in _FILES:
            with open(root / name, "rb", opener=_opener) as stream:
                info = os.fstat(stream.fileno())
                handle_stamp = file_stamp(info)
                if not matches_open_file(before[name], handle_stamp) or info.st_size > 256_000:
                    raise RecordError("正式 Skill 文件已变化")
                files[name] = stream.read(256_001)
                if file_stamp(os.fstat(stream.fileno())) != handle_stamp:
                    raise RecordError("读取期间正式 Skill 文件已变化")
        if file_stamp(root_stat) != before["."] or _tree(root) != before:
            raise RecordError("核对时正式 Skill 目录已变化")
    except (OSError, RuntimeError) as exc:
        raise RecordError("无法核实正式 Skill，请核对实际目录及完整文件") from exc
    lines = "".join(f"{sha256(data).hexdigest()}  {name}\n" for name, data in files.items())
    if sha256(lines.encode()).hexdigest() != BUNDLE:
        raise RecordError("正式 Skill 与核准的 0.1.0 整包摘要不符")
    from .special_locations import coordinates
    name, device = coordinates(root, root_stat, skill=True)
    return _digest([name, device, root_stat.st_ino, getattr(root_stat, "st_birthtime", None)]), files


def verify(directory):
    """核实固定版本的内容，并返回此处物理目录的本机绑定值。"""
    return _bundle(directory)[0]


def read(directory, *, work, stage, series, evidence, previous=None, expected=None,
         prior=None, previous_version=None, launch_guard=nullcontext):
    """调用方已核实原件字节。只提交定位和摘要，不能据此推断采用、实看或批准。"""
    if (stage not in _STAGES or type(series) is not bool or series != ("episode" in work)
            or not work.keys() <= {"project", "episode", "version", "entry", "target"}):
        raise RecordError("请核对本集阶段和定位，独立短片不传集号")
    location, files = _bundle(directory)
    if expected is not None and location != expected:
        raise RecordError("正式 Skill 的位置或目录身份已变，请重新核准")
    hashes = {key: row["sha256"] for key, row in evidence.items()}
    if prior is not None and not previous_version:
        raise RecordError("前版快照必须有明确前版号")
    recovery = "current" if previous is not None else "prior" if prior is not None else "none"
    context = {"records": [row for row in (previous, prior) if row is not None],
               "materials": [{"id": key, "need": "required", "ref": hashes[key],
                              "present": True, "checks": {"file": True}} for key in sorted(hashes)]}
    if previous_version:
        context["previous_version"] = previous_version
    # 不从可变的来源目录启动程序，也不向读取器传作品路径、会话回执或原文。
    with tempfile.TemporaryDirectory(prefix="muxia-notice-") as tmp:
        for name, raw in files.items():
            path = Path(tmp) / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(raw)
        args = [sys.executable, "-I", "-B", "scripts/read_notice.py", "--stage", _STAGES[stage],
                "--level", "core", "--facts", json.dumps({"series": series}),
                "--work", json.dumps(dict(work, evidence=_digest(hashes))), "--context", "-"]
        payload = json.dumps(context).encode()
        # 核准与启动连续进行，等待读取器返回时不占作品锁或个人锁。
        with launch_guard():
            process = subprocess.Popen(args, cwd=tmp, stdin=subprocess.PIPE,
                                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        with process:
            try:
                output, _ = process.communicate(payload, timeout=30)
                if process.returncode:
                    raise ValueError
                result = json.loads(output)
            except (subprocess.SubprocessError, ValueError, OSError) as exc:
                process.kill()
                raise RecordError("正式读取器未完成核查，请核实本轮定位、证据及原快照") from exc
    if (verify(directory) != location or result["edition"] != EDITION or result["source"] != SOURCE
            or "record" not in result or result["reused"] or "receipt" in result
            or result["handoff"]["recovery"] != recovery or result["handoff"]["excluded"]):
        raise RecordError("正式规则、来源或历史分支不符，保留原核查记录")
    current = {"material/" + k for k, v in result["handoff"]["materials"].items() if v["unresolved"]}
    result["current_open"] = sorted(current)
    result["history_only"] = sorted(set(result["record"]["open"]) - current)
    return result
