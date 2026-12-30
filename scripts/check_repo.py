#!/usr/bin/env python3
"""在任意工作目录检查开发源码。发行模式另要求完整的真实媒体回归。"""
import argparse
import importlib.metadata
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

if __name__ == "__main__":
    sys.dont_write_bytecode = True

sys.path.insert(0, str(Path(__file__).resolve().parent))
from build_release import ROOT, Source, check_links, package_contents

DOCS = ("README.md", "AGENTS.md", "CONTRIBUTING.md", "docs/设计/工程结构与开发规范.md",
        "docs/设计/统一创作模板重构方案.md", "docs/设计/分项定稿与制作衔接.md",
        "docs/归档/统一工作流早期实施与验证.md")
V1_TAG = "v1.0.0"
V1_COMMIT = "c18aefef140345a67fad83b82922ef32b3cf7af0"
V1_TEMPLATE = "视频制作模板（AI全流程版）"
BASELINE = {"audio_export", "b4_integration", "b4_unit", "c4_integration", "coverage_guard",
            "delivery_quality", "episode_reviews", "media_selection", "project_yaml", "r_fixes"}


def check_examples(docs):
    """文档中的可复制 YAML、台词块与开发接口使用相同的解析器。"""
    sys.path.insert(0, str(ROOT / "src"))
    from muxia import storage
    from muxia.screenplay import marked_lines

    for name, raw in docs.items():
        for match in re.finditer(r"^```(yaml|fountain)\r?\n(.*?)^```[ \t]*$", raw.decode("utf-8-sig"),
                                 re.MULTILINE | re.DOTALL):
            kind, body = match.groups()
            if kind == "fountain":
                if "[[line:" in body and not marked_lines(body):
                    raise ValueError(f"{name} 的台词标记示例不能解析")
                continue
            example = storage.parse_yaml(body.encode(), name)
            if isinstance(example, dict) and "shots" in example:
                storage.validate_data(example, "storyboard.json", name)
            elif isinstance(example, dict) and "voices" in example:
                storage.validate_data(example, "voice-cards.json", name)
            elif isinstance(example, dict) and "tasks" in example:
                creative = any(isinstance(task, dict) and "kind" in task for task in example["tasks"])
                storage.validate_data(example, "creative-tasks.json" if creative else "voice-tasks.json", name)
            elif isinstance(example, dict) and "stage_runs" in example:
                for run in example["stage_runs"]:
                    storage.validate_data(run, "stages.schema.json", name)


def check_sources():
    import yaml
    from jsonschema import Draft202012Validator, SchemaError
    from referencing import Registry, Resource
    from referencing.exceptions import Unresolvable

    source = Source(ROOT)
    docs = {name: source.read(name) for name in DOCS}
    for name, data in docs.items():
        if not data.strip():
            raise ValueError(f"缺少开发文档正文：{name}")
    check_links(docs, lambda name: (ROOT / name).exists())
    version, public, skill = package_contents(source)
    for files in (public, skill):
        check_links(files)
    check_examples({**docs, **{n: b for n, b in skill.items() if n.endswith(".md")}})
    schemas = {}
    for name, data in public.items():
        if name.endswith(".yaml"):
            try:
                if not isinstance(yaml.safe_load(data), dict):
                    raise ValueError(f"规则或模板的 YAML 顶层须为映射：{name}")
                template_schemas = {"templates/project/声音卡.yaml": "voice-cards.json",
                                    "templates/episode/语音任务.yaml": "voice-tasks.json",
                                    "templates/episode/创作任务.yaml": "creative-tasks.json",
                                    "templates/project/系列设定.yaml": "series.json",
                                    "templates/episode/素材索引.yaml": "media.json",
                                    "templates/episode/剪辑.yaml": "edit.json"}
                if name in template_schemas:
                    from muxia import storage
                    storage.validate_data(storage.parse_yaml(data, name), template_schemas[name], name)
            except yaml.YAMLError as exc:
                raise ValueError(f"{name} 的 YAML 格式不正确：{exc}") from exc
        if name.startswith("rules/schemas/") and name.endswith(".json"):
            schema = json.loads(data)
            if schema.get("$schema") != "https://json-schema.org/draft/2020-12/schema":
                raise ValueError(f"{name} 未声明 JSON Schema 2020-12")
            try:
                Draft202012Validator.check_schema(schema)
            except SchemaError as exc:
                raise ValueError(f"{name} 的 schema 无效：{exc.message}") from exc
            schemas[(ROOT / name).as_uri()] = Resource.from_contents(schema)
        if name.endswith(".py"):
            compile(data, name, "exec")
    registry = Registry().with_resources(schemas.items())
    for uri, resource in schemas.items():
        pending = [(registry.resolver(uri), resource)]
        while pending:
            resolver, node = pending.pop()
            if isinstance(node.contents, dict) and "$ref" in node.contents:
                try:
                    resolver.lookup(node.contents["$ref"])
                except Unresolvable as exc:
                    raise ValueError(f"{uri} 无法从随包 schema 解析：{exc}") from exc
            pending.extend((resolver.in_subresource(child), child) for child in node.subresources())
    print(f"源码文档、schema、包内资源与链接通过，版本 {version}", flush=True)
    return version, public, skill


def _offline_only(event, args):
    if event in {'subprocess.Popen', 'os.posix_spawn', 'os.exec', 'os.system',
                 'socket.connect', 'socket.getaddrinfo', 'socket.sendto'}:
        raise AssertionError(f"离线回归禁止启动外部进程或访问网络：{event}")


# 整个模块都要启动外部程序时按模块登记。混合套件精确到方法，避免漏掉同名用例。
EXTERNAL_MODULES = {
    "tests.workflow.test_review_media": "逐帧媒体核对",
    "tests.workflow.test_cli_sheets": "CLI 子进程",
    "tests.workflow.test_cli_voice": "CLI 子进程",
    "tests.workflow.test_media": "媒体工具",
    "tests.workflow.test_media_streams": "媒体工具",
    "tests.workflow.test_speech": "语音或媒体工具",
}
EXTERNAL_CASES = {
    "tests.packaging.test_release.ReleaseTests.test_historical_tests_use_the_release_tag_even_if_worktree_differs": "Git",
    "tests.packaging.test_release.ReleaseTests.test_selected_commit_ignores_dirty_worktree_and_manifest": "Git 与解压运行",
    "tests.packaging.test_release.ReleaseTests.test_known_credential_blocks_allowed_doc_and_hook_scans_staged_bytes": "Git 与钩子",
    "tests.packaging.test_release.ReleaseTests.test_worktree_preview_smoke_and_resource_receipts": "解压运行",
    "tests.packaging.test_release.ReleaseTests.test_failure_switching_preview_keeps_previous_complete_bundle": "解压运行",
    "tests.packaging.test_release.ReleaseTests.test_release_rejects_home_paths_and_accepts_portable_examples": "解压运行",
    "tests.unit.test_storage.ProjectStorageTest.test_parallel_add_and_record_edits": "并发子进程",
    "tests.workflow.test_jobs.GeneratedJobs.test_recover_actual_file_and_origin": "媒体工具",
    "tests.workflow.test_delivery.DeliveryWorkflow.test_manual_roundtrip_channel_requirements_and_retro": "媒体工具",
    "tests.workflow.test_delivery.DeliveryWorkflow.test_replacement_technical_failures_and_idempotent_recovery": "媒体工具",
    "tests.workflow.test_delivery.DeliveryWorkflow.test_roughcut_and_changed_selected_inputs": "媒体工具",
    "tests.workflow.test_delivery.DeliveryWorkflow.test_manual_external_provenance_vs_original_handoff_after_swap": "媒体工具",
}


def _offline_cases(suite):
    for test in suite:
        if isinstance(test, unittest.TestSuite):
            yield from _offline_cases(test)
            continue
        reason = EXTERNAL_MODULES.get(type(test).__module__) or EXTERNAL_CASES.get(test.id())
        if reason:
            print(f"离线另留 {test.id()}（{reason}）")
        else:
            yield test


def check_offline_archives(version, public, skill):
    from build_release import zip_payload, write_zip, verify_zip
    with tempfile.TemporaryDirectory() as temp:
        for kind, folder, files in [('public', 'MuXia-' + version, public), ('skill', 'muxia', skill)]:
            path = Path(temp) / (kind + '.zip')
            payload = zip_payload(kind, version, None, files)
            write_zip(path, folder, payload)
            verify_zip(path, folder, payload)
            print(f"{kind} 临时 ZIP 核对通过，共 {len(files)} 个清单文件", flush=True)


def check_tests(release, *, offline=False):
    # 作品创建会读取新作默认。所有测试及其子进程只使用一次性用户目录。
    with tempfile.TemporaryDirectory(prefix="muxia-tests-") as home, \
            patch.dict(os.environ, HOME=home, USERPROFILE=home):
        if offline:
            os.environ.pop("MUXIA_TEST_NOTICE_SKILL", None)
        _run_tests(release, offline)


def _run_tests(release, offline):
    # Keep the standard discovery layout checked, even if another suite still runs.
    from unittest import defaultTestLoader
    expected = {p.relative_to(ROOT).with_suffix("").as_posix().replace("/", ".")
                for p in (ROOT / "tests").rglob("test_*.py")}
    sys.path.insert(0, str(ROOT / "src"))
    suite = defaultTestLoader.discover(str(ROOT / "tests"), top_level_dir=str(ROOT))
    if offline:
        total = suite.countTestCases()
        suite = unittest.TestSuite(_offline_cases(suite))
        print(f"离线模式另留 {total - suite.countTestCases()} 项媒体、打包或外部进程检查", flush=True)
    if not suite.countTestCases():
        raise ValueError("v2 未发现任何用例")
    result = unittest.TextTestRunner(verbosity=1).run(suite)
    for test, reason in result.skipped:
        print(f"运行跳过 {test.id()}（{reason}）", flush=True)
    missing = expected - sys.modules.keys()
    if missing:
        raise ValueError("以下测试文件未成功载入：" + ", ".join(sorted(missing)))
    if not result.wasSuccessful() or (release and result.skipped):
        raise ValueError(f"v2 测试未达到要求：执行 {result.testsRun}，跳过 {len(result.skipped)}")
    print(f"v2 用例 {result.testsRun}，跳过 {len(result.skipped)}", flush=True)


def extract_v1_tests(repo, destination):
    """从已发布的 Git 树还原旧套件及其依赖，所有测试写入都留在临时目录。"""
    try:
        source = Source(repo, f"refs/tags/{V1_TAG}")
    except ValueError as exc:
        raise ValueError(f"发行回归需要本地 Git 标签 {V1_TAG}。请在源码克隆中运行；"
                         f"缺少标签时运行 git fetch origin tag {V1_TAG}。") from exc
    if source.commit != V1_COMMIT:
        raise ValueError(f"本地 {V1_TAG} 指向 {source.commit}，与已发布提交 {V1_COMMIT} 不符")
    for name in source.objects:
        if name.startswith(V1_TEMPLATE + "/"):
            contents = source.read(name)
            target = destination / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(contents)
    return destination / V1_TEMPLATE / "scripts/tests"


def check_v1():
    print("Pillow " + importlib.metadata.version("Pillow"), flush=True)
    for name in ("ffmpeg", "ffprobe"):
        program = shutil.which(name)
        if not program:
            raise ValueError(f"发行回归需要 {name}，请将它加入 PATH")
        result = subprocess.run([program, "-version"], capture_output=True, check=True)
        print(result.stdout.decode("utf-8", "replace").splitlines()[0], flush=True)
    env = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1")
    with tempfile.TemporaryDirectory() as work:
        tests = extract_v1_tests(ROOT, Path(work))
        files = {file.stem.removeprefix("test_") for file in tests.glob("test_*.py")}
        if BASELINE - files:
            raise ValueError("缺少 v1 基线套件：" + ", ".join(sorted(BASELINE - files)))
        print(f"历史回归 {V1_TAG} · {V1_COMMIT[:12]}", flush=True)
        result = subprocess.run([sys.executable, str(tests / "run_all.py"), "-v"], cwd=work, env=env,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding="utf-8")
    summary = re.search(r"汇总: PASS (\d+) / FAIL (\d+) / SKIP (\d+)（共 (\d+) 套）", result.stdout)
    if (result.returncode or not summary or tuple(map(int, summary.groups())) != (len(files), 0, 0, len(files))
            or re.search(r"\bskipped=[1-9]\d*\b|\[SKIP\]", result.stdout, re.IGNORECASE)):
        print(result.stdout, file=sys.stderr)
        raise ValueError("v1 媒体回归未全数通过，或有用例跳过")
    print(summary.group(), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--static-only", action="store_true", help="只检查文档、母本、schema 及包内源码关联")
    mode.add_argument("--offline", action="store_true", help="静态核对及模拟回归，禁止发起联网和外部进程")
    mode.add_argument("--release", action="store_true", help="v2 必须零跳过，并运行完整的 v1 媒体回归")
    args = parser.parse_args()
    try:
        print(f"Python {sys.version.split()[0]} · {sys.platform}", flush=True)
        print(" · ".join(name + " " + importlib.metadata.version(name)
                         for name in ("PyYAML", "jsonschema", "referencing")), flush=True)
        if args.offline:
            sys.addaudithook(_offline_only)
        packages = check_sources()
        if args.static_only:
            return 0
        if args.offline:
            check_offline_archives(*packages)
        check_tests(args.release, offline=args.offline)
        if args.release:
            check_v1()
    except (ImportError, OSError, ValueError, KeyError, subprocess.CalledProcessError,
            importlib.metadata.PackageNotFoundError) as exc:
        print(f"检查失败：{exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
