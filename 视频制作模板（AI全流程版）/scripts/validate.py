#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
validate.py — 校验项目状态机、依赖与跨文件一致性
用法: python validate.py <项目路径> [--stage S0..S5] [--strict]
动作:
  1. 校验 YAML 可解析
  2. 校验状态枚举合法（MANIFEST state_machine）
  3. 校验集目录结构（状态/分镜/任务存在）
  4. 校验 Gate 依赖（前一层通过才能进入下一层）
  5. 校验剧本非占位（S1+）
  6. 校验分镜 shots 与状态 shots 一致（S2+）
  7. 校验内容层引用文件存在性（角色卡/场景卡指向的资产）
  8. 校验剧集总览与状态/分镜的集数、标题、时长一致性（S2+）
退出码: 0=通过, 1=校验失败
"""
import os, sys, argparse, glob

def load(path):
    try:
        import yaml
    except ImportError:
        print('[引导] 缺少 pyyaml → 执行: pip install pyyaml（本脚本需完整 YAML 解析，不做降级）')
        sys.exit(2)
    with open(path, encoding='utf-8') as f:
        return yaml.safe_load(f)

def is_placeholder(text):
    """占位检测：含第XX集/（填写/（如：等模板占位即视为未填充"""
    return any(k in text for k in ['第XX集', '（填写', '（如：', '(填写', '填写日期'])

def count_speech_chars(text):
    """统计有效发声字符数（中文按字、英文/数字按词），排除标点与空白——与 check_audio 口径一致"""
    if not text:
        return 0
    import re
    return len(re.findall(r'[\u4e00-\u9fff]', text)) + len(re.findall(r'[A-Za-z0-9]+', text))

# 工具层定位：脚本位于 <模板>/scripts/，模板根 = scripts/..（MANIFEST/审查规则/标准库在模板，轻量项目不复制）
TEMPLATE_DIR = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))

def find_manifest(proj):
    """优先读项目内 MANIFEST（standalone 自包含项目），否则读模板 MANIFEST（轻量项目）"""
    local = os.path.join(proj, 'MANIFEST.yaml')
    if os.path.exists(local):
        return local
    tpl = os.path.join(TEMPLATE_DIR, 'MANIFEST.yaml')
    return tpl if os.path.exists(tpl) else None

def check_status_evidence(proj, ep, ep_name, st, cur, errors):
    """A3：集状态 ↔ 证据一致性（防跳级）。高阶状态必须有对应门禁/产物支撑，否则 error。
    只约束高阶状态（剪辑中/待发布/已发布）；合法在制项目（待策划/策划中/生成中/审查中）不误伤（向后兼容）。"""
    status = cur.get('status')
    gates = st.get('gates') or {}

    def gate_passed(g):
        v = gates.get(g)
        s = v.get('status') if isinstance(v, dict) else v
        return s in ('通过', '已通过')

    def gate_satisfied(g):
        # 【L2】gate 增「不适用」语义：空镜/无对应资产的门禁（如无角色→G1、无关键帧→G2、无旁白→G4）
        #   可标「不适用」，视为满足高阶状态前置；G5/G6 仍须真实通过（见下）。
        #   是否确属 N/A 由 agent/用户如实标注并承担审计责任（run_gate 记录仍须留存）。
        v = gates.get(g)
        s = v.get('status') if isinstance(v, dict) else v
        return gate_passed(g) or s == '不适用'

    if status in ('剪辑中', '待发布', '已发布'):
        miss_g = [g for g in ('G0', 'G1', 'G2', 'G3', 'G4') if not gate_satisfied(g)]
        if miss_g:
            errors.append(f'{ep_name}: 状态「{status}」但 Gate 未全通过（缺 {",".join(miss_g)}）→ 疑似状态跳级，请先完成审查')
        if not os.path.exists(os.path.join(ep, '时间轴.yaml')):
            errors.append(f'{ep_name}: 状态「{status}」但 时间轴.yaml 不存在（应先 build_timeline.py）')
    if status in ('待发布', '已发布'):
        if not gate_passed('G5'):
            errors.append(f'{ep_name}: 状态「{status}」但 G5 未通过 → 疑似状态跳级')
        if not glob.glob(os.path.join(ep, '成片', '*.mp4')):
            errors.append(f'{ep_name}: 状态「{status}」但 成片/*.mp4 不存在')
    if status == '已发布':
        if not gate_passed('G6'):
            errors.append(f'{ep_name}: 状态「已发布」但 G6 未通过 → 疑似状态跳级')
        if not os.path.exists(os.path.join(ep, '成片', '成片记录.yaml')):
            errors.append(f'{ep_name}: 状态「已发布」但 成片记录.yaml 不存在')


def untouched_episode_template(proj, ep_name, filename):
    """显式 S0 可以放行独立项目里尚未编辑的母本副本，不影响真实进度证据。"""
    from _common import yaml_or_exit
    if not os.path.isfile(os.path.join(proj, 'MANIFEST.yaml')):
        return False
    root = os.path.join(proj, '02_执行')
    template = os.path.join(root, '_集模板', filename)
    if not os.path.isfile(template):
        return False
    yaml = yaml_or_exit()
    try:
        with open(template, encoding='utf-8') as file:
            reference = file.read()
        return (is_placeholder(reference) and
                load(os.path.join(root, ep_name, filename)) ==
                yaml.safe_load(reference.replace('第XX集', ep_name)))
    except (OSError, yaml.YAMLError):
        return False


def check_episode(proj, ep_name, manifest, stage, errors, warns):
    ep = os.path.join(proj, '02_执行', ep_name)
    required = ['状态.yaml', '分镜.yaml', '任务.yaml']
    if stage in ('S0', 'S1'):
        # S0/S1 阶段集执行层可能尚未建立：三件套全缺属正常，不报错（内容层由 check_script/check_content_refs 负责）
        if not any(os.path.exists(os.path.join(ep, r)) for r in required):
            return
        if stage == 'S0' and all(untouched_episode_template(proj, ep_name, r) for r in required):
            return
    for req in required:
        if not os.path.exists(os.path.join(ep, req)):
            errors.append(f'{ep_name}: 缺少 {req}')
            return  # 缺必需文件则不再深入

    # ---- 1. 状态.yaml ----
    status_file = os.path.join(ep, '状态.yaml')
    try:
        st = load(status_file) or {}
    except Exception as e:
        errors.append(f'{ep_name} 状态.yaml 解析失败: {e}')
        return

    ep_states = (manifest.get('state_machine') or {}).get('episode') or []
    cur_raw = st.get('episode')
    # 兼容嵌套（episode 为 dict）与旧式扁平（episode 为标量 id，status/title 在顶层）两种 schema
    if isinstance(cur_raw, dict):
        cur = cur_raw
    else:
        cur = {
            'id': cur_raw if isinstance(cur_raw, str) else None,
            'title': st.get('title'),
            'status': st.get('status'),
        }
    if cur.get('status') not in ep_states:
        errors.append(f'{ep_name}: 集状态「{cur.get("status")}」非法，应为 {ep_states}')
    if is_placeholder(str(cur.get('id', ''))) or is_placeholder(str(cur.get('title', ''))):
        errors.append(f'{ep_name}: 状态.yaml 仍为模板占位（id/title 未填充）')

    # A3：状态 ↔ 证据一致性（防跳级；只约束高阶状态，合法在制项目不误伤）
    check_status_evidence(proj, ep, ep_name, st, cur, errors)

    astates = (manifest.get('state_machine') or {}).get('asset') or []
    for shot in st.get('shots') or []:
        for field in ['keyframe', 'video']:
            s = (shot.get(field) or {}).get('status')
            if s and s not in astates:
                errors.append(f'{ep_name} {shot.get("id")} {field}: 状态「{s}」非法')

    # gate 状态枚举校验
    for g, v in (st.get('gates') or {}).items():
        if isinstance(v, dict) and v.get('status') not in ('未执行', '执行中', '通过', '返工', '不适用'):
            errors.append(f'{ep_name} gates.{g}: 状态「{v.get("status")}」非法')

    # ---- 2. 分镜.yaml ----
    try:
        story = load(os.path.join(ep, '分镜.yaml')) or {}
    except Exception as e:
        errors.append(f'{ep_name} 分镜.yaml 解析失败: {e}')
        return

    shots = story.get('shots') or []
    if not shots:
        errors.append(f'{ep_name}: 分镜为空（无镜头）')

    def _dur(s):
        try:
            return int(float((s or {}).get('duration_s') or 0))
        except (TypeError, ValueError):
            return 0

    total = sum(_dur(s) for s in shots)
    warns.append(f'{ep_name}: 分镜总时长 {total}s（{len(shots)} 镜头）')

    # ---- 2b. 音画对齐源头字段合法性 + 旁白字数 vs budget（P0-6；字段可选，声明则校验，旧实例跳过）----
    SHOT_TYPES = ('narration', 'dialogue', 'mixed')
    MOTION_LEVELS = ('低', '中', '高')
    AMBIENT_SOURCES = ('native', 'library', 'generated')
    for s in shots:
        sid = s.get('id', '?')
        stype = s.get('shot_type')
        if stype is not None and stype not in SHOT_TYPES:
            errors.append(f'{ep_name} {sid}: shot_type「{stype}」非法，应为 {SHOT_TYPES} 之一')
        for num_field in ('target_duration_bucket', 'narration_char_budget'):
            v = s.get(num_field)
            if v is not None:
                try:
                    if float(v) <= 0:
                        errors.append(f'{ep_name} {sid}: {num_field} 须为正数（当前 {v}）')
                except (TypeError, ValueError):
                    errors.append(f'{ep_name} {sid}: {num_field} 非数值（{v}）')
        bm = s.get('beat_markers')
        if bm is not None:
            if not isinstance(bm, list):
                errors.append(f'{ep_name} {sid}: beat_markers 须为列表')
            else:
                for i, b in enumerate(bm):
                    if not isinstance(b, dict):
                        errors.append(f'{ep_name} {sid}: beat_markers[{i}] 须为映射（含 t/text/motion）')
                    elif 't' not in b:
                        warns.append(f'{ep_name} {sid}: beat_markers[{i}] 缺时间点 t')
        gen = s.get('generation') or {}
        mi = gen.get('motion_intensity')
        if mi is not None and mi not in MOTION_LEVELS:
            errors.append(f'{ep_name} {sid}: generation.motion_intensity「{mi}」非法，应为 {MOTION_LEVELS} 之一')
        ls = gen.get('lip_sync')
        if ls is not None and not isinstance(ls, bool):
            warns.append(f'{ep_name} {sid}: generation.lip_sync 应为布尔值（当前 {ls}）')
        au = s.get('audio') or {}
        amb = au.get('ambient_source')
        if amb is not None and amb not in AMBIENT_SOURCES:
            errors.append(f'{ep_name} {sid}: audio.ambient_source「{amb}」非法，应为 {AMBIENT_SOURCES} 之一或 null')
        # 旁白字数 vs budget（超10%容差=warn：源头未对齐，应拆镜或精简，勿变速拉伸）
        vo = au.get('voice_over') or ''
        budget = s.get('narration_char_budget')
        if budget and vo and not is_placeholder(str(vo)):
            n = count_speech_chars(vo)
            try:
                b = float(budget)
                if b > 0 and n > b * 1.1:
                    warns.append(f'{ep_name} {sid}: 旁白 {n} 字 超 narration_char_budget {b:.0f}（>10%容差），'
                                 f'源头未对齐 → 应拆镜或精简，勿变速拉伸旁白')
            except (TypeError, ValueError):
                pass

    # ---- 3. 任务.yaml ----
    try:
        tasks = load(os.path.join(ep, '任务.yaml')) or {}
    except Exception as e:
        errors.append(f'{ep_name} 任务.yaml 解析失败: {e}')
        return
    gate_names = set((manifest.get('gate_dependencies') or {}).keys()) | {'G0'}
    for b in tasks.get('batches') or []:
        g = b.get('gate')
        if g and g not in gate_names:
            errors.append(f'{ep_name} 批次「{b.get("id")}」gate「{g}」未在 MANIFEST 定义')

    # ---- 4. 分镜 shots 与状态 shots 一致性（S2+）----
    story_ids = [s.get('id') for s in shots]
    state_ids = [s.get('id') for s in (st.get('shots') or [])]
    if story_ids and state_ids:
        if set(story_ids) != set(state_ids):
            errors.append(f'{ep_name}: 分镜镜头 {story_ids} 与状态镜头 {state_ids} 不一致')
    elif story_ids:
        warns.append(f'{ep_name}: 状态.yaml shots 未初始化（应含镜头 {story_ids}）')

    # ---- 5. Gate 依赖校验（直读 MANIFEST gate_dependencies；先音频后视频契约：G4 依赖 G2，G3 依赖 G2+G4）----
    gate_deps = (manifest.get('gate_dependencies') or {})
    gates = st.get('gates') or {}
    for g in ['G1', 'G2', 'G3', 'G4', 'G5', 'G6']:
        dep = gate_deps.get(g) or {}
        reqs = dep.get('requires') or []
        if isinstance(reqs, str):
            reqs = [reqs]
        reqs = [r for r in reqs if isinstance(r, str) and r.startswith('G')]
        gv = gates.get(g)
        cur_st = gv.get('status') if isinstance(gv, dict) else None
        if cur_st not in ('通过', '返工'):
            continue
        for prev in reqs:
            pv = gates.get(prev)
            prev_st = pv.get('status') if isinstance(pv, dict) else None
            if prev_st not in ('通过',):
                errors.append(f'{ep_name}: Gate {g} 已有记录，但前置 {prev} 未通过')

    # ---- 6. 时长一致性：分镜总时长 vs 剧集总览 ----
    ov_path = os.path.join(proj, '01_内容', '剧集总览', '剧集总览.yaml')
    if os.path.exists(ov_path):
        try:
            overview = load(ov_path) or {}
        except Exception as e:
            warns.append(f'{ep_name}: 剧集总览.yaml 解析失败: {e}')
            overview = {}
        for e in overview.get('episodes') or []:
            if (e or {}).get('episode') == ep_name:
                target = e.get('episode_duration')
                if target is not None and total and str(target) != str(total):
                    warns.append(f'{ep_name}: 分镜总时长 {total}s 与剧集总览目标 {target}s 不一致')

    # ---- 7. 状态.yaml 中已通过资产的落盘存在性 ----
    for shot in st.get('shots') or []:
        for field in ['keyframe', 'video']:
            fv = shot.get(field) or {}
            f = fv.get('file')
            if f and fv.get('status') in ('已通过', '审查中', '已生成待审'):
                p = os.path.join(ep, f)
                if not os.path.exists(p):
                    errors.append(f'{ep_name} {shot.get("id")} {field}: 状态标「{fv.get("status")}」但文件不存在 {f}')

def check_content_refs(proj, errors, warns):
    """内容层引用存在性：角色卡 reference_images / 场景卡 atmosphere_images"""
    for f in glob.glob(os.path.join(proj, '01_内容', '角色', '*.yaml')):
        if os.path.basename(f).startswith('角色模板'):
            continue
        try:
            d = load(f)
        except Exception as e:
            errors.append(f'角色卡 {os.path.basename(f)} 解析失败: {e}')
            continue
        refs = (d.get('reference_images') or {})
        for k, v in refs.items():
            if not isinstance(v, str) or not v or v.startswith(('http://', 'https://')):
                continue
            # 与 audit_project 口径一致：项目内相对路径（各顶层目录）一律校验存在性
            if not v.startswith(('01_内容', '02_执行', '03_工具', '04_素材库')):
                continue
            if not os.path.exists(os.path.join(proj, v)):
                errors.append(f'角色卡 {os.path.basename(f)}: 参考图 {k} 文件不存在 {v}')

    for f in glob.glob(os.path.join(proj, '01_内容', '场景', '*.yaml')):
        if os.path.basename(f).startswith('场景模板'):
            continue
        try:
            d = load(f)
        except Exception as e:
            errors.append(f'场景卡 {os.path.basename(f)} 解析失败: {e}')
            continue
        for img in (d.get('atmosphere_images') or []):
            fp = img.get('file')
            if fp and not os.path.exists(os.path.join(proj, fp)):
                errors.append(f'场景卡 {os.path.basename(f)}: 氛围图不存在 {fp}')

def check_script(proj, ep_name, errors):
    """剧本非占位校验（S1+）：文件应为 {第XX集}.fountain 且内容非模板"""
    candidates = glob.glob(os.path.join(proj, '01_内容', '剧本', '*.fountain'))
    if not candidates:
        errors.append(f'{ep_name}: 剧本目录无 .fountain 文件（应写 01_内容/剧本/{ep_name}.fountain）')
        return
    # 期望的剧本文件名（按 MANIFEST 命名：{第XX集}.fountain）
    expected = os.path.join(proj, '01_内容', '剧本', f'{ep_name}.fountain')
    if not os.path.exists(expected):
        existing = [os.path.basename(c) for c in candidates]
        errors.append(f'{ep_name}: 缺少剧本 {ep_name}.fountain（现有: {existing}）')
        return
    text = open(expected, encoding='utf-8').read()
    if is_placeholder(text):
        errors.append(f'{ep_name}: 剧本 {ep_name}.fountain 仍为模板占位，未填充')

def check_platforms_audio(proj, warns):
    """平台.yaml 条目 audio_capability schema 校验（warn 级；连接器/本平台内置与插件同 schema，复用 _common.check_audio_capability）"""
    pf = os.path.join(proj, '03_工具', '平台', '平台.yaml')
    if not os.path.exists(pf):
        return
    try:
        d = load(pf) or {}
    except Exception as e:
        warns.append(f'平台.yaml 解析失败: {e}')
        return
    try:
        from _common import check_audio_capability
    except Exception:
        return
    for pl in d.get('platforms') or []:
        if not isinstance(pl, dict):
            continue
        for prob in check_audio_capability(pl):
            warns.append(f'平台.yaml {pl.get("name") or pl.get("id") or "?"}: {prob}')

def check_platform_registered(proj, errors, warns):
    """A4：平台接入登记硬校验（S0）。
    项目侧 平台.yaml 存在 → 至少一个平台 access 已登记（非空/非占位/非 null），否则 error；
    平台.yaml 缺失 → warn（轻量项目读模板默认，向后兼容存量，不 error）。"""
    pf = os.path.join(proj, '03_工具', '平台', '平台.yaml')
    if not os.path.exists(pf):
        warns.append('平台.yaml 缺失：轻量项目将读模板默认平台；如需项目自包含请在 S0 平台接入登记 access')
        return
    try:
        d = load(pf) or {}
    except Exception as e:
        warns.append(f'平台.yaml 解析失败: {e}')
        return
    registered = 0
    for pl in d.get('platforms') or []:
        if not isinstance(pl, dict):
            continue
        acc = pl.get('access')
        if acc is None:
            continue
        acc_s = str(acc).strip()
        if acc_s and acc_s.lower() != 'null' and not is_placeholder(acc_s):
            registered += 1
    if registered == 0:
        errors.append('平台.yaml 无任何平台登记 access（S0 平台接入未完成）→ 至少一个平台填 access'
                      '（连接器/MCP / CLI / API / 手动 / 本平台内置）')

def check_confirmations(proj, errors, warns, stage=None):
    """A2：用户确认留痕校验。缺文件 → warn（旧/轻量项目放行，向后兼容）；
    有文件 → 按**实际进度证据**强制对应段留痕（只要求项目已真正到达的阶段，不误伤在制项目）：
      需求引导（剧集总览已填实）/ 剧本确认（存在非占位剧本）/ 分镜确认（分镜有镜头）/ 成片确认（成片/*.mp4 存在）。
    confirmed_by=agent代填 合法但额外 warn 提示复核。"""
    cf = os.path.join(proj, '01_内容', '确认记录.yaml')
    if not os.path.exists(cf):
        warns.append('确认记录.yaml 缺失：未启用用户确认留痕（旧/轻量项目）；新项目由 init_project 生成，建议补填以留痕')
        return
    try:
        d = load(cf) or {}
    except Exception as e:
        warns.append(f'确认记录.yaml 解析失败: {e}')
        return

    def filled(v):
        s = str(v).strip() if v is not None else ''
        return bool(s) and '（' not in s and not is_placeholder(s)

    def is_agent(r):
        b = str((r or {}).get('confirmed_by') or '').lower()
        return 'agent' in b or '代填' in b

    def ep_confirmed(section, ep_name):
        for r in (d.get(section) or []):
            if isinstance(r, dict) and r.get('episode') == ep_name and filled(r.get('confirmed_by')) and filled(r.get('confirmed_at')):
                return True, is_agent(r)
        return False, False

    # 需求引导：项目已实质立项（剧集总览 genre 非占位）则要求九问项目级留痕
    ov_real = False
    ov = os.path.join(proj, '01_内容', '剧集总览', '剧集总览.yaml')
    if os.path.exists(ov):
        try:
            ov_real = filled(((load(ov) or {}).get('project') or {}).get('genre'))
        except Exception:
            ov_real = False
    if ov_real:
        rq = d.get('需求引导') or {}
        proj_lvl = rq.get('项目级') or {}
        if not all(filled(proj_lvl.get(k)) for k in ('题材风格', '平台画幅', '单集时长', '集数预算')):
            errors.append('确认记录.需求引导.项目级 未填全（S0.5 需求引导未留痕）→ 请补填九问答案')
        if not filled(rq.get('confirmed_by')) or not filled(rq.get('confirmed_at')):
            errors.append('确认记录.需求引导 缺 confirmed_by/confirmed_at（谁在何时确认）')
        elif is_agent(rq):
            warns.append('确认记录.需求引导 confirmed_by=agent代填 → 非用户直接确认，建议用户复核')

    # 各集：剧本/分镜/成片确认（按证据触发）
    exec_dir = os.path.join(proj, '02_执行')
    eps = [n for n in sorted(os.listdir(exec_dir)) if not n.startswith('_') and os.path.isdir(os.path.join(exec_dir, n))] if os.path.isdir(exec_dir) else []
    for ep_name in eps:
        # 剧本确认：存在非占位剧本
        fpath = os.path.join(proj, '01_内容', '剧本', f'{ep_name}.fountain')
        if os.path.exists(fpath):
            try:
                if not is_placeholder(open(fpath, encoding='utf-8').read()):
                    ok, ag = ep_confirmed('剧本确认', ep_name)
                    if not ok:
                        errors.append(f'确认记录.剧本确认 缺 {ep_name} 留痕（剧本已定稿但无用户确认记录）')
                    elif ag:
                        warns.append(f'确认记录.剧本确认 {ep_name} confirmed_by=agent代填 → 建议用户复核')
            except Exception:
                pass
        # 分镜确认：分镜有镜头
        sp = os.path.join(exec_dir, ep_name, '分镜.yaml')
        if os.path.exists(sp):
            try:
                if (load(sp) or {}).get('shots') and not (
                        stage == 'S0' and untouched_episode_template(proj, ep_name, '分镜.yaml')):
                    ok, ag = ep_confirmed('分镜确认', ep_name)
                    if not ok:
                        errors.append(f'确认记录.分镜确认 缺 {ep_name} 留痕（分镜已成但无用户确认记录）')
                    elif ag:
                        warns.append(f'确认记录.分镜确认 {ep_name} confirmed_by=agent代填 → 建议用户复核')
            except Exception:
                pass
        # 成片确认：成片/*.mp4 存在
        if glob.glob(os.path.join(exec_dir, ep_name, '成片', '*.mp4')):
            ok, ag = ep_confirmed('成片确认', ep_name)
            if not ok:
                errors.append(f'确认记录.成片确认 缺 {ep_name} 留痕（成片已出但无用户试看确认记录）')
            elif ag:
                warns.append(f'确认记录.成片确认 {ep_name} confirmed_by=agent代填 → 建议用户复核')

def check_native_audio_consistency(proj, warns):
    """分镜「原生音频意图」↔ 平台「原生音频能力」一致性告警（warn 级，D2 乙为主）。
    意图（对白/lip_sync/ambient_source=native，与 build_timeline 同判据）为真、但所选平台未声明 native_audio 能力时告警：
    实际生成将回退「统一TTS旁白 + 分层环境音」；若平台确实支持，请在 平台插件/平台.yaml 条目 audio_capability.native_audio 置真。
    仅对显式声明 video_platform 的镜头交叉（未声明平台→路由未定，不误报）。"""
    exec_dir = os.path.join(proj, '02_执行')
    if not os.path.isdir(exec_dir):
        return
    try:
        from _common import resolve_platform_audio, shot_intends_native_audio
    except Exception:
        return
    for ep_name in sorted(os.listdir(exec_dir)):
        if ep_name.startswith('_'):
            continue
        sp = os.path.join(exec_dir, ep_name, '分镜.yaml')
        if not os.path.isfile(sp):
            continue
        try:
            d = load(sp) or {}
        except Exception:
            continue
        for shot in d.get('shots') or []:
            if not isinstance(shot, dict) or not shot_intends_native_audio(shot):
                continue
            platform = (shot.get('generation') or {}).get('video_platform')
            if not platform:
                continue
            cap, source = resolve_platform_audio(proj, platform)
            if not cap.get('native_audio'):
                src_txt = f'（来源：{source}）' if source else '（平台未登记 audio_capability）'
                warns.append(
                    f'{ep_name}/{shot.get("id")}: 分镜意图原生音频（对白/lip_sync/ambient_source=native），'
                    f'但平台「{platform}」未声明 native_audio 能力{src_txt} → 生成将回退「统一TTS旁白+分层环境音」；'
                    f'若平台确实支持原生音频，请在其 audio_capability.native_audio 置真')

def main():
    ap = argparse.ArgumentParser(description='校验项目状态机、依赖与跨文件一致性')
    ap.add_argument('project_pos', nargs='?', default=None, metavar='project', help='项目路径（位置参数）')
    ap.add_argument('--project', default=None, help='项目路径（与位置参数等价，兼容 MANIFEST verify 写法）')
    ap.add_argument('--stage', default=None, help='校验到哪个阶段（S0-S5；S0/S1 不要求集执行层三件套）')
    ap.add_argument('--strict', action='store_true', help='严格模式：提示（warn）也视为失败')
    args = ap.parse_args()

    project = args.project or args.project_pos
    if not project:
        print('[错误] 未提供项目路径（位置参数或 --project 二选一）'); return 1
    proj = os.path.abspath(project)
    mf = find_manifest(proj)
    if not mf:
        print('[错误] 未找到 MANIFEST.yaml（项目或模板均无）'); return 1
    manifest = load(mf)
    errors, warns = [], []
    overview_path = os.path.join(proj, '01_内容', '剧集总览', '剧集总览.yaml')
    try:
        from _common import project_aspect
        overview = load(overview_path)
        if not isinstance(overview, dict):
            raise ValueError('须为映射')
        project_aspect(overview.get('project') or {})
    except Exception as exc:
        errors.append(f'剧集总览.yaml 无法读取：{exc}')

    # 剧本校验
    exec_dir = os.path.join(proj, '02_执行')
    eps = []
    if os.path.exists(exec_dir):
        eps = [n for n in sorted(os.listdir(exec_dir))
               if not n.startswith('_') and os.path.isdir(os.path.join(exec_dir, n))]
    for name in eps:
        # 剧本为 S1 交付物：--stage S0（项目初始化/平台接入）时尚无剧本属正常，跳过剧本校验
        if args.stage != 'S0':
            check_script(proj, name, errors)

    # 内容层引用校验
    check_content_refs(proj, errors, warns)

    # 平台.yaml 条目 audio_capability schema 校验（连接器/本平台内置与插件同 schema）
    check_platforms_audio(proj, warns)

    # A4：平台接入登记硬校验（S0）
    check_platform_registered(proj, errors, warns)

    # A2：用户确认留痕校验（缺文件 warn 放行；有文件按进度证据强制）
    check_confirmations(proj, errors, warns, args.stage)

    # 分镜原生音频意图 ↔ 平台能力 一致性告警（D2 乙为主）
    check_native_audio_consistency(proj, warns)

    # 各集校验
    for name in eps:
        check_episode(proj, name, manifest, args.stage, errors, warns)

    for w in warns:
        print(f'[提示] {w}')
    if errors:
        for e in errors:
            print(f'[FAIL] {e}')
        print(f'\n校验未通过（{len(errors)} 项）')
        return 1
    if args.strict and warns:
        print(f'\n[FAIL] 严格模式：存在 {len(warns)} 项提示，视为失败')
        return 1
    print('[OK] 项目校验通过')
    return 0

if __name__ == '__main__':
    sys.exit(main())
