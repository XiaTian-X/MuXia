#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
run_gate.py — 执行 Gate 审查（G0-G6）并写回结果
用法:
  python scripts/run_gate.py <项目路径> --gate G0 [--episode 第01集] [--asset 资产路径]
      → 输出检查清单，并生成判定模板 05_审查/记录/{集}_G{gate}.yaml（result 均待填）
  python scripts/run_gate.py <项目路径> --gate G0 --apply --reviewer human [--record 自定义判定表路径]
      → 读取已回填的判定模板，写回 02_执行/{集}/状态.yaml gates 与 05_审查/记录/{集}_gate.yaml
动作:
  1. 读取 05_审查/gate规则.yaml 中对应 Gate 的检查项
  2. 读取被审查文件/数据源（分镜/状态/资产目录）
  3. 输出检查清单 + 生成判定模板（agent 逐条填 pass/fail）
  4. --apply 将判定结果写回状态.yaml gates 与审查记录（闭环）
退出码: 0=全部通过, 1=审查执行/证据/红线校验不合格（A1红线拒agent、B1 note无证据、B4存疑拒agent、空items、记录项未覆盖规则全集、review_note空等）, 2=有返工项
"""
import os, sys, argparse, datetime, shlex

def _yaml_or_exit():
    try:
        import yaml
        return yaml
    except ImportError:
        print('[引导] 缺少 pyyaml → 执行: pip install pyyaml（本脚本需完整 YAML 解析，不做降级）')
        sys.exit(2)

def load(path):
    yaml = _yaml_or_exit()
    with open(path, encoding='utf-8') as f:
        return yaml.safe_load(f)

def save(path, data):
    yaml = _yaml_or_exit()
    with open(path, 'w', encoding='utf-8') as f:
        yaml.safe_dump(data, f, allow_unicode=True, sort_keys=False)

def _leading_comment_header(text):
    """提取文件开头连续的注释/空行块（首个非注释内容行之前）。
    yaml.dump 不保留注释；回填该头部块可在 gate 写回后保留模板的核心指引注释。"""
    header = []
    for ln in text.splitlines():
        s = ln.strip()
        if s == '' or s.startswith('#'):
            header.append(ln)
        else:
            break
    while header and header[-1].strip() == '':
        header.pop()
    return '\n'.join(header)

def update_gate_status(status_file, gate, status, date, record_path=None):
    """结构化更新 状态.yaml 的 gates.{gate}，保留 records 等已有字段，幂等可重复调用。
    改用 yaml.load/dump 而非文本正则，避免内联格式与展开格式冲突导致 YAML 解析错误。
    口径说明：yaml.dump 无法保留行内注释，故 body 内联注释在首次写回后会丢失；
    为不丢失模板头部指引，dump 前捕获文件开头的连续注释块并在写回时回填。"""
    yaml = _yaml_or_exit()
    with open(status_file, encoding='utf-8') as f:
        raw = f.read()
    data = yaml.safe_load(raw) or {}
    header = _leading_comment_header(raw)
    gates = data.setdefault('gates', {})
    entry = gates.get(gate) or {}
    if not isinstance(entry, dict):
        entry = {}
    entry['status'] = status
    entry['date'] = date.isoformat() if hasattr(date, 'isoformat') else (str(date) if date else None)
    if record_path:
        records = entry.setdefault('records', [])
        if record_path not in records:
            records.append(record_path)
    gates[gate] = entry
    body = yaml.dump(data, allow_unicode=True, sort_keys=False, default_flow_style=False)
    with open(status_file, 'w', encoding='utf-8') as f:
        if header:
            f.write(header + '\n\n')
        f.write(body)

def find_episode_dir(proj, episode=None):
    exec_dir = os.path.join(proj, '02_执行')
    if not os.path.isdir(exec_dir):
        return None
    if episode:
        d = os.path.join(exec_dir, episode)
        return d if os.path.exists(d) else None
    for name in sorted(os.listdir(exec_dir)):
        if name.startswith('_') or not os.path.isdir(os.path.join(exec_dir, name)):
            continue
        return os.path.join(exec_dir, name)
    return None

# 工具层定位：脚本位于 <模板>/scripts/，模板根 = scripts/..（审查规则/标准库在模板，项目不复制）
TEMPLATE_DIR = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))

def find_rules_file(proj):
    """优先读项目内规则（standalone 自包含项目），否则读模板规则（轻量项目）"""
    local = os.path.join(proj, '05_审查', 'gate规则.yaml')
    if os.path.exists(local):
        return local
    tpl = os.path.join(TEMPLATE_DIR, '05_审查', 'gate规则.yaml')
    if os.path.exists(tpl):
        return tpl
    print('[错误] 未找到 gate规则.yaml（项目或模板 05_审查/ 均无）')
    return None

def gate_command(args, ep_name):
    """从模板或独立项目根运行，续用同一集、资产及判定表。"""
    def quote(value):
        if os.name == 'nt':  # PowerShell 单引号字面量
            return "'" + value.replace("'", "''") + "'"
        return shlex.quote(value)

    command = f'python scripts/run_gate.py {quote(args.project)} --episode {quote(ep_name)} --gate {args.gate}'
    if args.record:
        command += f' --record {quote(args.record)}'
    if args.asset:
        command += f' --asset {quote(args.asset)}'
    return command


def gen_record_path(proj, ep_name, gate, record=None):
    """判定模板路径：默认 05_审查/记录/{集}_{gate}.yaml（gate 形如 G0）"""
    rec_dir = os.path.join(proj, '05_审查', '记录')
    os.makedirs(rec_dir, exist_ok=True)
    return record or os.path.join(rec_dir, f'{ep_name}_{gate}.yaml')

def _collect_target_media(proj, ep_name, gate_rule):
    """C2：解析 gate 规则的 target（目录/文件/glob，含 {第XX集}/{角色名} 占位）→ 候选媒体文件绝对路径列表。
    非媒体(.yaml/.fountain)由 media_fingerprint 按扩展名过滤；此处只负责把目录/glob 展开为文件。"""
    import glob as _g
    files = []
    for t in (gate_rule.get('target') or []):
        tp = os.path.join(proj, str(t).replace('{第XX集}', ep_name))
        if '{' in tp:                       # 其余占位（如 {角色名}）→ 通配展开
            tp = tp.replace('{角色名}', '*').replace('{场景名}', '*')
            tp = tp.replace('{', '*').replace('}', '')
        if os.path.isdir(tp):
            for f in sorted(os.listdir(tp)):
                fp = os.path.join(tp, f)
                if os.path.isfile(fp):
                    files.append(fp)
        elif '*' in tp:
            files += [x for x in _g.glob(tp) if os.path.isfile(x)]
        elif os.path.isfile(tp):
            files.append(tp)
    return files

def run_checklist(proj, ep, ep_name, gate, args):
    """输出清单并生成判定模板"""
    rules_path = find_rules_file(proj)
    if not rules_path:
        return 1
    rules = load(rules_path) or {}
    g = (rules.get('gates') or {}).get(args.gate)
    if not g:
        print(f'[错误] 未找到 {args.gate} 规则'); return 1

    print(f'===== {args.gate} {g.get("name", args.gate)} 审查 =====')
    targets = [t.replace('{第XX集}', ep_name) for t in (g.get('target') or [])]
    print(f'被审查对象: {", ".join(targets)}')
    print(f'审查资产: {args.asset or "（整批）"}')
    print()

    # 存在性预检：target 中带 {集}/资产 的目录/文件是否已生成
    missing = []
    for t in targets:
        p = os.path.join(proj, t)
        if not os.path.exists(p):
            missing.append(t)
    if missing:
        print('[警告] 以下被审查对象不存在（可能尚未生成，或路径待确认）:')
        for m in missing:
            print(f'  - {m}')
        print()

    today = datetime.date.today().isoformat()
    items = []
    human_items = []
    for it in (g.get('items') or []):
        rh = bool(it.get('require_human'))
        flag = '  🔴红线·须用户终审' if rh else ''
        print(f'  [{it["id"]}] {it["check"]}{flag}')
        print(f'      通过: {it["pass"]}')
        print(f'      返工: {it["fail"]}')
        if rh:
            human_items.append(it['id'])
        items.append({'id': it['id'], 'check': it['check'], 'pass_criteria': it['pass'],
                      'fail_criteria': it['fail'], 'require_human': rh,
                      'result': None, 'note': None})

    rec_path = gen_record_path(proj, ep_name, args.gate, args.record)
    template = {'episode': ep_name, 'gate': args.gate, 'date': today,
                'asset': args.asset,
                'reviewer': None, 'review_type': None, 'review_completed': False,
                'review_time': None, 'review_note': None,
                'items': items}
    save(rec_path, template)
    print()
    print(f'判定模板已生成: {rec_path}')
    print('下一步（强制审查执行 + 实事求是）：')
    print('  1. 逐项查看被审查资产（图片/视频/音频/成片），对照 pass/fail 标准判定')
    print('  2. 每条 result 填写具体判定依据 note（如：查看S01_01_v1.png，人物/场景/构图符合分镜，无变形）')
    print('  3. 填写 review_note 审查综述（审查了什么、确认了什么）')
    if human_items:
        print(f'  4. 本 Gate 含红线项 {", ".join(human_items)}（R1-R6 一票否决）→ 必须用户终审：')
        print(f'     {gate_command(args, ep_name)} --apply --reviewer human')
        print('     （--reviewer agent 会被拒绝：红线项不可由 AI 自审通过）')
    else:
        print(f'  4. 执行: {gate_command(args, ep_name)} --apply --reviewer agent')
        print('     （审查主体可为 agent 或 human；禁止伪造判定依据或空note批量通过）')
    return 0

def apply_results(proj, ep, ep_name, gate, args):
    """读取判定模板，写回状态.yaml gates 与审查记录
    强制审查执行 + 实事求是：
    - 审查主体可为 agent 或 human（--reviewer 必填），但审查必须真实执行
    - 每条 result=pass/fail 必须填写 note（判定依据），禁止空 note 批量通过
    - 审查记录必须填写 review_note（审查综述：审查了哪些资产、确认了什么）
    - 伪造默认文案（如"自动化审查通过"）会被拦截
    """
    rec_path = gen_record_path(proj, ep_name, gate, args.record)
    if not os.path.exists(rec_path):
        print(f'[错误] 判定模板不存在: {rec_path}')
        print(f'请先运行: {gate_command(args, ep_name)} 生成模板并回填 result')
        return 1
    rec = load(rec_path)

    # 强制审查执行校验
    if not args.reviewer:
        print('[错误] 缺少审查主体：--apply 必须携带 --reviewer agent|human')
        print('  审查必须真实执行：逐项查看被审查资产后填写 result + note（判定依据）')
        return 1
    reviewer_norm = args.reviewer.strip().lower()
    if reviewer_norm not in ('agent', 'ai', 'human', '人工', '人', 'user', '用户'):
        print(f'[错误] 审查主体不合法: {args.reviewer}（应为 agent / human）')
        return 1

    # A1：红线项（R1-R6）强制用户终审——从**规则文件**读 require_human（权威来源，
    # 防止 agent 在自填的判定模板里剥离标志位绕过）。含红线项的 Gate 不接受 --reviewer agent。
    if reviewer_norm in ('agent', 'ai'):
        rules_path = find_rules_file(proj)
        rules = (load(rules_path) or {}) if rules_path else {}
        g_rule = (rules.get('gates') or {}).get(gate) or {}
        human_items = [str(it.get('id')) for it in (g_rule.get('items') or []) if it.get('require_human')]
        if human_items:
            print(f'[错误] {gate} 含红线项 {", ".join(human_items)}（R1-R6 一票否决）→ 不可由 agent 自审通过')
            print('  红线项（水印/品牌/变形/违规/免责/发布合规）必须用户逐项查看资产后终审')
            print(f'  改用: {gate_command(args, ep_name)} --apply --reviewer human')
            return 1

    # B4：关键帧 vs 角色参考图 感知哈希「一致性存疑」→ 强制人审（数据驱动，向后兼容）
    #   读关键帧质检报告的 consistency_suspect；有存疑项时：agent 自审被拒，human 终审则记录在案。
    #   报告缺失/无该字段 → 静默跳过（存量与未跑质检的项目不受影响）。任何异常都不阻断审查。
    try:
        kf_report_path = os.path.join(ep, '关键帧质检报告.yaml')
        suspects = []
        if os.path.exists(kf_report_path):
            kf_rep = load(kf_report_path) or {}
            suspects = kf_rep.get('consistency_suspect') or []
        if suspects:
            if reviewer_norm in ('agent', 'ai'):
                print(f'[错误] B4 关键帧一致性存疑 {len(suspects)} 项: {", ".join(map(str, suspects))}')
                print('  感知哈希粗判：关键帧与角色参考图差异偏大，人物一致性存疑 → 不可由 agent 自审通过')
                print('  须用户逐项比对关键帧与角色参考图后终审:')
                print(f'  改用: {gate_command(args, ep_name)} --apply --reviewer human')
                print('  （B4为粗判信号，可能因风格化/角度/景别差异误报，请人工确认）')
                return 1
            rec['b4_consistency_suspect'] = list(suspects)
            rec['b4_consistency_note'] = 'B4感知哈希粗判：以上镜头关键帧与角色参考图差异偏大，须逐项人工比对确认人物一致性'
            print(f'[提示] B4 一致性存疑 {len(suspects)} 项: {", ".join(map(str, suspects))} —— 已记入审查记录，请逐项比对关键帧与角色参考图')
    except Exception:
        pass

    if not (rec.get('review_note') or '').strip():
        print('[错误] 审查记录 review_note 为空：必须先填写审查综述')
        print('  说明审查了哪些资产、逐项确认了什么（如：查看镜头01-08关键帧，确认人物一致/无变形/构图合理）')
        print(f'  编辑模板后重试: {gate_command(args, ep_name)} --apply --reviewer {reviewer_norm}')
        return 1

    # 空项守卫：items 为空时 unfilled 与后续 all() 均真空为真 → 会误判「通过」。
    # 正常 run_checklist 会按规则填充 items；此处拦截被清空/规则无 items 的异常记录。
    if not rec.get('items'):
        print(f'[错误] 判定记录 items 为空：无可判定项（疑似模板被清空，或 {gate} 规则无 items）')
        print(f'  请重跑生成判定表后逐项回填: {gate_command(args, ep_name)}')
        return 1

    # 【A1 加固·#7b】记录项须覆盖规则全集：防止从判定记录里删掉检查项（尤其红线项）以「少审」蒙混。
    # 仅对能读到规则文件、且规则含 items 的 Gate 生效；读不到规则则跳过（向后兼容，不误拦存量）。
    try:
        _rp = find_rules_file(proj)
        _g_rule = ((load(_rp) or {}).get('gates') or {}).get(gate) if _rp else {}
        rule_items = _g_rule.get('items') or []
        if rule_items:
            rec_ids = {str(it.get('id')) for it in rec.get('items', []) if isinstance(it, dict)}
            missing = [str(it.get('id')) for it in rule_items if str(it.get('id')) not in rec_ids]
            if missing:
                miss_human = [str(it.get('id')) for it in rule_items
                              if it.get('require_human') and str(it.get('id')) in missing]
                print(f'[错误] 判定记录缺少规则要求的检查项: {", ".join(missing)}')
                if miss_human:
                    print(f'  其中含红线项（require_human）: {", ".join(miss_human)} —— 删项不能免审')
                print(f'  请重跑生成完整判定表后逐项回填: {gate_command(args, ep_name)}')
                return 1
    except Exception:
        pass

    # 校验所有项已判定 + note 非空（实事求是）
    unfilled = [it['id'] for it in rec.get('items', []) if it.get('result') not in ('pass', 'fail')]
    if unfilled:
        print(f'[错误] 以下检查项未判定（result 须为 pass/fail）: {", ".join(unfilled)}')
        return 1
    fake_notes = ['自动化审查通过', '自动审查通过', 'pass', 'ok', '通过', '合格', 'auto']
    try:
        from _common import note_references_evidence
    except Exception:
        note_references_evidence = lambda n: True   # 兜底：_common 不可用时不因 B1 误拦
    no_note = []
    no_evidence = []
    for it in rec.get('items', []):
        note = (it.get('note') or '').strip()
        if not note:
            no_note.append(f'{it["id"]}（note为空）')
        elif note.strip().lower() in fake_notes or len(note) < 8:
            no_note.append(f'{it["id"]}（note疑似默认文案，须写明具体判定依据）')
        elif not note_references_evidence(note):
            # B1：note 未引用任何具体证据（文件名/路径/命名ID/时间码/脚本报告/数据源）→ 纯形容词判语不合格
            no_evidence.append(f'{it["id"]}（note无证据指向，须引用所查资产，如 S01_01_v1.png / 资产路径 / 时间码 / check_audio.py 报告）')
    if no_note:
        print(f'[错误] 以下检查项缺少实事求是的判定依据（note 必须说明看了什么、确认了什么）:')
        for n in no_note:
            print(f'  - {n}')
        return 1
    if no_evidence:
        print(f'[错误] B1 以下检查项判定依据未引用具体证据（抬高造假成本：note 须命名所查资产/报告，不能只写形容词）:')
        for n in no_evidence:
            print(f'  - {n}')
        return 1

    # 审查信息写回记录
    rec['reviewer'] = args.reviewer
    rec['review_type'] = 'agent' if reviewer_norm in ('agent', 'ai') else 'human'
    rec['review_completed'] = True
    rec['review_time'] = datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')

    # C2：记录被审媒体资产「内容指纹」（抗 mtime 篡改）；供 pre_deliver 复核审查后资产是否被改动。
    # 只对**新版记录**写入；存量旧记录无此字段 → pre_deliver 跳过（向后兼容）。失败不阻断审查写回。
    try:
        from _common import media_fingerprint
        rules_path = find_rules_file(proj)
        g_rule = ((load(rules_path) or {}).get('gates') or {}).get(gate) if rules_path else {}
        media = _collect_target_media(proj, ep_name, g_rule or {})
        fp = media_fingerprint(media, base=proj)
        if fp:
            rec['asset_fingerprint'] = fp
            rec['asset_fingerprint_note'] = '被审媒体资产内容指纹（size+头尾sha256，抗mtime篡改）；pre_deliver 复核审查后是否被改'
    except Exception:
        pass

    save(rec_path, rec)

    passed = all(it['result'] == 'pass' for it in rec['items'])
    status = '通过' if passed else '返工'

    # 1) 写回状态.yaml gates（结构化更新，保留 records，幂等）
    status_file = os.path.join(ep, '状态.yaml')
    update_gate_status(status_file, gate, status, rec.get('date'), record_path=rec_path)

    # 2) 追加到审查总记录 05_审查/记录/{集}_gate.yaml
    log_path = os.path.join(proj, '05_审查', '记录', f'{ep_name}_gate.yaml')
    log = load(log_path) if os.path.exists(log_path) else {'episode': ep_name, 'records': []}
    log.setdefault('records', [])
    log['records'].append({
        'rec': f'{gate}-{datetime.date.today().strftime("%m%d")}',
        'date': rec.get('date'), 'gate': gate, 'asset': rec.get('asset'),
        'verdict': status,
        'fail_items': [it['id'] for it in rec['items'] if it['result'] == 'fail'],
        'notes': [it['note'] for it in rec['items'] if it.get('note')],
    })
    save(log_path, log)

    print(f'[OK] {gate} 审查结果已写回:')
    print(f'  状态.yaml gates.{gate} = {status}')
    print(f'  审查记录: {log_path}')
    fails = [it['id'] for it in rec['items'] if it['result'] == 'fail']
    if fails:
        print(f'[返工] {len(fails)} 项未通过: {", ".join(fails)}')
        return 2
    print('[通过] 全部检查项通过，可进入下一阶段')
    return 0

def main():
    ap = argparse.ArgumentParser(description='执行 Gate 审查并写回结果')
    ap.add_argument('project', help='项目路径')
    ap.add_argument('--gate', required=True, choices=['G0','G1','G2','G3','G4','G5','G6'],
                    help='审查关卡')
    ap.add_argument('--episode', default=None, help='集数（默认自动找第一个非模板集）')
    ap.add_argument('--asset', default=None, help='单资产审查（如 资产/镜头视频/S01_01_02_OK.mp4）')
    ap.add_argument('--record', default=None, help='判定模板路径（默认 05_审查/记录/{集}_{gate}.yaml）')
    ap.add_argument('--apply', action='store_true', help='应用判定模板，写回状态与记录')
    ap.add_argument('--reviewer', default=None,
                    help='审查主体（--apply 必填）：agent（AI审查，逐项查看资产后判定）或 human（用户审查）')
    args = ap.parse_args()

    proj = os.path.abspath(args.project)
    ep = find_episode_dir(proj, args.episode)
    if not ep:
        print('[错误] 未找到集目录'); return 1
    ep_name = os.path.basename(ep)

    if args.apply:
        return apply_results(proj, ep, ep_name, args.gate, args)
    return run_checklist(proj, ep, ep_name, args.gate, args)

if __name__ == '__main__':
    sys.exit(main())
