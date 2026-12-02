#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
generate_asset.py — 按平台接入方式生成资产（官方 CLI / API / 手动 / 连接器）
用法:
  python generate_asset.py <项目路径> --shot 镜头01 [--platform 可灵] [--dry-run]
动作:
  1. 从 03_工具/平台/平台.yaml 查该平台 access（CLI/API/手动/连接器）
  2. gen_prompt.build_prompt 组装提示词（角色锁定块/场景风格/运镜/光影自动注入）
  3. 按接入方式分发生成：
     - CLI（可灵 kling / 即梦 dreamina / LibTV libtv）：调用官方 CLI → 轮询 → 下载落盘
     - API（通义万相 DashScope 等）：curl 提交异步任务 → 轮询 → 下载落盘
     - 手动：输出提示词与参数，引导用户手动生成后放入资产目录
     - 连接器/MCP：提示 agent 用已连接的工具生成
  4. 结果落盘到任务 target 路径（02_执行/{集}/资产/），校验文件
  --dry-run：只打印将执行的动作与命令，不真实调用
退出码: 0=成功, 2=需人工介入（手动生成/未登录/平台不支持）
"""
import os, sys, argparse, time, json, glob

# 工具层定位
TEMPLATE_DIR = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
sys.path.insert(0, TEMPLATE_DIR)
sys.path.insert(0, os.path.join(TEMPLATE_DIR, 'scripts'))
from _common import (load_y, find_episode_dir, cli_exists, run_cmd, download, extract_url, shell_escape,  # noqa: E402
                     KNOWN_API_DOMAINS, check_plugin_schema, scan_plugin_danger, resolve_audio_capability)
from gen_prompt import build_prompt, load_character_lock, CAMERA_MAP  # noqa: E402

# API 插件 endpoint 域名白名单（防恶意插件外发 Key；私有化场景由插件显式 allow_custom: true 声明）
# 定义于 _common（KNOWN_API_DOMAINS），供 generate_asset 与 selfcheck 复用

def load_platform(proj, platform_name):
    """平台.yaml 查接入方式；找不到时按默认平台名推断"""
    p = os.path.join(proj, '03_工具', '平台', '平台.yaml')
    if os.path.exists(p):
        d = load_y(p)
        for pl in d.get('platforms', []):
            if pl.get('name') == platform_name:
                return pl
    # 默认推断：可灵→CLI(kling)，即梦→CLI(dreamina)，通义万相→API，其余→手动
    infer = {
        '可灵': {'access': 'CLI', 'cli': 'kling'},
        '即梦': {'access': 'CLI', 'cli': 'dreamina'},
        '通义万相': {'access': 'API', 'api': 'dashscope'},
        'LibTV': {'access': 'CLI', 'cli': 'libtv'},
    }
    return infer.get(platform_name, {'access': '手动'})

def find_task_target(proj, ep_dir, shot_id):
    """从 任务.yaml 找该镜头视频任务的 target（落盘路径，相对集目录）
    优先匹配「镜头视频」任务（method 含 视频 或 target 含 镜头视频），
    避免同镜头的关键帧/其他资产任务抢先匹配（批次二关键帧 vs 批次四镜头视频都含 shot）"""
    tp = os.path.join(ep_dir, '任务.yaml')
    if not os.path.exists(tp):
        return None
    d = load_y(tp)
    fallback = None
    for b in d.get('batches', []):
        for t in b.get('tasks', []):
            if t.get('shot') != shot_id or not t.get('target'):
                continue
            if fallback is None:
                fallback = t['target']
            method = str(t.get('method') or '')
            tgt = str(t['target'])
            if '视频' in method or '视频' in tgt or 'video' in method.lower():
                return t['target']
    return fallback


def preflight_check(proj, ep, shot_id, platform):
    """执行前数据预检（借鉴 OpenMontage preflight）：返回问题清单（空=通过）
    检查：分镜/任务存在、镜头视频任务存在、平台登记、前置批次 Gate 已通过"""
    problems = []
    if not os.path.exists(os.path.join(ep, '分镜.yaml')):
        problems.append('分镜.yaml 缺失')
    if not os.path.exists(os.path.join(ep, '任务.yaml')):
        problems.append('任务.yaml 缺失')
    else:
        d = load_y(os.path.join(ep, '任务.yaml')) or {}
        batches = d.get('batches', [])
        found = None
        for b in batches:
            for t in b.get('tasks', []):
                if t.get('shot') == shot_id and '视频' in str(t.get('method', '')) + str(t.get('target', '')):
                    found = b
                    break
            if found:
                break
        if not found:
            problems.append(f'任务.yaml 无镜头 {shot_id} 的视频任务（method 含视频 / target 含镜头视频）')
        else:
            # 前置批次：依赖批次的 Gate 需已通过
            st = load_y(os.path.join(ep, '状态.yaml')) or {}
            gates = st.get('gates', {})
            for dep in found.get('depends_on', []) or []:
                dep_gate = next((x.get('gate') for x in batches if x.get('id') == dep), None)
                if dep_gate and gates.get(dep_gate, {}).get('status') != '通过':
                    problems.append(f'前置批次「{dep}」（Gate {dep_gate}）未通过 → 先完成该 Gate 审查（--apply）')
    if not platform_registered(proj, platform):
        problems.append(f'平台「{platform}」未在 03_工具/平台/平台.yaml 显式登记（access/api_ref）→ preflight 拦截（load_platform 默认推断不视为登记）')
    return problems


def platform_registered(proj, platform_name):
    """平台.yaml 是否显式登记该平台（preflight 用；区别于 load_platform 的默认推断）"""
    p = os.path.join(proj, '03_工具', '平台', '平台.yaml')
    if not os.path.exists(p):
        return False
    d = load_y(p)
    return any(pl.get('name') == platform_name for pl in d.get('platforms', []) or [])


def plugin_side(proj, platform):
    """插件来源侧（对标 VSCode Publisher Trust 的轻量来源信号）：项目/模板/None"""
    for i, pdir in enumerate(_plugin_dirs(proj)):
        for f in sorted(glob.glob(os.path.join(pdir, '*.yaml'))):
            if os.path.basename(f).startswith('_'):
                continue
            try:
                d = load_y(f)
            except Exception:
                continue
            if d and (d.get('id') == platform or d.get('name') == platform):
                return '项目' if i == 0 else '模板'
    return None


def record_attempt(proj, ep, shot_id, platform, target_rel, credits=1, ok=True):
    """生成后写 状态.yaml：shots[].attempts 版本历史 + cost.by_platform 调用计数（幂等）
    借鉴 ArcReel every-regen-is-history / per-provider cost；真实积分仍由 agent 维护 total_credits
    文本级增量更新（与 run_gate.update_gate_line 同理念，保留注释与 flow 格式）；
    结构不识别时回退 safe_dump 整体重写（功能优先，注释丢失）"""
    st_p = os.path.join(ep, '状态.yaml')
    if not os.path.exists(st_p):
        return
    import datetime, re
    try:
        st = load_y(st_p) or {}
    except Exception:
        return
    ts = datetime.date.today().isoformat()
    add_calls = max(1, int(credits or 1))
    # 基于解析结果计算新代次与新调用数（文本路径只负责写入）
    n = 1
    for s in st.get('shots') or []:
        if s.get('id') == shot_id:
            n = max([a.get('n', 0) or 0 for a in (s.get('attempts') or [])] or [0]) + 1
            break
    bp_old = (((st.get('cost') or {}).get('by_platform')) or {}).get(platform) or {}
    new_calls = int(bp_old.get('calls', 0) or 0) + add_calls
    entry = '{{n: {n}, platform: {p}, file: {f}, ts: {t}, ok: {o}}}'.format(
        n=n, p=platform, f=target_rel, t=ts, o='true' if ok else 'false')

    def _indent_of(s):
        return len(s) - len(s.lstrip())

    try:
        with open(st_p, encoding='utf-8') as f:
            lines = f.read().splitlines()

        # ---- 1) shots[].attempts 追加条目 ----
        i_shot = None
        for i, ln in enumerate(lines):
            if re.match(r'^\s*-\s+id:\s*%s\s*$' % re.escape(str(shot_id)), ln):
                i_shot = i
                break
        if i_shot is None:
            raise ValueError('shot 块未找到')
        base_ind = _indent_of(lines[i_shot])
        key_ind = base_ind + 2
        j = i_shot + 1
        while j < len(lines):
            if lines[j].strip() and _indent_of(lines[j]) <= base_ind:
                break
            j += 1
        block_end = j
        i_att = None
        for k in range(i_shot + 1, block_end):
            if re.match(r'^\s*attempts\s*:', lines[k]):
                i_att = k
                break
        if i_att is not None:
            m = re.match(r'^(\s*)attempts\s*:\s*(\[\]\s*)?(#.*)?$', lines[i_att])
            if not m:
                raise ValueError('attempts 形态不识别（非空 flow 等）')
            comment = ('  ' + m.group(3)) if m.group(3) else ''
            if m.group(2) is not None:                     # attempts: [] → 转块式，保留尾注
                lines[i_att] = ' ' * _indent_of(lines[i_att]) + 'attempts:' + comment
                lines.insert(i_att + 1, ' ' * (key_ind + 2) + '- ' + entry)
            else:                                          # 已是块式：追加到最后一个列表项之后
                p, last = i_att + 1, i_att
                while p < len(lines):
                    s = lines[p]
                    if s.strip() and _indent_of(s) <= _indent_of(lines[i_att]):
                        break
                    if re.match(r'^\s*-\s', s):
                        last = p
                    p += 1
                lines.insert(last + 1, ' ' * (key_ind + 2) + '- ' + entry)
        else:                                              # 该 shot 无 attempts 键：块尾补建
            lines.insert(block_end, ' ' * key_ind + 'attempts:')
            lines.insert(block_end + 1, ' ' * (key_ind + 2) + '- ' + entry)

        # ---- 2) cost.by_platform 调用计数 ----
        i_bp = None
        for i, ln in enumerate(lines):
            if re.match(r'^\s*by_platform\s*:', ln):
                i_bp = i
                break
        if i_bp is None:
            raise ValueError('by_platform 未找到')
        bp_ind = _indent_of(lines[i_bp])
        ln = lines[i_bp]
        if re.match(r'^\s*by_platform\s*:\s*\{\}\s*(#.*)?$', ln):        # 空 flow → 转块式
            cm = re.search(r'(#.*)$', ln)
            lines[i_bp] = ' ' * bp_ind + 'by_platform:' + (('  ' + cm.group(1)) if cm else '')
            lines.insert(i_bp + 1, ' ' * (bp_ind + 2) + '%s: {calls: %d}' % (platform, new_calls))
        elif re.match(r'^\s*by_platform\s*:\s*(#.*)?$', ln):              # 块式
            k, child_i, end = i_bp + 1, None, len(lines)
            while k < len(lines):
                s = lines[k]
                if s.strip() and _indent_of(s) <= bp_ind:
                    end = k
                    break
                if child_i is None and re.match(r'^\s*%s\s*:' % re.escape(str(platform)), s):
                    child_i = k
                k += 1
            if child_i is not None:
                cl = lines[child_i]
                if re.search(r'calls\s*:\s*\d+', cl):                     # 子项行内 flow
                    lines[child_i] = re.sub(r'(calls\s*:\s*)\d+', lambda mm: mm.group(1) + str(new_calls), cl)
                else:                                                     # 子项块式 calls 行
                    p = child_i + 1
                    done = False
                    while p < len(lines) and (not lines[p].strip() or _indent_of(lines[p]) > _indent_of(cl)):
                        if re.search(r'^\s*calls\s*:\s*\d+', lines[p]):
                            lines[p] = re.sub(r'(calls\s*:\s*)\d+', lambda mm: mm.group(1) + str(new_calls), lines[p])
                            done = True
                            break
                        p += 1
                    if not done:
                        raise ValueError('calls 字段未找到')
            else:
                lines.insert(end, ' ' * (bp_ind + 2) + '%s: {calls: %d}' % (platform, new_calls))
        else:                                                             # 非空 flow：行内替换或追加
            pat_flow = r'(%s\s*:\s*\{\s*calls\s*:\s*)\d+(\s*\})' % re.escape(str(platform))
            pat_flat = r'(%s\s*:\s*)\d+' % re.escape(str(platform))
            if re.search(pat_flow, ln):
                lines[i_bp] = re.sub(pat_flow, lambda mm: mm.group(1) + str(new_calls) + mm.group(2), ln)
            elif re.search(pat_flat, ln):
                lines[i_bp] = re.sub(pat_flat, lambda mm: mm.group(1) + str(new_calls), ln)
            elif ln.rstrip().endswith('}'):
                lines[i_bp] = ln.rstrip()[:-1].rstrip().rstrip(',') + ', %s: {calls: %d}}' % (platform, new_calls)
            else:
                raise ValueError('by_platform 形态不识别')

        with open(st_p, 'w', encoding='utf-8', newline='') as f:
            f.write('\n'.join(lines) + '\n')
        return
    except Exception:
        pass

    # 回退：safe_dump 整体重写（注释丢失，功能保底）
    for s in st.get('shots') or []:
        if s.get('id') == shot_id:
            atts = s.get('attempts') or []
            atts.append({'n': n, 'platform': platform, 'file': target_rel, 'ts': ts, 'ok': ok})
            s['attempts'] = atts
            break
    cost = st.get('cost') or {}
    bp = cost.get('by_platform') or {}
    item = bp.get(platform) or {}
    item['calls'] = new_calls
    bp[platform] = item
    cost['by_platform'] = bp
    st['cost'] = cost
    try:
        import yaml as _yaml
        io = __import__('io')
        io.open(st_p, 'w', encoding='utf-8', newline='').write(
            _yaml.safe_dump(st, allow_unicode=True, sort_keys=False))
    except Exception:
        pass

def _plugin_dirs(proj=None):
    """插件库查找顺序：项目侧覆盖 → 模板侧（借鉴 VSCode Workspace 配置覆盖 User 配置）"""
    dirs = []
    if proj:
        p = os.path.join(proj, '03_工具', '平台插件')
        if os.path.isdir(p):
            dirs.append(p)
    t = os.path.join(TEMPLATE_DIR, '03_工具', '平台插件')
    if os.path.isdir(t):
        dirs.append(t)
    return dirs

_check_plugin_schema = check_plugin_schema  # 兼容别名（_common 已下沉 schema 校验）

def load_plugin(platform, proj=None):
    """从插件库读插件声明（项目侧同名覆盖模板侧）；id 或 name 匹配
    返回 (plugin, missing_fields)；schema 不合格时 plugin=None 并带诊断"""
    for pdir in _plugin_dirs(proj):
        for f in sorted(glob.glob(os.path.join(pdir, '*.yaml'))):
            if os.path.basename(f).startswith('_'):
                continue
            try:
                with open(f, encoding='utf-8') as fh:
                    raw_text = fh.read()
                d = load_y(f)
            except Exception:
                continue
            if not d:
                continue
            if d.get('id') == platform or d.get('name') == platform:
                d['_raw_text'] = raw_text   # 原文供使用前安全审查的密钥泄露检测（KEY_PATTERN 需 raw）
                missing = _check_plugin_schema(d)
                return (d, missing) if not missing else (None, missing)
    return None, []

def list_plugins(proj=None):
    """列出插件库全部平台 + 状态（借鉴 DSH --dump-config 能力诊断）；返回行列表"""
    rows, seen = [], set()
    for pdir in _plugin_dirs(proj):
        for f in sorted(glob.glob(os.path.join(pdir, '*.yaml'))):
            if os.path.basename(f).startswith('_'):
                continue
            try:
                d = load_y(f)
            except Exception:
                d = {}
            if not d or d.get('id') in seen:
                continue
            seen.add(d.get('id'))
            caps = d.get('capabilities')
            caps = list(caps.keys()) if isinstance(caps, dict) else ([] if not caps else [str(caps)[:40]])
            installed = None
            if d.get('mode') == 'cli':
                installed = cli_exists(d.get('id', ''))
            rows.append({
                'id': d.get('id'), 'name': d.get('name'), 'mode': d.get('mode'),
                'caps': caps, 'installed': installed,
                'skill': d.get('official_skill'),
                'src': '项目' if pdir.startswith(os.path.join(proj or '', '')) and proj else '模板',
            })
    return rows

def render_cmd(tpl, **kw):
    """命令模板 {prompt}/{duration}/{poll}/{keyframe}/{tail} 占位符替换"""
    try:
        return tpl.format(**kw)
    except (KeyError, IndexError):
        return None

def get_path(data, path):
    """按点路径取结果 URL：works[].url → 首个 works 元素 url；output.video_url 等"""
    if not path or not data:
        return None
    cur = data
    for seg in path.split('.'):
        if not seg:
            continue
        if seg.endswith('[]'):
            if isinstance(cur, dict):
                cur = cur.get(seg[:-2], [])
            if isinstance(cur, list) and cur:
                cur = cur[0]
            else:
                return None
        else:
            if isinstance(cur, dict):
                cur = cur.get(seg)
            elif isinstance(cur, list) and cur:
                cur = cur[0].get(seg) if isinstance(cur[0], dict) else None
            else:
                return None
    return cur if isinstance(cur, str) else None

def gen_via_plugin(plugin, prompt, duration_s, target, dry_run, keyframe=None, end_frame=None):
    """声明驱动生成：mode=cli 命令模板渲染；mode=api HTTP 异步提交+轮询"""
    pname = plugin.get('name', plugin.get('id', ''))
    mode = plugin.get('mode', 'cli')
    try:
        poll = int((plugin.get('params') or {}).get('poll') or 300)
    except (TypeError, ValueError):
        poll = 300
    # duration 强制数值化：来源是项目 分镜.yaml（用户/agent 可写），拼入命令模板前必须收敛为 int，杜绝注入
    try:
        duration_s = int(float(duration_s))
    except (TypeError, ValueError):
        return 2, f'duration_s 非法（须为数字秒数）: {duration_s!r}'
    # 平台 OS 限制
    pf = plugin.get('platforms')
    if pf and sys.platform not in pf:
        return 2, f'{pname} 官方不支持当前系统（{sys.platform}，支持 {pf}）→ 换平台或用手动方式'
    if mode == 'cli':
        cmd_id = plugin.get('id', '')
        caps = plugin.get('capabilities')
        caps = caps if isinstance(caps, dict) else {}   # 字符串/降级解析产物按无能力处理（走缺能力报错）
        if keyframe:
            tpl = caps.get('image_to_video')
            tail = f' --tailImage "{shell_escape(end_frame)}"' if end_frame and '{tail}' in (tpl or '') else ''
        else:
            tpl = caps.get('text_to_video')
            tail = ''
        if not tpl:
            return 2, f'{pname} 插件无该生成能力（capabilities 缺 text_to_video/image_to_video）'
        # 动态参数 shell 转义（防 prompt/路径注入 → 命令注入；静态命令模板不受影响）
        cmd = render_cmd(tpl, prompt=shell_escape(prompt), duration=duration_s, poll=poll,
                         keyframe=shell_escape(keyframe or ''), tail=tail)
        if not cmd:
            return 2, f'{pname} 命令模板渲染失败（缺占位符参数）'
        if dry_run:
            print(f'  [dry-run] {cmd}')
            return 0, ''
        if not cli_exists(cmd_id):
            return 2, f'{pname} CLI 未安装 → 执行: {plugin.get("install", "安装说明")}；然后 {plugin.get("login", "登录")}'
        ok, out = run_cmd(cmd)
        if not ok:
            url = get_path(load_y_text(out), plugin.get('result')) if plugin.get('result') else None
            if not url:
                url = extract_url(out)
            if url:
                ok2, e2 = download(url, target)
                return (0 if ok2 else 2), e2
            return 2, f'{pname} 生成失败: {out[:300]}'
        return 0, out
    if mode == 'api':
        return gen_via_api_plugin(plugin, prompt, duration_s, target, dry_run, keyframe)
    if mode == 'manual':
        skill = plugin.get('official_skill')
        return 2, (f'{pname} 为手动/官方 Skill 接入平台：优先按官方 Skill'
                   f'{"（" + str(skill) + "）" if skill else ""}调用生成，或在平台网页手动生成；'
                   f'提示词已就绪（见上方输出），产物按命名约定落盘 {target} 后登记 状态.yaml')
    return 2, f'{pname} 未知 mode: {mode!r}（插件仅支持 cli/api/manual）'

def load_y_text(text):
    """CLI JSON 输出 → dict（解析失败返回 None）"""
    try:
        return json.loads(text)
    except Exception:
        return None

def gen_via_api_plugin(plugin, prompt, duration_s, target, dry_run, keyframe=None):
    """API 类平台（mode: api）：端点/模型/字段/轮询全由插件声明驱动（如通义 DashScope）
    安全（对标 DSH 插件化审计）：endpoint 必须 https + 域名白名单，防恶意插件外发 Key"""
    ep = plugin.get('endpoint') or ''
    if not ep.startswith('https://'):
        return 2, f'{plugin.get("name")} endpoint 非 https（明文传输 Key 不安全）→ 拒绝：{ep}'
    if not plugin.get('allow_custom'):
        from urllib.parse import urlparse
        host = urlparse(ep).hostname or ''
        if host not in KNOWN_API_DOMAINS:
            return 2, (f'{plugin.get("name")} endpoint 域名 {host} 不在白名单 {sorted(KNOWN_API_DOMAINS)} '
                       f'→ 拒绝（私有化/自托管场景需在插件显式声明 allow_custom: true）')
    key = os.environ.get(plugin.get('key_env') or '')
    if not key:
        return 2, f'未设置 {plugin.get("key_env")}（环境变量）→ {plugin.get("install")}'
    if dry_run:
        cap = 'image_to_video' if keyframe else 'text_to_video'
        print(f'  [dry-run] POST {ep} [{cap}] → poll → download')
        return 0, ''
    import urllib.request
    cap = 'image_to_video' if keyframe else 'text_to_video'
    model = (plugin.get('models') or {}).get(cap)
    inp = {'prompt': prompt}
    params = dict((plugin.get('params') or {}).get(cap, {}))
    if keyframe:
        if not str(keyframe).startswith(('http://', 'https://')):
            return 2, f'{plugin.get("name")} 图生视频需图片公网 URL（本地 {keyframe} 请先上传图床/OSS，或传 --keyframe-url）'
        inp[(plugin.get('input_fields') or {}).get('image', 'image')] = keyframe
    body = json.dumps({'model': model, 'input': inp, 'parameters': params}).encode('utf-8')
    headers = {'Authorization': f'Bearer {key}', 'Content-Type': 'application/json'}
    headers.update(plugin.get('headers') or {})
    req = urllib.request.Request(plugin['endpoint'], data=body, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            task = json.loads(r.read().decode('utf-8'))
        task_id = (task.get('output') or {}).get('task_id') or (task.get('output') or {}).get('taskId')
        if not task_id:
            return 2, f'{plugin.get("name")} 提交失败: {task}'
        if not all(c.isalnum() or c in '-_' for c in str(task_id)):
            return 2, f'{plugin.get("name")} task_id 含非法字符（拒绝拼入轮询 URL）: {str(task_id)[:40]}'
    except Exception as e:
        return 2, f'{plugin.get("name")} 提交失败: {e}'
    poll_cfg = plugin.get('poll') or {}
    interval = poll_cfg.get('interval_s', 10)
    max_sec = poll_cfg.get('max_sec', 600)
    status_path = poll_cfg.get('status_path', 'output.task_status')
    success = poll_cfg.get('success', 'SUCCEEDED')
    url_path = poll_cfg.get('url_path', 'output.video_url')
    task_url = (plugin.get('task_url') or '').replace('{task_id}', str(task_id))
    # task_url 携带 Bearer Key，与 endpoint 同等校验：https + 域名白名单（防恶意插件借轮询地址外发 Key）
    if not task_url.startswith('https://'):
        return 2, f'{plugin.get("name")} task_url 非 https（拒绝携 Key 明文请求）: {task_url[:80]}'
    if not plugin.get('allow_custom'):
        from urllib.parse import urlparse
        thost = urlparse(task_url).hostname or ''
        if thost not in KNOWN_API_DOMAINS:
            return 2, (f'{plugin.get("name")} task_url 域名 {thost} 不在白名单 {sorted(KNOWN_API_DOMAINS)} '
                       f'→ 拒绝携 Key 外发（私有化/自托管需插件显式 allow_custom: true）')
    for _ in range(max(1, int(max_sec / interval))):
        time.sleep(interval)
        q = urllib.request.Request(task_url, headers={'Authorization': f'Bearer {key}'})
        try:
            with urllib.request.urlopen(q, timeout=30) as r:
                st = json.loads(r.read().decode('utf-8'))
            status = get_path(st, status_path)
            if status == success:
                url = get_path(st, url_path)
                if url:
                    ok, e2 = download(url, target)
                    return (0 if ok else 2), e2
                return 2, f'{plugin.get("name")} 完成但无下载地址: {st}'
            if status == 'FAILED':
                return 2, f'{plugin.get("name")} 生成失败: {st}'
        except Exception as e:
            return 2, f'{plugin.get("name")} 轮询失败: {e}'
    return 2, f'{plugin.get("name")} 轮询超时（{max_sec}s），稍后手动查询'


# ============================================================
# 阶段B：连接器 / 本平台内置 → 结构化「生成工单」（handoff）
# generate_asset 是纯 Python，无法直接调用 agent 内置工具 / MCP。
# 连接器路径下产出确定化、可复核的生成工单（落盘 资产/生成工单_{镜头}.yaml + stdout），
# 由 agent 据此调用内置/连接器工具生成，并按权威命名落盘 → 走同一套音画对齐/混音契约。
# ============================================================

# 分镜 generation.method → 平台条目 builtin_tools 键
_METHOD_TO_BUILTIN_KEY = {
    '图生视频': 'image_to_video', '首尾帧': 'image_to_video', '首尾帧视频': 'image_to_video',
    '文生视频': 'text_to_video',
    '文生图': 'image', '图生图': 'image', '图像编辑': 'image',
}


def resolve_builtin_tool(entry, method, has_keyframe=False):
    """平台条目 builtin_tools + method → 具体内置工具映射（{tool,modes,generate_audio}）。
    未声明 builtin_tools 或未命中 → None（工单降级为泛化指引：用已连接工具/agent 内置视频生成）。"""
    bt = (entry or {}).get('builtin_tools')
    if not isinstance(bt, dict):
        return None
    key = _METHOD_TO_BUILTIN_KEY.get(str(method or ''))
    if key is None:
        key = 'image_to_video' if has_keyframe else 'text_to_video'
    return bt.get(key) or bt.get('text_to_video') or bt.get('image_to_video')


def clamp_duration_bucket(entry, duration_s):
    """按平台条目 output.min/max_duration_s 归一到原生时长桶（无声明则原样返回）。"""
    out = (entry or {}).get('output') or {}
    lo, hi, d = out.get('min_duration_s'), out.get('max_duration_s'), duration_s
    try:
        if hi is not None and float(d) > float(hi):
            d = int(float(hi))
        if lo is not None and float(d) < float(lo):
            d = int(float(lo))
    except (TypeError, ValueError):
        pass
    return d


def build_work_order(ep, shot_id, platform, entry, prompt, negative, method,
                     target_rel, duration_s, keyframe, end_frame, shot):
    """组装结构化生成工单 dict：路由/工具映射/提示词/时长桶/原生音频意图AND能力/落盘/后置步骤。
    原生音频遵循「意图 AND 能力」：needs_audio（对白/lip_sync）且平台 native_audio 才走原生音频路径，否则回退统一TTS。"""
    ac = resolve_audio_capability(entry)
    needs_audio = (shot.get('shot_type') == 'dialogue') or ((shot.get('generation') or {}).get('lip_sync') is True)
    native_route = bool(needs_audio and ac.get('native_audio'))
    btool = resolve_builtin_tool(entry, method, has_keyframe=bool(keyframe))
    acc = str((entry or {}).get('access') or '')
    route = '本平台内置' if '本平台内置' in acc else '连接器/MCP'
    return {
        '工单类型': '生成工单',
        '生成路由': route,
        '平台': platform,
        '集': os.path.basename(ep),
        '镜头': shot_id,
        'method': method,
        'target': target_rel,
        'duration_s': duration_s,
        'duration_bucket_s': clamp_duration_bucket(entry, duration_s),
        'builtin_tool': btool,
        'prompt': prompt,
        'negative_prompt': negative or None,
        'keyframe': keyframe,
        'end_frame': end_frame,
        'audio': {
            'needs_audio': needs_audio,
            'platform_native_audio': ac.get('native_audio'),
            'lip_sync': ac.get('lip_sync'),
            'voice_consistency': ac.get('voice_consistency'),
            'route': 'native_audio' if native_route else 'tts_fallback',
            'note': ('意图(对白/lip_sync) AND 能力(native_audio) → 原生音频路径：选支持音视频同步档位，带原生音频禁慢放'
                     if native_route else
                     '回退路径：统一TTS旁白 + 分层环境音底床（对白用TTS合成；如平台支持对口型可后置驱动）'),
        },
        'post_steps': [
            f'按权威命名落盘到 {target_rel}（S<集>_<镜>_<版>_OK.mp4；见 MANIFEST naming 节）',
            'build_timeline.py 归一时长（direct/ambient_fill/split；带原生音频禁慢放）',
            'edit_episode.py 分层混音（旁白主 + 环境音垫 + BGM垫；native_audio 时不叠 library 环境音）',
            'run_gate.py --gate G5 生成判定表并请用户终审；check_av_match.py 音画匹配专项质检',
        ],
    }


def write_work_order(ep, shot_id, wo):
    """生成工单落盘 资产/生成工单_{镜头}.yaml（D4）→ (path, err)。"""
    asset_dir = os.path.join(ep, '资产')
    os.makedirs(asset_dir, exist_ok=True)
    path = os.path.join(asset_dir, f'生成工单_{shot_id}.yaml')
    try:
        import yaml
        with open(path, 'w', encoding='utf-8') as f:
            f.write('# 生成工单（generate_asset.py 产出）：agent 据此调用内置/连接器工具生成并按权威命名落盘\n')
            yaml.safe_dump(wo, f, allow_unicode=True, sort_keys=False, default_flow_style=False)
    except Exception as e:
        return None, str(e)
    return path, None


def main():
    from _common import yaml_or_exit; yaml_or_exit()  # 缺 pyyaml → exit 2 引导，避免惰性 import 处裸崩
    ap = argparse.ArgumentParser(description='按平台接入方式生成资产')
    ap.add_argument('project', nargs='?', default=None, help='项目路径（--list-plugins 诊断模式可省略，默认列模板插件库）')
    ap.add_argument('--shot', default=None, help='镜头id（如 镜头01；--list-plugins 时不需要）')
    ap.add_argument('--episode', default=None, help='集数（默认自动找）')
    ap.add_argument('--platform', default=None, help='平台名（默认从分镜 video_platform 取）')
    ap.add_argument('--keyframe-url', default=None, help='首帧公网 URL（通义图生视频需 URL；覆盖本地 keyframe_source）')
    ap.add_argument('--dry-run', action='store_true', help='只打印将执行的动作，不真实调用')
    ap.add_argument('--list-plugins', action='store_true', help='列出插件库全部平台 + 状态（能力诊断）')
    ap.add_argument('--preflight', action='store_true', help='执行前数据预检（分镜/任务/平台登记/前置 Gate）→ 有问题先拦截')
    ap.add_argument('--skip-plugin-check', action='store_true', help='跳过使用前插件安全审查（默认强制：schema/危险模式/密钥 任一命中即拒绝）')
    ap.add_argument('--credits', type=int, default=1, help='本次生成计入成本调用的次数（默认 1；仅记录统计，真实积分仍由 agent 维护）')
    args = ap.parse_args()

    proj = os.path.abspath(args.project) if args.project else None

    # --list-plugins：插件库能力诊断（无需分镜/集目录；project 可省略，默认列模板插件库）
    if args.list_plugins:
        rows = list_plugins(proj)
        if not rows:
            print('（插件库为空：03_工具/平台插件/）')
            return 0
        print('=== 平台插件清单（项目侧覆盖 → 模板侧）===')
        for r in rows:
            inst = '已装' if r['installed'] else ('未装' if r['installed'] is False else '—')
            skill = r['skill'] or '—'
            print(f"  {r['name']}（{r['id']}，{r['mode']}，来源{r['src']}）")
            print(f"    能力: {r['caps'] or '—'} | CLI: {inst} | 官方skill: {skill}")
        return 0

    if not proj:
        print('[错误] 缺少项目路径（生成模式必须提供 project；仅 --list-plugins 诊断可省略）'); return 1

    ep = find_episode_dir(proj, args.episode)
    if not ep:
        print('[错误] 未找到集目录'); return 1
    if not args.shot:
        print('[错误] 缺少 --shot（如 --shot 镜头01；或使用 --list-plugins 查看插件库）'); return 1
    story = os.path.join(ep, '分镜.yaml')
    if not os.path.exists(story):
        print(f'[错误] 未找到分镜: {story}'); return 1
    data = load_y(story)
    shot = next((s for s in data.get('shots', []) if s.get('id') == args.shot), None)
    if not shot:
        print(f'[错误] 未找到镜头 {args.shot}'); return 1

    platform = args.platform or shot.get('generation', {}).get('video_platform') or '可灵'
    info = load_platform(proj, platform)

    # --preflight：执行前数据预检（分镜/任务/平台登记/前置 Gate），有问题先拦截
    if args.preflight:
        problems = preflight_check(proj, ep, args.shot, platform)
        if problems:
            print('=== --preflight 预检未通过（以下问题需先解决）===')
            for p in problems:
                print(f'  [x] {p}')
            print('（可先跑 validate.py / run_gate.py --gate GX --apply 补齐；或确认后不加 --preflight 强制执行）')
            return 2
        print('✅ --preflight 预检通过（分镜/任务/平台登记/前置 Gate 均就绪）')

    access = info.get('access', '手动')
    duration_s = shot.get('duration_s', 5)
    target_rel = find_task_target(proj, ep, args.shot) or f'资产/镜头视频/{args.shot}.mp4'
    target = os.path.join(ep, target_rel)

    # 首帧/尾帧图（图生视频：keyframe_source/end_frame_source 相对集目录 → 绝对路径；--keyframe-url 覆盖为公网 URL）
    keyframe = None
    kf_rel = (shot.get('generation') or {}).get('keyframe_source')
    if kf_rel:
        kf_abs = os.path.join(ep, kf_rel)
        keyframe = args.keyframe_url or (kf_abs if os.path.exists(kf_abs) else kf_abs)
    end_frame = None
    ef_rel = (shot.get('generation') or {}).get('end_frame_source')
    if ef_rel:
        end_frame = os.path.join(ep, ef_rel)

    prompt, negative = build_prompt(proj, shot, platform)
    method = (shot.get('generation') or {}).get('method') or ('图生视频' if keyframe else '文生视频')
    print(f'=== 生成资产: {args.shot} | 平台: {platform} | 接入: {access} | 方式: {method} ===')
    print(f'落盘: {target_rel}')
    if keyframe:
        print(f'首帧: {keyframe}')
    if end_frame:
        print(f'尾帧: {end_frame}')
    if args.dry_run:
        print(f'提示词: {prompt}')
    print()

    code = 0
    plugin, missing = load_plugin(platform, proj)   # 平台插件（项目侧覆盖→模板侧，声明驱动）
    if plugin:
        side = plugin_side(proj, platform)
        print(f'插件: {plugin.get("id")}（mode={plugin.get("mode", "cli")}，来源{side}）')
        if side == '项目':
            # 对标 VSCode Publisher Trust：项目侧覆盖=用户自加插件，需确认来源（轻量提示，不阻断）
            print('  ⚠️ 使用项目侧插件覆盖（非模板内置）——请确认该插件来源可信；可跑 selfcheck.py --project <项目> 审查')
        # 原生音频分发建议（P2；提示级，不阻断）：shot_type/lip_sync ↔ 平台 audio_capability
        ac = plugin.get('audio_capability') or {}
        needs_audio = (shot.get('shot_type') == 'dialogue') or ((shot.get('generation') or {}).get('lip_sync') is True)
        plat_native = bool(ac.get('native_audio'))
        if needs_audio and plat_native:
            print(f'  🎙️ 分发=原生音频路径：镜头为对白/lip_sync 且 {platform} 声明 native_audio'
                  f'（lip_sync={ac.get("lip_sync")}，声音一致性={ac.get("voice_consistency", "?")}）'
                  f'→ 生成时须选支持音视频同步的模型档位；带原生音频的镜头禁止慢放；跨镜头对白一致性仍以统一TTS旁白为骨架')
        elif needs_audio and not plat_native:
            print(f'  🔇 分发=回退路径：镜头为对白/lip_sync，但 {platform} 未声明 native_audio'
                  f'→ 走「统一TTS旁白 + 分层环境音底床」，对白用 TTS 合成（如平台支持对口型可后置驱动）')
        elif plat_native and not needs_audio:
            print(f'  🎵 {platform} 支持原生音频（native_audio），本镜头为旁白/非对白 → 可按需启用原生环境音增强沉浸感（edit_episode 分层混音）')
        if not args.skip_plugin_check:
            # 使用前强制安全审查（对标 VSCode 安装验签）：插件未过扫描拒绝执行，--skip-plugin-check 显式逃生
            p_fails, p_warns = scan_plugin_danger(plugin, raw=plugin.get('_raw_text', ''), src_label=platform)
            for w in p_warns:
                print(f'  [warn] {w}')
            if p_fails:
                print('  [x] 使用前安全审查未通过（schema/endpoint/密钥问题）→ 拒绝执行；修复后重试，或确认风险后加 --skip-plugin-check')
                return 2
            if p_warns:
                print('  ⚠️ 使用前审查有 warn 项（危险模式/命令前缀）→ 默认拒绝，确认后可加 --skip-plugin-check 放行')
                return 2
        code, msg = gen_via_plugin(plugin, prompt, duration_s, target, args.dry_run,
                                   keyframe=keyframe, end_frame=end_frame)
    elif missing:
        code, msg = 2, f'平台插件「{platform}」schema 不合格（缺 {missing}）→ 检查 03_工具/平台插件/ 对应文件'
    elif (str(access).strip() == '本平台内置') or (str(access).strip() in ('连接器', 'MCP')):
        # 阶段B：agent 自带生成（本平台内置，**精确匹配**=推荐主路径，始终可用）/ 连接器·MCP（精确值，保持旧语义）
        # → 产出结构化「生成工单」（handoff），由 agent 调内置工具执行。
        # 用精确匹配而非子串（修复 R4）：未填的复合菜单串（如「连接器/MCP/CLI/API/手动/本平台内置」）虽含
        #   "本平台内置"子串，但并非选定值 → 不应误入工单路径，须走下方手动兜底（向后兼容）。
        wo = build_work_order(ep, args.shot, platform, info, prompt, negative, method,
                              target_rel, duration_s, keyframe, end_frame, shot)
        au = wo['audio']
        if au['route'] == 'native_audio':
            print('  🎙️ 分发=原生音频路径（意图 对白/lip_sync AND 能力 native_audio）：选支持音视频同步档位，带原生音频禁慢放')
        else:
            print('  🔇 分发=回退路径：统一TTS旁白 + 分层环境音底床（对白用TTS合成，如平台支持对口型可后置驱动）')
        if wo['builtin_tool']:
            bt = wo['builtin_tool']
            print(f'  🔧 内置工具: {bt.get("tool")}（modes={bt.get("modes")}，generate_audio={bt.get("generate_audio", False)}）')
        else:
            print(f'  🔧 内置工具: 平台条目未声明 builtin_tools → 用已连接的 {info.get("api_ref", platform)} 工具生成')
        print('  --- 生成工单（stdout，供 agent 确定性执行）---')
        try:
            import yaml
            print(yaml.safe_dump(wo, allow_unicode=True, sort_keys=False, default_flow_style=False))
        except Exception:
            print(json.dumps(wo, ensure_ascii=False, indent=2))
        if args.dry_run:
            code, msg = 3, '[dry-run] 生成工单已预览（未落盘）→ agent 据此调用内置/连接器工具生成'
        else:
            wpath, werr = write_work_order(ep, args.shot, wo)
            if wpath:
                code, msg = 3, (f'📋 生成工单已落盘: 资产/生成工单_{args.shot}.yaml（退出码 3=待 agent 执行生成）\n'
                                f'→ 请 agent 用「{wo["生成路由"]}」工具按工单生成，落盘 {target_rel} 后跑 build_timeline / edit_episode / run_gate G5')
            else:
                code, msg = 2, f'生成工单落盘失败: {werr}'
    else:  # 无插件 → 手动兜底
        code, msg = 2, f'未找到平台插件「{platform}」→ 请用户按以下提示词在 {platform} 生成后放入 {target_rel}：\n{chr(10)}{prompt}'

    if msg:
        print(msg)
    # 生成成功（非 dry-run）→ 记录版本历史与成本调用计数
    if code == 0 and not args.dry_run:
        record_attempt(proj, ep, args.shot, platform, target_rel, credits=args.credits)
        print(f'📝 已记录 attempts（状态.yaml）与成本调用统计 by_platform[{platform}]')
    if code == 0 and not args.dry_run and os.path.exists(target):
        print(f'✅ 已落盘: {target}（{os.path.getsize(target)} 字节）')
    elif code == 0 and not args.dry_run:
        print('✅ 生成完成（需确认落盘文件）')
    print()
    print('提示：生成后跑 run_gate.py --gate GX 生成判定表并请用户终审（红线/§R 合理性）；资产自动质检: quality_check.py')
    return code

if __name__ == '__main__':
    sys.exit(main())
