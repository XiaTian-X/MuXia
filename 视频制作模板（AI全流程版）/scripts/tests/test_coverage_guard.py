#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""#7b 回归测试：run_gate --apply「记录项须覆盖规则全集」守卫

回归用途：验证 A1 加固 #7b——从判定记录里删掉检查项（尤其红线项）不能「少审」蒙混：
  ① 记录覆盖规则全 2 项且逐项合规 → --apply --reviewer human 通过（exit 0）；
  ② 删掉普通项 → --apply 拒（exit 1），提示「缺少规则要求的检查项」；
  ③ 删掉红线项（require_human）→ --apply 拒（exit 1），额外点名红线项「删项不能免审」；
  ④ 记录为规则超集（含额外项）→ 守卫只查「规则⊆记录」，不误拦（exit 0，向后兼容）。
夹具用**自定义 standalone G2 规则**（含 1 红线 + 1 普通项）。全程 --reviewer human 以隔离 A1 的 agent 拦截，
使断言精确落在 #7b 覆盖守卫上。仅依赖 pyyaml（无需 Pillow）。
路径自适配：SCRIPTS 由 __file__ 推导，子进程用 sys.executable。
"""
import os, sys, subprocess, tempfile, shutil

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.dirname(TESTS_DIR)          # scripts/tests/ → scripts/
sys.path.insert(0, SCRIPTS)

import yaml

PY = sys.executable
ENV = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
tmp = tempfile.mkdtemp(prefix="cov7b_")
proj = os.path.join(tmp, "proj")
ep = os.path.join(proj, "02_执行", "第01集")
os.makedirs(ep)
os.makedirs(os.path.join(proj, "01_内容", "剧集总览"))
os.makedirs(os.path.join(proj, "05_审查", "记录"))
rec_path = os.path.join(proj, "05_审查", "记录", "第01集_G2.yaml")

# --- 项目文件 ---
with open(os.path.join(proj, "01_内容", "剧集总览", "剧集总览.yaml"), "w", encoding="utf-8") as f:
    yaml.dump({"project": {"main_aspect": "16:9"}}, f, allow_unicode=True)
with open(os.path.join(ep, "状态.yaml"), "w", encoding="utf-8") as f:
    yaml.dump({"episode": "第01集", "status": "生成中", "gates": {}}, f, allow_unicode=True)

# 自定义 gate规则：G2 含 1 红线项(G2-1 require_human) + 1 普通项(G2-2)
RULES_PATH = os.path.join(proj, "05_审查", "gate规则.yaml")
RULES = {"gates": {"G2": {"name": "关键帧", "target": ["02_执行/{第XX集}/资产/关键帧/"],
    "items": [
        {"id": "G2-1", "check": "品牌与水印", "pass": "无品牌/无水印", "fail": "有", "require_human": True},
        {"id": "G2-2", "check": "构图与景别", "pass": "与分镜一致", "fail": "不符"},
    ]}}}
def write_rules():
    with open(RULES_PATH, "w", encoding="utf-8") as f:
        yaml.dump(RULES, f, allow_unicode=True)
write_rules()

def run(*a):
    return subprocess.run([PY, os.path.join(SCRIPTS, "run_gate.py"), proj, *a],
                          capture_output=True, text=True, encoding="utf-8", env=ENV)

def gen_full_record():
    """生成判定表并回填为「全项合规」（含证据指向的 note），供各场景改写。"""
    if os.path.exists(rec_path):
        os.remove(rec_path)  # 独立夹具需要全新的规则表；生产命令重跑会续用已有表。
    r = run("--gate", "G2", "--episode", "第01集")
    assert r.returncode == 0, f"run_checklist 失败: {r.stdout}\n{r.stderr}"
    rec = yaml.safe_load(open(rec_path, encoding="utf-8"))
    rec["review_note"] = "查看 资产/关键帧/S01_01_v1.png，逐项确认无品牌水印、构图与分镜一致"
    for it in rec.get("items", []):
        it["result"] = "pass"
        it["note"] = "S01_01_v1.png 与 分镜.yaml 景别一致，四角无品牌/水印"
    yaml.dump(rec, open(rec_path, "w", encoding="utf-8"), allow_unicode=True, sort_keys=False)
    return rec

print("=== #7b 覆盖守卫 集成测试 ===")

# --- 1) 全覆盖 + 逐项合规 → human 通过 (exit 0) ---
gen_full_record()
r = run("--gate", "G2", "--episode", "第01集", "--apply", "--reviewer", "human")
print(f"[1] 全覆盖 --apply human exit={r.returncode}")
assert r.returncode == 0, f"FAIL: 全覆盖应通过，实得 {r.returncode}\n{r.stdout}\n{r.stderr}"
print("    ✅ 全覆盖记录正常通过")

# --- 2) 删掉普通项 G2-2 → 拒 (exit 1) ---
rec = yaml.safe_load(open(rec_path, encoding="utf-8"))
rec["items"] = [it for it in rec["items"] if it.get("id") != "G2-2"]
rec["review_completed"] = False
yaml.dump(rec, open(rec_path, "w", encoding="utf-8"), allow_unicode=True, sort_keys=False)
r = run("--gate", "G2", "--episode", "第01集", "--apply", "--reviewer", "human")
print(f"[2] 删普通项 --apply exit={r.returncode}")
print("    ", "\n     ".join(r.stdout.strip().splitlines()[-4:]))
assert r.returncode == 1, f"FAIL: 缺项应被拒(exit1)，实得 {r.returncode}"
assert "缺少规则要求的检查项" in r.stdout and "G2-2" in r.stdout, "FAIL: 应点名缺失项 G2-2"
print("    ✅ 删普通项被覆盖守卫拦截")

# --- 3) 删掉红线项 G2-1 → 拒 (exit 1) 且点名红线 ---
gen_full_record()
rec = yaml.safe_load(open(rec_path, encoding="utf-8"))
rec["items"] = [it for it in rec["items"] if it.get("id") != "G2-1"]
rec["review_completed"] = False
yaml.dump(rec, open(rec_path, "w", encoding="utf-8"), allow_unicode=True, sort_keys=False)
r = run("--gate", "G2", "--episode", "第01集", "--apply", "--reviewer", "human")
print(f"[3] 删红线项 --apply human exit={r.returncode}")
print("    ", "\n     ".join(r.stdout.strip().splitlines()[-4:]))
assert r.returncode == 1, f"FAIL: 删红线项应被拒(exit1)，实得 {r.returncode}"
assert "G2-1" in r.stdout and "红线" in r.stdout, "FAIL: 应点名红线项 G2-1「删项不能免审」"
print("    ✅ 删红线项被拦截并点名（删项不能免审）")

# --- 4) 记录为规则超集（多出一项）→ 守卫只查「规则⊆记录」，不要求相等 → 放行 (exit 0) ---
# 说明：find_rules_file 在项目无规则副本时回退到**模板**规则（既有 A1 设计），故「无规则」不可达；
#       此处改测更真实的向后兼容面——记录含额外项不应被覆盖守卫误拦。
gen_full_record()
rec = yaml.safe_load(open(rec_path, encoding="utf-8"))
rec["review_completed"] = False
rec["items"].append({"id": "G2-X", "check": "额外自选项", "result": "pass",
                     "note": "S01_01_v1.png 额外复核项，与 分镜.yaml 一致"})
for it in rec.get("items", []):
    it["result"] = "pass"
    if not (it.get("note") or "").strip():
        it["note"] = "S01_01_v1.png 复核：无品牌水印、构图与分镜一致"
yaml.dump(rec, open(rec_path, "w", encoding="utf-8"), allow_unicode=True, sort_keys=False)
r = run("--gate", "G2", "--episode", "第01集", "--apply", "--reviewer", "human")
print(f"[4] 记录超集 --apply human exit={r.returncode}")
assert "缺少规则要求的检查项" not in r.stdout, "FAIL: 记录为超集时覆盖守卫不应触发"
assert r.returncode == 0, f"FAIL: 超集记录应通过，实得 {r.returncode}\n{r.stdout}\n{r.stderr}"
print("    ✅ 记录含额外项不被误拦（守卫只查缺失，不要求相等）")

print()
print("✅ #7b 覆盖守卫 集成测试全部通过")
shutil.rmtree(tmp, ignore_errors=True)
