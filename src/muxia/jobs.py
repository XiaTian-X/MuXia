"""离线记录生成授权、首次手工提交机会和平台对账。此模块不连接外部服务。"""
import os
import re

from . import creative, media, project, prompts, storage, views


_FILE = '生成交接.yaml'
_PRIVATE = re.compile(
    r'(?:^|\s)(?:/|~/|[a-z]:[\\/])|Bearer\s+|(?:sk[-_]|gh[pousr]_|github_pat_)[\w-]{12,}'
    r'|AKIA[A-Z0-9]{16}|eyJ[\w-]+\.eyJ|-----BEGIN [\w ]*PRIVATE KEY-----'
    r'|(?:api[_ -]?key|password|access[_ -]?token|授权令牌|口令|密钥)\s*[:=：]', re.I)


def _public(text):
    if '://' in text:
        from .delivery import _public_locator
        _public_locator(text)
    if _PRIVATE.search(text) or any(ord(c) < 32 and c not in '\r\n\t' for c in text):
        raise ValueError('生成交接只保存公开文字和订单编号，请移除凭据或本机路径')


def _identity(ledger, job):
    terms = {k:v for k,v in job.items() if k not in ('request_id','status','events')}
    return media._fingerprint({'project_id':ledger['project_id'],'episode':ledger['episode'],'terms':terms})


def _history(job):
    """用已落盘事件推导状态，阻止跳过送出记录、重发及终态回退。"""
    state, remote = 'prepared', None
    for event in job['events']:
        outcome = event['outcome']
        keys = set(event)
        if outcome == 'dispatch':
            if state != 'prepared' or keys != {'outcome'}:
                raise ValueError('生成请求已进入送出流程，不能再发一次')
            state = 'awaiting_receipt'
        elif outcome == 'recovered':
            if state != 'accepted' or keys != {'outcome','result'}:
                raise ValueError('真实素材回收需要该请求已有平台回执')
            state = 'recovered'
        else:
            valid_keys = {'outcome','evidence'} | ({'remote_id'} if 'remote_id' in event else set())
            if keys != valid_keys or 'evidence' not in event or state not in ('awaiting_receipt','accepted'):
                raise ValueError('请依据已送出的请求和真实回执顺序登记')
            _public(event['evidence'])
            ref = event.get('remote_id')
            if ref:
                _public(ref)
                if not re.fullmatch(r'[\w.-]{1,150}',ref) or (remote and ref != remote):
                    raise ValueError('同一请求须沿用平台返回的公开订单编号')
                remote = ref
            if outcome == 'unknown':
                if state == 'accepted' or ref:
                    raise ValueError('有确定的订单号时请登记平台回执')
            elif outcome == 'accepted':
                if not ref or state == 'accepted':
                    raise ValueError('接受回执须记录一次明确的平台订单号')
                state = 'accepted'
            elif outcome == 'failed':
                state = 'failed'
    return state, remote


def validate_ledger(data, episode):
    storage.validate_data(data,'jobs.json',_FILE)
    if data['episode'] != project._episode_id(episode):
        raise ValueError('生成交接所属分集与目录不一致')
    seen, slots, receipts, recovered, grants = set(), set(), set(), set(), {}
    for job in data['jobs']:
        request = job['request_id']
        if _identity(data,job) != request or request in seen:
            raise ValueError('生成请求编号与作品、集、轮次或采用版本不符，或已重复')
        seen.add(request)
        slot = (job['run'],job['key'],job['origin']['kind'],job['origin']['task'])
        if slot in slots:
            raise ValueError('该任务的同一请求标识已用于另一份提交')
        slots.add(slot)
        for key in ('platform','entry','budget','authorization'):
            _public(job[key])
        state, remote = _history(job)
        if job['status'] != state:
            raise ValueError('生成请求状态与实际记录不一致')
        grant = (job['run'],job['authorization'])
        terms = (job['platform'],job['entry'],job['operation'],job['budget'],job['max_requests'])
        scope, count = grants.get(grant,(terms,0))
        if scope != terms:
            raise ValueError('同一授权原话的目标、操作或限额不一致，请核对授权范围')
        count += int(state != 'prepared')
        if count > job['max_requests']:
            raise ValueError('本次授权的提交次数已用完，需要新的实际授权')
        grants[grant] = (terms,count)
        if remote:
            locator = (job['platform'].casefold(),remote)
            if locator in receipts:
                raise ValueError('同一平台回执不能绑定到多条生成请求')
            receipts.add(locator)
        if state == 'recovered':
            result = job['events'][-1]['result']
            key = (result['asset'],result['version'])
            if key in recovered:
                raise ValueError('一个素材版本不能作为不同请求的回收结果')
            recovered.add(key)
    return data


def list_jobs(root,episode):
    record = project.open_record(root,episode)
    info = project.open_record(root)
    path = media._file(root,f'分集/{episode}/{_FILE}')
    data = storage.read_yaml(path) if os.path.lexists(path) else {
        'schema_version':1,'project_id':info['project_id'],'episode':episode,'jobs':[]}
    validate_ledger(data,episode)
    if data['project_id'] != info['project_id']:
        raise ValueError('生成交接属于另一部作品')
    runs = {r['run_id']:r for r in record['stage_runs']}
    known_assets = None
    for job in data['jobs']:
        run = runs.get(job['run'])
        if not run or run['stage'] != '05' or not run['user_reply']:
            raise ValueError('生成请求须关联本集实际已答复的阶段 05')
        history = media._origin_history(record,job['origin'])
        if not any(a['sha256'] == job['origin']['sha256'] for a in history):
            raise ValueError('生成请求记录的采用稿不属于本集')
        if job['status'] == 'recovered':
            if known_assets is None:
                known_assets = {(a['id'],a['version']):a for a in media._ledger(root,episode)['assets']}
            result = job['events'][-1]['result']
            asset = known_assets.get((result['asset'],result['version']))
            if (not asset or asset['source'] != 'generated' or asset['sha256'] != result['sha256']
                    or asset.get('origin') != job['origin']):
                raise ValueError('生成交接的回收凭据与本集实际登记的素材版本不符')
    return data


def _save(root,episode,data):
    validate_ledger(data,episode)
    media._save(root,episode,_FILE,data)


def _job(data,request,run):
    job = next((j for j in data['jobs'] if j['request_id'] == request),None)
    if not job or job['run'] != run:
        raise ValueError('当前分集、轮次没有这条生成请求')
    return job


def _actual_asset(root,episode,entry):
    path = media._source(root,episode,entry['path'])
    if not path.is_file() or path.stat().st_size != entry['size_bytes'] or media._digest(path) != entry['sha256']:
        raise ValueError('素材原件未放回或内容与登记版本不同，请先核对')
    return {'asset':entry['id'],'version':entry['version'],'sha256':entry['sha256']}


def _submission_inputs(root,episode,job):
    origin = job['origin']
    task,kind,digest = origin['task'],origin['kind'],origin['sha256']
    record = project.open_record(root,episode)
    history = media._origin_history(record,origin)
    if not history or history[-1]['sha256'] != digest:
        raise ValueError('请使用本集此任务当前采用的文字工单')
    adopted = history[-1]
    if kind == 'voice':
        current = prompts.load_voice(root,episode,task_id=task)[task]
        relative = views.voice_sheet_path(episode,task,digest)
        refs = [current['reference']] if 'reference' in current else []
    else:
        current = creative.load_tasks(root,episode,task_id=task,record=record)[task]
        if current['kind'] != kind:
            raise ValueError('采用任务类型不一致')
        relative = creative.sheet_path(episode,kind,task,digest)
        refs = list(current.get('references',[]))
        for shot in current.get('shots',[]):
            refs.extend({**ref,'status':'registered'} for ref in shot.get('references',[]))
    actual = media._file(root,relative)
    if (not actual.is_file() or media._digest(actual) != digest or not current['ready']
            or current['source_sha256'] != adopted['source_sha256']):
        raise ValueError('工单、引用或创作依据已改版，请先核对并重新采用')
    target = current['target']
    if target['mode'] == 'manual':
        raise ValueError('人工台本须另行约定并采用生成文字稿')
    if target['mode'] == 'platform' and (target['platform'],target['entry']) != (job['platform'],job['entry']):
        raise ValueError('生成请求的平台或入口与采用稿不符')
    if not refs:
        return []
    assets,_ = media._indexes(root,episode,media._ledger(root,episode))
    selected = []
    for ref in refs:
        if 'task' in ref:
            if ref.get('state') != 'adopted_text':
                raise ValueError('上游参考稿尚未核准或已改版')
            ref_origin = {'kind':'image','task':ref['task'],'sha256':ref['adopted_sha256']}
            matches = [a for a in assets.values() if a.get('origin') == ref_origin]
            if len(matches) != 1:
                raise ValueError('上游图像需绑定唯一一份真实素材，或改用明确的素材及版本引用')
            entry = matches[0]
        else:
            entry = assets.get((ref.get('asset'),ref.get('version')))
            if not entry or ref.get('status') not in ('available','registered'):
                raise ValueError('这次提交依赖的参考资料须有已登记的实际素材与版本')
        bound = _actual_asset(root,episode,entry)
        if bound not in selected:
            selected.append(bound)
    if selected and job['operation'] != 'upload_and_generate':
        raise ValueError('本工单需要交付参考素材，请先确认上传对象及授权范围')
    return selected


def prepare(root,episode,run,kind,task,sha256,platform,entry,operation,budget,authorization,key='K01',max_requests=1):
    """把一次外部操作的真实授权按采用版本绑定，不依赖创作模式推测外部权限。"""
    with project.project_lock(root):
        media._run(root,episode,run,'05')
        data = list_jobs(root,episode)
        origin = {'kind':kind,'task':task,'sha256':sha256}
        job = {'run':run,'key':key,'origin':origin,'platform':platform,'entry':entry,'operation':operation,
               'budget':budget,'max_requests':max_requests,'authorization':authorization,'status':'prepared','events':[]}
        job['request_id'] = _identity(data,job)
        old = next((j for j in data['jobs'] if j['run'] == run and j['key'] == key
                    and (j['origin']['kind'],j['origin']['task']) == (kind,task)),None)
        if old:
            if any(old[k] != v for k,v in job.items() if k not in ('request_id','status','events')):
                raise ValueError('同一请求的授权、预算或入口已记录为其他值，请核对旧请求')
            return old
        data['jobs'].append(job)
        validate_ledger(data,episode)
        inputs = _submission_inputs(root,episode,job)
        if inputs:
            job['inputs'] = inputs
            job['request_id'] = _identity(data,job)
        _save(root,episode,data)
        return job


def dispatch(root,episode,run,request):
    """先写待核记录，再发出唯一一次手工送出提示；中断后查原请求。"""
    with project.project_lock(root):
        data = list_jobs(root,episode)
        job = _job(data,request,run)
        if job['status'] != 'prepared':
            return {**job,'send_now':False}
        media._run(root,episode,run,'05')
        for other in data['jobs']:
            if (other['status'] == 'awaiting_receipt' and other['origin']['task'] == job['origin']['task']
                    and other['origin']['kind'] == job['origin']['kind']):
                raise ValueError('同一任务已有送出结果待核的请求，先向平台对账，再安排其他尝试')
        if _submission_inputs(root,episode,job) != job.get('inputs',[]):
            raise ValueError('准备工单时选定的输入已经改变，请重新确认')
        job['events'].append({'outcome':'dispatch'})
        job['status'] = 'awaiting_receipt'
        _save(root,episode,data)
        return {**job,'send_now':True}


def reconcile(root,episode,run,request,outcome,evidence,remote_id=None):
    """登记查到的结果；已送出请求的对账可以在创作轮次结束后继续。"""
    if outcome not in ('unknown','accepted','failed'):
        raise ValueError('平台结果须为 unknown、accepted 或 failed')
    with project.project_lock(root):
        data = list_jobs(root,episode)
        job = _job(data,request,run)
        event = {'outcome':outcome,'evidence':evidence}
        if remote_id is not None:
            event['remote_id'] = remote_id
        if event in job['events']:
            return job
        if outcome == 'accepted' and remote_id and any(
                old['outcome'] == 'accepted' and old['remote_id'] == remote_id for old in job['events']):
            return job
        job['events'].append(event)
        job['status'] = {'unknown':'awaiting_receipt','accepted':'accepted','failed':'failed'}[outcome]
        _save(root,episode,data)
        return job


def recover(root,episode,run,request,asset,version):
    """把已登记且在本机可校验的生成素材绑定到有回执的原请求。"""
    with project.project_lock(root):
        data = list_jobs(root,episode)
        job = _job(data,request,run)
        if job['status'] == 'recovered':
            previous = job['events'][-1]['result']
            if (asset,version) == (previous['asset'],previous['version']):
                return job
            raise ValueError('该请求已回收另一份素材版本')
        if job['status'] != 'accepted':
            raise ValueError('素材回收需要平台已接单的回执')
        assets,_ = media._indexes(root,episode,media._ledger(root,episode))
        entry = assets.get((asset,version))
        if not entry or entry['source'] != 'generated' or entry.get('origin') != job['origin']:
            raise ValueError('请先按这份采用稿在本集登记实际生成素材及其版本')
        job['events'].append({'outcome':'recovered','result':_actual_asset(root,episode,entry)})
        job['status'] = 'recovered'
        _save(root,episode,data)
        return job
