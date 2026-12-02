#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""视频制作模板回归测试统一入口。

运行 python scripts/tests/run_all.py，使用 -v 显示每套测试的输出。
各套测试在临时目录创建项目，覆盖初始化、审查、选材、音视频与交付。
图像测试使用 Pillow，真实音视频测试使用 FFmpeg 和 ffprobe。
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
    print("===== 视频制作模板回归测试=====")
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
    print("✅ 全部通过" + ("（部分因缺少可选测试依赖而跳过）" if skipped else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
