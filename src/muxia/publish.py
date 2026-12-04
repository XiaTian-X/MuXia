"""YouTube Data API v3：离线授权、原会话断点续传、按频道核对回执。"""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
import hashlib
import json
from pathlib import Path
import re
import subprocess
import tempfile
from urllib.parse import parse_qs, urlencode

from . import delivery, job_grants, media, project, remote, stages, storage


_HOSTS = ('www.googleapis.com', 'youtube.googleapis.com')
_API = 'https://www.googleapis.com/youtube/v3/'
_UPLOAD = 'https://www.googleapis.com/upload/youtube/v3/'
_CHUNK = 8 * 1024 * 1024
_PROGRESS = {'id', 'state', 'video_id', 'receipt_id', 'cover_uploaded', 'reconciliation_sha256',
             'observed_at', 'observed_visibility', 'observed_publish_at'}
_COVERS = {'.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.png': 'image/png'}


def _timestamp(text):
    try:
        if not re.fullmatch(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?(?:Z|[+-]\d\d:\d\d)', text):
            raise ValueError
        return datetime.fromisoformat(text)
    except (ValueError, TypeError):
        raise ValueError('排期应为带时区的 RFC3339 时间') from None


def _future(item):
    if 'publish_at' in item and _timestamp(item['publish_at']) <= datetime.now(timezone.utc):
        raise ValueError('原排期已过，请先核对原上传结果；不可用过去的时间提交定时发布')


def _request_id(ledger, item):
    return media._fingerprint({'project_id': ledger['project_id'], 'episode': ledger['episode'],
                               'request': {k: v for k, v in item.items() if k not in _PROGRESS}})


def validate_ledger(data, episode):
    storage.validate_data(data, 'publish.json', '发布委托.yaml')
    if data['episode'] != project._episode_id(episode):
        raise ValueError('发布委托的分集不符')
    active = set()
    all_ids = set()
    previous = {}
    for item in data['requests']:
        binding = (item['movie_sha256'], item['channel_id'])
        if not re.fullmatch(r'UC[A-Za-z0-9_-]{22}',item['channel_id']):
            raise ValueError('请输入完整的 YouTube 频道 ID')
        if (binding in active or item['id'] in all_ids or item['id'] != _request_id(data,item)
                or item.get('replaces') != previous.get(binding)):
            raise ValueError('发布委托重复或授权范围的摘要不符')
        all_ids.add(item['id'])
        previous[binding] = item['id']
        if item['state'] != 'cancelled':
            active.add(binding)
        if 'publish_at' in item:
            _timestamp(item['publish_at'])
            if item['visibility'] != 'private':
                raise ValueError('定时发布必须选择 private 初始可见性')
        if ((item['state'] in ('processing','verified','complete')) != ('video_id' in item)
                or (item['state'] == 'complete') != ('receipt_id' in item)):
            raise ValueError('发布进度、视频编号和回执不一致')
        verified = item['state'] in ('verified','complete')
        if verified != ('observed_visibility' in item) or verified != ('observed_at' in item):
            raise ValueError('完成回执须保留平台实际可见性与核对时间')
        if verified:
            when = _timestamp(item['observed_at'])
            scheduled = _timestamp(item['publish_at']) if 'publish_at' in item else None
            if item['observed_visibility'] != item['visibility'] and not (
                    scheduled and when >= scheduled and item['observed_visibility'] == 'public'):
                raise ValueError('平台回执中的可见性与授权不符')
            observe_schedule = scheduled is not None and item['observed_visibility'] == 'private'
            if observe_schedule != ('observed_publish_at' in item) or (
                    observe_schedule and _timestamp(item['observed_publish_at']) != scheduled):
                raise ValueError('平台回执中的排期与授权不符')
        elif 'observed_publish_at' in item:
            raise ValueError('尚未核验的平台排期不能写入完成回执')
        if 'cover_uploaded' in item and ('cover_sha256' not in item or 'video_id' not in item):
            raise ValueError('封面回执没有对应的已上传视频及封面版本')
        if item['state'] in ('verified','complete') and 'cover_sha256' in item and not item.get('cover_uploaded'):
            raise ValueError('渠道包的封面尚未取得平台回执')
    return data


def _metadata(package, item):
    title, description = package['title'], package['description']
    if package.get('disclosure'):
        description += '\n\n' + package['disclosure']
    if len(title) > 100 or len(description.encode()) > 5000 or any(c in title+description for c in '<>'):
        raise ValueError('YouTube 标题或描述（含披露）的长度或字符不符合接口要求，请调整渠道包')
    status = {'privacyStatus': item['visibility']}
    for local, api in [('publish_at','publishAt'), ('synthetic','containsSyntheticMedia'), ('made_for_kids','selfDeclaredMadeForKids')]:
        if local in item:
            status[api] = item[local]
    return {'snippet': {'title': title, 'description': description, 'categoryId': item['category_id']}, 'status': status}


def _matches_channel(name, channel_id):
    return delivery._channel(name) in ('youtube', 'youtube:' + channel_id)


def _ledger(root, episode):
    episode = project._episode_id(episode)
    pid = project.open_record(root)['project_id']
    record = project.open_record(root, episode)
    path = media._file(root, f'分集/{episode}/发布委托.yaml')
    data = storage.read_yaml(path) if path.exists() else {'schema_version':1, 'project_id':pid, 'episode':episode, 'requests':[]}
    validate_ledger(data, episode)
    if data['project_id'] != pid:
        raise ValueError('发布委托属于另一作品')
    if data['requests']:
        _, deliveries = delivery._ledger(root, episode)
        for item in data['requests']:
            run = stages._find_run(record, item['run'])
            deciders = {run['final_decider'], *(r['previous']['final_decider'] for r in run.get('revisions', []))}
            if run['stage'] != '08' or item['decided_by'] not in deciders:
                raise ValueError('发布委托的轮次或授权定稿人不符')
            package = delivery._event(deliveries, item['package_id'], 'package')
            if (package['review_id'] != item['review_id'] or package['movie_sha256'] != item['movie_sha256']
                    or package.get('cover', {}).get('sha256') != item.get('cover_sha256')
                    or not _matches_channel(package['channel'], item['channel_id'])
                    or media._fingerprint(_metadata(package,item)) != item['metadata_sha256']):
                raise ValueError('发布委托不对应原渠道包及其元数据')
            if 'receipt_id' in item:
                receipt = delivery._event(deliveries, item['receipt_id'], 'publication')
                if (receipt['package_id'] != item['package_id'] or receipt.get('method') != 'youtube-api'
                        or receipt['run'] != item['run'] or receipt['decided_by'] != item['decided_by']
                        or receipt['channel_receipt'] != _video_url(item['video_id'])):
                    raise ValueError('平台回执不对应本次发布委托')
    return path, data


def list_requests(root, episode):
    return _ledger(root, episode)[1]


def _save(path, ledger):
    validate_ledger(ledger, ledger['episode'])
    storage.atomic_write(path, project._record_bytes(ledger))


def _local_path(root, request):
    return media._file(root, f'private/youtube/{request}.json')


def _save_local(path, local):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    storage.atomic_write(path, json.dumps(local, ensure_ascii=False).encode())


def _local(root, item):
    path = _local_path(root, item['id'])
    if not path.is_file():
        raise ValueError('缺少本机发布授权或原会话；请在原设备续传，或凭已上传视频编号重新核对')
    local = storage.read_yaml(path)
    if (not isinstance(local, dict) or local.get('id') != item['id']
            or not isinstance(local.get('authorization'),str)
            or _sha(local['authorization']) != item['authorization_sha256']):
        raise ValueError('本机授权内容与委托摘要不符')
    return path, local


def _sha(text):
    if not isinstance(text,str) or not text.strip():
        raise ValueError('请填写真实且非空的授权或核对依据')
    return hashlib.sha256(text.encode()).hexdigest()


def _checked_package(root, episode, run, package_id, channel_id, actor, requests, *, known_video=None,
                     reconcile=False):
    if not reconcile:
        media._run(root, episode, run, '08', actor)
    _, ledger = delivery._ledger(root, episode)
    package = delivery._event(ledger, package_id, 'package')
    if not _matches_channel(package['channel'], channel_id):
        raise ValueError('请使用绑定 YouTube 或指定频道 ID 的渠道包')
    prior = delivery._channel_packages(ledger, package['movie_sha256'], channel_id)
    delivery._require_clearances(package, prior)
    package_ids = {p['id'] for p in prior}
    for event in ledger['events']:
        if event['type'] == 'publication' and event['package_id'] in package_ids:
            # 通用 YouTube 渠道名可交给不同账号，各次 API 回执对应具体频道。
            origin = next((r for r in requests if r['package_id'] == event['package_id'] and
                           r.get('video_id') and _video_url(r['video_id']) == event['channel_receipt']), None)
            if event.get('method') == 'youtube-api' and origin and origin['channel_id'] != channel_id:
                continue
            if not (known_video and event['package_id'] == package_id and event.get('method') == 'youtube-api'
                    and event['channel_receipt'] == _video_url(known_video)):
                raise ValueError('本频道已登记同版成片的发布，请先核对原回执')
    review = delivery._current_review(root, episode, ledger, package['review_id'])
    delivery._require_approvals(root, episode, ledger, review, package)
    manifest = media._file(root, delivery._artifact_name(episode, package))
    delivery._package_files(root, episode, package, review, manifest, delivery._artifact_bytes(ledger,package),
                            verify_only=not reconcile)
    if 'cover' in package:
        cover = package['cover']
        if Path(cover['path']).suffix.lower() not in _COVERS or cover['size_bytes'] > 50_000_000:
            raise ValueError('请为 YouTube 渠道包选用不超过 50 MB 的 JPEG/PNG 缩略图')
    return package, manifest.parent


def prepare(root, episode, run, package_id, channel_id, visibility, authorization, decided_by, *,
            publish_at=None, category_id='22', notify_subscribers=False, synthetic=None, made_for_kids=None):
    with project.project_lock(root):
        path, ledger = _ledger(root, episode)
        package, _ = _checked_package(root, episode, run, package_id, channel_id, decided_by,ledger['requests'])
        item = {'run':run, 'package_id':package_id, 'review_id':package['review_id'], 'channel_id':channel_id,
                'movie_sha256':package['movie_sha256'], 'visibility':visibility, 'decided_by':decided_by,
                'authorization_sha256':_sha(authorization), 'category_id':category_id, 'notify_subscribers':notify_subscribers}
        if 'cover' in package:
            item['cover_sha256'] = package['cover']['sha256']
        for key, value in [('publish_at',publish_at),('made_for_kids',made_for_kids),('synthetic',synthetic)]:
            if value is not None:
                item[key] = value
        item['metadata_sha256'] = media._fingerprint(_metadata(package,item))
        for prior in ledger['requests']:
            if prior['channel_id'] != channel_id or prior['movie_sha256'] != item['movie_sha256']:
                continue
            if prior['state'] == 'cancelled':
                item['replaces'] = prior['id']
            elif prior['id'] == _request_id(ledger,item):
                return prior
            else:
                raise ValueError('本频道已有这版成片的发布委托；尚未送出的可先取消')
        item.update(id=_request_id(ledger,item),state='prepared')
        _future(item)
        ledger['requests'].append(item)
        validate_ledger(ledger,episode)
        local_path = _local_path(root,item['id'])
        if local_path.exists():
            _local(root,item)
        else:
            _save_local(local_path, {'id':item['id'], 'authorization':authorization, 'owner':job_grants._owner(root)})
        _save(path,ledger)
        return item


def _get(ledger, run, request):
    for item in ledger['requests']:
        if item['id'] == request and item['run'] == run:
            return item
    raise ValueError('本集、本阶段轮次没有该发布委托')


def _video_url(video):
    return 'https://youtu.be/' + video


def _video_id(value):
    if not isinstance(value,str) or not re.fullmatch('[A-Za-z0-9_-]{11}',value):
        raise ValueError('平台没有提供有效的视频编号，请查询原上传会话')
    return value


def _authorization_headers(token_env, gcloud):
    if not gcloud:
        return remote.bearer(token_env or 'MUXIA_YOUTUBE_TOKEN')
    if token_env:
        raise ValueError('请选择环境变量或已配置的 gcloud 作为令牌来源')
    try:
        result = subprocess.run(['gcloud','auth','print-access-token','--quiet'], capture_output=True,
                                stdin=subprocess.DEVNULL, timeout=30, check=True)
        token = result.stdout.decode('ascii').strip()
    except (OSError, subprocess.SubprocessError, UnicodeError):
        raise ValueError('未能从本机已配置的 gcloud 取得访问令牌') from None
    if not token or any(ord(c) < 33 or ord(c) > 126 for c in token):
        raise ValueError('gcloud 返回的访问令牌无效')
    return {'Authorization':'Bearer '+token}


def _query(endpoint, params, headers):
    _, _, result = remote.call('GET', _API + endpoint + '?' + urlencode(params), _HOSTS, headers)
    return result.get('items', [])


def _account(item, headers):
    channels = _query('channels', {'part':'id','mine':'true'}, headers)
    if (not isinstance(channels,list) or len(channels) != 1 or not isinstance(channels[0],dict)
            or channels[0].get('id') != item['channel_id']):
        raise ValueError('令牌实际对应的 YouTube 频道与本次授权不符')


def _session(url):
    parts = remote.safe_url(url,_HOSTS)
    if parts.path != '/upload/youtube/v3/videos' or not parse_qs(parts.query).get('upload_id'):
        raise ValueError('平台未返回有效的 YouTube 上传会话')
    return url


@contextmanager
def _movie_snapshot(path, expected):
    digest = hashlib.sha256()
    with tempfile.TemporaryFile() as snapshot, path.open('rb') as original:
        for chunk in iter(lambda:original.read(1024*1024), b''):
            snapshot.write(chunk)
            digest.update(chunk)
        if not snapshot.tell() or digest.hexdigest() != expected:
            raise ValueError('待上传成片的实际字节与授权版本不同')
        yield snapshot, snapshot.tell()


def _record_video(item, remote_id, path, ledger):
    item.update(video_id=_video_id(remote_id),state='processing')
    _save(path,ledger)


def _upload(item, ledger, path, package, folder, headers, local_path, local):
    mime = 'video/mp4' if package['movie_file'].lower().endswith('.mp4') else 'application/octet-stream'
    with _movie_snapshot(folder / package['movie_file'], item['movie_sha256']) as (movie, size):
        # 只有尚未发出初始请求的本地凭据才可创建会话。若在两份记录间中断，继续原操作。
        preflight = item['state'] == 'starting' and local.get('opening')
        if (item['state'] == 'prepared' or preflight) and not local.get('started') and not local.get('session'):
            _future(item)
            local['opening'] = True
            _save_local(local_path,local)
            item['state'] = 'starting'
            _save(path,ledger)
            local['started'] = True
            _save_local(local_path,local)
            params = {'uploadType':'resumable','part':'snippet,status','notifySubscribers':str(item['notify_subscribers']).lower()}
            status, reply, _ = remote.call('POST', _UPLOAD + 'videos?' + urlencode(params), _HOSTS,
                                      {**headers,'X-Upload-Content-Type':mime,'X-Upload-Content-Length':str(size)},
                                      _metadata(package,item), ok=(200,201,400,401,403,413,429))
            if status not in (200,201):
                # 初始 POST 明确被拒，未取得会话且从未发送视频字节。
                local.pop('started',None)
                _save_local(local_path,local)
                item['state'] = 'prepared'
                _save(path,ledger)
                raise ValueError(f'YouTube 拒绝了初始上传请求（HTTP {status}），可修正授权后重试原委托')
            local['session'] = _session(reply.get('location'))
            local.pop('opening')
            _save_local(local_path,local)
            pos = 0
        else:
            if not local.get('session'):
                if local.get('opening'):
                    raise ValueError('初始化会话中断，尚未上传视频字节。请先核对平台，再取消原委托并重新准备')
                raise ValueError('先前请求未取回原会话地址；请核对平台后台，不能自动另起上传')
            if 'retry_at' in local and _timestamp(local['retry_at']) > datetime.now(timezone.utc):
                raise ValueError('平台要求稍后续传，请于 '+local['retry_at']+' 后续查')
            reply, pos, complete = _put(local['session'], headers, size)
            _backoff(reply, local_path, local)
            if complete is not None:
                _record_video(item,complete,path,ledger)
                return
        item['state'] = 'uploading'
        _save(path,ledger)
        while pos < size:
            _future(item)
            movie.seek(pos)
            block = movie.read(min(_CHUNK,size-pos))
            end = pos+len(block)
            reply, confirmed, complete = _put(local['session'], headers,size, block=block, start=pos, mime=mime)
            _backoff(reply, local_path, local)
            if complete is not None:
                if end != size:
                    raise ValueError('平台在确认成片全部字节之前返回了完成回执；请核对原会话')
                _record_video(item,complete,path,ledger)
                return
            if not pos < confirmed <= end:
                raise ValueError('平台确认的分块范围无进展或越界；请用原委托续查')
            pos = confirmed
        raise ValueError('平台仍未返回完成回执；请用原委托续查')


def _put(url, headers, size, *, block=None, start=0, mime=None):
    url = _session(url)
    body = b'' if block is None else block
    span = '*/' + str(size) if block is None else f'{start}-{start+len(block)-1}/{size}'
    hdr = {**headers,'Content-Length':str(len(body)),'Content-Range':'bytes '+span}
    if mime:
        hdr['Content-Type'] = mime
    status, reply, data = remote.call('PUT',url,_HOSTS,hdr,body,ok=(200,201,308,404,410))
    if status in (404,410):
        raise ValueError('原上传会话已失效；请核对平台后台并使用 reconcile 登记实际视频，不能自动重新发布')
    if status != 308:
        return {}, size, _video_id(data.get('id'))
    if 'range' not in reply:
        return reply, 0, None
    match = re.fullmatch('bytes=0-([0-9]+)',reply['range'])
    if not match or not 0 < int(match[1])+1 <= size:
        raise ValueError('平台返回的已接收范围无效')
    return reply, int(match[1])+1, None


def _backoff(reply, local_path, local):
    value = reply.get('retry-after')
    if value is None:
        return
    now = datetime.now(timezone.utc)
    try:
        until = now + timedelta(seconds=int(value)) if value.isdecimal() else parsedate_to_datetime(value)
        if until.tzinfo is None:
            raise ValueError
    except (TypeError,ValueError,OverflowError):
        raise ValueError('平台返回了无法解析的 Retry-After，请稍后续查') from None
    if until > now:
        local['retry_at'] = until.isoformat()
        _save_local(local_path,local)
        raise ValueError('平台要求稍后续传，请于 '+local['retry_at']+' 后续查')


def _observe(item, package, video, headers):
    values = _query('videos', {'part':'snippet,status,processingDetails,fileDetails','id':video}, headers)
    if not isinstance(values,list) or len(values) != 1 or not isinstance(values[0],dict) or values[0].get('id') != video:
        raise ValueError('平台尚未返回这个频道中的指定视频，请凭原编号续查')
    resource = values[0]
    snippet, status = resource.get('snippet',{}), resource.get('status',{})
    metadata = _metadata(package,item)
    if (snippet.get('channelId') != item['channel_id'] or
            any(snippet.get(k) != v for k,v in metadata['snippet'].items())):
        raise ValueError('平台视频的频道、标题、简介或类别与签核的渠道包不同')
    wanted = metadata['status']
    due = 'publish_at' in item and _timestamp(item['publish_at']) <= datetime.now(timezone.utc)
    if not (due and status.get('privacyStatus') == 'public'):
        if status.get('privacyStatus') != wanted['privacyStatus']:
            raise ValueError('平台可见性与授权不符，请在原视频核对设置')
        if 'publish_at' in item and ('publishAt' not in status or
                                     _timestamp(status['publishAt']) != _timestamp(item['publish_at'])):
            raise ValueError('平台排期与授权不符')
        if 'publish_at' not in item and status.get('publishAt'):
            raise ValueError('平台对无排期的委托设置了发布时间')
    for key in ('selfDeclaredMadeForKids','containsSyntheticMedia'):
        if key in wanted and status.get(key) is not wanted[key]:
            raise ValueError('平台返回的儿童受众或合成媒体设置与授权不符')
    upload = status.get('uploadStatus')
    processing = resource.get('processingDetails',{}).get('processingStatus')
    if upload in ('failed','rejected','deleted') or processing in ('failed','terminated'):
        raise ValueError('平台报告视频处理失败，请凭已有视频编号核对')
    ready = processing == 'succeeded' or (processing is None and upload == 'processed')
    observed = {'observed_visibility':status['privacyStatus'], 'observed_at':datetime.now(timezone.utc).isoformat()}
    if status.get('publishAt') and status['privacyStatus'] == 'private':
        observed['observed_publish_at'] = status['publishAt']
    return ready, resource.get('fileDetails',{}).get('fileSize'), observed


def _cover(item, package, folder, headers):
    ext = Path(package['cover']['path']).suffix.lower()
    with (folder / ('封面'+ext)).open('rb') as src:
        raw = src.read(50_000_001)
    if len(raw) > 50_000_000 or hashlib.sha256(raw).hexdigest() != item['cover_sha256']:
        raise ValueError('封面实际字节与渠道包授权不符')
    _, _, response = remote.call('POST', _UPLOAD+'thumbnails/set?'+urlencode({'videoId':item['video_id'],'uploadType':'media'}),
                                 _HOSTS, {**headers, 'Content-Type':_COVERS[ext]}, raw)
    if response.get('kind') != 'youtube#thumbnailSetResponse' or not response.get('items'):
        raise ValueError('尚未收到平台封面回执，请用原委托续查')


def _recorded(root, episode, item):
    """交付登记已落盘而发布委托未收尾时，仅补回指针，不再执行发布。"""
    if item['state'] != 'verified':
        return None
    _, deliveries = delivery._ledger(root, episode)
    return next((e for e in deliveries['events'] if e['type'] == 'publication'
                 and e.get('method') == 'youtube-api' and e['package_id'] == item['package_id']
                 and e['run'] == item['run'] and e['decided_by'] == item['decided_by']
                 and e['channel_receipt'] == _video_url(item['video_id'])), None)


def _execute(root, episode, run, request, token_env, *, gcloud=False, video=None, evidence=None, authorization=None,
             retry_cover=False, cover_confirmed=False):
    with project.project_lock(root):
        path, ledger = _ledger(root, episode)
        item = _get(ledger,run,request)
        if video is not None:
            _video_id(video)
            if 'video_id' in item and video != item['video_id']:
                raise ValueError('该委托已经绑定不同的视频编号')
            evidence_sha = _sha(evidence)
        if item['state'] == 'complete':
            return item
        if item['state'] == 'cancelled':
            raise ValueError('该发布委托已取消')
        if event := _recorded(root, episode, item):
            item.update(state='complete', receipt_id=event['id'])
            _save(path, ledger)
            return item
        if retry_cover and ('cover_sha256' not in item or item['state'] != 'processing'):
            raise ValueError('仅可明确重试已取得视频编号但尚无回执的封面')
        if cover_confirmed and (not video or 'cover_sha256' not in item):
            raise ValueError('人工确认封面须提供已核对的视频编号和绑定封面的渠道包')
        local_path = _local_path(root,item['id'])
        local = _local(root,item)[1] if local_path.exists() else {}
        if local.get('cancelled'):
            raise ValueError('原设备已撤销此项授权')
        if local.get('confirmed_video') not in (None, video or item.get('video_id')):
            raise ValueError('已有视频核对记录，请用 reconcile 和同一视频编号完成登记')
        if not local or local.get('owner') != job_grants._owner(root):
            if video is None:
                raise ValueError('缺少本机原作品的发布授权，请回原设备办理或用 reconcile 核对已上传视频')
            if authorization is None or _sha(authorization) != item['authorization_sha256']:
                raise ValueError('已迁移的委托需提供原授权文字及独立的本次核对依据')
            # 换机核对不会生成可发起上传的本机许可，也不复制旧设备的续传会话。
            local = {'id':item['id'],'authorization':authorization}
        package, folder = _checked_package(root,episode,run,item['package_id'],item['channel_id'],item['decided_by'],ledger['requests'],
                                          known_video=item.get('video_id',video), reconcile=video is not None)
        attested = False
        if video is None and item['state'] == 'verified':
            attested = local.get('verified_video') == item['video_id']
        if not attested:
            if retry_cover and local.get('cover_pending') != item.get('video_id'):
                raise ValueError('尚无需要重试的封面上传记录')
            headers = _authorization_headers(token_env,gcloud)
            _account(item,headers)
            if video is None and 'video_id' not in item:
                _upload(item,ledger,path,package,folder,headers,local_path,local)
            actual = video or item['video_id']
            ready, remote_size, observed = _observe(item,package,actual,headers)
            if remote_size is not None and str(remote_size) != str((folder/package['movie_file']).stat().st_size):
                raise ValueError('平台记录的上传文件长度与签核成片不同')
            if video is not None:
                local['reconciliation_evidence'] = evidence
                local['confirmed_video'] = actual
                _save_local(local_path,local)
                item['reconciliation_sha256'] = evidence_sha
                for key in ('observed_at','observed_visibility','observed_publish_at'):
                    item.pop(key,None)
                _record_video(item,actual,path,ledger)
            if not ready:
                return item
            if 'cover_sha256' in item and local.get('cover_video') != item['video_id']:
                if video is not None:
                    if not cover_confirmed:
                        raise ValueError('对账不会发送封面。请核对平台已使用本版封面，再用 --cover-confirmed 补登')
                else:
                    if local.get('cover_pending') and not retry_cover:
                        raise ValueError('上次封面上传结果待核。已设置请用 reconcile --cover-confirmed，确认需重新上传才用 send --retry-cover')
                    local['cover_pending'] = item['video_id']
                    _save_local(local_path,local)
                    _cover(item,package,folder,headers)
                local['cover_video'] = item['video_id']
                local.pop('cover_pending',None)
                _save_local(local_path,local)
            if 'cover_sha256' in item:
                item['cover_uploaded'] = True
            local['verified_video'] = item['video_id']
            _save_local(local_path,local)
            item.pop('observed_publish_at',None)
            item.update(observed, state='verified')
            _save(path,ledger)
        receipt = _video_url(item['video_id'])
    # 交付登记本身持锁并按回执幂等。若在两次写入间退出，下次从 verified 继续。
    event = delivery.record_publication(root,episode,run,item['package_id'],receipt,item['decided_by'],method='youtube-api',
                                        reconciled_request=request if video is not None else None)
    with project.project_lock(root):
        path, ledger = _ledger(root,episode)
        item = _get(ledger,run,request)
        item.update(state='complete',receipt_id=event['id'])
        _save(path,ledger)
        return item


def cancel(root, episode, run, request):
    with project.project_lock(root):
        path, ledger = _ledger(root,episode)
        item = _get(ledger,run,request)
        if item['state'] == 'cancelled':
            return item
        local_path, local = _local(root,item)
        if item['state'] != 'prepared' and not (item['state'] == 'starting' and local.get('opening')):
            raise ValueError('委托已尝试发送，请先用原会话续查')
        if local.get('owner') and local['owner'] != job_grants._owner(root):
            raise ValueError('请在原设备的原作品中撤销发布委托')
        # 会话地址保存后才有可能发送视频字节。仅初始请求中断时可显式放弃空会话。
        if ((local.get('started') and not local.get('opening')) or local.get('session')
                or local.get('confirmed_video')):
            raise ValueError('原设备已开始上传，不可撤销后重复送出')
        local['cancelled'] = True
        _save_local(local_path,local)
        item['state'] = 'cancelled'
        _save(path,ledger)
        return item


def send(root, episode, run, request, *, token_env=None, gcloud=False, retry_cover=False):
    return _execute(root,episode,run,request,token_env,gcloud=gcloud,retry_cover=retry_cover)


def reconcile(root, episode, run, request, video_id, evidence, *, token_env=None, gcloud=False,
              authorization=None, cover_confirmed=False):
    """人工核对实际上传版本后的补登。YouTube 接口不提供原件 SHA-256。"""
    return _execute(root,episode,run,request,token_env,gcloud=gcloud,video=video_id,evidence=evidence,
                    authorization=authorization,cover_confirmed=cover_confirmed)


def add_commands(top,leaf):
    group = top.add_parser('publish',help='绑定已签核渠道包，授权、发送或续查 YouTube 发布').add_subparsers(dest='action',required=True)
    leaf(group,'list','读取本集发布委托和回执',episodes='required')
    cmd = leaf(group,'cancel','撤销仍在原设备且未尝试发送的委托',episodes='required')
    cmd.add_argument('--run',required=True)
    cmd.add_argument('--request',required=True)
    cmd = leaf(group,'prepare','离线登记频道、版本及本次发布授权',episodes='required')
    cmd.add_argument('--run',required=True)
    cmd.add_argument('--package',required=True)
    cmd.add_argument('--channel-id',required=True)
    cmd.add_argument('--visibility',choices=('private','unlisted','public'),required=True)
    cmd.add_argument('--authorization',required=True,help='本次明确发布授权的内容；保留在原设备')
    cmd.add_argument('--decided-by',choices=('human','ai'),required=True)
    cmd.add_argument('--publish-at',help='带时区的未来 RFC3339 时间；须同时选 private')
    cmd.add_argument('--category-id',default='22')
    cmd.add_argument('--notify-subscribers',action='store_true')
    for name in ('synthetic','made-for-kids'):
        cmd.add_argument('--'+name,choices=('yes','no'))
    for name,label in [('send','核对频道并发送，重试时续传原会话'),('reconcile','按已实际核对的视频编号补登，不重新上传成片')]:
        cmd = leaf(group,name,label,episodes='required')
        cmd.add_argument('--run',required=True)
        cmd.add_argument('--request',required=True)
        auth = cmd.add_mutually_exclusive_group()
        auth.add_argument('--token-env',help='本机保存 YouTube OAuth access token 的环境变量名，默认 MUXIA_YOUTUBE_TOKEN')
        auth.add_argument('--gcloud',action='store_true',help='调用已配置的 gcloud auth print-access-token')
        if name == 'reconcile':
            cmd.add_argument('--video-id',required=True)
            cmd.add_argument('--evidence',required=True,help='说明如何核实平台视频为该签核版本；原文保留在本机')
            cmd.add_argument('--authorization',help='在新设备补登时重新提供原授权文字')
            cmd.add_argument('--cover-confirmed',action='store_true',help='已人工核对平台使用本版封面，依据写入 --evidence')
        else:
            cmd.add_argument('--retry-cover',action='store_true',help='已核对上次结果，明确重新提交同一视频的同一版封面')


def dispatch(args):
    if args.action == 'list':
        return list_requests(args.project,args.episode)
    base = (args.project,args.episode,args.run)
    if args.action == 'prepare':
        opts = {k:(v == 'yes') for k in ('made_for_kids','synthetic') if (v := getattr(args,k)) is not None}
        return prepare(*base,args.package,args.channel_id,args.visibility,args.authorization,args.decided_by,
                       publish_at=args.publish_at,category_id=args.category_id,notify_subscribers=args.notify_subscribers,**opts)
    if args.action == 'cancel':
        return cancel(*base,args.request)
    if args.action == 'send':
        return send(*base,args.request,token_env=args.token_env,gcloud=args.gcloud,retry_cover=args.retry_cover)
    return reconcile(*base,args.request,args.video_id,args.evidence,authorization=args.authorization,
                     token_env=args.token_env,gcloud=args.gcloud,cover_confirmed=args.cover_confirmed)
