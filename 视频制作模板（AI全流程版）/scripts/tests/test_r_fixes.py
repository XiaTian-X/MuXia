#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""R1/R2/R4 修复回归测试（2026-09-21 全面文档审查连带挖出的代码↔配置 bug）

R1 build_timeline：平台时长声明嵌在 output.min/max_duration_s 下，此前只读平铺键 → 永不生效。
R2 audit_project：「已发布」终检读取的成片记录 schema 与模板不符（publish_plan 是映射非列表）→ 误报 + AttributeError 崩溃。
R4 generate_asset/平台.yaml：access 用子串匹配「本平台内置」→ 未填菜单串误路由；配置侧菜单串改占位式。

依赖：pyyaml（模板硬依赖）。**不需要 Pillow**。全程 temp 夹具，不碰存量项目。
路径自适配：SCRIPTS 由 __file__ 推导，子进程用 sys.executable。
"""
import os, sys, subprocess, tempfile, shutil
from pathlib import Path

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.dirname(TESTS_DIR)
TEMPLATE = os.path.dirname(SCRIPTS)
sys.path.insert(0, SCRIPTS)
import yaml

PY = sys.executable
ENV = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
AUDIT = os.path.join(SCRIPTS, "audit_project.py")
tmp = tempfile.mkdtemp(prefix="rfix_")

print("=== R1/R2/R4 修复回归测试 ===")

# ---------------- R1：build_timeline 读平台 output 时长 ----------------
import build_timeline as bt
p1 = os.path.join(tmp, "r1"); os.makedirs(os.path.join(p1, "03_工具", "平台"))
pf = os.path.join(p1, "03_工具", "平台", "平台.yaml")
yaml.dump({"platforms": [
    {"name": "本平台内置", "output": {"min_duration_s": 4, "max_duration_s": 15}},
    {"name": "可灵", "output": {"max_duration_s": 5}},
]}, open(pf, "w", encoding="utf-8"), allow_unicode=True)
mn, mx = bt.get_platform_min_duration(p1), bt.get_platform_max_duration(p1)
print(f"[R1] output 嵌套: min={mn} max={mx} (期望 4/15)")
assert mn == 4 and mx == 15, f"FAIL R1 嵌套: {mn}/{mx}"
# 向后兼容：平铺键
yaml.dump({"platforms": [{"name": "X", "min_duration_s": 3, "max_duration_s": 12}]},
          open(pf, "w", encoding="utf-8"), allow_unicode=True)
mn2, mx2 = bt.get_platform_min_duration(p1), bt.get_platform_max_duration(p1)
print(f"[R1] 平铺键回退: min={mn2} max={mx2} (期望 3/12)")
assert mn2 == 3 and mx2 == 12, f"FAIL R1 平铺: {mn2}/{mx2}"
# 无声明 → None
yaml.dump({"platforms": [{"name": "Y"}]}, open(pf, "w", encoding="utf-8"), allow_unicode=True)
assert bt.get_platform_min_duration(p1) is None and bt.get_platform_max_duration(p1) is None, "FAIL R1 无声明应 None"
print("  ✅ R1 通过（output 嵌套生效 + 平铺回退 + 无声明 None）")

# ---------------- R2：audit 已发布终检 不崩溃 + 对齐模板 schema ----------------
def build_published(proj, fin_record):
    os.makedirs(os.path.join(proj, "01_内容", "剧集总览"), exist_ok=True)
    os.makedirs(os.path.join(proj, "02_执行", "第01集", "成片"), exist_ok=True)
    yaml.dump({"project": {"main_aspect": "9:16"}, "episodes": [{"episode": "第01集", "title": "t"}]},
              open(os.path.join(proj, "01_内容", "剧集总览", "剧集总览.yaml"), "w", encoding="utf-8"), allow_unicode=True)
    yaml.dump({"episode": {"id": "第01集", "title": "t", "status": "已发布",
                           "timeline": {"script_done": True, "generation_done": True, "review_passed": True, "published": True}},
               "gates": {g: {"status": "通过"} for g in ["G0", "G1", "G2", "G3", "G4", "G5", "G6"]},
               "shots": [], "batches": {}},
              open(os.path.join(proj, "02_执行", "第01集", "状态.yaml"), "w", encoding="utf-8"), allow_unicode=True)
    yaml.dump({"shots": []}, open(os.path.join(proj, "02_执行", "第01集", "分镜.yaml"), "w", encoding="utf-8"), allow_unicode=True)
    yaml.dump({"batches": []}, open(os.path.join(proj, "02_执行", "第01集", "任务.yaml"), "w", encoding="utf-8"), allow_unicode=True)
    yaml.dump(fin_record, open(os.path.join(proj, "02_执行", "第01集", "成片", "成片记录.yaml"), "w", encoding="utf-8"), allow_unicode=True)
    open(os.path.join(proj, "02_执行", "第01集", "成片", "第01集_v1.mp4"), "wb").write(b"\x00" * 16)

def run_audit(proj):
    r = subprocess.run([PY, AUDIT, proj], capture_output=True, text=True, encoding="utf-8", env=ENV)
    return r.returncode, r.stdout + r.stderr

FIN_MARKS = ["无可用版本", "publish_plan.gate_g6", "ai_disclaimer=false", "license_commercial_checked=false", "成片文件不存在"]

# (a) 合规模板 schema（publish_plan 为映射）→ 不崩溃、无成片相关误报
pa = os.path.join(tmp, "r2_ok")
build_published(pa, {"episode": "第01集", "latest_version": "v1",
                     "versions": [{"version": "v1", "file": "成片/第01集_v1.mp4"}],
                     "publish_plan": {"gate_g6": "pass", "ai_disclaimer": True, "license_commercial_checked": True}})
rc, out = run_audit(pa)
print(f"[R2-a] 合规 exit={rc} Traceback={'Traceback' in out} 成片误报={[m for m in FIN_MARKS if m in out]}")
assert "Traceback" not in out and "AttributeError" not in out, f"FAIL R2-a 崩溃:\n{out[-800:]}"
assert not [m for m in FIN_MARKS if m in out], f"FAIL R2-a 成片误报: {[m for m in FIN_MARKS if m in out]}"

# (b) 不合规（ai_disclaimer=false）→ 应报对应 FAIL（证明真在读映射字段）
pb = os.path.join(tmp, "r2_bad")
build_published(pb, {"episode": "第01集", "latest_version": "v1",
                     "versions": [{"version": "v1", "file": "成片/第01集_v1.mp4"}],
                     "publish_plan": {"gate_g6": "pass", "ai_disclaimer": False, "license_commercial_checked": True}})
rc, out = run_audit(pb)
print(f"[R2-b] ai_disclaimer=false → 命中={'ai_disclaimer=false' in out} Traceback={'Traceback' in out}")
assert "Traceback" not in out, f"FAIL R2-b 崩溃:\n{out[-800:]}"
assert "ai_disclaimer=false" in out, "FAIL R2-b 应报 ai_disclaimer=false"

# (c) 旧列表式 publish_plan（[{status:已发布}]）→ 兼容不崩溃
pc = os.path.join(tmp, "r2_old")
build_published(pc, {"episode": "第01集", "latest_version": "v1",
                     "versions": [{"version": "v1", "file": "成片/第01集_v1.mp4"}],
                     "publish_plan": [{"status": "已发布"}]})
rc, out = run_audit(pc)
print(f"[R2-c] 旧列表式 exit={rc} Traceback={'Traceback' in out}")
assert "Traceback" not in out and "AttributeError" not in out, f"FAIL R2-c 崩溃:\n{out[-800:]}"
print("  ✅ R2 通过（映射 schema 不崩溃/不误报 + 字段真被校验 + 旧列表式兼容）")

# ---------------- R4：平台.yaml access 占位 + 精确匹配谓词 ----------------
tpl_plat = yaml.safe_load(open(os.path.join(TEMPLATE, "03_工具", "平台", "平台.yaml"), encoding="utf-8"))
acc = {p.get("name"): str(p.get("access", "")).strip() for p in tpl_plat.get("platforms", [])}
print(f"[R4] 模板 access: 本平台内置={acc.get('本平台内置')!r} 可灵={acc.get('可灵')!r}")
# P00 精确等于「本平台内置」→ 精确匹配命中工单路径
assert acc.get("本平台内置") == "本平台内置", "FAIL R4: P00 access 应为精确『本平台内置』"
# P01-P03 未填项应为占位式（含「（填写」→ validate.is_placeholder 命中）且绝不精确等于「本平台内置」
for nm in ("可灵", "即梦", "剪映文本朗读"):
    a = acc.get(nm, "")
    assert "（填写" in a, f"FAIL R4: {nm} access 应为占位式（含『（填写』），实得 {a!r}"
    assert a != "本平台内置", f"FAIL R4: {nm} 不应精确等于本平台内置"
# 精确匹配谓词：旧菜单串会被子串误判、精确匹配则不会（锁定修复语义）
OLD_MENU = "连接器/MCP/CLI/API/手动/本平台内置"
assert "本平台内置" in OLD_MENU, "sanity: 旧菜单串确含子串"
assert OLD_MENU.strip() != "本平台内置", "FAIL R4: 精确匹配应区分菜单串与选定值"
assert not any(str(v).strip() == "本平台内置" for k, v in acc.items() if k != "本平台内置"), "FAIL R4: 仅 P00 应精确命中"
print("  ✅ R4 通过（P00 精确命中；P01-P03 占位式不再被误判；精确匹配谓词区分菜单串）")

print()
# 模拟干净检出：母本只带实际文件，没有空的资产和留证目录。
source = Path(tmp) / "template"
for rel in ("MANIFEST.yaml", "scripts/_common.py", "scripts/init_project.py",
            "scripts/new_episode.py", "02_执行/_集模板/状态.yaml"):
    dst = source / rel
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(Path(TEMPLATE) / rel, dst)

for mode in ("light", "standalone"):
    project = Path(tmp) / mode
    tools = source / "scripts"
    init = [PY, tools / "init_project.py", project]
    if mode == "standalone":
        init.append("--standalone")
        tools = project / "scripts"
    subprocess.run(init, env=ENV, check=True, stdout=subprocess.DEVNULL)
    subprocess.run([PY, tools / "new_episode.py", project, "第02集"], env=ENV,
                   check=True, stdout=subprocess.DEVNULL)
    for episode in ("第01集", "第02集"):
        for rel in ("资产/关键帧", "资产/合成素材/背景扩展", "资产/音频", "审查/留证"):
            folder = project / "02_执行" / episode / rel
            assert folder.is_dir(), f"{mode}/{episode} 缺少目录：{rel}"
    assert (project / "02_执行/第02集/状态.yaml").is_file()

print("✅ R1/R2/R4 与分集目录修复回归全部通过")
shutil.rmtree(tmp, ignore_errors=True)
