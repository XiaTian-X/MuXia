#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""B4 集成测试：check_keyframes 标记存疑（不 FAIL）+ run_gate 拦 agent / 记录 human + 向后兼容

回归用途：验证 B4 端到端链路——
  ① 关键帧 vs 参考图差异大 → check_keyframes 记入 consistency_suspect 但 exit 0（永不自动 FAIL）；
  ② run_gate G2 --apply --reviewer agent 遇存疑 → 拒（exit 1）；③ --reviewer human → 通过且记录在案；
  ④ 一致 → agent 放行；⑤ 无报告 → 静默跳过（存量兼容）。
夹具用**自定义无红线 G2 规则**隔离 A1（否则 A1 会先于 B4 拦 agent）。
依赖：**Pillow（可选）** + pyyaml。未装 Pillow → SKIP（exit 0）。
路径自适配：SCRIPTS 由 __file__ 推导，子进程用 sys.executable。
"""
import os, sys, subprocess, tempfile, shutil, random

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.dirname(TESTS_DIR)          # scripts/tests/ → scripts/
sys.path.insert(0, SCRIPTS)

try:
    from PIL import Image
except ImportError:
    print('=== B4 集成测试 === [SKIP] 未安装 Pillow（可选依赖）→ 跳过；安装：pip install Pillow')
    sys.exit(0)

import yaml
from _common import PHASH_SUSPECT_THRESHOLD

PY = sys.executable
ENV = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
tmp = tempfile.mkdtemp(prefix="b4int_")
proj = os.path.join(tmp, "proj")
ep = os.path.join(proj, "02_执行", "第01集")
kf_dir = os.path.join(ep, "资产", "关键帧")
ref_dir = os.path.join(ep, "资产", "角色资产")
os.makedirs(kf_dir); os.makedirs(ref_dir)
os.makedirs(os.path.join(proj, "01_内容", "剧集总览"))
os.makedirs(os.path.join(proj, "05_审查", "记录"))

def big_img(kind):
    """生成 >10KB、720x720 的纹理图（避开文件过小/低分辨率告警）"""
    random.seed(kind)
    img = Image.new('RGB', (720, 720))
    px = img.load()
    for y in range(720):
        for x in range(720):
            n = random.randrange(-6, 7)   # 逐像素噪声 → PNG 不可压缩至 10KB 以下
            if kind == 1:   # 亮方块角色
                base = (220, 220, 220) if 200 < x < 520 and 200 < y < 520 else (50, 50, 60)
            else:           # kind1 的结构反相（暗方块+亮背景）→ dHash 距离大，超阈存疑
                base = (50, 50, 60) if 200 < x < 520 and 200 < y < 520 else (220, 220, 220)
            px[x, y] = tuple(max(0, min(255, c + n)) for c in base)
    return img

# --- 项目文件 ---
with open(os.path.join(proj, "01_内容", "剧集总览", "剧集总览.yaml"), "w", encoding="utf-8") as f:
    yaml.dump({"project": {"main_aspect": "1:1"}}, f, allow_unicode=True)

with open(os.path.join(ep, "分镜.yaml"), "w", encoding="utf-8") as f:
    yaml.dump({"shots": [
        {"id": "镜头01", "generation": {"character_anchor": "资产/角色资产/角色A.png"}},
    ]}, f, allow_unicode=True)

with open(os.path.join(ep, "状态.yaml"), "w", encoding="utf-8") as f:
    yaml.dump({"episode": "第01集", "status": "生成中", "gates": {}}, f, allow_unicode=True)

# 自定义 gate规则（standalone，G2 无 require_human → 隔离测试 B4 拦截，避免 A1 先触发）
with open(os.path.join(proj, "05_审查", "gate规则.yaml"), "w", encoding="utf-8") as f:
    yaml.dump({"gates": {"G2": {"name": "关键帧", "target": ["02_执行/{第XX集}/资产/关键帧/"],
        "items": [{"id": "G2-1", "check": "构图与景别", "pass": "与分镜一致", "fail": "不符"}]}}}, f, allow_unicode=True)

# 关键帧 = kind1，参考图 = kind2（差异大 → 应存疑）
big_img(1).save(os.path.join(kf_dir, "S01_01_v1.png"))
big_img(2).save(os.path.join(ref_dir, "角色A.png"))

def run(script, *a):
    return subprocess.run([PY, os.path.join(SCRIPTS, script), proj, *a],
                          capture_output=True, text=True, encoding="utf-8", env=ENV)

print("=== B4 集成测试 ===")

# --- 1) check_keyframes 标记存疑，但 exit 0（不 FAIL）---
report = os.path.join(ep, "关键帧质检报告.yaml")
r = run("check_keyframes.py", "--episode", "第01集", "--output", report)
print(f"[1] check_keyframes exit={r.returncode}")
print("    stdout尾:", "\n        ".join(r.stdout.strip().splitlines()[-4:]))
assert r.returncode == 0, f"FAIL: 存疑不应导致 FAIL(exit≠0)，实得 {r.returncode}\n{r.stdout}\n{r.stderr}"
rep = yaml.safe_load(open(report, encoding="utf-8"))
susp = rep.get("consistency_suspect") or []
meta = (rep.get("items", {}).get("镜头01", {}) or {}).get("meta", {})
print(f"    consistency_suspect={susp}  meta.consistency_suspect={meta.get('consistency_suspect')}  phash_distance={meta.get('phash_distance')}")
assert susp == ["镜头01"], f"FAIL: 应标记镜头01存疑，实得 {susp}"
assert meta.get("consistency_suspect") is True and (meta.get("phash_distance") or 0) > PHASH_SUSPECT_THRESHOLD, "FAIL: meta 存疑/距离不符"
print("    ✅ 存疑已记录，且未误判为 FAIL")

# --- 2) 生成 G2 判定模板并回填 ---
r = run("run_gate.py", "--gate", "G2", "--episode", "第01集")
assert r.returncode == 0, f"run_checklist 失败: {r.stdout}\n{r.stderr}"
rec_path = os.path.join(proj, "05_审查", "记录", "第01集_G2.yaml")
assert os.path.exists(rec_path), "判定模板未生成"
rec = yaml.safe_load(open(rec_path, encoding="utf-8"))
rec["review_note"] = "查看镜头01关键帧 S01_01_v1.png，与角色参考图 资产/角色资产/角色A.png 比对，构图与分镜一致"
for it in rec.get("items", []):
    it["result"] = "pass"
    it["note"] = "S01_01_v1.png 构图与 分镜.yaml 景别一致"
yaml.dump(rec, open(rec_path, "w", encoding="utf-8"), allow_unicode=True, sort_keys=False)

# --- 3) agent 自审 → 应被 B4 拦截 (exit 1) ---
r = run("run_gate.py", "--gate", "G2", "--episode", "第01集", "--apply", "--reviewer", "agent")
print(f"[3] run_gate --apply --reviewer agent exit={r.returncode}")
print("    ", "\n     ".join(r.stdout.strip().splitlines()[-6:]))
assert r.returncode == 1, f"FAIL: 存疑项 agent 自审应被拒(exit1)，实得 {r.returncode}"
assert "B4" in r.stdout, "FAIL: 应提示 B4 拦截原因"
print("    ✅ agent 自审被 B4 拦截")

# --- 4) human 终审 → 应通过 (exit 0) 且记录 b4_consistency_suspect ---
r = run("run_gate.py", "--gate", "G2", "--episode", "第01集", "--apply", "--reviewer", "human")
print(f"[4] run_gate --apply --reviewer human exit={r.returncode}")
assert r.returncode == 0, f"FAIL: human 终审应通过，实得 {r.returncode}\n{r.stdout}\n{r.stderr}"
rec2 = yaml.safe_load(open(rec_path, encoding="utf-8"))
print(f"    b4_consistency_suspect={rec2.get('b4_consistency_suspect')}  review_type={rec2.get('review_type')}")
assert rec2.get("b4_consistency_suspect") == ["镜头01"], "FAIL: human 记录应含 b4 存疑清单"
assert rec2.get("review_type") == "human"
print("    ✅ human 终审通过并存疑在案")

# --- 5) 向后兼容：关键帧与参考图一致（无存疑）→ agent 自审应放行 ---
big_img(1).save(os.path.join(ref_dir, "角色A.png"))  # 参考图改成与关键帧相同
r = run("check_keyframes.py", "--episode", "第01集", "--output", report)
rep = yaml.safe_load(open(report, encoding="utf-8"))
print(f"[5] 一致场景 consistency_suspect={rep.get('consistency_suspect')}  exit={r.returncode}")
assert not (rep.get("consistency_suspect") or []), "FAIL: 一致时不应存疑"
# 重新回填模板（上一次 apply 已写回，需重置 items 供再次 apply）
rec = yaml.safe_load(open(rec_path, encoding="utf-8"))
rec.pop("b4_consistency_suspect", None); rec.pop("b4_consistency_note", None)
rec["review_note"] = "查看镜头01关键帧 S01_01_v1.png，与角色参考图一致"
for it in rec.get("items", []):
    it["result"] = "pass"; it["note"] = "S01_01_v1.png 与 资产/角色资产/角色A.png 一致"
yaml.dump(rec, open(rec_path, "w", encoding="utf-8"), allow_unicode=True, sort_keys=False)
# 用无红线自定义规则 + 无存疑 → agent 应放行
r = run("run_gate.py", "--gate", "G2", "--episode", "第01集", "--apply", "--reviewer", "agent")
print(f"    agent 自审(无存疑) exit={r.returncode}")
assert r.returncode == 0, f"FAIL: 无存疑时 agent 应放行，实得 {r.returncode}\n{r.stdout}\n{r.stderr}"
print("    ✅ 无存疑时 agent 放行（向后兼容）")

# --- 6) 向后兼容：无关键帧报告 → agent 不受 B4 影响 ---
os.remove(report)
rec = yaml.safe_load(open(rec_path, encoding="utf-8"))
rec.pop("b4_consistency_suspect", None); rec.pop("b4_consistency_note", None)
rec["review_completed"] = False
for it in rec.get("items", []):
    it["result"] = "pass"; it["note"] = "S01_01_v1.png 复核一致"
yaml.dump(rec, open(rec_path, "w", encoding="utf-8"), allow_unicode=True, sort_keys=False)
r = run("run_gate.py", "--gate", "G2", "--episode", "第01集", "--apply", "--reviewer", "agent")
print(f"[6] 无报告 agent 自审 exit={r.returncode}")
assert r.returncode == 0, f"FAIL: 无报告应跳过 B4，实得 {r.returncode}\n{r.stdout}\n{r.stderr}"
print("    ✅ 无报告时静默跳过 B4（存量兼容）")

print()
print("✅ B4 集成测试全部通过")
shutil.rmtree(tmp, ignore_errors=True)
