#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""门禁加固回归测试统一入口（B4 / C4）

用法：
    python scripts/tests/run_all.py            # 跑本目录下全部 test_*.py
    python scripts/tests/run_all.py -v         # 同时打印每个测试的完整输出

说明：
  - 这些测试验证「流程漏洞修复」中 B4（关键帧 vs 角色参考图 感知哈希粗判）与
    C4（跨集角色一致性）的行为，及其向后兼容/降级路径。
  - **依赖 Pillow（可选）**：未安装时各测试自动 SKIP（exit 0），本入口汇总为「整体跳过」，
    不视为失败——与模板「仅 pyyaml 为硬依赖、Pillow 可选、缺则优雅降级」的原则一致。
  - 测试全程在系统临时目录构造夹具，**不读写任何存量项目**。
退出码：0=全部通过或整体跳过；1=有测试失败。
"""
import os, sys, subprocess, glob

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
PY = sys.executable
ENV = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
VERBOSE = "-v" in sys.argv or "--verbose" in sys.argv


def pillow_available():
    try:
        subprocess.run([PY, "-c", "import PIL"], capture_output=True, env=ENV, check=True)
        return True
    except Exception:
        return False


def main():
    tests = sorted(glob.glob(os.path.join(TESTS_DIR, "test_*.py")))
    print("===== 门禁加固回归测试（B4/C4/R 系列）=====")
    if not pillow_available():
        print("[提示] 未检测到 Pillow（可选依赖）→ 依赖它的 B4/C4 视觉测试将各自 SKIP；不依赖 Pillow 的测试照常运行。")

    passed, failed, skipped = [], [], []
    for t in tests:
        name = os.path.basename(t)
        r = subprocess.run([PY, t], capture_output=True, text=True, encoding="utf-8", env=ENV)
        out = (r.stdout or "") + (r.stderr or "")
        if VERBOSE:
            print(f"\n----- {name} -----\n{out.strip()}")
        if r.returncode == 0:
            if "[SKIP]" in out:
                skipped.append(name); tag = "SKIP"
            else:
                passed.append(name); tag = "PASS"
        else:
            failed.append(name); tag = "FAIL"
        if not VERBOSE:
            tail = [l for l in out.strip().splitlines() if l.strip()]
            print(f"  [{tag}] {name}" + (f"  ← {tail[-1].strip()}" if tail and tag == "FAIL" else ""))
        if tag == "FAIL":
            print("        " + "\n        ".join(out.strip().splitlines()[-8:]))

    print()
    print(f"===== 汇总: PASS {len(passed)} / FAIL {len(failed)} / SKIP {len(skipped)}（共 {len(tests)} 套）=====")
    if failed:
        print("❌ 有测试失败：" + ", ".join(failed))
        return 1
    print("✅ 全部通过" + ("（部分因缺 Pillow 跳过）" if skipped else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
