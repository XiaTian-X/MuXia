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

sys.path.insert(0, str(Path(__file__).resolve().parent))
from build_release import ROOT, Source, check_links, package_contents

DOCS = ("README.md", "AGENTS.md", "CONTRIBUTING.md", "docs/设计/工程结构与开发规范.md",
        "docs/设计/统一创作模板重构方案.md")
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


def check_tests(release):
    # Keep the standard discovery layout checked, even if another suite still runs.
    from unittest import defaultTestLoader
    expected = {p.relative_to(ROOT).with_suffix("").as_posix().replace("/", ".")
                for p in (ROOT / "tests").rglob("test_*.py")}
    sys.path.insert(0, str(ROOT / "src"))
    suite = defaultTestLoader.discover(str(ROOT / "tests"), top_level_dir=str(ROOT))
    if not suite.countTestCases():
        raise ValueError("v2 未发现任何用例")
    result = unittest.TextTestRunner(verbosity=1).run(suite)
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
    parser.add_argument("--release", action="store_true", help="v2 必须零跳过，并运行完整的 v1 媒体回归")
    args = parser.parse_args()
    try:
        print(f"Python {sys.version.split()[0]} · {sys.platform}", flush=True)
        print(" · ".join(name + " " + importlib.metadata.version(name)
                         for name in ("PyYAML", "jsonschema", "referencing")), flush=True)
        check_sources()
        check_tests(args.release)
        if args.release:
            check_v1()
    except (ImportError, OSError, ValueError, KeyError, subprocess.CalledProcessError,
            importlib.metadata.PackageNotFoundError) as exc:
        print(f"检查失败：{exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
