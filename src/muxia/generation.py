"""将已采用工单交给指定账号，保存订单号并按原请求回收。"""
import base64
import hashlib
import json
import mimetypes
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from . import creative, jobs, media, project, prompts, remote, storage

_REPLICATE = 'https://api.replicate.com/v1'
_HOSTS = ('api.replicate.com',)
_EXTENSIONS = {'image': {'png','jpg','jpeg','webp'}, 'video': {'mp4','webm','mov'},
               'music': {'mp3','wav','flac','ogg','m4a'}, 'voice': {'wav','mp3','flac','ogg','m4a'}}
_COMMON = {'provider','account','platform','entry','kind','model','extension'}
_AWS = {'region','profile','s3_uri'}
_REPL = {'token_env','prompt_field','reference_fields','instructions_field','version','output_index'}
_CREDENTIAL_FIELDS = {'token','apikey','apitoken','accesstoken','refreshtoken','idtoken','authtoken',
                      'authorization','password','secret','clientsecret','secretaccesskey','awssecretaccesskey',
                      'replicateapitoken','hftoken','huggingfacetoken','credentials','bearertoken'}


def config(path):
    value = storage.read_yaml(Path(path))
    if not isinstance(value, dict) or not _COMMON <= value.keys():
        raise ValueError('适配配置须填写 provider、account、platform、entry、kind、model 与 extension')
    kind, provider = value['kind'], value['provider']
    if (any(not isinstance(value[k],str) or not value[k].strip() for k in _COMMON)
            or kind not in _EXTENSIONS or value['extension'] not in _EXTENSIONS[kind]):
        raise ValueError('适配配置中的类型、扩展名或名称无效')
    def match(key, pattern):
        if not isinstance(value.get(key),str) or not re.fullmatch(pattern,value[key]):
            raise ValueError(f'请核对适配配置的 {key}')
    if provider == 'aws-nova':
        if set(value) != _COMMON | _AWS or kind != 'video' or value['extension'] != 'mp4':
            raise ValueError('Nova Reel 适配视频 MP4，须指定 region、profile 及 S3 输出前缀')
        match('region',r'[a-z]{2}(?:-[a-z0-9]+)+-\d+')
        match('account',r'\d{12}')
        match('profile',r'[a-zA-Z0-9_][a-zA-Z0-9_.-]*')
        match('model',r'amazon\.nova-reel-v\d+:\d+')
        match('s3_uri',r's3://[a-z0-9][a-z0-9.-]{1,61}[a-z0-9](?:/[A-Za-z0-9_/-]*)?')
    elif provider == 'replicate':
        if set(value) - (_COMMON | _REPL):
            raise ValueError('Replicate 配置含未知字段')
        match('account',r'[A-Za-z0-9][A-Za-z0-9_-]*')
        match('model',r'[a-z0-9_-]+/[a-z0-9_-]+')
        match('token_env',r'[a-zA-Z_][a-zA-Z0-9_]*')
        if 'version' in value:
            match('version',r'[0-9a-f]{64}')
        fields = value.get('reference_fields',[])
        if not isinstance(fields,list):
            raise ValueError('reference_fields 须按采用稿实际引用次序填写')
        fields = [value.get('prompt_field','prompt'),*fields]
        if 'instructions_field' in value:
            fields.append(value['instructions_field'])
        if (any(not isinstance(f,str) or not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{0,63}',f) for f in fields)
                or len(set(fields)) != len(fields)):
            raise ValueError('平台输入名须明确且不能重复')
        if 'output_index' in value and (type(value['output_index']) is not int or value['output_index'] < 0):
            raise ValueError('output_index 须为从零起算的输出序号')
    else:
        raise ValueError('生成适配支持 aws-nova 或 replicate')
    return value


def binding(path,job):
    cfg = config(path)
    if (cfg['platform'],cfg['entry'],cfg['kind']) != (job['platform'],job['entry'],job['origin']['kind']):
        raise ValueError('配置中的平台、入口、任务种类须与本次授权完全一致')
    return {'provider':cfg['provider'],'account':cfg['account'],'sha256':media._fingerprint(cfg)}


def _aws(cfg, *args):
    return remote.cli_json(['aws',*args,'--profile',cfg['profile'],'--region',cfg['region'],'--output','json','--no-cli-pager'])


def _auth(cfg):
    if cfg['provider'] == 'aws-nova':
        identity = _aws(cfg,'sts','get-caller-identity').get('Account')
        headers = {}
    else:
        headers = remote.bearer(cfg['token_env'])
        _,_,data = remote.call('GET',_REPLICATE+'/account',_HOSTS,headers)
        identity = data.get('username')
    if identity != cfg['account']:
        raise ValueError('本机凭据对应的账号与委托不符')
    return headers


def _inputs(root,episode,references):
    if not references:
        return []
    entries,_ = media._indexes(root,episode,media._ledger(root,episode))
    files = []
    for ref in references:
        path = media._source(root,episode,entries[(ref['asset'],ref['version'])]['path'])
        content = path.read_bytes()
        if hashlib.sha256(content).hexdigest() != ref['sha256']:
            raise ValueError('拟上传素材已经换版')
        mime = mimetypes.guess_type(path.name)[0]
        if not mime or mime.split('/')[0] not in ('image','audio','video'):
            raise ValueError('参考素材须有明确的媒体类型')
        files.append((mime,base64.b64encode(content).decode('ascii')))
    return files


def _payload(task,cfg,files):
    target = task['target']
    if target['mode'] == 'platform' and target.get('model') != cfg['model']:
        raise ValueError('模型与已核对的平台稿不符')
    parameters = dict(task.get('parameters',{}))
    if task.get('settings') and not parameters:
        raise ValueError('工单含人工设置，请先把对应模型参数写入 parameters 并重新采用')
    for name,value in parameters.items():
        values = value if isinstance(value,list) else [value]
        if (name.replace('_','').casefold() in _CREDENTIAL_FIELDS
                or any(isinstance(v,str) and re.search(r'\w+://|^data:|^file:',v,re.I) for v in values)):
            raise ValueError('模型参数只接受公开设置；参考文件需通过已授权的素材引用传入')
    instructions = None
    line_id = None
    if cfg['kind'] == 'voice' and task['lines']:
        if len(task['lines']) != 1:
            raise ValueError('逐句语音接口每单只送出一个说话人块，请先拆分并采用工单')
        row = task['lines'][0]
        line_id, text = row['line'], row['text']
        instructions = target.get('prepared_text')
        if not instructions:
            directions = [v for v in (row.get('voice_card',{}).get('description'),task.get('language'),
                                       row.get('performance'),task.get('anchor')) if v]
            directions.extend(f'第 {d["after_lines"]} 行后：{d["text"]}' for d in row['directions'])
            instructions = '\n'.join(directions)
    elif cfg['kind'] == 'voice':
        text = target.get('prepared_text')
        if not text:
            raise ValueError('声音事件生成须先采用适配此模型的确切提示词')
    else:
        text = target.get('prepared_text') or task.get('prompt_text') or creative._generic_text(task)
    if not text.strip():
        raise ValueError('本次委托没有可执行的提示词')
    if cfg['provider'] == 'aws-nova':
        if len(files) > 1 or any(m not in ('image/png','image/jpeg') for m,_ in files):
            raise ValueError('Nova Reel 单镜输入最多使用一张 PNG 或 JPEG 参考图')
        if set(parameters) - {'durationSeconds','fps','dimension','seed'}:
            raise ValueError('此 Nova Reel 接口只支持 durationSeconds、fps、dimension 和 seed')
        settings = {'durationSeconds':6,'fps':24,'dimension':'1280x720',**parameters}
        if (settings['durationSeconds'] != 6 or settings['fps'] != 24 or settings['dimension'] != '1280x720'
                or 'seed' in settings and (type(settings['seed']) is not int or not 0 <= settings['seed'] <= 2147483646)):
            raise ValueError('请使用 Nova Reel 单镜接口支持的时长、帧率、尺寸及种子值')
        if len(text) > 512:
            raise ValueError('本次单镜提示词超过 Nova Reel 的 512 字符限制，请核对后重新采用')
        params = {'text':text}
        if files:
            mime,encoded = files[0]
            params['images'] = [{'format':mime.split('/')[1],'source':{'bytes':encoded}}]
        return {'taskType':'TEXT_VIDEO','textToVideoParams':params,'videoGenerationConfig':settings},line_id
    fields = cfg.get('reference_fields',[])
    if len(files) != len(fields):
        raise ValueError('模型配置中每个参考输入须与本单的实际已授权素材一一对应')
    payload = {cfg.get('prompt_field','prompt'):text}
    if instructions:
        if 'instructions_field' not in cfg:
            raise ValueError('此配音稿含表演或平台指令，请配置模型支持的独立 instructions_field')
        payload[cfg['instructions_field']] = instructions
    payload.update({key:f'data:{mime};base64,{encoded}' for key,(mime,encoded) in zip(fields,files)})
    if payload.keys() & parameters.keys():
        raise ValueError('模型设置重复占用了提示词或参考素材输入')
    return {**parameters,**payload},line_id


def _load(root,episode,run,request,path):
    cfg = config(path)
    job = jobs._job(jobs.list_jobs(root,episode),request,run)
    executor = {'provider':cfg['provider'],'account':cfg['account'],'sha256':media._fingerprint(cfg)}
    if job.get('executor') != executor:
        raise ValueError('请使用本请求准备时绑定的账号与适配配置')
    return cfg,job


def _arn(cfg,remote_id):
    partition = 'aws-cn' if cfg['region'].startswith('cn-') else 'aws-us-gov' if cfg['region'].startswith('us-gov-') else 'aws'
    return f'arn:{partition}:bedrock:{cfg["region"]}:{cfg["account"]}:async-invoke/{remote_id}'


def send(root,episode,run,request,path,*,resume=False):
    cfg,job = _load(root,episode,run,request,path)
    if resume and job['status'] == 'prepared':
        raise ValueError('尚未送出，--resume 仅用于等待回执的 AWS 原请求')
    retry = resume and job['status'] == 'awaiting_receipt'
    if retry and cfg['provider'] != 'aws-nova':
        raise ValueError('此接口不支持按本地编号幂等重送，请核对原平台订单')
    if job['status'] != 'prepared' and not retry:
        return job
    if changed := jobs.check_send(root,episode,run,request,resume=retry):
        return changed
    references = jobs._submission_inputs(root,episode,job,per_reference=True)
    if jobs._unique_inputs(references) != job.get('inputs',[]):
        raise ValueError('准备任务时登记的参考素材与当前依据不符')
    tid = job['origin']['task']
    loader = prompts.load_voice if cfg['kind'] == 'voice' else creative.load_tasks
    task = loader(root,episode,task_id=tid)[tid]
    selected = media._origin_history(project.open_record(root,episode),job['origin'])[-1]
    if selected['sha256'] != job['origin']['sha256'] or task['source_sha256'] != selected['source_sha256']:
        raise ValueError('读取工单期间创作依据已变化')
    payload,_ = _payload(task,cfg,_inputs(root,episode,references))
    payload_sha = media._fingerprint(payload)
    if retry and payload_sha != job['events'][0]['payload_sha256']:
        raise ValueError('原请求输入已变化，不能以同一幂等编号重送')
    headers = _auth(cfg)
    if cfg['provider'] == 'replicate' and 'version' in cfg:
        url = f'{_REPLICATE}/models/{cfg["model"]}/versions/{cfg["version"]}'
        _,_,version = remote.call('GET',url,_HOSTS,headers)
        if version.get('id') != cfg['version']:
            raise ValueError('未能在指定模型下核实采用的版本，尚未送出')
    issued = jobs.dispatch(root,episode,run,request,executor=job['executor'],payload_sha256=payload_sha,resume=retry)
    if not issued['send_now']:
        return jobs._job(jobs.list_jobs(root,episode),request,run)
    if cfg['provider'] == 'aws-nova':
        args = {'clientRequestToken':request,'modelId':cfg['model'],'modelInput':payload,
                'outputDataConfig':{'s3OutputDataConfig':{'s3Uri':cfg['s3_uri'],'bucketOwner':cfg['account']}}}
        with TemporaryDirectory() as temp:
            file = Path(temp)/'request.json'
            file.write_text(json.dumps(args), encoding='utf-8')
            data = _aws(cfg,'bedrock-runtime','start-async-invoke','--cli-input-json','file://'+str(file))
        arn = data.get('invocationArn','')
        rid = arn.rsplit('/',1)[-1]
        if arn != _arn(cfg,rid) or not re.fullmatch(r'[a-z0-9]{12}',rid):
            raise ValueError('AWS 回执与指定账号或区域不符，请对账原委托')
    else:
        body = {'input':payload}
        if 'version' in cfg:
            body['version'] = f'{cfg["model"]}:{cfg["version"]}'
            url = _REPLICATE+'/predictions'
        else:
            url = f'{_REPLICATE}/models/{cfg["model"]}/predictions'
        _,_,data = remote.call('POST',url,_HOSTS,headers,body)
        rid = data.get('id','')
        if (not isinstance(rid,str) or not re.fullmatch(r'[a-zA-Z0-9_-]+',rid)
                or 'model' in data and data['model'] != cfg['model']
                or 'version' in cfg and 'version' in data and data['version'] != cfg['version']):
            raise ValueError('平台没有返回有效订单编号，请对账原请求')
    return jobs._record_receipt(root,episode,run,request,'accepted',jobs._DIRECT_RECEIPT,rid,provider_response=True)


def _status(cfg,job,headers):
    _,rid = jobs._history(job)
    if not rid or job['status'] != 'accepted':
        raise ValueError('请先按原委托取得平台订单号；提交结果待核时请查平台历史并对账')
    if cfg['provider'] == 'aws-nova':
        arn = _arn(cfg,rid)
        data = _aws(cfg,'bedrock-runtime','get-async-invoke','--invocation-arn',arn)
        if (data.get('invocationArn') != arn or data.get('modelArn','').split('/')[-1] != cfg['model']
                or data.get('clientRequestToken') != job['request_id']):
            raise ValueError('平台回执的订单或模型与委托不符')
        status = {'InProgress':'processing','Completed':'succeeded','Failed':'failed'}.get(data.get('status'))
    else:
        _,_,data = remote.call('GET',f'{_REPLICATE}/predictions/{rid}',_HOSTS,headers)
        if data.get('id') != rid or data.get('model') != cfg['model'] or 'version' in cfg and data.get('version') != cfg['version']:
            raise ValueError('平台回执的订单或模型版本与委托不符')
        receipt = next(event for event in job['events'] if event['outcome'] == 'accepted')
        # 旧版自动接单没有单列来源，保留其固定的接口回执记录。
        direct = receipt.get('receipt_source') == 'provider_response' or receipt['evidence'] == jobs._DIRECT_RECEIPT
        if not direct and (not isinstance(data.get('input'),dict)
                           or media._fingerprint(data['input']) != job['events'][0]['payload_sha256']):
            raise ValueError('人工补登的订单无法核实与本次发送输入相同，请核对实际成品后走人工回收')
        status = data.get('status')
    if status not in ('starting','processing','succeeded','failed','canceled','aborted'):
        raise ValueError('平台返回未知状态，请人工核对该订单')
    return status, rid, data


def poll(root,episode,run,request,path):
    cfg,job = _load(root,episode,run,request,path)
    if job['status'] != 'accepted':
        return job
    status,_,_ = _status(cfg,job,_auth(cfg))
    if status in ('failed','canceled','aborted'):
        return jobs.reconcile(root,episode,run,request,'failed','平台订单状态 '+status)
    return {**job,'platform_status':status}


def _download(cfg,rid,data,target):
    if cfg['provider'] == 'aws-nova':
        bucket,_,prefix = cfg['s3_uri'][5:].partition('/')
        key = '/'.join(filter(None,(prefix.rstrip('/'),rid,'output.mp4')))
        _aws(cfg,'s3api','get-object','--bucket',bucket,'--key',key,'--expected-bucket-owner',cfg['account'],str(target))
    else:
        output = data.get('output')
        urls = output if isinstance(output,list) else [output]
        index = cfg.get('output_index',0)
        if (len(urls) != 1 and 'output_index' not in cfg) or index >= len(urls) or not isinstance(urls[index],str):
            raise ValueError('本模型输出须为文件地址；多项输出请在准备委托时明确 output_index')
        remote.download(urls[index],('replicate.delivery',),target,subdomains=True)


def _registered_output(root, episode, job, relative, asset, version, shot, cue):
    for item in media._ledger(root,episode)['assets']:
        if item['path'] != relative:
            continue
        if (item['source'] != 'generated' or not jobs._same_origin(item,job)
                or (item['id'],item['version']) != (asset,version)
                or (shot is not None and item.get('shot') != shot)
                or (cue is not None and item.get('cue') != cue)):
            raise ValueError('本订单的素材已登记，请沿用原编号、版本和对应镜头或声音')
        return item
    return None


def _download_receipt(request, remote_id, digest):
    return project._record_bytes({'request_id':request, 'remote_id':remote_id, 'sha256':digest})


def collect(root,episode,run,request,path,asset,version,*,shot=None,cue=None,collection_run=None):
    cfg,job = _load(root,episode,run,request,path)
    if job['status'] == 'recovered':
        return jobs.recover(root,episode,run,request,asset,version)
    if job['status'] != 'accepted':
        raise ValueError('请先取得实际接单回执，再查询和回收成品')
    rel = f'分集/{episode}/素材/生成/{request}/output.{cfg["extension"]}'
    proof = media._file(root, f'private/生成回收/{request}.yaml')
    item = _registered_output(root,episode,job,rel,asset,version,shot,cue)
    # 登记后中断时仅凭本次核实过的下载记录续办，手工放在同名路径的素材仍须对账。
    if item and proof.is_file() and proof.read_bytes() == _download_receipt(request,jobs._history(job)[1],item['sha256']):
        return jobs.recover(root,episode,run,request,asset,version)
    active = collection_run or run
    media._run(root,episode,active,'05')
    status,rid,data = _status(cfg,job,_auth(cfg))
    if status != 'succeeded':
        raise ValueError(f'该订单尚无可回收成品，当前状态为 {status}')
    dest = media._file(root,rel)
    dest.parent.mkdir(parents=True,exist_ok=True)
    with TemporaryDirectory(dir=dest.parent) as tmp:
        file = Path(tmp)/'output'
        _download(cfg,rid,data,file)
        if not file.is_file() or file.stat().st_size == 0:
            raise ValueError('平台返回的素材为空')
        with project.project_lock(root):
            latest = jobs._job(jobs.list_jobs(root,episode),request,run)
            if latest['status'] == 'recovered':
                return jobs._recover(root,episode,run,request,asset,version)
            if latest['status'] != 'accepted' or jobs._history(latest)[1] != rid:
                raise ValueError('下载期间订单状态已改动，请重新核对回执')
            item = _registered_output(root,episode,latest,rel,asset,version,shot,cue)
            digest = media._digest(file)
            if item and item['sha256'] != digest:
                raise ValueError('该订单的下载内容与先前登记的素材版本不同，请核对')
            origin = job['origin']
            if cfg['kind'] == 'voice':
                record = project.open_record(root,episode)
                entry = next(a for a in media._origin_history(record,origin) if a['sha256'] == origin['sha256'])
                lines = prompts.adopted_line_versions(root,episode,origin['task'],entry)
                if lines and len(lines) == 1:
                    origin = prompts.voice_origin(root,episode,origin['task'],next(iter(lines)),origin['sha256'])
            created = not dest.exists()
            if created:
                os.link(file,dest)
            elif digest != media._digest(dest):
                raise ValueError('同一平台订单已有内容不同的素材，请核对')
            try:
                proof.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                storage.atomic_write(proof, _download_receipt(request,rid,digest))
                if not item:
                    media._register(root,episode,active,asset,version,rel,'generated',shot,cue,origin,
                                    required_stream=jobs.output_stream(job),expected_sha256=digest)
            except (OSError, ValueError):
                # 保留先前存在的原件，以及素材索引已写入、仅回执尚未补齐的版本。
                if created and dest.exists() and dest.samefile(file):
                    if not any(item['path'] == rel for item in media._ledger(root,episode)['assets']):
                        dest.unlink()
                raise
            return jobs._recover(root,episode,run,request,asset,version)


def add_commands(group,leaf):
    for name,label in [('send','按本单授权向指定账号送出一次生成请求'),('poll','查询已接单请求的状态'),
                       ('collect','回收指定订单的实际输出并登记素材')]:
        cmd = leaf(group,name,label,episodes='required')
        cmd.add_argument('--run',required=True)
        cmd.add_argument('--request',required=True)
        cmd.add_argument('--adapter',required=True,type=Path)
        if name == 'send':
            cmd.add_argument('--resume',action='store_true',help='AWS 待回执时使用同一幂等编号恢复原请求')
        if name == 'collect':
            for field in ('asset','version'):
                cmd.add_argument('--'+field,required=True)
            for field in ('shot','cue','collection-run'):
                cmd.add_argument('--'+field)


def dispatch(args):
    params = (args.project,args.episode,args.run,args.request,args.adapter)
    if args.action == 'collect':
        return collect(*params,args.asset,args.version,shot=args.shot,cue=args.cue,collection_run=args.collection_run)
    if args.action == 'send':
        return send(*params,resume=args.resume)
    return poll(*params)
