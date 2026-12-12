"""在已答复的阶段中登记分项、依赖及实际交回的版本。"""
from . import project, stages


def needs_approval(run, item):
    return ('approval' not in item and any(d['kind'] == 'work' and d['object'] == item['id']
                                           for d in run.get('decisions', [])))


def _require_original(root, record, run, item):
    key, artifact = item['id'], item['artifact']
    if needs_approval(run,item):
        raise ValueError(f'请先由分项定稿人确认 {key} 交回的版本')
    actual = stages._artifact_record(root,artifact['path'],record.get('episode'),run['stage'],existing=True)
    if actual != artifact:
        raise ValueError(f'分项 {key} 的交回原件已变更，请恢复交回版本或另开一轮改稿')


def pending_handoffs(root, record):
    """只核对进行中的交回件。逐项列出阻塞源，避免沿依赖链重复报告。"""
    for run in record['stage_runs']:
        if run['status'] != '进行中':
            continue
        for item in run.get('work_items', []):
            if item['status'] != 'done':
                continue
            try:
                _require_original(root,record,run,item)
            except (OSError,ValueError) as exc:
                yield {'episode':record.get('episode'), 'run_id':run['run_id'], 'task':item['id'],
                       'path':item['artifact']['path'], 'reason':str(exc)}


def require_handoffs(root, record, run, known, keys):
    """下游实际使用和整轮交付时，核对全部依赖的交回版本。"""
    pending = list(keys)
    checked = set()
    while pending:
        key = pending.pop()
        if key in checked:
            continue
        item = known[key]
        if item['status'] != 'done':
            raise ValueError(f'依赖分项 {key} 尚未交回')
        artifact = item['artifact']
        stages.require_review_clear(record,artifact['sha256'])
        _require_original(root,record,run,item)
        checked.add(key)
        pending.extend(item['after'])


def validate(run, episode):
    agreements = [run, *(r['previous'] for r in run.get('revisions',[]))]
    def allowed(actor):
        return any(a['mode'] in ('collaborative',actor) for a in agreements)
    known = {}
    for item in run.get('work_items', []):
        if not run.get('user_reply') or item['id'] in known:
            raise ValueError('分项需要本轮真实答复和独立编号')
        owner = item['owner']
        if not allowed(owner):
            raise ValueError('分项负责人未在本轮分工中获准')
        for transfer in reversed(item.get('transfers',[])):
            if transfer['owner'] != owner or owner == transfer['previous'] or not allowed(transfer['previous']):
                raise ValueError('分项交接记录与实际负责人不符')
            owner = transfer['previous']
        deps = item['after']
        if any(ref not in known for ref in deps):
            raise ValueError('分项依赖须指向先登记的同轮事项')
        if item['status'] != 'waiting' and any(known[ref]['status'] != 'done' for ref in deps):
            raise ValueError('依赖材料尚未交回，本项暂不能开工')
        if item['status'] == 'done':
            stages._check_artifact_path(item['artifact']['path'],episode)
        elif run['status'] == '已完成':
            raise ValueError('本轮还有尚未交回的分项')
        approval = item.get('approval')
        if run['status'] == '已完成' and needs_approval(run,item):
            raise ValueError('完成轮次前须由分项定稿人确认实际版本')
        if approval and (item['status'] != 'done' or approval['sha256'] != item['artifact']['sha256']
                         or not stages.decision_matches(run, 'work', item['id'], approval['decided_by'],
                                                        approval.get('decision_ref'))):
            raise ValueError('分项定稿须对应实际交回的版本和当时的分工')
        known[item['id']] = item
    return known


def _bind(run, kind, key, actor, decided_by, reply):
    if run['mode'] != 'collaborative' or not reply or not reply.strip():
        raise ValueError('分项定稿须在已答复的协作轮次中登记实际答复')
    row = {'kind': kind, 'object': key, 'owner': actor, 'final_decider': decided_by,
           'reply': reply, 'revision': len(run.get('revisions', []))}
    rows = run.setdefault('decisions', [])
    ref = stages.decision_fields(run, kind, key).get('decision_ref')
    if not ref or rows[ref - 1] != row:
        rows.append(row)
    return row


def update(root,episode,run_id,action,key,actor,*,description=None,after=None,artifact=None,reply=None,
           kind=None,decided_by=None):
    def edit(record):
        run = stages._find_run(record,run_id)
        if run['status'] != '进行中' or run['mode'] not in ('collaborative',actor):
            raise ValueError('须先答复本轮开场并按实际分工操作')
        known = validate(run,episode)
        item = known.get(key)
        if action == 'decide':
            if kind == 'work' and (not item or item['owner'] != actor or 'approval' in item):
                raise ValueError('请先登记普通分项并确认负责人，已定稿的分项请保留原记录')
            return _bind(run, kind, key, actor, decided_by, reply)
        if action == 'assign':
            terms = {'id':key,'owner':actor,'description':description,'after':after or []}
            if item and any(item[k] != val for k,val in terms.items()):
                raise ValueError('本轮已有同号其他约定，请核对原分项')
            if not item:
                item = {**terms,'status':'waiting'}
                run.setdefault('work_items',[]).append(item)
        elif not item:
            raise ValueError('本轮没有该分项')
        elif action == 'transfer':
            if item['status'] == 'done' or not reply or not reply.strip():
                raise ValueError('交接未完成分项须记录本次实际答复')
            if item['owner'] != actor:
                item.setdefault('transfers',[]).append({'previous':item['owner'],'owner':actor,'reply':reply})
                item['owner'] = actor
                if stages.decision_fields(run, 'work', key):
                    _bind(run, 'work', key, actor, stages.decider_for(run, 'work', key), reply)
        elif action == 'approve':
            if item['status'] != 'done' or actor != stages.decider_for(run, 'work', key):
                raise ValueError('请由约定的分项定稿人确认已交回的原件')
            require_handoffs(root,record,run,known,item['after'])
            receipt = stages._artifact_record(root, artifact, episode, run['stage'])
            if receipt != item['artifact']:
                raise ValueError('请核对与分项实际交回相符的原件及版本')
            stages.require_review_clear(record, receipt['sha256'])
            if episode and run['stage'] in ('07', '08', '09'):
                from . import delivery
                delivery.verify_finish(root, record, run, receipt, run['final_decider'], finishing=False)
            approval = {'decided_by':actor, 'sha256':receipt['sha256'], **stages.decision_fields(run,'work',key)}
            if item.get('approval', approval) != approval:
                raise ValueError('该分项已有定稿记录，请保留原件')
            item['approval'] = approval
        elif action in ('start','finish'):
            if actor != item['owner']:
                raise ValueError('请由约定负责人交回，分工变化时先登记交接')
            if item['status'] != 'done':
                require_handoffs(root,record,run,known,item['after'])
                item['status'] = 'active'
            if action == 'finish':
                receipt = stages._artifact_record(root,artifact,episode,run['stage'])
                if item.get('artifact',receipt) != receipt:
                    raise ValueError('该分项已有其他交回版本；改稿请另建分项')
                item.update(status='done',artifact=receipt)
        else:
            raise ValueError('未知的分项操作')
        validate(run,episode)
        return item
    return project.edit_record(root,episode,edit)


def add_commands(top,leaf):
    group = top.add_parser('work',help='在本轮约定下拆分工作、跟踪依赖和交接').add_subparsers(dest='action',required=True)
    decide = leaf(group, 'decide', '按本轮实际答复约定具体对象的负责人和定稿人')
    decide.add_argument('--run', required=True)
    kinds = {'work', *(k for group_kinds in stages._OBJECT_KINDS.values() for k in group_kinds)}
    decide.add_argument('--kind', required=True, choices=sorted(kinds))
    decide.add_argument('--object', dest='id', required=True)
    decide.add_argument('--actor', required=True, choices=('human','ai'))
    decide.add_argument('--decided-by', required=True, choices=('human','ai'))
    decide.add_argument('--reply', required=True)
    for action,desc in [('assign','登记分项负责人和依赖'),('start','领取材料已齐的分项'),
                        ('finish','交回分项实际版本'),('approve','确认普通分项交回的实际版本'),
                        ('transfer','按实际答复交接未完成分项')]:
        cmd = leaf(group,action,desc)
        for key in ('run','id'):
            cmd.add_argument('--'+key,required=True)
        cmd.add_argument('--actor',choices=('human','ai'),required=True)
        if action == 'assign':
            cmd.add_argument('--description',required=True)
            cmd.add_argument('--after',action='append',default=[])
        if action in ('finish','approve'):
            cmd.add_argument('--artifact',required=True)
        if action == 'transfer':
            cmd.add_argument('--reply',required=True)


def dispatch(args):
    return update(args.project,args.episode,args.run,args.action,args.id,args.actor,
                  **{k:getattr(args,k) for k in ('description','after','artifact','reply','kind','decided_by') if hasattr(args,k)})
