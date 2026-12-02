#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
audit_project.py — 全面跨文件一致性审查（增强版 validate）
用法: python audit_project.py <项目路径>
覆盖 13 类校验：
  1. 剧集总览 ↔ 集目录 ↔ 剧本 ↔ 状态（集数/标题）
  2. 剧本 ↔ 分镜（场景编号 SC01、旁白逐句对应）
  3. 分镜 ↔ 任务（各批次镜头覆盖、依赖链完整）
  4. 任务 target ↔ 资产文件（落盘即事实）
  5. 状态 ↔ 分镜（镜头 id 一致、时长总和）
  6. 状态「已通过」资产 ↔ 文件存在
  7. 内容层引用 ↔ 资产（角色参考图/场景氛围图/used_by 镜头）
  8. 分镜音频 ↔ 素材索引（音效已登记/音乐有条目）
  9. 平台引用 ↔ 平台.yaml 登记
  10. 命名约定 ↔ MANIFEST naming（关键帧 S01_01_v1 等）
  11. 05_审查/记录 ↔ 状态 gates（通过门须有记录）
  12. 生命周期闭环（A3/C1）：待发布→交付级证据（G0–G5+成片）；已发布/已复盘→全链路一致
  13. 跨集角色一致性（C4）：同名角色参考图跨集 dHash 视觉比对，疑似漂移 → 提示（永不 FAIL）；单集项目自动跳过
用法与 validate.py 互补：validate 校验结构/枚举/依赖，audit 校验跨文件内容一致性。
退出码: 0=通过, 1=有 FAIL
"""
import os, sys, re, glob, argparse
try:
    import yaml
except ImportError:
    print('[引导] 缺少 pyyaml → 执行: pip install pyyaml（本脚本需完整 YAML 解析，不做降级）')
    sys.exit(2)

def load(p):
    with open(p, encoding='utf-8') as f:
        return yaml.safe_load(f)

def is_placeholder(v):
    """占位检测：含 （如：/（填写/第XX集 等模板占位视为未填充，跳过校验"""
    return isinstance(v, str) and any(k in v for k in ['（如：', '（填写', '第XX集', '（如', '填写'])

# 工具层定位：脚本位于 <模板>/scripts/，模板根 = scripts/..（MANIFEST/审查规则/标准库在模板，轻量项目不复制）
TEMPLATE_DIR = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))

def find_manifest(proj):
    """优先读项目内 MANIFEST（standalone 自包含项目），否则读模板 MANIFEST（轻量项目）"""
    local = os.path.join(proj, 'MANIFEST.yaml')
    if os.path.exists(local):
        return local
    tpl = os.path.join(TEMPLATE_DIR, 'MANIFEST.yaml')
    return tpl if os.path.exists(tpl) else None

def main():
    ap = argparse.ArgumentParser(
        description='全面跨文件一致性审查（S3 后/发布前跑）：剧集总览/集目录/剧本/状态/分镜/任务/审查记录/发布 全链路校验',
        epilog='与 validate.py 互补：validate 校验结构/枚举/依赖，audit 校验跨文件内容一致性。退出码 0=通过, 1=有 FAIL')
    ap.add_argument('project', help='项目路径')
    args = ap.parse_args()
    root = os.path.abspath(args.project)
    P = lambda *a: os.path.join(root, *a)
    errors, warns = [], []

    # ---- 1. 剧集总览 ↔ 集目录 ↔ 剧本 ↔ 状态 ----
    ov_path = P('01_内容', '剧集总览', '剧集总览.yaml')
    if not os.path.exists(ov_path):
        errors.append('缺少 01_内容/剧集总览/剧集总览.yaml')
        for e in errors:
            print(f'[FAIL] {e}')
        for w in warns:
            print(f'[提示] {w}')
        print(f'结果: FAIL {len(errors)} 项, 提示 {len(warns)} 项')
        return 1
    ov = load(ov_path) or {}
    for e in ov.get('episodes') or []:
        ep = (e or {}).get('episode')
        if not ep:
            continue
        if is_placeholder(ep):
            continue  # 模板示例集（第01集 占位），跳过
        if not os.path.isdir(P('02_执行', ep)):
            warns.append(f'剧集总览 {ep} 暂无对应集目录（未初始化或未创建）')
            continue
        if not os.path.exists(P('01_内容', '剧本', f'{ep}.fountain')):
            errors.append(f'剧本缺失: 01_内容/剧本/{ep}.fountain')
        st_path = P('02_执行', ep, '状态.yaml')
        if not os.path.exists(st_path):
            errors.append(f'{ep}: 缺状态.yaml')
            continue
        st = load(st_path) or {}
        st_ep_raw = st.get('episode')
        # 兼容两种 schema：嵌套（episode 为 dict，含 id/title/status/timeline）
        # 与旧式扁平（episode 为标量 id，title/status/timeline 位于顶层）——如 身体的答案_v2 实例。
        # 统一归一为 dict 视图 st_ep，供本节及后续生命周期闭环（status/timeline）引用。
        if isinstance(st_ep_raw, dict):
            st_ep = st_ep_raw
        else:
            st_ep = {
                'id': st_ep_raw if isinstance(st_ep_raw, str) else None,
                'title': st.get('title'),
                'status': st.get('status'),
                'timeline': st.get('timeline') or {},
            }
        if st_ep.get('id') != ep:
            errors.append(f'状态.yaml id={st_ep.get("id")} 与剧集总览 {ep} 不一致')
        if st_ep.get('title') != (e or {}).get('title'):
            errors.append(f'状态.yaml title={st_ep.get("title")} 与剧集总览 {(e or {}).get("title")} 不一致')

        story_path = P('02_执行', ep, '分镜.yaml')
        tasks_path = P('02_执行', ep, '任务.yaml')
        if not (os.path.exists(story_path) and os.path.exists(tasks_path)):
            errors.append(f'{ep}: 缺分镜.yaml 或 任务.yaml')
            continue

        # ---- 2. 剧本 ↔ 分镜（剧本缺失时跳过比对，validate 已报缺失）----
        script_path = P('01_内容', '剧本', f'{ep}.fountain')
        if not os.path.exists(script_path):
            warns.append(f'{ep}: 剧本 {ep}.fountain 缺失，跳过剧本↔分镜比对')
            script_text = ''
        else:
            script_text = open(script_path, encoding='utf-8').read()
        story = load(story_path) or {}
        story_shots = story.get('shots') or []
        scene_ids = set(re.findall(r'^\.(SC\d+)', script_text, re.M))
        story_scenes = set(s.get('scene') for s in story_shots if s.get('scene'))
        if scene_ids and story_scenes and scene_ids != story_scenes:
            errors.append(f'剧本场景 {scene_ids} 与分镜场景 {story_scenes} 不一致')
        vos_script = [x for x in re.findall(r'^（(.+?)）', script_text, re.M) if x.strip()]
        vos_story = [(s.get('audio') or {}).get('voice_over') for s in story_shots if (s.get('audio') or {}).get('voice_over')]
        for vs in vos_script:
            if vs not in vos_story:
                warns.append(f'剧本旁白「{vs[:14]}…」未在分镜 voice_over 找到')

        # ---- 3. 分镜 ↔ 任务 ----
        tasks = load(tasks_path) or {}
        story_ids = [s.get('id') for s in story_shots]
        task_batches = tasks.get('batches') or []
        video_batches = [b for b in task_batches if any('镜头视频' in str(t) for t in (b.get('tasks') or []))]
        for vb in video_batches:
            b3 = [t.get('shot') for t in (vb.get('tasks') or []) if t.get('shot')]
            if b3 and set(b3) != set(story_ids):
                errors.append(f'批次「{vb.get("id")}」镜头 {b3} 与分镜 {story_ids} 不一致')
        dep_ids = {b.get('id') for b in task_batches}
        for b in task_batches:
            for d in b.get('depends_on') or []:
                if d and d not in dep_ids:
                    errors.append(f'批次 {b.get("id")} 依赖 {d} 不存在')

        # ---- 3b. 分镜帧引用 ↔ 任务批次（批次二关键帧产出 → 批次四镜头视频消费，路径闭环）----
        kf_targets = {}   # shot → 关键帧批次 target
        vid_refs = {}     # shot → 视频批次 keyframe/end_frame 引用
        for b in task_batches:
            for t in b.get('tasks', []):
                s = t.get('shot')
                if not s:
                    continue
                if t.get('target') and '关键帧' in str(b.get('id', '')):
                    kf_targets.setdefault(s, t['target'])
                if '镜头视频' in str(b.get('id', '')):
                    vid_refs[s] = {'keyframe': t.get('keyframe'), 'end_frame': t.get('end_frame')}
        for s in story_ids:
            gen = (next((x for x in story.get('shots', []) if x['id'] == s), {})).get('generation', {})
            kf_src = gen.get('keyframe_source')
            end_src = gen.get('end_frame_source')
            refs = vid_refs.get(s, {})
            if kf_src:
                if refs.get('keyframe') and refs['keyframe'] != kf_src:
                    errors.append(f'镜头 {s}: 分镜 keyframe_source({kf_src}) 与批次四（镜头视频）keyframe({refs["keyframe"]}) 不一致')
                if s in kf_targets and kf_targets[s] != kf_src:
                    errors.append(f'镜头 {s}: 分镜 keyframe_source({kf_src}) 与关键帧批次 target({kf_targets[s]}) 不一致')
            if end_src and refs.get('end_frame') and refs['end_frame'] != end_src:
                errors.append(f'镜头 {s}: 分镜 end_frame_source({end_src}) 与批次四（镜头视频）end_frame({refs["end_frame"]}) 不一致')

        # ---- 4. 任务 target ↔ 资产 ----
        for b in tasks.get('batches', []):
            for t in b.get('tasks', []):
                tg = t.get('target')
                if tg and not os.path.exists(P('02_执行', ep, tg)):
                    errors.append(f'任务 target 未落盘: {tg}')

        # ---- 5. 状态 ↔ 分镜 ----
        st_ids = [s['id'] for s in st.get('shots', [])]
        if story_ids and st_ids and set(st_ids) != set(story_ids):
            errors.append(f'状态镜头 {st_ids} 与分镜 {story_ids} 不一致')
        total = sum(int(s.get('duration_s', 0)) for s in story.get('shots', []))
        target = ov.get('project', {}).get('episode_duration')
        target_n = re.sub(r'\D', '', str(target or ''))
        if target_n and str(total) != target_n:
            warns.append(f'分镜总时长 {total}s 与剧集总览目标 {target} 不一致')

        # ---- 6. 状态「已通过」资产落盘 ----
        for s in st.get('shots') or []:
            for field in ['keyframe', 'video', 'audio']:
                fv = s.get(field) or {}
                f = fv.get('file')
                if f and fv.get('status') == '已通过' and not os.path.exists(P('02_执行', ep, f)):
                    errors.append(f'状态 {s.get("id")} {field} 标已通过但文件不存在: {f}')

        # ---- 8. 分镜音频 ↔ 素材索引 ----
        sfx_idx = load(P('04_素材库', '音效', '音效索引.yaml')) if os.path.exists(P('04_素材库', '音效', '音效索引.yaml')) else {}
        sfx_names = [s.get('name') for s in ((sfx_idx or {}).get('sfx') or [])]
        music_idx = load(P('04_素材库', '音乐', '音乐索引.yaml')) if os.path.exists(P('04_素材库', '音乐', '音乐索引.yaml')) else {}
        for s in story_shots:
            sa = s.get('audio') or {}
            sname = sa.get('sfx')
            if sname and sname not in sfx_names:
                errors.append(f'镜头 {s.get("id")} 音效「{sname}」未在音效索引登记')
            if sa.get('music') and not (music_idx or {}).get('music'):
                warns.append(f'镜头 {s.get("id")} 用了音乐，但音乐索引未登记')

        # ---- 8b. 时间轴 ↔ 分镜 音画对齐字段一致性（仅当时间轴存在；旧实例跳过）----
        tl_path = P('02_执行', ep, '时间轴.yaml')
        if os.path.exists(tl_path):
            tl_data = load(tl_path) or {}
            tl_map = {it.get('shot'): it for it in (tl_data.get('shots') or []) if isinstance(it, dict)}
            SLOW_METHODS = ('slight_slow', 'slow')
            SPLIT_METHODS = ('split', 'concat_loop')
            for sid, it in tl_map.items():
                sf = it.get('slow_factor')
                if sf is not None:
                    try:
                        if float(sf) > 1.2 + 1e-6:
                            errors.append(f'时间轴 {sid}: slow_factor {sf} 超慢放限幅 1.2x（应拆镜）')
                    except (TypeError, ValueError):
                        pass
                if it.get('native_audio') and it.get('video_adjustment') in SLOW_METHODS:
                    errors.append(f'时间轴 {sid}: 原生音频镜头使用了慢放（{it.get("video_adjustment")}），违反禁慢放铁律')
                if it.get('video_adjustment') in SPLIT_METHODS and not it.get('split_count'):
                    warns.append(f'时间轴 {sid}: 拆镜方式 {it.get("video_adjustment")} 但无 split_count')
            # 分镜 dialogue/lip_sync ↔ 时间轴 native_audio（陈旧时间轴检测）
            for s in story_shots:
                sid = s.get('id')
                gen = s.get('generation') or {}
                is_dialogue = (s.get('shot_type') == 'dialogue') or (gen.get('lip_sync') is True)
                if is_dialogue and sid in tl_map and not tl_map[sid].get('native_audio'):
                    warns.append(f'{ep} {sid}: 分镜声明对白/lip_sync，但时间轴 native_audio 未置真（时间轴可能陈旧，请重跑 build_timeline.py）')

            # 甲（可选交叉校验，warn 级）：时间轴 native_audio（意图）↔ 平台原生音频能力（生成路由无关）
            # 意图为真但平台未声明能力 → 实际生成回退统一TTS+分层环境音；提示据实置真 audio_capability.native_audio
            try:
                from _common import resolve_platform_audio
                plat_by_sid = {s.get('id'): (s.get('generation') or {}).get('video_platform') for s in story_shots}
                for sid, it in tl_map.items():
                    if not it.get('native_audio'):
                        continue
                    plat = plat_by_sid.get(sid)
                    if not plat:
                        continue
                    cap, source = resolve_platform_audio(root, plat)
                    if not cap.get('native_audio'):
                        src_txt = f'（来源：{source}）' if source else '（未登记 audio_capability）'
                        warns.append(
                            f'{ep} {sid}: 时间轴标记 native_audio（意图原生音频），但平台「{plat}」未声明该能力{src_txt}'
                            f' → 实际将回退统一TTS+分层环境音；如平台确实支持请置真 audio_capability.native_audio')
            except Exception:
                pass

        # ---- 11. 05_审查/记录 ↔ 状态 gates ----
        gates = st.get('gates') or {}
        log_path = P('05_审查', '记录', f'{ep}_gate.yaml')
        rec_gates = set()
        if os.path.exists(log_path):
            rec_gates = {r.get('gate') for r in ((load(log_path) or {}).get('records') or [])}
        for g, v in gates.items():
            if isinstance(v, dict) and v.get('status') == '通过' and g not in rec_gates:
                errors.append(f'Gate {g} 通过但审查总记录缺失')

        # ---- 12. 生命周期闭环（A3/C1：待发布→交付级证据；已发布/已复盘→全链路一致）----
        _lc_status = st_ep.get('status')
        if _lc_status == '待发布':
            # 放宽终检触发：停在待发布也须有交付级证据，防跳级规避审查
            for g in ['G0', 'G1', 'G2', 'G3', 'G4', 'G5']:
                if (gates.get(g) or {}).get('status') != '通过':
                    errors.append(f'{ep}: 状态待发布但 Gate {g} = {(gates.get(g) or {}).get("status")}')
            if not glob.glob(P('02_执行', ep, '成片', '*.mp4')):
                errors.append(f'{ep}: 状态待发布但 成片/*.mp4 不存在')
        elif _lc_status in ('已发布', '已复盘'):
            for g in ['G0', 'G1', 'G2', 'G3', 'G4', 'G5', 'G6']:
                if (gates.get(g) or {}).get('status') != '通过':
                    errors.append(f'{ep}: 状态已发布但 Gate {g} = {(gates.get(g) or {}).get("status")}')
            tl = st_ep.get('timeline') or {}
            for k in ['script_done', 'generation_done', 'review_passed', 'published']:
                if not tl.get(k):
                    errors.append(f'{ep}: 状态已发布但 timeline.{k} 未填')
            for name, b in (st.get('batches') or {}).items():
                if b.get('status') != '已通过':
                    errors.append(f'{ep}: 状态已发布但批次 {name} = {b.get("status")}')
            fin_path = P('02_执行', ep, '成片', '成片记录.yaml')
            if os.path.exists(fin_path):
                fin = load(fin_path) or {}
                versions = [v for v in (fin.get('versions') or []) if isinstance(v, dict)]
                latest = fin.get('latest_version')
                # 当前版本：模板用 latest_version 指向 versions[].version；兼容旧式 status=='当前版本'；再兜底取末条
                cur = [v for v in versions
                       if v.get('status') == '当前版本' or (latest and v.get('version') == latest)]
                if not cur and versions:
                    cur = [versions[-1]]
                if not cur:
                    errors.append(f'{ep}: 已发布但成片记录无可用版本（latest_version/versions 缺失）')
                else:
                    f0 = cur[0].get('file')
                    if f0:
                        # 兼容两种约定：file 相对集目录（成片/xxx.mp4）或旧式裸文件名（实际在 成片/ 下）
                        cands = [P('02_执行', ep, f0), P('02_执行', ep, '成片', f0)]
                        if not any(os.path.exists(c) for c in cands):
                            errors.append(f'{ep}: 成片文件不存在: {f0}')
                # 发布合规：模板 publish_plan 为映射（gate_g6 + 各免责布尔）；兼容旧列表式（每项 status/compliance）
                pp = fin.get('publish_plan')
                if isinstance(pp, dict):
                    if pp.get('gate_g6') not in ('pass', '通过', True):
                        errors.append(f'{ep}: 已发布但 publish_plan.gate_g6={pp.get("gate_g6")}（G6 未通过）')
                    if not pp.get('ai_disclaimer'):
                        errors.append(f'{ep}: 已发布但 ai_disclaimer=false（G6-1 未标注「画面由AI生成」）')
                    if not pp.get('license_commercial_checked'):
                        errors.append(f'{ep}: 已发布但 license_commercial_checked=false（G6-6 平台商用授权未核对）')
                elif isinstance(pp, list):
                    for pl in pp:
                        if isinstance(pl, dict) and pl.get('status') == '已发布':
                            comp = fin.get('compliance') or {}
                            if not comp.get('ai_declaration'):
                                errors.append(f'{ep}: 已发布但 ai_declaration=false')
                            if not comp.get('platform_license'):
                                errors.append(f'{ep}: 已发布但 platform_license=false')
            rep_path = P('02_执行', ep, '复盘.yaml')
            if os.path.exists(rep_path):
                rep = load(rep_path)
                for pb in rep.get('problems', []):
                    g = pb.get('gate')
                    if g and g not in rec_gates:
                        warns.append(f'{ep}: 复盘问题 gate={g} 在审查总记录中无对应记录')
        else:
            warns.append(f'{ep}: 状态={_lc_status}（未到待发布，跳过生命周期闭环终检）')

    # ---- 7. 内容层引用 ↔ 资产 ----
    for rfile in glob.glob(P('01_内容', '角色', '*.yaml')):
        if '模板' in os.path.basename(rfile): continue
        d = load(rfile) or {}
        for k, v in (d.get('reference_images') or {}).items():
            if isinstance(v, str) and v and not os.path.exists(P(v)):
                errors.append(f'角色卡 {os.path.basename(rfile)} 参考图 {k} 不存在: {v}')
    for sfile in glob.glob(P('01_内容', '场景', '*.yaml')):
        if '模板' in os.path.basename(sfile): continue
        d = load(sfile) or {}
        for img in (d.get('atmosphere_images') or []):
            fp = img.get('file')
            if fp and not os.path.exists(P(fp)):
                errors.append(f'场景卡 {os.path.basename(sfile)} 氛围图不存在: {fp}')
        for u in d.get('used_by') or []:
            u_ep = (u or {}).get('episode')
            if not u_ep:
                continue
            sp = P('02_执行', u_ep, '分镜.yaml')
            if not os.path.exists(sp):
                warns.append(f'场景卡 used_by 指向 {u_ep}，其分镜.yaml 不存在（该集尚未建立？）')
                continue
            story_u = load(sp) or {}
            story_ids_u = [s.get('id') for s in (story_u.get('shots') or [])]
            for sh in u.get('shots') or []:
                if sh not in story_ids_u:
                    errors.append(f'场景卡 used_by 镜头 {sh} 不在 {u_ep} 分镜中')

    # ---- 9. 平台引用 ↔ 平台.yaml ----
    plat_path = P('03_工具', '平台', '平台.yaml')
    plat = load(plat_path) if os.path.exists(plat_path) else {}
    plat_names = [p.get('name') for p in ((plat or {}).get('platforms') or [])]
    used_plats = set()
    for e in ov.get('episodes') or []:
        ai = ((ov.get('project') or {}).get('ai_strategy') or {})
        used_plats |= {ai.get('image_platform'), ai.get('video_platform'), ai.get('tts_platform')}
        e_ep = (e or {}).get('episode')
        if not e_ep:
            continue
        tp = P('02_执行', e_ep, '任务.yaml')
        if os.path.exists(tp):
            for b in (load(tp) or {}).get('batches') or []:
                for t in b.get('tasks') or []:
                    used_plats.add(t.get('platform'))
    for up in used_plats:
        if up and not is_placeholder(up) and up not in plat_names:
            errors.append(f'使用平台「{up}」未在 03_工具/平台/平台.yaml 登记')

    # ---- 9.5 角色锚定：分镜每镜头须声明 character_anchor 且文件存在 ----
    for e in ov.get('episodes') or []:
        e_ep = (e or {}).get('episode')
        if not e_ep:
            continue
        sp = P('02_执行', e_ep, '分镜.yaml')
        if not os.path.exists(sp):
            continue
        for s in (load(sp) or {}).get('shots') or []:
            gen = (s.get('generation') or {})
            anchor = gen.get('character_anchor') or ''
            method = str(gen.get('method') or '')
            # 【空镜感知】与 check_keyframes 同口径：文生视频且无关键帧来源、无角色锚定 → 不产关键帧，
            #   锚定强制检查 N/A（纯空镜无角色可锚）。图生视频/文生图/有 keyframe_source/有 anchor 的镜头不受影响。
            expects_kf = bool(gen.get('keyframe_source')) or bool(anchor) or ('图生' in method) or ('文生图' in method)
            if not expects_kf:
                continue
            if not anchor:
                errors.append(f'{e_ep} 镜头 {s.get("id")} 未声明 character_anchor（关键帧须锚定角色参考图）')
            elif not os.path.exists(P('02_执行', e_ep, anchor)) and not os.path.exists(P(anchor)):
                errors.append(f'{e_ep} 镜头 {s.get("id")} 声明的角色参考图不存在: {anchor}')

    # ---- 10. 命名约定（关键帧 S01_01_v1 格式；镜头视频 S01_01_02_OK 格式，warn 级）----
    mf_path = find_manifest(root)
    naming = ((load(mf_path) or {}).get('naming') or {}) if mf_path else {}
    for e in ov.get('episodes') or []:
        e_ep = (e or {}).get('episode')
        if not e_ep:
            continue
        sp = P('02_执行', e_ep, '分镜.yaml')
        if os.path.exists(sp):
            for s in (load(sp) or {}).get('shots') or []:
                kf = (s.get('generation') or {}).get('keyframe_source') or ''
                if kf and not re.search(r'S\d\d_\d\d_v\d+', os.path.basename(kf)):
                    errors.append(f'关键帧命名不符 {naming.get("关键帧", "S01_01_v1.png")}: {os.path.basename(kf)}')
        st_p = P('02_执行', e_ep, '状态.yaml')
        if os.path.exists(st_p):
            for s in (load(st_p) or {}).get('shots') or []:
                vf = ((s.get('video') or {}).get('file')) or ''
                if vf and not vf.endswith('_adj.mp4') \
                        and not re.search(r'S\d\d_\d\d(_\d\d)?_OK\.mp4$', os.path.basename(vf)):
                    warns.append(f'镜头视频命名不符权威式 {naming.get("资产文件", "S01_01_02_OK.mp4")}: {os.path.basename(vf)}')

    # ---- 13. 跨集角色一致性（C4，提示级；永不 FAIL）----
    # 同名角色参考图在各集应视觉一致（防系列化人物漂移）。用 B4 的 dHash 做 like-with-like 比对：
    #   同名正面人像跨集距离应极小；超 PHASH_CROSS_EP_THRESHOLD → 提示疑似漂移，转人工/AI视觉确认。
    # 单集项目 / 无角色资产 / 读图失败 / 缺 Pillow → 自动跳过（向后兼容；存量单集项目零新增输出）。
    try:
        from _common import image_consistency_suspect, PHASH_CROSS_EP_THRESHOLD
    except Exception:
        image_consistency_suspect, PHASH_CROSS_EP_THRESHOLD = None, 16
    if image_consistency_suspect:
        ref_map = {}   # {参考图文件名: {集名: 绝对路径}}
        for e in ov.get('episodes') or []:
            e_ep = (e or {}).get('episode')
            if not e_ep or is_placeholder(e_ep):
                continue
            ref_dir = P('02_执行', e_ep, '资产', '角色资产')
            if not os.path.isdir(ref_dir):
                continue
            for fn in sorted(os.listdir(ref_dir)):
                if fn.lower().endswith(('.png', '.jpg', '.jpeg', '.webp')):
                    ref_map.setdefault(fn, {})[e_ep] = os.path.join(ref_dir, fn)
        for fn, eps in sorted(ref_map.items()):
            if len(eps) < 2:
                continue   # 仅单集出现 → 无跨集比对意义
            ep_list = sorted(eps)
            base_ep, base_path = ep_list[0], eps[ep_list[0]]
            cname = re.split(r'_v\d', fn)[0]
            for other_ep in ep_list[1:]:
                susp, dist, reason = image_consistency_suspect(
                    eps[other_ep], base_path, threshold=PHASH_CROSS_EP_THRESHOLD)
                if dist is None:
                    continue   # 读图失败 / 缺 Pillow → 降级跳过
                if susp:
                    warns.append(
                        f'跨集角色参考图疑似漂移（C4）：{cname}〔{fn}〕在 {other_ep} 与 {base_ep} '
                        f'视觉差异偏大（{reason}）——须人工/AI视觉确认是否同一角色（提示级，不阻断交付）')

    print('===== 全面一致性审查结果 =====')
    for e in errors: print(f'[FAIL] {e}')
    for w in warns: print(f'[提示] {w}')
    print(f'\n结果: FAIL {len(errors)} 项, 提示 {len(warns)} 项')
    return 1 if errors else 0

if __name__ == '__main__':
    sys.exit(main())
