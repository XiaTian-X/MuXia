"""离线记录生成授权、首次手工提交机会和平台对账。此模块不连接外部服务。"""
import os
import re

from . import asset_review, creative, job_grants, media, project, prompts, stages, storage, views


_FILE = '生成交接.yaml'
_DIRECT_RECEIPT = '平台生成接口返回订单号'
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
    terms = {k:v for k,v in job.items() if k not in ('request_id','status','events','quote','settlement','revoked')}
    return media._fingerprint({'project_id':ledger['project_id'],'episode':ledger['episode'],'terms':terms})


def _history(job):
    """用已落盘事件推导状态，阻止跳过送出记录、重发及终态回退。"""
    state, remote = 'prepared', None
    for event in job['events']:
        outcome = event['outcome']
        keys = set(event)
        if outcome == 'cancel':
            if state != 'prepared' or keys != {'outcome'} or 'grant' not in job:
                raise ValueError('仅可撤回原机尚未尝试送出的许可')
            state = 'cancelled'
        elif outcome == 'dispatch':
            required = {'outcome','payload_sha256'} if job.get('executor') else {'outcome'}
            if state != 'prepared' or keys != required:
                raise ValueError('生成请求已进入送出流程，不能再发一次')
            state = 'awaiting_receipt'
        elif outcome == 'recovered':
            if state != 'accepted' or keys != {'outcome','result'}:
                raise ValueError('真实素材回收需要该请求已有平台回执')
            state = 'recovered'
        else:
            valid_keys = {'outcome','evidence'} | ({'remote_id'} if 'remote_id' in event else set())
            if 'receipt_source' in event and outcome == 'accepted' and job.get('executor'):
                valid_keys.add('receipt_source')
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


def validate_project_jobs(rows):
    """同一平台账号的同一回执只能属于一次生成请求，跨集亦然。"""
    receipts = {}
    for job in rows:
        remote_id = next((event['remote_id'] for event in job['events'] if event.get('remote_id')), None)
        if not remote_id:
            continue
        executor = job.get('executor')
        account = (executor['provider'], executor['account']) if executor else None
        label = job['platform'].casefold()
        prior = receipts.setdefault(remote_id, [])
        if any((account == other_account if account and other_account else label == other_label)
               for other_account, other_label in prior):
            raise ValueError('同一平台回执不能绑定到多条生成请求')
        prior.append((account, label))
    job_grants.validate_terms(rows)


def output_stream(job):
    return {'image':'image', 'video':'video', 'voice':'audio', 'music':'audio'}[job['origin']['kind']]


def validate_ledger(data, episode):
    storage.validate_data(data,'jobs.json',_FILE)
    if data['episode'] != project._episode_id(episode):
        raise ValueError('生成交接所属分集与目录不一致')
    seen, slots, recovered, grants = set(), set(), set(), {}
    for job in data['jobs']:
        request = job['request_id']
        if _identity(data,job) != request or request in seen:
            raise ValueError('生成请求编号与作品、集、轮次或采用版本不符，或已重复')
        seen.add(request)
        slot = (job['run'],job['key'],job['origin']['kind'],job['origin']['task'])
        if slot in slots:
            raise ValueError('该任务的同一请求标识已用于另一份提交')
        slots.add(slot)
        for key in ('platform','entry','budget'):
            if (key == 'entry' and job['origin']['kind'] == 'voice' and job[key] == 'wss://api.x.ai/v1/tts'
                    and job['platform'].casefold() in ('xai', 'grok', 'xai tts', 'grok tts')):
                continue
            _public(job[key])
        if 'grant' in job:
            _public(job['grant']['id'])
            _public(job['grant'].get('unit',''))
            _public(job.get('executor',{}).get('account',''))
            _public(job.get('settlement',{}).get('unit',''))
        state, _ = _history(job)
        if job['status'] != state:
            raise ValueError('生成请求状态与实际记录不一致')
        if 'authorization' in job:
            # 旧账本按原来的分集和轮次解释，只允许查询、对账和回收。
            _public(job['authorization'])
            grant = (job['run'],job['authorization'])
            terms = (job['platform'],job['entry'],job['operation'],job['budget'],job['max_requests'])
            scope, count = grants.get(grant,(terms,0))
            if scope != terms:
                raise ValueError('同一授权原话的目标、操作或限额不一致，请核对授权范围')
            count += int(state != 'prepared')
            if count > job['max_requests']:
                raise ValueError('本次授权的提交次数已用完，需要新的实际授权')
            grants[grant] = (terms,count)
        if state == 'recovered':
            result = job['events'][-1]['result']
            key = (result['asset'],result['version'])
            if key in recovered:
                raise ValueError('一个素材版本不能作为不同请求的回收结果')
            recovered.add(key)
    validate_project_jobs(data['jobs'])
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
                    or not _same_origin(asset,job) or output_stream(job) not in asset['streams']):
                raise ValueError('生成交接的回收凭据与本集实际登记的素材版本不符')
    return data


def _save(root,episode,data):
    validate_ledger(data,episode)
    media._save(root,episode,_FILE,data)


def _project_jobs(root, data):
    """在作品锁下汇总各集公开账本，不依赖别集的本机媒体。"""
    rows = list(data['jobs'])
    directory = media._file(root,'分集')
    for child in directory.iterdir():
        if child.name == data['episode'] or not child.name.startswith('EP'):
            continue
        eid = project._episode_id(child.name)
        path = media._file(root,f'分集/{eid}/{_FILE}')
        if path.exists():
            other = validate_ledger(storage.read_yaml(path),eid)
            if other['project_id'] != data['project_id']:
                raise ValueError('生成交接属于另一部作品')
            rows.extend(other['jobs'])
    validate_project_jobs(rows)
    return rows


def _permit(root, data, job, authorization=None):
    return job_grants.Permit(root, data['project_id'], job.get('grant'), _project_jobs(root,data),
                             authorization=authorization)


def describe(root,episode):
    data = list_jobs(root,episode)
    rows = _project_jobs(root,data)
    result = {}
    for job in data['jobs']:
        grant = job.get('grant')
        if not grant or grant['id'] in result:
            continue
        siblings = [row for row in rows if row.get('grant') == grant]
        totals = job_grants.summary(job,siblings)
        try:
            job_grants.Permit(root,data['project_id'],grant,rows)
            totals['local_permit'] = True
        except ValueError as error:
            totals.update(local_permit=False,notice=str(error))
        result[grant['id']] = totals
    return {**data,'grants':list(result.values())}


def _job(data,request,run):
    job = next((j for j in data['jobs'] if j['request_id'] == request),None)
    if not job or job['run'] != run:
        raise ValueError('当前分集、轮次没有这条生成请求')
    return job


def _same_origin(asset, job):
    origin = asset.get('origin') or {}
    return all(origin.get(k) == v for k, v in job['origin'].items())


def _actual_asset(root,episode,entry):
    path = media._source(root,episode,entry['path'])
    if not path.is_file() or path.stat().st_size != entry['size_bytes'] or media._digest(path) != entry['sha256']:
        raise ValueError('素材原件未放回或内容与登记版本不同，请先核对')
    return {'asset':entry['id'],'version':entry['version'],'sha256':entry['sha256']}


def _unique_inputs(inputs):
    unique = []
    for item in inputs:
        if item not in unique:
            unique.append(item)
    return unique


def _submission_inputs(root,episode,job,*,per_reference=False):
    origin = job['origin']
    task,kind,digest = origin['task'],origin['kind'],origin['sha256']
    record = project.open_record(root,episode)
    stages.require_review_clear(record,digest)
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
    if job.get('executor') and target['mode'] == 'platform' and 'model' not in target:
        raise ValueError('当前自动生成适配器需要独立型号。该语音工单可按已核对的官方入口手工交接')
    if not refs:
        return []
    ledger = media._ledger(root,episode)
    assets,choices = media._indexes(root,episode,ledger)
    selected = []
    for ref in refs:
        if 'task' in ref:
            if ref.get('state') != 'adopted_text':
                raise ValueError('上游参考稿尚未核准或已改版')
            ref_origin = {'kind':'image','task':ref['task'],'sha256':ref['adopted_sha256']}
            stages.require_review_clear(record,ref_origin['sha256'])
            matches = [a for a in assets.values() if a.get('origin') == ref_origin]
            if len(matches) != 1:
                raise ValueError('上游图像需绑定唯一一份真实素材，或改用明确的素材及版本引用')
            entry = matches[0]
        else:
            entry = assets.get((ref.get('asset'),ref.get('version')))
            if not entry or ref.get('status') not in ('available','registered'):
                raise ValueError('这次提交依赖的参考资料须有已登记的实际素材与版本')
        if any(asset_review.coverage(ledger.get('reviews',[]),entry,stream) for stream in entry['streams']):
            raise ValueError('本次需上传的整份素材尚有待核或返工的流、区间')
        stages.require_review_clear(record,entry['sha256'])
        selected.append(_actual_asset(root,episode,entry))
    targets = {(item['asset'],item['version']) for item in selected}
    issues = media.source_issues(assets,choices,root=root,episode=episode,targets=targets)
    if issues:
        raise ValueError('本次参考素材或其合成来源待核：' + next(iter(issues.values()))[0])
    if selected and job['operation'] != 'upload_and_generate':
        raise ValueError('本工单需要交付参考素材，请先确认上传对象及授权范围')
    # 授权清单按实物去重；平台字段仍须逐个对应同一实物担任的首帧、尾帧等角色。
    return selected if per_reference else _unique_inputs(selected)


def prepare(root,episode,run,kind,task,sha256,platform,entry,operation,budget,authorization,key='K01',
            max_requests=1,adapter=None,*,grant=None,expires_at=None,count_only=False,limit=None,unit=None,
            ceiling=None,basis=None):
    """授权原话留在本机。相同答复跨分集共用累计次数和费用。"""
    with project.project_lock(root):
        media._run(root,episode,run,'05')
        data = list_jobs(root,episode)
        terms = job_grants.terms(authorization,grant,expires_at,count_only,limit,unit)
        _public(authorization)
        origin = {'kind':kind,'task':task,'sha256':sha256}
        job = {'run':run,'key':key,'origin':origin,'platform':platform,'entry':entry,'operation':operation,
               'budget':budget if budget is not None else '依授权约定','max_requests':max_requests,
               'grant':terms,'status':'prepared','events':[]}
        if ceiling is not None or basis is not None:
            job['quote'] = job_grants.quotation(ceiling,basis)
            _public(basis)
        if adapter is not None:
            from . import generation
            job['executor'] = generation.binding(adapter, job)
        old = next((j for j in data['jobs'] if j['run'] == run and j['key'] == key
                    and (j['origin']['kind'],j['origin']['task']) == (kind,task)),None)
        if old:
            if 'grant' not in old:
                raise ValueError('旧委托仅供对账，请凭新的实际授权另设 key 准备')
            if any(old.get(k) != v for k,v in job.items() if k not in ('status','events')) or old.get('executor') != job.get('executor'):
                raise ValueError('同一请求的授权、预算或入口已记录为其他值，请核对旧请求')
            return old
        inputs = _submission_inputs(root,episode,job)
        if inputs:
            job['inputs'] = inputs
        job['request_id'] = _identity(data,job)
        permit = _permit(root,data,job,authorization)
        if any(other.get('revoked') for other in permit.siblings):
            raise ValueError('本份授权已撤回，请取得新的实际授权')
        for previous in data['jobs']:
            if (previous.get('grant') == terms and previous['origin']['kind'] == kind
                    and previous['origin']['task'] == task and
                    (previous['origin'] != origin or previous.get('inputs') != job.get('inputs'))):
                raise ValueError('本集工单或上传对象已换版，请取得对应新版的实际授权')
        job_grants.validate_terms([*permit.siblings,job])
        data['jobs'].append(job)
        validate_ledger(data,episode)
        permit.commit(job,lambda: _save(root,episode,data),basis=basis)
        return job


def quote(root,episode,run,request,ceiling,basis):
    """记录原机核对的单次费用上界，尚未送出时可按新依据更新。"""
    value = job_grants.quotation(ceiling,basis)
    _public(basis)
    with project.project_lock(root):
        data = list_jobs(root,episode)
        job = _job(data,request,run)
        if job.get('quote') == value:
            return job
        permit = _permit(root,data,job)
        if job['status'] != 'prepared' or job['grant']['mode'] != 'money':
            raise ValueError('只能为尚未送出的金额授权登记单次上界')
        job['quote'] = value
        permit.commit(job,lambda: _save(root,episode,data),basis=basis)
        return job


def settle(root,episode,run,request,actual,unit,evidence):
    """实扣独立于平台进度。即使失败或超支也按实际账单入账。"""
    value = {'actual':job_grants.amount(actual),'unit':unit,'evidence_sha256':job_grants.digest(evidence)}
    _public(evidence)
    with project.project_lock(root):
        data = list_jobs(root,episode)
        job = _job(data,request,run)
        if job.get('settlement') == value:
            return job
        if 'settlement' in job:
            raise ValueError('这次请求已登记另一份结算，请先核对账单')
        permit = _permit(root,data,job)
        job['settlement'] = value
        validate_ledger(data,episode)
        permit.commit(job,lambda: _save(root,episode,data),evidence=evidence)
        return job


def cancel(root,episode,run,request,*,grant_wide=False):
    with project.project_lock(root):
        data = list_jobs(root,episode)
        job = _job(data,request,run)
        if grant_wide and job.get('revoked'):
            return job
        if not grant_wide and job['status'] == 'cancelled':
            return job
        if not grant_wide and job['status'] != 'prepared':
            raise ValueError('已尝试送出的请求请先对账，不能撤回本地提交记录')
        permit = _permit(root,data,job)
        if grant_wide:
            job['revoked'] = True
        if job['status'] == 'prepared':
            job['status'] = 'cancelled'
            job['events'].append({'outcome':'cancel'})
        permit.commit(job,lambda: _save(root,episode,data))
        return job


def _ready(root,data,job,*,resume=False):
    media._run(root,data['episode'],job['run'],'05')
    permit = _permit(root,data,job)
    if resume:
        if (job['status'] != 'awaiting_receipt' or job.get('executor',{}).get('provider') != 'aws-nova'
                or 'settlement' in job):
            raise ValueError('此项只可继续对账，不能恢复送出')
    elif any(other['status'] == 'awaiting_receipt' and other['origin']['task'] == job['origin']['task']
             and other['origin']['kind'] == job['origin']['kind'] for other in data['jobs']):
        raise ValueError('同一任务已有送出结果待核的请求，先向平台对账，再安排其他尝试')
    job_grants.check_capacity(job,permit.siblings,retry=resume)
    return permit


def check_send(root,episode,run,request,*,resume=False):
    """访问平台账号之前先在本地核对执行权，实际送出时在作品锁内再确认。"""
    with project.project_lock(root):
        data = list_jobs(root,episode)
        job = _job(data,request,run)
        if job['status'] != ('awaiting_receipt' if resume else 'prepared'):
            return job
        _ready(root,data,job,resume=resume)
        return None


def dispatch(root,episode,run,request,*,executor=None,payload_sha256=None,resume=False):
    """先保存预留、核销和待核记录，再发出一次送出提示。"""
    with project.project_lock(root):
        data = list_jobs(root,episode)
        job = _job(data,request,run)
        if job.get('executor') != executor:
            raise ValueError('请使用准备本次委托时指定的送出方式与配置')
        if job['status'] != 'prepared' and not resume:
            return {**job,'send_now':False}
        if _submission_inputs(root,episode,job) != job.get('inputs',[]):
            raise ValueError('准备工单时选定的输入已经改变，请重新确认')
        permit = _ready(root,data,job,resume=resume)
        if resume:
            if payload_sha256 != job['events'][0]['payload_sha256']:
                raise ValueError('原请求输入已变化，不能以同一幂等编号重送')
            return {**job,'send_now':True}
        event = {'outcome':'dispatch'}
        if executor:
            event['payload_sha256'] = payload_sha256
        job['events'].append(event)
        job['status'] = 'awaiting_receipt'
        validate_ledger(data,episode)
        permit.commit(job,lambda: _save(root,episode,data))
        return {**job,'send_now':True}


def reconcile(root,episode,run,request,outcome,evidence,remote_id=None):
    """登记查到的结果；已送出请求的对账可以在创作轮次结束后继续。"""
    if evidence == _DIRECT_RECEIPT:
        raise ValueError('请填写人工核对到的实际凭据；接口回执由送出操作自动登记')
    return _record_receipt(root,episode,run,request,outcome,evidence,remote_id)


def _record_receipt(root,episode,run,request,outcome,evidence,remote_id,*,provider_response=False):
    if outcome not in ('unknown','accepted','failed'):
        raise ValueError('平台结果须为 unknown、accepted 或 failed')
    with project.project_lock(root):
        data = list_jobs(root,episode)
        job = _job(data,request,run)
        event = {'outcome':outcome,'evidence':evidence}
        if provider_response:
            event['receipt_source'] = 'provider_response'
        if remote_id is not None:
            event['remote_id'] = remote_id
        if event in job['events']:
            return job
        if outcome == 'accepted' and remote_id and any(
                old['outcome'] == 'accepted' and old['remote_id'] == remote_id for old in job['events']):
            return job
        job['events'].append(event)
        job['status'] = {'unknown':'awaiting_receipt','accepted':'accepted','failed':'failed'}[outcome]
        if remote_id is not None:
            validate_ledger(data, episode)
            _project_jobs(root, data)
        _save(root,episode,data)
        return job


def recover(root,episode,run,request,asset,version):
    """把已登记且在本机可校验的生成素材绑定到有回执的原请求。"""
    with project.project_lock(root):
        return _recover(root,episode,run,request,asset,version)


def _recover(root,episode,run,request,asset,version):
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
    if not entry or entry['source'] != 'generated' or not _same_origin(entry,job):
        raise ValueError('请先按这份采用稿在本集登记实际生成素材及其版本')
    if output_stream(job) not in entry['streams']:
        raise ValueError(f'回收素材缺少本次生成委托要求的 {output_stream(job)} 流')
    job['events'].append({'outcome':'recovered','result':_actual_asset(root,episode,entry)})
    job['status'] = 'recovered'
    media.input_graph(assets, data['jobs'])
    _save(root,episode,data)
    return job
