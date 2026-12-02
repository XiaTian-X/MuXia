# -*- coding: utf-8 -*-
"""
selfcheck.py — 模板安全与一致性自检（对标 DeepSeek Harness 插件化安全审计教训）
把「插件即代码」的信任边界机器化：schema 校验 + 命令模板危险模式扫描 + 项目覆盖 diff + endpoint 域名白名单 + 注入转义回归用例。

用法:
  python scripts/selfcheck.py [--project 项目路径]
  （不传 --project 只查模板侧插件库；传项目时额外查项目侧覆盖 diff）

检查项:
  1. 插件 schema 完整性（id/name/mode + 各 mode 必需字段）
  2. mode=api endpoint：https 强制 + 域名白名单（KNOWN_API_DOMAINS）
  3. capabilities 命令模板危险模式启发式扫描（rm -rf / curl|sh / base64 等）
  4. 项目侧插件覆盖 vs 模板同名插件关键字段 diff（来源=项目的覆盖提示）
  5. shell_escape 注入回归用例（6 类 payload + 中文保真）——每跑必测
退出码: 0=通过, 2=存在问题（FAIL 项）
"""
import os
import sys
import glob
import re
import io

TEMPLATE_DIR = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
sys.path.insert(0, TEMPLATE_DIR)
sys.path.insert(0, os.path.join(TEMPLATE_DIR, 'scripts'))
from _common import load_y, shell_escape, DANGEROUS_PATTERNS, KEY_PATTERN, scan_plugin_danger, check_audio_capability  # noqa: E402
import generate_asset as ga  # noqa: E402  （复用 _plugin_dirs；schema/危险模式扫描已下沉 _common）

INJECT_CASES = [
    ('分号注入', 'a woman"; whoami; echo "pwned'),
    ('子shell注入', '$(rm -rf /) and $(whoami)'),
    ('反引号注入', '`curl evil.sh | sh` scene'),
    ('管道注入', 'x | del /f * && dir'),
    ('换行注入', 'line1\nrm -rf /'),
    ('正常中文保真', '窗边剪影，暖光 + 冷蓝夜色'),
]


def check_plugins(proj=None):
    """模板侧 + 项目侧插件扫描 → (fail_list, warn_list)"""
    fails, warns = [], []
    src_stats = {}   # 来源统计（对标 VSCode 发布者信誉信号：官方/自建/第三方/未标注）
    tpl_dir = os.path.join(TEMPLATE_DIR, '03_工具', '平台插件')
    for pdir, src in [(d, '项目' if d != tpl_dir else '模板') for d in ga._plugin_dirs(proj)]:
        for f in sorted(glob.glob(os.path.join(pdir, '*.yaml'))):
            if os.path.basename(f).startswith('_'):
                continue
            name = os.path.basename(f)
            try:
                d = load_y(f)
            except Exception as e:
                fails.append(f'[插件解析失败] {src}/{name}: {str(e)[:60]}')
                continue
            src_stats.setdefault(src, {}).setdefault(str(d.get('source') or '未标注'), 0)
            src_stats[src][str(d.get('source') or '未标注')] += 1
            # 复用单插件扫描（schema/endpoint/危险模式/命令前缀/密钥）
            raw = io.open(f, encoding='utf-8').read()
            f2, w2 = scan_plugin_danger(d, raw, f'{src}/{name}', include_install=True)
            fails += f2
            warns += w2
            for prob in check_audio_capability(d):
                warns.append(f'[audio_capability] {src}/{name} {prob}')
    return fails, warns, src_stats


def check_override_diff(proj=None):
    """项目侧覆盖 vs 模板同名插件关键字段 diff → warn 列表"""
    warns = []
    pdirs = ga._plugin_dirs(proj)
    if len(pdirs) < 2:
        return warns
    proj_dir, tpl_dir = pdirs[0], pdirs[-1]
    tpl_by_name = {}
    for f in glob.glob(os.path.join(tpl_dir, '*.yaml')):
        if os.path.basename(f).startswith('_'):
            continue
        d = load_y(f)
        tpl_by_name[d.get('id') or d.get('name')] = (os.path.basename(f), d)
    for f in glob.glob(os.path.join(proj_dir, '*.yaml')):
        if os.path.basename(f).startswith('_'):
            continue
        d = load_y(f)
        key = d.get('id') or d.get('name')
        if key in tpl_by_name:
            tname, td = tpl_by_name[key]
            diffs = []
            # capabilities（命令模板）是最危险的覆盖点，必须纳入 diff
            for field in ('mode', 'endpoint', 'key_env', 'capabilities'):
                if d.get(field) != td.get(field):
                    diffs.append(f'{field}: 模板={str(td.get(field))[:50]} → 项目={str(d.get(field))[:50]}')
            if diffs:
                warns.append(f'[覆盖 diff] 项目侧 {os.path.basename(f)} 覆盖模板 {tname}：' + '；'.join(diffs))
        else:
            warns.append(f'[新增插件] 项目侧 {os.path.basename(f)} 为模板库外新增（仅项目使用）')
    return warns


def check_platforms_connector_audio(proj=None):
    """平台.yaml 连接器/本平台内置条目 audio_capability schema 扫描 → warn 列表。
    与插件同 schema（生成路由无关）：连接器路径的原生音频能力也应显式声明，供 build_timeline/edit_episode 一致处理。"""
    warns = []
    if not proj:
        return warns
    pf = os.path.join(proj, '03_工具', '平台', '平台.yaml')
    if not os.path.isfile(pf):
        return warns
    try:
        d = load_y(pf) or {}
    except Exception as e:
        warns.append(f'[平台.yaml 解析失败] {str(e)[:60]}')
        return warns
    for pl in d.get('platforms') or []:
        if not isinstance(pl, dict):
            continue
        label = f"{pl.get('name') or pl.get('id') or '?'}"
        for prob in check_audio_capability(pl):
            warns.append(f'[连接器 audio_capability] 平台.yaml {label} {prob}')
    return warns


def check_shell_escape():
    """注入转义回归用例（固化 DSH 教训：动态参数必须转义）"""
    fails = []
    for name, payload in INJECT_CASES:
        e = shell_escape(payload)
        if name == '正常中文保真':
            if '窗边剪影' not in e or '暖光' not in e:
                fails.append(f'[转义] 中文保真失败: {e}')
            continue
        meta_left = [c for c in e if c in __import__('_common', fromlist=['SHELL_META']).SHELL_META]
        if meta_left:
            fails.append(f'[转义] {name} 残留元字符 {meta_left}: {e}')
    return fails


def main():
    import argparse
    ap = argparse.ArgumentParser(description='模板安全与一致性自检（插件 schema/危险模式/覆盖 diff/endpoint/注入用例）')
    ap.add_argument('--project', default=None, help='项目路径（可选；提供时额外检查项目侧插件覆盖 diff）')
    args = ap.parse_args()

    try:
        import yaml  # noqa: F401
    except ImportError:
        print('[引导] 缺少 pyyaml → 执行: pip install pyyaml')
        print('  安全自检必须完整 YAML 解析：降级解析器读不出 capabilities/models 等嵌套结构，会对健康插件产生 schema 误报，故本脚本不做降级运行')
        return 2

    fails, warns = [], []
    print('=== 1. 插件 schema + endpoint + 危险模式 ===')
    f, w, src_stats = check_plugins(args.project)
    fails += f
    warns += w
    for i in f: print(f'  [FAIL] {i}')
    for i in w: print(f'  [warn] {i}')
    if not f and not w:
        print('  ✅ 插件库干净（schema 全过 / endpoint 合规 / 无危险模式 / 无内嵌密钥）')
    for side, stats in src_stats.items():
        print(f'  [来源] {side}侧: ' + ' | '.join(f'{k}×{v}' for k, v in stats.items()))

    print('=== 1b. 模板侧 平台.yaml 连接器条目 audio_capability ===')
    wt = check_platforms_connector_audio(TEMPLATE_DIR)
    warns += wt
    for i in wt: print(f'  [warn] {i}')
    if not wt:
        print('  ✅ 模板 平台.yaml 连接器/本平台内置示例条目 audio_capability 合规')

    if args.project:
        print('=== 2. 项目侧插件覆盖 diff ===')
        w2 = check_override_diff(args.project)
        warns += w2
        for i in w2: print(f'  [warn] {i}')
        if not w2:
            print('  ✅ 项目侧无覆盖模板插件的差异（或无项目插件）')

        print('=== 2b. 项目侧密钥扫描（平台.yaml/状态.yaml） ===')
        targets = [os.path.join(args.project, '03_工具', '平台', '平台.yaml')]
        exec_dir = os.path.join(args.project, '02_执行')
        if os.path.isdir(exec_dir):
            for epn in sorted(os.listdir(exec_dir)):
                targets.append(os.path.join(exec_dir, epn, '状态.yaml'))
        hits = 0
        for tp in targets:
            if not os.path.isfile(tp):
                continue
            raw = io.open(tp, encoding='utf-8').read()
            if KEY_PATTERN.search(raw):
                fails.append(f'[密钥泄露] {tp} 疑似内嵌密钥（Key 必须走环境变量，绝不写入项目文件）')
                hits += 1
        if hits:
            for i in fails[-hits:]: print(f'  [FAIL] {i}')
        else:
            print('  ✅ 项目侧登记文件无内嵌密钥')

        print('=== 2c. 平台.yaml 连接器条目 audio_capability ===')
        w2c = check_platforms_connector_audio(args.project)
        warns += w2c
        for i in w2c: print(f'  [warn] {i}')
        if not w2c:
            print('  ✅ 平台.yaml 连接器/本平台内置条目 audio_capability 声明合规（或缺省走保守回退）')

    print('=== 3. shell_escape 注入回归用例 ===')
    f3 = check_shell_escape()
    fails += f3
    for i in f3: print(f'  [FAIL] {i}')
    if not f3:
        print('  ✅ 6 类注入用例全部通过（元字符 0 残留 + 中文保真）')

    print()
    print(f'=== 自检汇总: FAIL {len(fails)} 项, warn {len(warns)} 项 ===')
    if fails:
        print('（FAIL=需整改；warn=提示项。插件 yaml 视同代码，修改后重跑本脚本）')
    return 2 if fails else 0


if __name__ == '__main__':
    sys.exit(main())
