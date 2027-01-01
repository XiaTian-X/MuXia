import argparse
import json
from pathlib import Path
import sys


class UsageError(ValueError):
    pass


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise UsageError(f"{message}。使用 {self.prog} --help 查看用法。")


def _leaf(sub, name, help_text, *, episodes="optional"):
    parser = sub.add_parser(name, help=help_text, description=help_text)
    parser.add_argument("project", type=Path, help="作品根目录")
    if episodes != "none":
        parser.add_argument("--episode", required=episodes == "required", help="分集编号，例如 EP01")
    parser.add_argument("--json", action="store_true", help="返回结构化结果")
    return parser


def _parser():
    parser = Parser(prog="muxia", description="幕夏 MùXià 视频创作工作台")
    top = parser.add_subparsers(dest="command", required=True)
    from . import asset_review, generation, manuscript, publish, special_cli, subtitles, work_items
    from . import library, review
    library.add_commands(top, _leaf)
    review.add_commands(top, _leaf)
    special_cli.add_commands(top, _leaf)
    publish.add_commands(top, _leaf)
    work_items.add_commands(top, _leaf)
    subtitles.add_commands(top, _leaf)
    manuscript.add_commands(top, _leaf)
    new = _leaf(top, "init", "在新目录建立作品骨架", episodes="none")
    new.add_argument("--kind", choices=("series","single"), help="已选个人专项默认时明确系列或独立短片")
    diff = _leaf(top, "diff", "对比工单原件与当前草稿或另一份导出稿", episodes="required")
    diff.add_argument("--kind", choices=("image","video","music","voice"), required=True)
    diff.add_argument("--task", required=True)
    diff.add_argument("--from-sha256", help="基础工单摘要，默认取最近采用稿")
    diff.add_argument("--to-sha256", help="另一个导出版本，默认取当前草稿")
    migration = top.add_parser("migrate", help="预览并导入 v1 作品").add_subparsers(dest="action", required=True)
    from . import legacy_transfer
    legacy_transfer.add_commands(migration)
    for name, help_text in (("plan", "只读列出迁移范围和冲突"), ("apply", "建立或核对迁移副本"),
                            ("relink", "旧作品搬家后按相同来源摘要重新关联")):
        command = migration.add_parser(name, help=help_text)
        if name == "plan":
            command.add_argument("--diff",action="store_true",help="在本机展示冲突文件两边的改词")
        command.add_argument("source", type=Path)
        command.add_argument("destination", type=Path)
        command.add_argument("--json", action="store_true")
    ep = top.add_parser("episode", help="管理分集").add_subparsers(dest="action", required=True)
    _leaf(ep, "add", "新增一个分集", episodes="required")
    _leaf(ep, "identity", "核对一集的永久编号、展示号和本机位置", episodes="required")
    plan = _leaf(ep, "identity-plan", "只读预览分集登记、调序或位置重绑", episodes="none")
    plan.add_argument("--labels", type=Path, help="全部实际集号到展示号的 YAML 映射")
    plan.add_argument("--rebind", action="store_true", help="核实是原集后，预览重绑本机目录")
    apply = _leaf(ep, "identity-apply", "按已核对的完整预览确认分集身份", episodes="none")
    apply.add_argument("--ticket", required=True, type=Path, help="identity-plan 输出的预览文件")
    _leaf(top, "status", "读取当前范围的阶段分工和待办")
    _leaf(top, "check", "只读校验作品和分集记录")
    record = top.add_parser("record", help="交接作品记录包").add_subparsers(dest="action", required=True)
    _leaf(record, "pack", "在作品内导出本轮可携带的记录", episodes="none")
    restore = _leaf(record, "restore", "在新目录恢复作品记录包", episodes="none")
    restore.add_argument("--archive", required=True, type=Path, help="待恢复的作品记录 ZIP")
    jobs = top.add_parser("job", help="准备、送出与回收平台生成委托").add_subparsers(dest="action", required=True)
    generation.add_commands(jobs, _leaf)
    _leaf(jobs, "list", "读取本集生成交接状态", episodes="required")
    request = _leaf(jobs, "prepare", "根据实际授权保存一次生成委托", episodes="required")
    for field in ("task", "sha256", "platform", "entry", "authorization", "run"):
        request.add_argument("--" + field, required=True)
    request.add_argument("--budget", help="公开预算备注。仅填此项时可先准备，实际送出须明确限次或金额")
    request.add_argument("--grant", help="作品内共用的授权编号，默认按同份授权原话累计")
    request.add_argument("--expires-at", help="带时区的授权截止时间")
    scope = request.add_mutually_exclusive_group()
    scope.add_argument("--count-only", action="store_true", help="创作者明确只限制提交次数")
    scope.add_argument("--limit", help="本份授权的总金额上限，使用十进制字符串")
    request.add_argument("--unit", help="授权的计费单位，如 CNY 或积分")
    request.add_argument("--kind", required=True, choices=("image", "video", "music", "voice"))
    request.add_argument("--operation", required=True, choices=("generate", "upload_and_generate"))
    request.add_argument("--adapter", type=Path, help="本机生成适配配置，用于锁定账号、模型和具体入口")
    request.add_argument("--key", default="K01", help="本次委托的去重编号")
    request.add_argument("--max-requests", type=int, default=1, help="本份实际授权允许的平台委托次数")
    dispatch = _leaf(jobs, "dispatch", "在手动提交前持久化本次交接", episodes="required")
    cancel = _leaf(jobs, "cancel", "撤回本机尚未送出的单条委托", episodes="required")
    cancel.add_argument("--grant-wide", action="store_true", help="撤回同份授权跨集剩余额度，保留已送订单供对账")
    quote = _leaf(jobs, "quote", "为未送出的金额授权核对单次费用上界", episodes="required")
    for command in (request, quote):
        command.add_argument("--ceiling", required=command is quote, help="可核实的单次费用上界")
        command.add_argument("--basis", required=command is quote, help="本机保存的核价依据")
    settle = _leaf(jobs, "settle", "凭平台账单登记实扣并结清预留", episodes="required")
    for field in ("actual", "unit", "evidence"):
        settle.add_argument("--" + field, required=True)
    reconcile = _leaf(jobs, "reconcile", "对照平台实际状态登记结果", episodes="required")
    reconcile.add_argument("--outcome", required=True, choices=("unknown", "accepted", "failed"))
    reconcile.add_argument("--evidence", required=True)
    reconcile.add_argument("--remote-id")
    recover = _leaf(jobs, "recover", "核对已登记的实际生成素材", episodes="required")
    recover.add_argument("--asset", required=True)
    recover.add_argument("--version", required=True)
    for action in (dispatch, reconcile, recover, cancel, quote, settle):
        action.add_argument("--request", required=True)
        action.add_argument("--run", required=True)
    for group, label in (("voice", "语音"), ("creative", "图像、视频或音乐")):
        actions = top.add_parser(group, help=f"登记{label}工单的采用版本").add_subparsers(dest="action", required=True)
        adopt = _leaf(actions, "adopt", f"采用本轮已核对的{label}工单", episodes="required")
        adopt.add_argument("--task", required=True, help="本集任务编号")
        adopt.add_argument("--run", required=True)
        adopt.add_argument("--sha256", required=True, help="导出结果中的完整工单摘要")
        adopt.add_argument("--decided-by", choices=("human", "ai"), required=True)
        if group == "voice":
            read = _leaf(actions, "synthesize", "使用指定 macOS 本机声音试读一句已采用的通用稿", episodes="required")
            for field in ("run", "task", "line", "sha256", "voice-name"):
                read.add_argument("--" + field, required=True)
    notes = top.add_parser("note", help="登记与合并现场批注").add_subparsers(dest="action", required=True)
    _leaf(notes, "list", "查看本集批注", episodes="required")
    add = _leaf(notes, "add", "登记原批注和提议的新值", episodes="required")
    for field in ("sheet", "id", "object", "field", "value", "comment"):
        add.add_argument("--" + field, required=True)
    add.add_argument("--target", choices=("shot", "line"), required=True)
    insert = _leaf(notes, "insert-line", "登记新增台词，分别交剧本和分镜轮次确认", episodes="required")
    for field in ("sheet", "id", "shot", "line", "speaker", "text", "comment"):
        insert.add_argument("--" + field, required=True)
    position = insert.add_mutually_exclusive_group(required=True)
    position.add_argument("--after-line", help="本镜中已有的台词编号")
    position.add_argument("--after-row", type=int, help="剧本物理行号，0 表示开头")
    apply_note = _leaf(notes, "apply", "在本轮授权下合并一项批注", episodes="required")
    apply_note.add_argument("--id", required=True)
    apply_note.add_argument("--run", required=True)
    apply_note.add_argument("--decided-by", choices=("human", "ai"), required=True)
    materials = top.add_parser("media", help="登记与选用实际素材").add_subparsers(dest="action", required=True)
    mount = _leaf(materials, "bind-root", "核对并重连本机外置素材目录", episodes="none")
    mount_scope = mount.add_mutually_exclusive_group(required=True)
    mount_scope.add_argument("--episode", help="将本集素材映射到外置目录")
    mount_scope.add_argument("--shared", action="store_true", help="映射作品的共享素材")
    mount_action = mount.add_mutually_exclusive_group(required=True)
    mount_action.add_argument("--directory", type=Path, help="新的物理素材目录")
    mount_action.add_argument("--clear", action="store_true", help="解除此范围的本机目录绑定")
    mount.add_argument("--prefix", help="只绑定素材根下的指定子目录")
    register = _leaf(materials, "register", "登记素材流、版本、路径和内容摘要", episodes="required")
    register.add_argument("--path", required=True, help="素材在作品内的相对路径")
    register.add_argument("--source", required=True, choices=("capture", "recording", "generated", "library", "composite"))
    register.add_argument("--layers", type=Path, help="合成素材的输入层 YAML 列表")
    register.add_argument("--shot")
    register.add_argument("--cue")
    register.add_argument("--prompt-kind", choices=("image", "video", "music", "voice"))
    register.add_argument("--prompt-task")
    register.add_argument("--prompt-sha256")
    register.add_argument("--prompt-line", help="实际录音对应的已采用台词编号")
    select = _leaf(materials, "select", "采用某镜头或声音的指定版本", episodes="required")
    select.add_argument("--role", required=True, choices=("picture", "sound"))
    select.add_argument("--object", required=True)
    select.add_argument("--decided-by", required=True, choices=("human", "ai"))
    for action in (register, select):
        for field in ("asset", "version", "run"):
            action.add_argument("--" + field, required=True)
    asset_review.add_commands(materials, notes, _leaf)
    edit = top.add_parser("edit", help="交接和回收多轨剪辑表").add_subparsers(dest="action", required=True)
    from . import timeline
    timeline.add_commands(edit, _leaf)
    cut_sheet = _leaf(edit, "handoff", "导出基于当前剪辑和选条的手剪副本", episodes="required")
    cut_sheet.add_argument("--run", required=True)
    cut_sheet.add_argument("--fps", type=int, help="可附整数帧率的非丢帧人读时间码")
    receive = _leaf(edit, "receive", "核对并采用手剪副本", episodes="required")
    receive.add_argument("--run", required=True)
    receive.add_argument("--file", required=True, type=Path)
    receive.add_argument("--decided-by", required=True, choices=("human", "ai"))
    render = _leaf(edit, "render", "用 FFmpeg 从当前剪辑表导出本地粗剪", episodes="required")
    render.add_argument("--run", required=True)
    render.add_argument("--width", type=int, default=1280)
    render.add_argument("--height", type=int, default=720)
    render.add_argument("--subtitles", action="store_true", help="加入已核对的可切换字幕轨")
    render.add_argument("--fps", type=int, default=25)
    delivery = top.add_parser("delivery", help="审查实际成片、准备渠道材料及复盘").add_subparsers(dest="action", required=True)
    review = _leaf(delivery, "review", "登记具体版本的实际审查证据", episodes="required")
    for field in ("version", "path", "picture-evidence", "sound-evidence"):
        review.add_argument("--" + field, required=True)
    review.add_argument("--reviewer", choices=("human", "ai"), required=True)
    review.add_argument("--reviewer-name")
    review.add_argument("--verdict", choices=("approve", "revise", "pending"), required=True)
    review.add_argument("--silent", action="store_true", help="作品选择静音")
    review.add_argument("--edit-note", help="外部手剪成片的来源和剪辑说明")
    review.add_argument("--handoff", help="声称沿用本地手剪时，给出最终确认且含选段的交接原件路径")
    prepare = _leaf(delivery, "prepare", "准备与已审版本一致的本地渠道材料", episodes="required")
    for field in ("review", "channel", "title", "description"):
        prepare.add_argument("--" + field, required=True)
    for field in ("cover", "required-signer", "signoff", "rights-evidence", "disclosure"):
        prepare.add_argument("--" + field)
    prepare.add_argument("--rights-required", action="store_true")
    published = _leaf(delivery, "receipt", "登记已经发生的手工发布回执", episodes="required")
    published.add_argument("--package", required=True)
    published.add_argument("--receipt", required=True)
    retrospective = _leaf(delivery, "retrospect", "根据实际回执和观察登记复盘", episodes="required")
    basis = retrospective.add_mutually_exclusive_group(required=True)
    for field in ("publication","review","basis-run"):
        basis.add_argument("--" + field)
    retrospective.add_argument("--costs",type=Path,help="逐项实际成本 YAML，含 item、amount、unit、source")
    retrospective.add_argument("--hypothesis")
    retrospective.add_argument("--lesson",help="已经同意写入系列设定的一条经验")
    for field in ("source", "observation", "next-step"):
        retrospective.add_argument("--" + field, required=True)
    for action in (review, prepare, published, retrospective):
        action.add_argument("--run", required=True)
        action.add_argument("--decided-by", required=True, choices=("human", "ai"))
    stage = top.add_parser("stage", help="约定和交接阶段工作").add_subparsers(dest="action", required=True)
    change = _leaf(stage, "rescope", "交付范围变化时保存旧轮次，按新约定重新开场")
    for field in ("run","deliverable","reply"):
        change.add_argument("--"+field,required=True)
    opening = _leaf(stage, "open", "开启或恢复本阶段，先提问再开工")
    opening.add_argument("--stage", required=True, help="01 至 09")
    opening.add_argument("--new-round", action="store_true", help="已结束的阶段重新开工")
    for action, label in [("answer", "登记创作者对本轮的实际答复"), ("revise", "修订进行中轮次的分工")]:
        answer = _leaf(stage, action, label)
        answer.add_argument("--run", required=True)
        answer.add_argument("--mode", choices=("human", "collaborative", "ai"), required=True)
        answer.add_argument("--reply", required=True, help="创作者的实际答复")
        answer.add_argument("--human-work", help="人工负责的内容")
        answer.add_argument("--ai-work", help="AI 负责的内容")
        answer.add_argument("--final-decider", choices=("human", "ai"))
        answer.add_argument("--handoff", help="约定的交接点")
    inspect = _leaf(stage, "review", "记录当前阶段对具体版本的审查或原稿登记")
    for field in ("run","artifact","object","evidence"):
        inspect.add_argument("--"+field,required=True)
    inspect.add_argument("--reviewer",choices=("human","ai"),required=True)
    inspect.add_argument("--verdict",choices=("registered","approve","pending","revise"),required=True)
    finish = _leaf(stage, "finish", "登记本轮实际产物及定稿者")
    finish.add_argument("--run", required=True)
    finish.add_argument("--artifact", required=True, help="相对作品根的实际产物路径")
    finish.add_argument("--decided-by", choices=("human", "ai"), required=True)
    for action, label in [("pause", "暂缓本轮"), ("resume", "恢复已暂缓的同一轮")]:
        _leaf(stage, action, label).add_argument("--run", required=True)
    export = _leaf(top, "export", "从本轮约定生成可批注的工作单")
    export.add_argument("--kind", choices=("brief", "storyboard", "shooting", "voice", "creative"), required=True)
    export.add_argument("--run", required=True)
    export.add_argument("--task", help="创作或语音工单的任务编号")
    return parser


def _dispatch(args):
    from . import project, stages, views

    if args.command == "library":
        from . import library
        return library.dispatch(args)
    if args.command == "review":
        from . import review
        return review.dispatch(args)
    if args.command == "publish":
        from . import publish
        return publish.dispatch(args)
    if args.command == "work":
        from . import work_items
        return work_items.dispatch(args)
    if args.command == "subtitle":
        from . import subtitles
        return subtitles.dispatch(args)
    if (args.command == "media" and args.action in ("select", "review", "reviews")
            or args.command == "note" and args.action in ("take","merge-take")):
        from . import asset_review
        return asset_review.dispatch(args)
    if args.command == "script":
        from . import manuscript
        return manuscript.dispatch(args)
    if args.command == "diff":
        from . import changes
        return changes.compare(args.project,args.episode,args.kind,args.task,args.from_sha256,args.to_sha256)
    if args.command == "migrate":
        from . import legacy, legacy_transfer
        if args.action in ("catalog","transfer"):
            return legacy_transfer.dispatch(args)
        if args.action == "plan":
            return legacy.plan_migration(args.source,args.destination,show_diff=args.diff)
        handler = {"apply": legacy.apply_migration, "relink": legacy.relink_migration}[args.action]
        return handler(args.source, args.destination)
    root = args.project
    if args.command == "special":
        from . import special_cli
        return special_cli.dispatch(args)
    if args.command == "init":
        return project.init_project(root, kind=args.kind)
    if args.command == "record":
        from . import record_pack

        if args.action == "pack":
            return record_pack.pack_project(root)
        return record_pack.restore_project(root, args.archive)
    if args.command == "episode":
        from . import identity, storage
        if args.action == "add":
            return project.add_episode(root, args.episode)
        if args.action == "identity":
            return identity.current(root, args.episode)
        if args.action == "identity-plan":
            labels = storage.read_yaml(args.labels) if args.labels else None
            if args.labels and labels is None:
                raise UsageError("展示号文件为空，请填写完整映射或省略 --labels")
            return identity.plan(root, labels, rebind=args.rebind)
        ticket = storage.read_yaml(args.ticket)
        if isinstance(ticket, dict) and ticket.get("api_version") == 1 and ticket.get("status") == "ok":
            ticket = ticket.get("data")
        return identity.apply(root, ticket)
    episode = args.episode
    if args.command == "job":
        from . import jobs
        if args.action == "list":
            return jobs.describe(root, episode)
        if args.action == "prepare":
            return jobs.prepare(root, episode, args.run, args.kind, args.task, args.sha256, args.platform, args.entry,
                                args.operation, args.budget, args.authorization, key=args.key, max_requests=args.max_requests,
                                adapter=args.adapter, grant=args.grant, expires_at=args.expires_at, count_only=args.count_only,
                                limit=args.limit, unit=args.unit, ceiling=args.ceiling, basis=args.basis)
        if args.action == "cancel":
            return jobs.cancel(root, episode, args.run, args.request, grant_wide=args.grant_wide)
        if args.action == "quote":
            return jobs.quote(root, episode, args.run, args.request, args.ceiling, args.basis)
        if args.action == "settle":
            return jobs.settle(root, episode, args.run, args.request, args.actual, args.unit, args.evidence)
        if args.action in ("send","poll","collect"):
            from . import generation
            return generation.dispatch(args)
        if args.action == "dispatch":
            return jobs.dispatch(root, episode, args.run, args.request)
        if args.action == "reconcile":
            return jobs.reconcile(root, episode, args.run, args.request, args.outcome, args.evidence, remote_id=args.remote_id)
        return jobs.recover(root, episode, args.run, args.request, args.asset, args.version)
    if args.command == "status":
        from . import identity, special
        result = project.open_record(root, episode)
        if overview := identity.overview(root, episode):
            result["episode_identity"] = overview
        if episode and (topics := special.discover(root,episode)):
            args.discovered_topics = topics
            result.setdefault("special_reviews",topics)
        return result
    if args.command == "check":
        return project.check_project(root, episode)
    if args.command == "export":
        if args.kind == "creative":
            from . import creative
            if not (episode and args.task):
                raise UsageError("图像、视频或音乐工单需要 --episode 和 --task")
            return creative.export_sheet(root, episode, args.run, args.task)
        return views.export_sheet(root, args.run, args.kind, episode, task_id=args.task)
    if args.command == "creative":
        from . import creative
        return creative.adopt(root, episode, args.run, args.task, args.sha256, args.decided_by)
    if args.command == "note":
        from . import field_notes
        if args.action == "insert-line":
            from . import new_lines
            return new_lines.add(root, episode, args.sheet, args.id, args.shot, args.line, args.speaker,
                                 args.text, args.comment, after_line=args.after_line, after_row=args.after_row)
        if args.action == "list":
            return field_notes.list_notes(root, episode)
        if args.action == "apply":
            return field_notes.apply_note(root, episode, args.id, args.run, args.decided_by)
        return field_notes.add_note(root, episode, args.sheet, args.id, args.target, args.object,
                                    args.field, args.value, args.comment)
    if args.command == "media":
        if args.action == "bind-root":
            from . import media_roots
            return media_roots.bind_root(root, episode, args.directory, shared=args.shared,
                                         prefix=args.prefix, clear=args.clear)
        from . import media
        origin = None
        if any((args.prompt_kind, args.prompt_task, args.prompt_sha256)):
            if not all((args.prompt_kind, args.prompt_task, args.prompt_sha256)):
                raise UsageError("记录提示词来源需要种类、任务编号和完整采用稿摘要")
            origin = {"kind": args.prompt_kind, "task": args.prompt_task, "sha256": args.prompt_sha256}
        if args.prompt_line:
            if not origin or origin["kind"] != "voice":
                raise UsageError("逐句录音来源须同时给出语音任务和已采用工单摘要")
            from . import prompts
            origin = prompts.voice_origin(root, episode, args.prompt_task, args.prompt_line, args.prompt_sha256)
        from . import storage
        layers = storage.read_yaml(args.layers) if args.layers is not None else None
        return media.register(root, episode, args.run, args.asset, args.version, args.path, args.source,
                              args.shot, args.cue, origin, layers=layers)
    if args.command == "edit":
        from . import media
        if args.action in ("draft", "retime"):
            from . import timeline
            return timeline.dispatch(args)
        if args.action == "handoff":
            return media.handoff(root, episode, args.run, fps=args.fps)
        if args.action == "render":
            from .render import roughcut
            return roughcut(root, episode, args.run, args.width, args.height, args.fps, with_subtitles=args.subtitles)
        return media.receive(root, episode, args.run, args.file, args.decided_by)
    if args.command == "delivery":
        from . import delivery
        if args.action == "review":
            return delivery.review(root, episode, args.run, args.version, args.path, args.reviewer, args.decided_by,
                                   args.verdict, args.picture_evidence, args.sound_evidence, silent=args.silent,
                                   edit_note=args.edit_note, reviewer_name=args.reviewer_name, handoff=args.handoff)
        if args.action == "prepare":
            return delivery.prepare(root, episode, args.run, args.review, args.channel, args.title, args.description,
                                    args.decided_by, cover=args.cover, required_signer=args.required_signer,
                                    signoff=args.signoff, rights_required=args.rights_required, rights_evidence=args.rights_evidence, disclosure=args.disclosure)
        if args.action == "receipt":
            return delivery.record_publication(root, episode, args.run, args.package, args.receipt, args.decided_by)
        from . import storage
        return delivery.retrospect(root, episode, args.run, args.publication, args.source, args.observation,
                                   args.next_step, args.decided_by, review_id=args.review, basis_run=args.basis_run,
                                   costs=storage.read_yaml(args.costs) if args.costs else None,
                                   hypothesis=args.hypothesis, lesson=args.lesson)
    if args.command == "voice":
        if args.action == "synthesize":
            from . import speech
            return speech.synthesize(root, episode, args.run, args.task, args.line, args.sha256, args.voice_name)
        return stages.adopt_voice(root, episode, args.run, args.task, args.sha256, args.decided_by)
    if args.action == "rescope":
        return stages.rescope(root,args.run,episode,args.deliverable,args.reply)
    if args.action == "open":
        return stages.open_stage(root, args.stage, episode, args.new_round)
    if args.action == "review":
        return stages.review_artifact(root,args.episode,args.run,args.artifact,args.object,args.reviewer,args.verdict,args.evidence)
    if args.action == "finish":
        return stages.finish_stage(root, args.run, args.artifact, episode, args.decided_by)
    if args.action == "pause":
        return stages.pause_stage(root, args.run, episode)
    if args.action == "resume":
        return stages.resume_stage(root, args.run, episode)
    handler = stages.answer_stage if args.action == "answer" else stages.revise_stage
    return handler(root, args.run, args.mode, args.reply, episode,
                   args.human_work, args.ai_work, args.final_decider, args.handoff)


def _show_run(run):
    print(f'{run["scope"]} · 阶段 {run["stage"]} · {run["run_id"]} · {run["status"]}')
    if run["status"] == "待答":
        print(run["question"])
        if run.get("review_focus"):
            print("交接时核对 " + run["review_focus"])
        if run.get("missing_fields"):
            print("还需明确 " + "、".join(run["missing_fields"]))
    elif run.get("continued_as"):
        print("范围已变更，续作轮次 " + run["continued_as"])
    elif run["status"] == "已完成":
        print("已登记 " + run["artifact"]["path"])
    elif run["status"] == "进行中":
        print("本轮约定 " + run["user_reply"])
        from . import stages
        for index, item in enumerate(run.get("decisions", []),1):
            ref = stages.decision_fields(run,item["kind"],item["object"])
            if ref.get("decision_ref") == index:
                print(f'  {item["kind"]} · {item["object"]} · {item["owner"]} 负责 · {item["final_decider"]} 定稿')
        for work in run.get("work_items", []):
            print(f'  {work["id"]} · {work["owner"]} · {work["status"]} · {work["description"]}')


def _show(command, data):
    if command == "library":
        from . import library
        return library.show(data)
    if command == "special":
        from . import special_cli
        return special_cli.show(data)
    if command == "migrate" and "preview_sha256" in data:
        print(json.dumps(data,ensure_ascii=False,indent=2))
        return
    if command == "diff":
        print(data["diff"] or "两版工单显示的内容相同。")
        if data["source_changed"]:
            print("创作依据已变化，请核对引用、设置和原稿。")
        return
    if command == "migrate" and any("diff" in row for row in data.get("changes", [])):
        print(json.dumps({**data,"changes":[{k:v for k,v in row.items() if k != "diff"}
                                           for row in data["changes"]]},ensure_ascii=False,indent=2))
        for row in data["changes"]:
            if "diff" in row:
                print(row["diff"] or f'{row["target"]} 的可见文字相同，请核对文件状态或编码。')
        return
    if "path" in data:
        print("文件 " + data["path"])
        if command == "review":
            print("清单 SHA-256 " + data["manifest_sha256"])
            print(data["notice"])
        if command == "delivery":
            if "binding" in data:
                labels = {"roughcut": "幕夏粗剪", "handoff": "手剪交接版", "independent": "外部独立版"}
                print("成片来源 · " + labels[data["binding"]])
            for key in ("id", "status", "verdict", "pending"):
                if key in data:
                    print(f"{key} · {data[key]}")
        if "ready" in data:
            print("可供定稿" if data["ready"] else "平台稿待适配或重新核对")
            if "basis_sha256" in data:
                print("输入依据 " + data["basis_sha256"])
            print("工单摘要 " + data["sha256"])
    elif {"run_id", "scope", "stage", "status"}.issubset(data):
        _show_run(data)
    elif command == "check":
        print("作品结构检查通过。")
        for item in data.get("pending", []):
            affected = item.get("task") or "、".join(item.get("line_ids", []))
            print(f'待核 {item.get("episode") or "项目"} · {affected or item.get("path", "记录")} · {item["reason"]}')
    elif command == "record" and "project_id" in data:
        print("已恢复作品 " + data["project_id"])
    elif "stage_runs" in data:
        print(data.get("episode") or data.get("title", "作品"))
        labels = {"bound":"已核对", "needs_rebind":"待重绑", "missing":"原集缺失", "unregistered":"待补号"}
        for slot, row in data.get("episode_identity", {}).get("episodes", {}).items():
            print(f'目录 {slot} · 展示 {row.get("label", "未登记")} · {labels[row["status"]]}')
        if not data["stage_runs"]:
            print("此范围尚未开启阶段。")
        for run in data["stage_runs"]:
            _show_run(run)
    else:
        print(json.dumps(data, ensure_ascii=False, indent=2))
    if command == "record":
        if data.get("notice"):
            print(data["notice"])
        for check in data.get("artifact_checks", []):
            if check["status"] != "matched":
                print(f'{check["scope"]} {check["run_id"]} · {check["status"]} · {check["path"]}')
        for item in data.get("companions", []):
            digest = ' · ' + item['sha256'] if 'sha256' in item else ''
            print(f'另带 · {item["purpose"]} · {item["path"]}{digest}')


def main(argv=None):
    if sys.platform == "win32":
        for stream in (sys.stdout, sys.stderr):
            if hasattr(stream, "reconfigure"):
                stream.reconfigure(encoding="utf-8")
    arguments = sys.argv[1:] if argv is None else argv
    try:
        args = _parser().parse_args(arguments)
        data = _dispatch(args)
    except (OSError, ValueError, ImportError) as exc:
        code = "record_error"
        detail = str(exc)
        if isinstance(exc, UsageError):
            code = "usage_error"
        elif isinstance(exc, OSError):
            code = "file_error"
        elif isinstance(exc, ImportError):
            code = "dependency_error"
            detail = f"运行依赖无法载入（{exc}）。请从幕夏根目录安装 pyproject.toml 声明的依赖。"
        if "--json" in arguments:
            print(json.dumps({"api_version": 1, "status": "error", "error": {"code": code, "message": detail}},
                             ensure_ascii=False))
        print(detail, file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps({"api_version": 1, "status": "ok", "data": data}, ensure_ascii=False))
    else:
        _show(args.command, data)
        if args.command=="status" and getattr(args,"discovered_topics",None):
            from . import special_cli
            special_cli.show({"topics":args.discovered_topics})
    return 0
