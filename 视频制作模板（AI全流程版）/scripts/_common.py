#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
_common.py — 模板脚本公共模块（借鉴 libtv-skills 的 _common.py 设计）
供 scripts/ 下各脚本复用：YAML 读取、集目录定位、命令执行、文件下载。
"""
import os, sys, shutil, subprocess, time, re, hashlib

from contextlib import contextmanager


@contextmanager
def file_lock(path):
    """阻塞至取得该路径的跨进程排他锁。保持锁文件稳定，内核在关闭或退出时释放。"""
    with open(path, 'a+b') as handle:
        if os.name == 'nt':
            import errno
            import msvcrt
            # Windows 允许从文件起点锁定超出文件长度的区域。
            handle.seek(0)
            while True:
                try:
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError as exc:
                    if exc.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                        raise
                    time.sleep(0.05)
        else:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        yield


ASPECTS = {'16:9': 16 / 9, '9:16': 9 / 16, '4:3': 4 / 3, '3:4': 3 / 4, '1:1': 1.0}
# 旧 YAML 裸写 16:9 等会被解析为六十进制整数。
_LEGACY_ASPECTS = {969: '16:9', 556: '9:16', 243: '4:3', 184: '3:4', 61: '1:1'}


def project_aspect(project):
    """返回明确支持的画幅；缺字段沿用横屏默认值，异常值禁止跳过质检。"""
    if not isinstance(project, dict):
        raise ValueError('剧集总览 project 须为映射')
    value = project.get('main_aspect', '16:9')
    if type(value) is int:
        value = _LEGACY_ASPECTS.get(value, value)
    if not isinstance(value, str) or value.strip() not in ASPECTS:
        raise ValueError(f'剧集总览 main_aspect 无效：{value!r}，请填写带引号的画幅，如 "16:9"')
    return value.strip()


# 一次性 UTF-8 stdout/stderr 守卫：Windows cmd 默认 GBK，脚本打印 ✅/中文会 UnicodeEncodeError 崩溃。
# 导入本模块的脚本自动获得 UTF-8 输出（errors='replace' 兜底，不崩溃）。
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass

# ============================================================
# 插件安全（对标 DeepSeek Harness 审计 + VSCode 插件安全经验）
# 下沉到 _common（零依赖），供 generate_asset（使用前强制审查）与 selfcheck（全库审查）复用
# ============================================================

# API 插件 endpoint 域名白名单（防恶意插件外发 Key；私有化场景由插件显式 allow_custom: true 声明）
KNOWN_API_DOMAINS = {'dashscope.aliyuncs.com'}

# 命令模板危险模式（启发式；静态命令本身不执行，重点防模板被投毒）
DANGEROUS_PATTERNS = [
    (r'\brm\s+-rf\b', 'rm -rf 递归删除'),
    (r'curl\s+[^|]*\|\s*(ba)?sh\b', 'curl|sh 下载执行'),
    (r'wget\s+[^|]*\|\s*(ba)?sh\b', 'wget|sh 下载执行'),
    (r'base64\s+-(d|D)\b', 'base64 解码执行'),
    (r'/etc/passwd', '读取系统口令文件'),
    (r'\bchmod\s+777\b', 'chmod 777 提权'),
    (r'\b(mkfs|fdisk|dd\s+if=)', '磁盘操作'),
    (r'powershell\s+(-c|-enc)', 'PowerShell 编码执行'),
    (r'cmd\s+/c\s+(del|format|rd)', 'cmd 破坏性命令'),
    (r'\bmv\s+/etc\b|\bdel\s+/f\s+/s\b', '批量删除'),
]

# 密钥泄露检测（对原始文件文本；key_env: sk- 这类；忽略大小写以命中 DASHSCOPE_API_KEY 等大写写法）
KEY_PATTERN = re.compile(r'(?:key|token|secret|api_?key)\w*\s*[:=]\s*["\']?\s*(?:sk-|AKLT|Bearer\s|ghp_|xox[bap]-|AIza)', re.IGNORECASE)


# ============================================================
# B1：判定依据「证据引用」检测（抬高造假成本；纯形容词判语不合格）
# 供 run_gate --apply 强制 gate note 引用具体证据；水印确认（B2）复用同一证据意识判据。
# 设计取向：宁宽勿严——只要 note 命名了任一具体产物/数据源/时间码即视为有据，
# 仅拦截「符合要求/无异常/通过」这类无任何证据指向的纯判语。
# ============================================================
# 证据 token：扩展名文件名 / 路径分隔 / 命名式ID(S01_01) / 时间码(mm:ss) / 脚本·报告名 / 数据源关键词 / 抽帧证据关键词
EVIDENCE_TOKEN_RE = re.compile(
    r'\.[A-Za-z0-9]{2,4}\b'                                   # .png/.mp4/.wav/.yaml/.fountain
    r'|[/\\]'                                                  # 路径分隔
    r'|S\d{2}_\d{2}'                                           # 命名式 S01_01
    r'|\d{1,2}:\d{2}'                                          # 时间码 mm:ss
    r'|check_\w+|quality_check|build_timeline|check_av_match'  # 质检/构建脚本
    r'|质检报告|审查记录|时间轴|分镜|状态\.yaml|任务\.yaml|剧集总览|提示词|角色卡|场景卡|声音配置|成片记录'  # 数据源
    r'|首中尾|四角|抽帧|corner|_wm\d|首帧|尾帧|关键帧|水印证据'  # 抽帧证据类
)


def note_references_evidence(note):
    """B1：判定依据是否引用了具体证据（文件名/路径/命名ID/时间码/脚本报告/数据源/抽帧证据）。
    纯形容词判语（如「符合要求，无异常」）→ False（不合格）。空/None → False。"""
    s = str(note or '')
    if not s.strip():
        return False
    return bool(EVIDENCE_TOKEN_RE.search(s))


# ============================================================
# C2：被审资产「内容指纹」——抗 mtime 篡改（touch/复制会重置 mtime，但改不了内容哈希）
# 供 run_gate --apply 记录被审媒体指纹、pre_deliver 复核「审查后资产是否被改动」。
# 大文件友好：只读头尾各 64KB + size，视频再大也是 O(1) 读取；不信任 mtime。
# ============================================================
# 媒体资产扩展名（只覆盖生成产物；排除 .yaml/.fountain 等流程会合法改写的文件，如 状态.yaml 被 run_gate 写回）
# 注：与下方 download 白名单 MEDIA_EXTS（set）区分命名，避免模块级覆盖
FINGERPRINT_MEDIA_EXTS = ('.png', '.jpg', '.jpeg', '.webp', '.bmp', '.mp4', '.mov', '.mkv', '.webm', '.wav', '.mp3', '.m4a', '.aac', '.flac')


def _partial_sha(path, chunk=65536):
    """单文件内容指纹：{size, sha}（sha = 头尾各 chunk 字节的 sha256）。读失败 → None。"""
    try:
        size = os.path.getsize(path)
        h = hashlib.sha256()
        with open(path, 'rb') as f:
            h.update(f.read(chunk))
            if size > chunk * 2:
                f.seek(-chunk, os.SEEK_END)
                h.update(f.read(chunk))
        return {'size': size, 'sha': h.hexdigest()}
    except Exception:
        return None


def media_fingerprint(files, base=None):
    """对文件列表计算内容指纹 → {key: {size,sha}}。
    过滤：非媒体扩展名 / 不存在 / 水印证据子目录(_watermark_check) 一律跳过。
    base 给定则 key 存相对 base 的路径（项目可迁移）；否则存原路径。"""
    fp = {}
    for p in files or []:
        if not p or '_watermark_check' in p.replace('\\', '/'):
            continue
        if not str(p).lower().endswith(FINGERPRINT_MEDIA_EXTS):
            continue
        if not os.path.isfile(p):
            continue
        sig = _partial_sha(p)
        if sig:
            key = os.path.relpath(p, base).replace('\\', '/') if base else p
            fp[key] = sig
    return fp


def verify_fingerprint(stored, base=None):
    """对比存档指纹与当前文件 → 变更/缺失描述列表（只查存档过的路径；新增文件不报，避免误伤合法追加）。
    base 给定时把相对 key 还原为绝对路径再核。"""
    changed = []
    for key, sig in (stored or {}).items():
        p = os.path.join(base, key) if base else key
        cur = _partial_sha(p) if os.path.isfile(p) else None
        if cur is None:
            changed.append(f'{os.path.basename(key)}（已缺失）')
        elif cur.get('size') != (sig or {}).get('size') or cur.get('sha') != (sig or {}).get('sha'):
            changed.append(f'{os.path.basename(key)}（内容已变）')
    return changed


# ============================================================
# B4：感知哈希（Pillow 可选依赖；缺失则优雅降级，绝不阻断既有流程）
# 用途：关键帧 vs character_anchor 参考图的**粗粒度**一致性信号。
# 方法学局限（务必知悉）：整幅 dHash 比较「场景关键帧」与「角色正面参考图」时，二者构图本就不同，
#   距离天然偏大 → 本检查只能抓「严重不符/错图/占位」，**不能判别人物细微漂移**；永不自动 FAIL，仅超阈转人审。
# 依赖取向：只用 Pillow 自实现 dHash/aHash，不引入 imagehash（避免拖入 numpy/scipy/PyWavelets 重依赖）。
# ============================================================
PHASH_SIZE = 8              # 8x8 → 64 位哈希
# dHash 汉明距离阈值（0-64）：>阈值 视为「严重不符」存疑（转人审，永不自动 FAIL）。
# 阈值取 32（≈无关图的随机基线）而非更低——实测存量项目 _v2：同一角色的合规关键帧 vs 正面参考图
#   距离天然落在 17-29（构图不同所致），而「明显不同」的合成图也仅 ~24，二者重叠、无干净分界。
#   取 32 → 存量零误报，仅对「结构性严重不符」（如反相/完全无关图，实测 47）报警。
# 结论：本检查是「粗错兜底网」（抓错图/占位/损坏），**不是人物身份一致性判据**；细微漂移须靠人审/AI视觉。
PHASH_SUSPECT_THRESHOLD = 32


# C4 跨集角色一致性阈值：比较**同名**参考图（如 第01集/小健_v1_正面.png vs 第02集/小健_v1_正面.png）。
# 这是 like-with-like 比对（同为正面人像、同构图约定），方法学上比 B4 的「场景帧 vs 人像」可靠得多——
#   同一主图 image_edit 重生成/重编码的视觉一致参考图，dHash 距离极小（实测同图0、轻噪声2），故可用比 B4(32) 更紧的阈值。
# ⚠️ 未经真实多集数据校准：当前无 ≥2 集的存量项目可标定，16 为**临时保守值**（≈留出一倍余量防重编码误报）；
#   待系列化产出多集后，应据实重新校准（同角色合规距离分布 vs 漂移距离分布）。超阈仅提示、永不 FAIL。
PHASH_CROSS_EP_THRESHOLD = 16


def perceptual_hash(path, size=PHASH_SIZE, algo='dhash'):
    """图像感知哈希 → int（size*size 位）。Pillow 缺失 / 读图失败 → None（调用方据此降级）。
    dhash（默认）：相邻像素梯度，对轻微噪声/压缩鲁棒；ahash：均值阈值。用 tobytes() 取灰度字节（避开 getdata 弃用）。"""
    try:
        from PIL import Image
    except Exception:
        return None
    try:
        img = Image.open(path).convert('L')
        if algo == 'ahash':
            img = img.resize((size, size), Image.LANCZOS)
            data = img.tobytes()
            avg = sum(data) / float(len(data)) if data else 0
            h = 0
            for v in data:
                h = (h << 1) | (1 if v >= avg else 0)
            return h
        img = img.resize((size + 1, size), Image.LANCZOS)
        data = img.tobytes()                      # row-major, (size+1)*size 字节
        h = 0
        for r in range(size):
            base = r * (size + 1)
            for c in range(size):
                h = (h << 1) | (1 if data[base + c] < data[base + c + 1] else 0)
        return h
    except Exception:
        return None


def hamming_distance(h1, h2):
    """两哈希汉明距离（0=完全一致）；任一为 None → None。"""
    if h1 is None or h2 is None:
        return None
    return bin(int(h1) ^ int(h2)).count('1')


def image_consistency_suspect(keyframe, reference, threshold=PHASH_SUSPECT_THRESHOLD, size=PHASH_SIZE):
    """B4：关键帧 vs 参考图一致性粗判 → (suspect:bool, distance:int|None, reason:str)。
    Pillow 缺失 / 读图失败 → (False, None, 'skip:...')（优雅降级，不判存疑、不阻断）。
    distance > threshold → suspect=True（建议 --reviewer human 终审；**不自动 FAIL**，避免误杀风格化/角度差异）。"""
    hk = perceptual_hash(keyframe, size)
    hr = perceptual_hash(reference, size)
    if hk is None or hr is None:
        return False, None, 'skip（Pillow 缺失或读图失败，降级跳过视觉比对）'
    dist = hamming_distance(hk, hr)
    suspect = dist is not None and dist > threshold
    return suspect, dist, f'dHash距离={dist}（阈值{threshold}）'


def check_plugin_schema(d):
    """插件必填字段校验（借鉴 VSCode manifest / DSH schema 校验）；返回缺失字段列表"""
    missing = [k for k in ('id', 'name', 'mode') if not d.get(k)]
    mode = d.get('mode')
    if mode == 'cli' and not d.get('capabilities'):
        missing.append('capabilities(mode=cli 必需)')
    if mode == 'api':
        for k in ('endpoint', 'models', 'poll'):
            if not d.get(k):
                missing.append(f'{k}(mode=api 必需)')
    return missing


AUDIO_CONSISTENCY_ENUM = ('确定', '较好非确定', '弱', '无')


def check_audio_capability(d):
    """校验插件 audio_capability 声明块 schema → 问题列表（warn 级）。
    audio_capability 为可选字段：缺失/None 不报问题（向后兼容旧插件）。"""
    problems = []
    ac = d.get('audio_capability')
    if ac is None:
        return problems          # 未声明 = 可选，跳过（管线走统一TTS回退）
    if not isinstance(ac, dict):
        return ['audio_capability 须为映射（含 native_audio/ambient/lip_sync/voice_consistency/audio_models/note）']
    for bk in ('native_audio', 'ambient', 'lip_sync'):
        if bk in ac and not isinstance(ac.get(bk), bool):
            problems.append(f'audio_capability.{bk} 须为布尔值（当前 {ac.get(bk)!r}）')
    vc = ac.get('voice_consistency')
    if vc is not None and vc not in AUDIO_CONSISTENCY_ENUM:
        problems.append(f'audio_capability.voice_consistency「{vc}」非法，应为 {AUDIO_CONSISTENCY_ENUM} 之一')
    am = ac.get('audio_models')
    if am is not None and not isinstance(am, list):
        problems.append(f'audio_capability.audio_models 须为列表（当前 {am!r}）')
    if ac.get('native_audio') is True and vc == '无':
        # 【L6】纯环境音原生音频（ambient=true 且 lip_sync≠true）无人声，voice_consistency=无 属合法诚实值，不 warn；
        #   仅当原生音频含人声（非 ambient-only）却声明 voice_consistency=无 时才判不一致。
        ambient_only = ac.get('ambient') is True and ac.get('lip_sync') is not True
        if not ambient_only:
            problems.append('audio_capability 不一致：native_audio=true 但 voice_consistency=无（原生音频含人声时应有声音一致性等级；纯环境音原生音频请置 ambient=true 且 lip_sync=false 以表明无人声）')
    return problems


AUDIO_CAP_DEFAULTS = {
    'native_audio': False, 'ambient': False, 'lip_sync': False,
    'voice_consistency': '无', 'audio_models': [], 'note': '',
}


def resolve_audio_capability(entry):
    """归一化平台条目的 audio_capability（插件 与 平台.yaml 连接器条目同 schema，生成路由无关）。
    entry: 平台条目 dict（含可选 audio_capability）。缺失/非 dict → 返回全默认（保守：按不支持原生音频，走统一TTS回退）。
    返回: {native_audio,ambient,lip_sync:bool, voice_consistency:str, audio_models:list, note:str}"""
    out = dict(AUDIO_CAP_DEFAULTS)
    if not isinstance(entry, dict):
        return out
    ac = entry.get('audio_capability')
    if not isinstance(ac, dict):
        return out
    for k in ('native_audio', 'ambient', 'lip_sync'):
        if isinstance(ac.get(k), bool):
            out[k] = ac[k]
    vc = ac.get('voice_consistency')
    if vc in AUDIO_CONSISTENCY_ENUM:
        out['voice_consistency'] = vc
    am = ac.get('audio_models')
    if isinstance(am, list):
        out['audio_models'] = am
    if isinstance(ac.get('note'), str):
        out['note'] = ac['note']
    return out


# 模板根（scripts/..）：resolve_platform_audio 查模板侧插件库用
_COMMON_TEMPLATE_DIR = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))


def _find_platform_entry(proj, platform_name):
    """03_工具/平台/平台.yaml 中按 name 匹配的平台条目（连接器/本平台内置路由的能力声明来源）。找不到→None。"""
    pf = os.path.join(proj, '03_工具', '平台', '平台.yaml')
    if not os.path.isfile(pf):
        return None
    d = load_y(pf) or {}
    for pl in d.get('platforms') or []:
        if isinstance(pl, dict) and (pl.get('name') == platform_name or pl.get('id') == platform_name):
            return pl
    return None


def _find_plugin_entry(proj, platform_name):
    """平台插件库（项目侧覆盖→模板侧）中按 id/name 匹配的插件条目。找不到→None。
    与 generate_asset.load_plugin 同查找序，但只取声明不做 schema 拦截（供能力解析/一致性告警用）。"""
    dirs = []
    if proj:
        p = os.path.join(proj, '03_工具', '平台插件')
        if os.path.isdir(p):
            dirs.append(p)
    t = os.path.join(_COMMON_TEMPLATE_DIR, '03_工具', '平台插件')
    if os.path.isdir(t):
        dirs.append(t)
    for pdir in dirs:
        for fn in sorted(os.listdir(pdir)):
            if not fn.endswith('.yaml') or fn.startswith('_'):
                continue
            try:
                d = load_y(os.path.join(pdir, fn))
            except Exception:
                continue
            if isinstance(d, dict) and (d.get('id') == platform_name or d.get('name') == platform_name):
                return d
    return None


def resolve_platform_audio(proj, platform_name):
    """按平台名解析 audio_capability（生成路由无关）→ (cap_dict, source)。
    查找序与 generate_asset 实际分发一致：**插件优先**（有插件走插件路由，用插件 audio_capability），
    否则用 平台.yaml 连接器/本平台内置条目；都未命中 → 全默认保守（native_audio=False，走统一TTS回退）。
    source ∈ {'插件','平台.yaml',None}，供告警文案标注能力来源。"""
    plug = _find_plugin_entry(proj, platform_name)
    if plug is not None:
        return resolve_audio_capability(plug), '插件'
    entry = _find_platform_entry(proj, platform_name)
    if entry is not None:
        return resolve_audio_capability(entry), '平台.yaml'
    return dict(AUDIO_CAP_DEFAULTS), None


def shot_intends_native_audio(shot):
    """分镜是否**意图**原生音频（对白/lip_sync/ambient_source=native）——与 build_timeline 派生 native_audio 同判据。"""
    if not isinstance(shot, dict):
        return False
    gen = shot.get('generation') or {}
    audio_meta = shot.get('audio') or {}
    return bool(
        (gen.get('lip_sync') is True)
        or (audio_meta.get('ambient_source') == 'native')
        or (shot.get('shot_type') == 'dialogue')
    )


def scan_plugin_danger(d, raw='', src_label='', include_install=False):
    """单插件安全扫描 → (fails, warns)
    供 generate_asset（使用前强制审查）与 selfcheck（全库审查）复用。
    FAIL：schema 缺失 / endpoint 非 https / 域名非白名单 / 密钥泄露
    warn：命令模板危险模式 / 命令前缀与插件 id 不符（防借壳执行）
    include_install=True（selfcheck 全库审查用）：危险模式扫描扩展到 install/login/check——
    官方安装命令常用 curl|bash / iwr|iex，记 warn 供人工确认来源域名，不作 fail 阻断"""
    fails, warns = [], []
    missing = check_plugin_schema(d)
    if missing:
        fails.append(f'[schema] {src_label} 缺字段: {missing}')
    if d.get('mode') == 'api':
        ep = d.get('endpoint') or ''
        if not ep.startswith('https://'):
            fails.append(f'[endpoint] {src_label} 非 https: {ep}')
        elif not d.get('allow_custom'):
            from urllib.parse import urlparse
            host = urlparse(ep).hostname or ''
            if host not in KNOWN_API_DOMAINS:
                fails.append(f'[endpoint] {src_label} 域名 {host} 不在白名单 {sorted(KNOWN_API_DOMAINS)}（私有化需 allow_custom: true）')
    cli_hint = str(d.get('id') or '')
    caps = d.get('capabilities')
    if isinstance(caps, dict):
        cap_items = list(caps.values())
    elif caps:
        cap_items = [caps]      # 字符串声明或降级解析产物：按单命令模板处理
    else:
        cap_items = []
    for cap in cap_items:
        if not cap:          # 无能力（如 LibTV 占位 null）跳过
            continue
        cap_s = str(cap)
        for pat, label in DANGEROUS_PATTERNS:
            if re.search(pat, cap_s):
                warns.append(f'[危险模式] {src_label} capabilities 含「{label}」: {cap_s[:60]}')
        # 命令前缀匹配插件 id（防借壳执行：kling 插件却调其他命令）
        first = cap_s.strip().split()[0] if cap_s.strip() else ''
        if first and cli_hint and not first.startswith(cli_hint) and not first.startswith('示例'):
            warns.append(f'[命令前缀] {src_label} capabilities 首命令「{first}」与插件 id「{cli_hint}」不符（确认非借壳执行）')
    if include_install:
        for fld in ('install', 'login', 'check'):
            v = d.get(fld)
            if not v:
                continue
            v_s = str(v)
            for pat, label in DANGEROUS_PATTERNS:
                if re.search(pat, v_s):
                    warns.append(f'[危险模式-{fld}] {src_label} {fld} 含「{label}」（官方安装/登录命令，执行前人工确认来源域名）: {v_s[:60]}')
    if KEY_PATTERN.search(raw):
        fails.append(f'[密钥泄露] {src_label} 疑似内嵌密钥（Key 必须走环境变量）')
    return fails, warns


def load_y(path, missing_ok=False):
    """读取 YAML（依赖 pyyaml；缺依赖时降级为极简解析）。
    缺文件契约（遗留②澄清）：默认**抛 FileNotFoundError**（必需文件语义，让调用方清晰感知缺失）；
    可选文件（时间轴/质检报告/索引等可能合法缺席者）调用方须 missing_ok=True（缺→{}）或先 os.path.exists 守卫。
    注意：`load_y(p) or {}` 只防「空文件」（safe_load→None），**不**防缺文件。"""
    try:
        import yaml
        with open(path, encoding='utf-8') as f:
            return yaml.safe_load(f) or {}
    except ImportError:
        return _parse_simple(path)
    except FileNotFoundError:
        if missing_ok:
            return {}
        raise

def _parse_simple(path):
    """极简 YAML 解析（仅标量/一层列表/字典，无 pyyaml 时兜底）"""
    result = {}
    with open(path, encoding='utf-8') as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith('#') or line.startswith('---'):
                continue
            if ':' in line and not line.startswith('-'):
                k, v = line.split(':', 1)
                result[k.strip()] = v.strip().strip('"\'')
    return result

def yaml_or_exit():
    """返回 pyyaml 模块；缺失时打印安装引导并 exit 2（不做危险降级解析）。
    供需要 yaml.dump/复杂结构解析的脚本在 main() 入口统一调用，避免惰性 import 处裸崩 traceback。"""
    try:
        import yaml
        return yaml
    except ImportError:
        print('[引导] 缺少 pyyaml → 执行: pip install pyyaml（本脚本需完整 YAML 解析，不做降级）')
        sys.exit(2)

def create_episode_dirs(episode_dir):
    """显式建好分集工作目录，兼容未保留空目录的模板副本。"""
    for subdir in (
        '资产/角色资产', '资产/场景资产', '资产/道具资产', '资产/关键帧',
        '资产/镜头视频', '资产/合成素材/背景扩展', '资产/合成素材/特效元素',
        '资产/音频', '成片', '审查/留证',
    ):
        os.makedirs(os.path.join(episode_dir, subdir), exist_ok=True)


# 镜头资产在各阶段使用同一登记与回退规则。目录回退仅用于没有文件登记的旧项目。
_MEDIA_NAME = re.compile(
    r'(?:(?:SC?|V)(?P<scene>\d+)_(?P<shot>\d+)|(?:镜头|S)(?P<short>\d+))'
    r'(?:_(?:(?P<generation>\d+)_OK|(?P<ok>OK)|v(?P<version>\d+)|(?P<adjusted>adj)))?',
    re.IGNORECASE,
)


def media_sha256(path):
    digest = hashlib.sha256()
    with open(path, 'rb') as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def adaptation_inputs(ep, source, item):
    return {
        'source': os.path.relpath(source, ep).replace(os.sep, '/'),
        'source_sha256': media_sha256(source),
        'target_s': float(item.get('video_target_duration_s') or 0),
        'adjustment': item.get('video_adjustment') or 'direct',
        'native_audio': bool(item.get('native_audio')),
        'split_count': item.get('split_count'),
        'slow_factor': item.get('slow_factor'),
    }


def adaptation_matches(inputs, item, output):
    saved = item.get('video_adaptation') or {}
    duration = saved.get('output_duration_s')
    return (isinstance(duration, (int, float)) and duration > 0 and abs(duration - inputs['target_s']) <= 0.5
            and saved.get('inputs') == inputs and os.path.isfile(output)
            and saved.get('output_sha256') == media_sha256(output))


class EpisodeMedia:
    """读取本集登记一次；原始视频与剪辑用的已适配视频分别解析。"""

    def __init__(self, ep):
        self.ep = ep
        state = load_y(os.path.join(ep, '状态.yaml'), missing_ok=True)
        story = load_y(os.path.join(ep, '分镜.yaml'), missing_ok=True)
        tasks = load_y(os.path.join(ep, '任务.yaml'), missing_ok=True)
        self.state = {s['id']: s for s in state.get('shots') or [] if s.get('id')}
        self.story = {s['id']: s for s in story.get('shots') or [] if s.get('id')}
        self.videos, self.keyframes = {}, {}
        for batch in tasks.get('batches') or []:
            for task in batch.get('tasks') or []:
                sid, target = task.get('shot'), task.get('target')
                if not sid or not isinstance(target, str):
                    continue
                method = str(task.get('method') or '').lower()
                if (target.lower().endswith(('.mp4', '.mov', '.m4v', '.mkv', '.webm'))
                        or '视频' in method or 'video' in method or '镜头视频' in target):
                    self.videos.setdefault(sid, target)
                    if task.get('keyframe'):
                        self.keyframes.setdefault(sid, task['keyframe'])
                elif ('关键帧' in target or '关键帧' in str(batch.get('id', ''))
                      or batch.get('gate') == 'G2'):
                    self.keyframes[sid] = target

    def _identity(self, sid):
        number = re.fullmatch(r'(?:镜头|S)?(\d+)', str(sid), re.IGNORECASE)
        scene_id = self.story.get(sid, {}).get('scene') or self.state.get(sid, {}).get('scene')
        scene = re.fullmatch(r'(?:SC?|场景)(\d+)', str(scene_id), re.IGNORECASE)
        return (int(number[1]) if number else None, int(scene[1]) if scene else None)

    def _declared(self, sid, values, directory):
        for value in values:
            if not isinstance(value, str) or not value.strip() or value.startswith(('（', '(', '<')):
                continue
            value = value.strip().replace('\\', '/')
            identity = _MEDIA_NAME.fullmatch(os.path.splitext(os.path.basename(value))[0])
            number, scene = self._identity(sid)
            if identity and number is not None:
                if int(identity['shot'] or identity['short']) != number:
                    raise ValueError(f'{sid} 的登记文件属于另一个镜头：{value}')
                if scene is not None and identity['scene'] and int(identity['scene']) != scene:
                    raise ValueError(f'{sid} 的登记文件属于另一个场景：{value}')
            if '/' not in value:
                value = os.path.join('资产', directory, value)
            return os.path.normpath(os.path.join(self.ep, value))
        return None

    def _legacy(self, sid, directory, extensions, adjusted=False, approved_only=False):
        number, scene = self._identity(sid)
        folder = os.path.join(self.ep, '资产', directory)
        if number is None or not os.path.isdir(folder):
            return None
        candidates = []
        scenes = set()
        for name in os.listdir(folder):
            stem, ext = os.path.splitext(name)
            match = _MEDIA_NAME.fullmatch(stem)
            if ext.lower() not in extensions or not match or bool(match['adjusted']) != adjusted:
                continue
            if approved_only and not (match['ok'] or match['generation']):
                continue
            if int(match['shot'] or match['short']) != number:
                continue
            if scene is not None and match['scene'] and int(match['scene']) != scene:
                continue
            if not os.path.isfile(os.path.join(folder, name)):
                continue
            if match['scene']:
                scenes.add(int(match['scene']))
            rank = (bool(match['ok'] or match['generation']), int(match['generation'] or match['version'] or 0))
            candidates.append((rank, os.path.join(folder, name)))
        if not candidates:
            return None
        best = max(rank for rank, _ in candidates)
        paths = [path for rank, path in candidates if rank == best]
        if len(paths) > 1 or len(scenes) > 1:
            raise ValueError(f'{sid} 有多个候选文件，请在状态或任务中指定采用文件')
        return paths[0]

    def keyframe(self, sid):
        state = self.state.get(sid, {}).get('keyframe') or {}
        generation = self.story.get(sid, {}).get('generation') or {}
        return (self._declared(sid, [state.get('file'), generation.get('keyframe_source'), self.keyframes.get(sid)], '关键帧')
                or self._legacy(sid, '关键帧', ('.png', '.jpg', '.jpeg', '.webp')))

    def registered_video(self, sid, item=None, include_adjusted=False):
        item = item or {}
        state = self.state.get(sid, {})
        generation = self.story.get(sid, {}).get('generation') or {}
        saved = (item.get('video_adaptation') or {}).get('inputs') or {}
        values = [state.get('adopt'), (state.get('video') or {}).get('file'), self.videos.get(sid),
                  generation.get('video_source'), item.get('video_original'), saved.get('source'), item.get('video_source')]
        if not include_adjusted:
            values = [v for v in values if isinstance(v, str) and not v.lower().endswith('_adj.mp4')]
        return self._declared(sid, values, '镜头视频')

    def original_video(self, sid, item=None):
        return self.registered_video(sid, item) or self._legacy(sid, '镜头视频', ('.mp4',))

    def filelist_video(self, sid, latest, item=None):
        chosen = self.registered_video(sid, item, include_adjusted=True)
        if chosen or not latest:
            return chosen
        return self._legacy(sid, '镜头视频', ('.mp4',), approved_only=True)

    def playback_video(self, sid, item=None):
        item = item or {}
        explicit = self._declared(sid, [item.get('video_source')], '镜头视频')
        if explicit and not os.path.isfile(explicit):
            raise ValueError(f'{sid} 时间轴指定的视频不存在：{explicit}')
        original = self.original_video(sid, item)
        if original and not os.path.isfile(original):
            raise ValueError(f'{sid} 登记的原片不存在：{original}')
        if explicit and explicit.lower().endswith('_adj.mp4'):
            if original:
                if not adaptation_matches(adaptation_inputs(self.ep, original, item), item, explicit):
                    raise ValueError(f'{sid} 适配视频的原片或参数未经核实，请重新运行 adjust_video_duration.py')
            elif item.get('video_adaptation'):
                raise ValueError(f'{sid} 缺少适配时登记的原片')
            return explicit
        if original:
            return original
        # 旧项目仅留成品适配文件时，仍须按完整镜号匹配。
        return self._legacy(sid, '镜头视频', ('.mp4',), adjusted=True)


def find_episode_dir(proj, episode=None):
    """定位集目录：指定集 → 否则第一个非 _ 开头的集目录（02_执行 缺失返回 None）"""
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

def cli_exists(cmd):
    """命令是否可用（PATH 中）"""
    return shutil.which(cmd) is not None

# shell 元字符集：注意不含反斜杠——Windows 绝对路径（C:\…）须原样保留；
# POSIX 下 `$、反引号、引号均已被剥离，残留反斜杠无注入能力；补 % 防 cmd 变量展开
SHELL_META = set('&|;$`<>()\'"{}[]*?~!#^%')

def shell_escape(value):
    """Shell 插值安全化（防 prompt/路径注入 → 命令注入，对标 DSH 配置求值漏洞教训）
    保留中文/字母/数字/常规标点，剥离 shell 元字符与换行；
    用于命令模板中拼接的动态参数（prompt/keyframe/end_frame 等），模板作者控制的静态命令不动"""
    if value is None:
        return ''
    s = str(value)
    s = s.replace('\r', ' ').replace('\n', ' ').replace('\t', ' ')
    out = []
    for ch in s:
        if ch in SHELL_META:
            out.append(' ')          # 元字符替换为空格，破坏注入
        else:
            out.append(ch)
    # 折叠连续空格，避免命令参数被意外拆分
    return ' '.join(''.join(out).split())

MAX_CMD_OUT = 50 * 1024  # 命令输出截断上限（防异常 CLI 无限输出撑爆内存/日志）

def run_cmd(cmd, timeout=600):
    """执行 shell 命令，返回 (ok, output)
    注意：命令中拼接的用户可控参数必须先经 shell_escape() 转义（见 generate_asset.render 链）
    输出截断 MAX_CMD_OUT，防资源耗尽（借鉴 DSH 审计：任务/输出无上限教训）"""
    try:
        r = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=timeout)
        out = (r.stdout or '') + (r.stderr or '')
        if len(out) > MAX_CMD_OUT:
            out = out[:MAX_CMD_OUT] + f'\n...（输出截断 {MAX_CMD_OUT} 字节）'
        return r.returncode == 0, out
    except subprocess.TimeoutExpired:
        return False, '超时'
    except Exception as e:
        return False, str(e)

MEDIA_EXTS = {'.mp4', '.webm', '.mov', '.png', '.jpg', '.jpeg', '.wav', '.mp3', '.aac', '.m4a', '.gif'}

def download(url, target, timeout=300):
    """下载文件到 target（curl 可用性高，跨平台）
    安全：仅 https（防明文被篡改）+ URL 危险字符拒绝 + 列表参数执行（不经 shell，杜绝命令替换注入）
    + 落盘扩展名白名单（防下载任意可执行文件）"""
    url = str(url)
    if not url.startswith('https://'):
        return False, f'URL 非 https（拒绝明文下载，防中间人篡改）: {url[:80]}'
    if re.search(r'[`$(){}<>\'\"|;&\\\r\n]', url):
        return False, f'URL 含 shell 危险字符（拒绝潜在命令注入）: {url[:80]}'
    d = os.path.dirname(target)
    if d:
        os.makedirs(d, exist_ok=True)
    try:
        r = subprocess.run(['curl', '-sL', '--max-time', str(int(timeout)), '-o', str(target), url],
                           capture_output=True, text=True, timeout=int(timeout) + 30)
        ok = r.returncode == 0
        out = (r.stdout or '') + (r.stderr or '')
    except subprocess.TimeoutExpired:
        return False, '下载超时'
    except Exception as e:
        return False, str(e)
    if not ok or not os.path.exists(target) or os.path.getsize(target) == 0:
        return False, out[:2000]
    if os.path.splitext(target)[1].lower() not in MEDIA_EXTS:
        return False, f'落盘扩展名不在白名单 {sorted(MEDIA_EXTS)}（拒绝非媒体文件）'
    return True, ''

def extract_url(text):
    """从文本提取首个媒体文件 URL（仅 https；mp4/webm/mov/png/jpg/wav）"""
    m = re.search(r'https://[^\s"\'）)]+\.(mp4|webm|mov|png|jpg|jpeg|wav)', text)
    return m.group(0) if m else None
