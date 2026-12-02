#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""C4 跨集角色一致性集成测试（audit_project.py 第13节）

回归用途：验证 C4「同名角色参考图跨集 dHash 比对」——
  ① 双集同名参考图一致 → 无 C4 提示；② 双集漂移 → C4 提示（且恒为提示级、不增 FAIL）；
  ③ 单集 → 静默跳过（向后兼容）；④ 第02集缺参考图（同名文件仅单集存在）→ 不比对。
依赖：**Pillow（可选）** + pyyaml。未装 Pillow → SKIP（exit 0）。
路径自适配：SCRIPTS 由 __file__ 推导，子进程用 sys.executable。
"""
import os, sys, subprocess, tempfile, shutil, random

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.dirname(TESTS_DIR)          # scripts/tests/ → scripts/
AUDIT = os.path.join(SCRIPTS, "audit_project.py")
sys.path.insert(0, SCRIPTS)

try:
    from PIL import Image
except ImportError:
    print('=== C4 跨集一致性集成测试 === [SKIP] 未安装 Pillow（可选依赖）→ 跳过；安装：pip install Pillow')
    sys.exit(0)

import yaml

PY = sys.executable
ENV = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")

def big_img(kind):
    random.seed(kind)
    img = Image.new('RGB', (256, 256)); px = img.load()
    for y in range(256):
        for x in range(256):
            n = random.randrange(-6, 7)
            if kind == 1:
                base = (220, 220, 220) if 70 < x < 186 and 70 < y < 186 else (50, 50, 60)
            else:  # 结构反相 → dHash 距离大
                base = (50, 50, 60) if 70 < x < 186 and 70 < y < 186 else (220, 220, 220)
            px[x, y] = tuple(max(0, min(255, c + n)) for c in base)
    return img

def build(proj, eps_with_ref):
    """eps_with_ref: [(集名, kind or None)]；kind=None 表示该集不放参考图"""
    os.makedirs(os.path.join(proj, "01_内容", "剧集总览"), exist_ok=True)
    with open(os.path.join(proj, "01_内容", "剧集总览", "剧集总览.yaml"), "w", encoding="utf-8") as f:
        yaml.dump({"project": {"main_aspect": "9:16"},
                   "episodes": [{"episode": e, "title": f"{e}标题"} for e, _ in eps_with_ref]},
                  f, allow_unicode=True)
    for ep, kind in eps_with_ref:
        ref_dir = os.path.join(proj, "02_执行", ep, "资产", "角色资产")
        os.makedirs(ref_dir, exist_ok=True)
        if kind is not None:
            big_img(kind).save(os.path.join(ref_dir, "小健_v1_正面.png"))

def run_audit(proj):
    r = subprocess.run([PY, AUDIT, proj], capture_output=True, text=True, encoding="utf-8", env=ENV)
    return r.returncode, r.stdout + r.stderr

C4_MARK = "跨集角色参考图疑似漂移（C4）"
tmp = tempfile.mkdtemp(prefix="c4int_")
print("=== C4 跨集一致性集成测试 ===")

# ① 双集一致（同 kind=1 → 距离0）→ 无 C4 提示
p1 = os.path.join(tmp, "p_same"); build(p1, [("第01集", 1), ("第02集", 1)])
rc1, out1 = run_audit(p1)
has1 = C4_MARK in out1
print(f"[① 双集一致] C4提示出现={has1}  exit={rc1}  (期望 无提示)")
assert not has1, f"FAIL: 一致参考图不应触发 C4 提示\n{out1}"

# ② 双集漂移（第02集反相 kind=2 → 距离大）→ 有 C4 提示，且 C4 不贡献 FAIL
p2 = os.path.join(tmp, "p_drift"); build(p2, [("第01集", 1), ("第02集", 2)])
rc2, out2 = run_audit(p2)
has2 = C4_MARK in out2
c4_lines = [l for l in out2.splitlines() if C4_MARK in l]
print(f"[② 双集漂移] C4提示出现={has2}  exit={rc2}")
for l in c4_lines:
    print("     ", l.strip())
assert has2, f"FAIL: 漂移参考图应触发 C4 提示\n{out2}"
# C4 必须是「提示」而非「FAIL」
assert any(l.strip().startswith("[提示]") for l in c4_lines), "FAIL: C4 应为提示级，不得为 FAIL"
assert not any(l.strip().startswith("[FAIL]") and "C4" in l for l in out2.splitlines()), "FAIL: C4 不得进 FAIL"

# ③ 单集 → 静默跳过（无 C4 提示）
p3 = os.path.join(tmp, "p_single"); build(p3, [("第01集", 1)])
rc3, out3 = run_audit(p3)
has3 = C4_MARK in out3
print(f"[③ 单集] C4提示出现={has3}  exit={rc3}  (期望 无提示，向后兼容)")
assert not has3, f"FAIL: 单集项目不应触发 C4\n{out3}"

# ④ 双集但第02集无参考图（仅单集出现同名文件）→ 无 C4 提示
p4 = os.path.join(tmp, "p_missing"); build(p4, [("第01集", 1), ("第02集", None)])
rc4, out4 = run_audit(p4)
has4 = C4_MARK in out4
print(f"[④ 第02集缺参考图] C4提示出现={has4}  (期望 无提示)")
assert not has4, f"FAIL: 同名参考图仅单集存在不应比对\n{out4}"

print()
print("✅ C4 集成测试全部通过（一致/漂移/单集/缺图 四场景符合预期，C4 恒为提示级）")
shutil.rmtree(tmp, ignore_errors=True)
