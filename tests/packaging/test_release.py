"""发行物、确定提交来源与脱离开发仓库的用户入口。"""
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import tomllib
import unittest
from unittest.mock import patch
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
import build_release as release
import check_repo


def digest(data):
    return hashlib.sha256(data).hexdigest()


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.work = Path(temporary.name)
        self.source = self.work / "源码"
        self.output = self.work / "发行结果"
        self.manifest = tomllib.loads((ROOT / release.LIST).read_text(encoding="utf-8"))
        declared = [release.LIST, self.manifest["public"]["readme"], *self.manifest["public"]["files"],
                    *(f"{release.SKILL}/{p}" for p in self.manifest["shared"]["skill_files"]),
                    *self.manifest["shared"]["resources"], *self.manifest["shared"]["notices"]]
        for relative in declared:
            dest = self.source / relative
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / relative, dest)

    def test_historical_tests_use_the_release_tag_even_if_worktree_differs(self):
        repo = self.work / "基线仓库"
        dest = self.work / "临时回归"
        repo.mkdir()

        def git(*args):
            return subprocess.check_output([
                "git", "-C", str(repo), "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                "-c", "core.hooksPath=" + str(self.work / "empty-hooks"), "-c", "commit.gpgSign=false",
                "-c", "tag.gpgSign=false", *args])

        git("init", "-q")
        original = repo / check_repo.V1_TEMPLATE / "scripts/tests/run_all.py"
        original.parent.mkdir(parents=True)
        original.write_bytes(b"# released\n")
        (repo / "README.md").write_bytes(b"root\n")
        git("add", "--all")
        git("commit", "-qm", "release fixture")
        released = git("rev-parse", "HEAD").decode().strip()
        git("tag", "-a", check_repo.V1_TAG, "-m", "release")
        original.unlink()
        git("commit", "-qam", "remove historical template")
        with patch.object(check_repo, "V1_COMMIT", released):
            tests = check_repo.extract_v1_tests(repo, dest)
            self.assertEqual((tests / "run_all.py").read_bytes(), b"# released\n")
            self.assertFalse((dest / "README.md").exists())
            self.assertFalse(original.exists())
            git("tag", "-d", check_repo.V1_TAG)
            with self.assertRaisesRegex(ValueError, "git fetch origin tag"):
                check_repo.extract_v1_tests(repo, dest)
            git("tag", check_repo.V1_TAG)
            with self.assertRaisesRegex(ValueError, "与已发布提交"):
                check_repo.extract_v1_tests(repo, dest)

    def test_worktree_preview_smoke_and_resource_receipts(self):
        for unexpected in ("private/example.md", "templates/project/拍摄原片.mp4", "templates/同名/分镜.yaml",
                           "rules/私稿.yaml", "旧包.zip", "制作项目/项目.yaml", ".env", ".yunxia/state.json"):
            path = self.source / unexpected
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"local-only fixture")
        public, skill = release.build(self.source, self.output)
        version = tomllib.loads((self.source / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
        self.assertEqual(public.name, f"MuXia-{version}-preview.zip")
        self.assertEqual(skill.name, f"muxia-skill-{version}-preview.zip")
        self.assertEqual(public.parent, skill.parent)
        checksums = (public.parent / "SHA256SUMS-preview.txt").read_text(encoding="utf-8")
        pointer = public.parent.parent / "latest.txt"
        self.assertEqual(pointer.read_text(encoding="ascii").strip(), public.parent.name)
        expected_resources = {"templates/project/项目.yaml", "templates/project/立项稿.yaml",
                              "templates/episode/制作记录.yaml", "templates/episode/剧本.fountain", "templates/episode/分镜.yaml",
                              "templates/views/立项工作单.md", "templates/views/拍摄单.md", "rules/stages.yaml",
                              "rules/schemas/project.json", "rules/schemas/episode.json",
                              "rules/schemas/brief.json", "rules/schemas/storyboard.json",
                              "rules/schemas/stages.schema.json", "rules/schemas/voice-tasks.json",
                              "rules/schemas/voice-cards.json", "templates/project/声音卡.yaml",
                              "templates/episode/语音任务.yaml"}
        expected_resources.update(f"rules/schemas/{name}.json" for name in (
            "legacy-materials", "model-parameters", "publish", "take-notes",
            "job-grant-local", "legacy-link", "legacy-transfer"))
        for path, folder, kind in [(public, f"MuXia-{version}", "public"), (skill, "muxia", "skill")]:
            with self.subTest(kind=kind), ZipFile(path) as archive:
                members = archive.namelist()
                self.assertTrue(all(name.startswith(folder + "/") for name in members))
                names = {name.removeprefix(folder + "/") for name in members}
                self.assertEqual(len(names), len(members))
                for notice in ("LICENSE.md", "PROJECT-RIGHTS.md", "DISTRIBUTION.md"):
                    self.assertEqual(archive.read(f"{folder}/{notice}"), (self.source / notice).read_bytes())
                self.assertFalse(any(".yunxia" in Path(name).parts for name in names))
                meta = json.loads(archive.read(f"{folder}/{release.METADATA}"))
                self.assertEqual(meta["source"], {"worktree_preview": True})
                self.assertEqual((meta["version"], meta["kind"]), (version, kind))
                self.assertEqual(meta["sha256"].keys(), names - {release.METADATA})
                for name, checksum in meta["sha256"].items():
                    content = archive.read(f"{folder}/{name}")
                    self.assertEqual(digest(content), checksum)
                    self.assertNotEqual(content, b"local-only fixture")
                resource_base = "assets/" if kind == "skill" else ""
                skill_base = "" if kind == "skill" else release.SKILL + "/"
                for name in expected_resources:
                    self.assertEqual(archive.read(f"{folder}/{resource_base}{name}"),
                                     (self.source / name).read_bytes())
                for name in ("SKILL.md", "references/创作与交接.md", "agents/openai.yaml"):
                    self.assertIn(skill_base + name, names)
                self.assertIn(f"{digest(path.read_bytes())}  {path.name}", checksums)

    def test_incomplete_notices_block_both_packages(self):
        manifest = self.source / release.LIST
        original = manifest.read_bytes()
        manifest.write_bytes(original.replace(b'"PROJECT-RIGHTS.md", ', b''))
        with self.assertRaisesRegex(ValueError, "项目权利声明"):
            release.package_contents(release.Source(self.source))
        manifest.write_bytes(original)
        (self.source / "LICENSE.md").write_bytes(b"")
        with self.assertRaisesRegex(ValueError, "LICENSE.md"):
            release.package_contents(release.Source(self.source))

    def test_selected_commit_ignores_dirty_worktree_and_manifest(self):
        # A local disposable repository creates test objects without altering the developer's Git state.
        subprocess.run(["git", "init", "-q", str(self.source)], check=True)
        def git(*args):
            return subprocess.check_output(["git", "-C", str(self.source), "-c", "user.name=Fixture",
                                            "-c", "user.email=fixture@example.invalid",
                                            "-c", "core.hooksPath=" + str(self.work / "empty-hooks"),
                                            "-c", "core.autocrlf=false",
                                            "-c", "commit.gpgSign=false", *args])
        git("add", "--all")
        git("commit", "-qm", "fixture")
        commit = git("rev-parse", "HEAD").decode().strip()
        home = self.source / self.manifest["public"]["readme"]
        original = home.read_bytes()
        home.write_bytes(b"uncommitted")
        (self.source / release.LIST).write_bytes(b"[unknown]\n")
        public, skill = release.build(self.source, self.output, ref=commit)
        first_bytes, first_time = public.read_bytes(), public.stat().st_mtime_ns
        repeat, _ = release.build(self.source, self.output, ref=commit)
        self.assertEqual(repeat, public)
        self.assertEqual((first_bytes, first_time), (repeat.read_bytes(), repeat.stat().st_mtime_ns))
        self.assertNotIn("-preview", public.name)
        self.assertNotIn("-preview", skill.name)
        with ZipFile(public) as archive:
            folder = archive.namelist()[0].split("/")[0]
            self.assertEqual(archive.read(folder + "/README.md"), original)
            self.assertEqual(json.loads(archive.read(folder + "/RELEASE.json"))["source"], {"commit": commit})
        before = {p.name: p.read_bytes() for p in public.parent.iterdir()}
        git("restore", "packaging/release.toml")
        git("add", "--all")
        git("commit", "-qm", "different content, same version")
        with self.assertRaisesRegex(ValueError, "保留原附件"):
            release.build(self.source, self.output, ref="HEAD")
        self.assertEqual({p.name: p.read_bytes() for p in public.parent.iterdir()}, before)

    def test_known_credential_blocks_allowed_doc_and_hook_scans_staged_bytes(self):
        marker = b"gh" + b"p_" + b"A" * 40
        path = self.source / self.manifest["public"]["readme"]
        subprocess.run(["git", "init", "-q", str(self.source)], check=True)
        add = ["git", "-C", str(self.source), "add", "--", self.manifest["public"]["readme"]]
        subprocess.run(add, check=True)
        path.write_bytes(path.read_bytes() + b"\n" + marker + b"\n")
        hook = [sys.executable, str(ROOT / ".githooks/pre-commit")]
        clean = subprocess.run(hook, cwd=self.source, capture_output=True)
        self.assertEqual(clean.returncode, 0, clean.stderr)
        subprocess.run(add, check=True)
        blocked = subprocess.run(hook, cwd=self.source, capture_output=True)
        self.assertNotEqual(blocked.returncode, 0)
        self.assertNotIn(marker, blocked.stderr)
        self.assertIn(self.manifest["public"]["readme"].encode(), blocked.stderr)
        with self.assertRaisesRegex(ValueError, "访问令牌") as failure:
            release.build(self.source, self.output)
        self.assertNotIn(marker.decode(), str(failure.exception))
        self.assertFalse(self.output.exists())

    def test_failure_switching_preview_keeps_previous_complete_bundle(self):
        public, skill = release.build(self.source, self.output)
        previous = {p.name: p.read_bytes() for p in public.parent.iterdir()}
        self.assertIn(skill.name, previous)
        pointer = public.parent.parent / "latest.txt"
        original = pointer.read_bytes()
        home = self.source / self.manifest["public"]["readme"]
        home.write_bytes(home.read_bytes() + b"\nrevised preview\n")
        replace = release.os.replace
        def interrupted(src, dst):
            if Path(dst) == pointer:
                raise OSError("simulated interruption")
            return replace(src, dst)
        with patch.object(release.os, "replace", side_effect=interrupted), self.assertRaises(OSError):
            release.build(self.source, self.output)
        self.assertEqual(original, pointer.read_bytes())
        self.assertEqual(previous, {p.name: p.read_bytes() for p in public.parent.iterdir()})

    def test_release_rejects_home_paths_and_accepts_portable_examples(self):
        readme = self.source / self.manifest["public"]["readme"]
        original = readme.read_bytes()
        for path in ("/Users/mock-editor/片场", "/home/mock-editor", r"D:\uSeRs\mock-editor\片场",
                     r"C:\\Users\\mock-editor\\素材", "file:///Users/mock-editor/片场"):
            readme.write_bytes(original + f"\n本机：{path}\n".encode())
            with self.subTest(path=path), self.assertRaises(ValueError) as failure:
                release.build(self.source, self.output)
            self.assertEqual(str(failure.exception), "发行内容检查未通过：README.md（开发机家目录绝对路径）")
            self.assertFalse(self.output.exists())
        examples = ("docs/home/mock-editor ../Users/demo/archive $ROOT/home/draft "
                    "https://example.org/home/docs?return=/Users/test "
                    "/Users/<用户名>/素材 /home/$USER/素材 /home/USERNAME/素材 "
                    r"C:\Users\%USERNAME%\素材")
        readme.write_bytes(original + ("\n" + examples + "\n").encode())
        public, _ = release.build(self.source, self.output)
        self.assertTrue(public.is_file())

    def test_missing_declared_asset_even_when_basename_exists(self):
        missing = self.source / "templates/episode/分镜.yaml"
        missing.rename(self.source / "templates/project/分镜.yaml")
        with self.assertRaisesRegex(ValueError, "templates/episode/分镜.yaml"):
            release.build(self.source, self.output)
        self.assertFalse(self.output.exists())

    def test_rejects_cli_dependency_omitted_from_manifest(self):
        manifest = self.source / release.LIST
        original = manifest.read_text(encoding="utf-8")
        manifest.write_text(original.replace('  "src/muxia/speech.py",\n', ''), encoding="utf-8")
        self.assertTrue((self.source / "src/muxia/speech.py").is_file())
        with self.assertRaisesRegex(ValueError, r"src/muxia/cli\.py:\d+ 导入的 muxia\.speech 不在公开发行清单"):
            release.build(self.source, self.output)
        (self.source / "src/muxia/speech.py").unlink()
        with self.assertRaisesRegex(ValueError, r"muxia\.speech 不在公开发行清单"):
            release.build(self.source, self.output)
        self.assertFalse(self.output.exists())

    def test_unsafe_or_duplicate_manifest_entries_and_bad_links(self):
        for bad in ("/x", "a/../x", "a//b", r"C:\test", "A/.git/config", "private/sample.md"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                release.safe_path(bad)
        manifest = self.source / release.LIST
        original = manifest.read_text(encoding="utf-8")
        marker = '"templates/project/项目.yaml",'
        manifest.write_text(original.replace(marker, marker + " " + marker), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "重名"):
            release.package_contents(release.Source(self.source))
        for bad in ("../missing.md", "/etc/config", "missing.md", "../outside", "file:notes"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                release.check_links({"references/a.md": f"[link]({bad})".encode()})
        with self.assertRaises(ValueError):
            release.build(self.source, self.source / "templates/结果")
        self.assertFalse((self.source / "templates/结果").exists())
