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
    _leaf(top, "init", "在新目录建立作品骨架", episodes="none")
    migration = top.add_parser("migrate", help="预览并导入 v1 作品").add_subparsers(dest="action", required=True)
    for name, help_text in (("plan", "只读列出迁移范围和冲突"), ("apply", "建立或核对迁移副本"),
                            ("relink", "旧作品搬家后按相同来源摘要重新关联")):
        command = migration.add_parser(name, help=help_text)
        command.add_argument("source", type=Path)
        command.add_argument("destination", type=Path)
        command.add_argument("--json", action="store_true")
    ep = top.add_parser("episode", help="管理分集").add_subparsers(dest="action", required=True)
    _leaf(ep, "add", "新增一个分集", episodes="required")
    _leaf(top, "status", "读取当前范围的阶段分工和待办")
    _leaf(top, "check", "只读校验作品和分集记录")
    record = top.add_parser("record", help="交接作品记录包").add_subparsers(dest="action", required=True)
    _leaf(record, "pack", "在作品内导出本轮可携带的记录", episodes="none")
    restore = _leaf(record, "restore", "在新目录恢复作品记录包", episodes="none")
    restore.add_argument("--archive", required=True, type=Path, help="待恢复的作品记录 ZIP")
    jobs = top.add_parser("job", help="登记外部生成委托并核对手工平台回执").add_subparsers(dest="action", required=True)
    _leaf(jobs, "list", "读取本集生成交接状态", episodes="required")
    request = _leaf(jobs, "prepare", "根据实际授权保存一次生成委托", episodes="required")
    for field in ("task", "sha256", "platform", "entry", "budget", "authorization", "run"):
        request.add_argument("--" + field, required=True)
    request.add_argument("--kind", required=True, choices=("image", "video", "music", "voice"))
    request.add_argument("--operation", required=True, choices=("generate", "upload_and_generate"))
    request.add_argument("--key", default="K01", help="本次委托的去重编号")
    request.add_argument("--max-requests", type=int, default=1, help="本份实际授权允许的平台委托次数")
    dispatch = _leaf(jobs, "dispatch", "在手动提交前持久化本次交接", episodes="required")
    reconcile = _leaf(jobs, "reconcile", "对照平台实际状态登记结果", episodes="required")
    reconcile.add_argument("--outcome", required=True, choices=("unknown", "accepted", "failed"))
    reconcile.add_argument("--evidence", required=True)
    reconcile.add_argument("--remote-id")
    recover = _leaf(jobs, "recover", "核对已登记的实际生成素材", episodes="required")
    recover.add_argument("--asset", required=True)
    recover.add_argument("--version", required=True)
    for action in (dispatch, reconcile, recover):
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
    apply_note = _leaf(notes, "apply", "在本轮授权下合并一项批注", episodes="required")
    apply_note.add_argument("--id", required=True)
    apply_note.add_argument("--run", required=True)
    apply_note.add_argument("--decided-by", choices=("human", "ai"), required=True)
    materials = top.add_parser("media", help="登记与选用实际素材").add_subparsers(dest="action", required=True)
    register = _leaf(materials, "register", "登记素材流、版本、路径和内容摘要", episodes="required")
    register.add_argument("--path", required=True, help="素材在作品内的相对路径")
    register.add_argument("--source", required=True, choices=("capture", "recording", "generated", "library", "composite"))
    register.add_argument("--shot")
    register.add_argument("--cue")
    register.add_argument("--prompt-kind", choices=("image", "video", "music", "voice"))
    register.add_argument("--prompt-task")
    register.add_argument("--prompt-sha256")
    select = _leaf(materials, "select", "采用某镜头或声音的指定版本", episodes="required")
    select.add_argument("--role", required=True, choices=("picture", "sound"))
    select.add_argument("--object", required=True)
    select.add_argument("--decided-by", required=True, choices=("human", "ai"))
    for action in (register, select):
        for field in ("asset", "version", "run"):
            action.add_argument("--" + field, required=True)
    edit = top.add_parser("edit", help="交接和回收多轨剪辑表").add_subparsers(dest="action", required=True)
    _leaf(edit, "handoff", "导出基于当前剪辑和选条的手剪副本", episodes="required").add_argument("--run", required=True)
    receive = _leaf(edit, "receive", "核对并采用手剪副本", episodes="required")
    receive.add_argument("--run", required=True)
    receive.add_argument("--file", required=True, type=Path)
    receive.add_argument("--decided-by", required=True, choices=("human", "ai"))
    render = _leaf(edit, "render", "用 FFmpeg 从当前剪辑表导出本地粗剪", episodes="required")
    render.add_argument("--run", required=True)
    render.add_argument("--width", type=int, default=1280)
    render.add_argument("--height", type=int, default=720)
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
    for field in ("cover", "required-signer", "signoff", "rights-evidence"):
        prepare.add_argument("--" + field)
    prepare.add_argument("--rights-required", action="store_true")
    published = _leaf(delivery, "receipt", "登记已经发生的手工发布回执", episodes="required")
    published.add_argument("--package", required=True)
    published.add_argument("--receipt", required=True)
    retrospective = _leaf(delivery, "retrospect", "根据实际回执和观察登记复盘", episodes="required")
    for field in ("publication", "source", "observation", "next-step"):
        retrospective.add_argument("--" + field, required=True)
    for action in (review, prepare, published, retrospective):
        action.add_argument("--run", required=True)
        action.add_argument("--decided-by", required=True, choices=("human", "ai"))
    stage = top.add_parser("stage", help="约定和交接阶段工作").add_subparsers(dest="action", required=True)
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

    if args.command == "migrate":
        from . import legacy
        handler = {"plan": legacy.plan_migration, "apply": legacy.apply_migration, "relink": legacy.relink_migration}[args.action]
        return handler(args.source, args.destination)
    root = args.project
    if args.command == "init":
        return project.init_project(root)
    if args.command == "record":
        from . import record_pack

        if args.action == "pack":
            return record_pack.pack_project(root)
        return record_pack.restore_project(root, args.archive)
    episode = args.episode
    if args.command == "episode":
        return project.add_episode(root, episode)
    if args.command == "job":
        from . import jobs
        if args.action == "list":
            return jobs.list_jobs(root, episode)
        if args.action == "prepare":
            return jobs.prepare(root, episode, args.run, args.kind, args.task, args.sha256, args.platform, args.entry,
                                args.operation, args.budget, args.authorization, key=args.key, max_requests=args.max_requests)
        if args.action == "dispatch":
            return jobs.dispatch(root, episode, args.run, args.request)
        if args.action == "reconcile":
            return jobs.reconcile(root, episode, args.run, args.request, args.outcome, args.evidence, remote_id=args.remote_id)
        return jobs.recover(root, episode, args.run, args.request, args.asset, args.version)
    if args.command == "status":
        return project.open_record(root, episode)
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
        if args.action == "list":
            return field_notes.list_notes(root, episode)
        if args.action == "apply":
            return field_notes.apply_note(root, episode, args.id, args.run, args.decided_by)
        return field_notes.add_note(root, episode, args.sheet, args.id, args.target, args.object,
                                    args.field, args.value, args.comment)
    if args.command == "media":
        from . import media
        if args.action == "select":
            return media.select(root, episode, args.run, args.role, args.object, args.asset, args.version, args.decided_by)
        origin = None
        if any((args.prompt_kind, args.prompt_task, args.prompt_sha256)):
            if not all((args.prompt_kind, args.prompt_task, args.prompt_sha256)):
                raise UsageError("记录提示词来源需要种类、任务编号和完整采用稿摘要")
            origin = {"kind": args.prompt_kind, "task": args.prompt_task, "sha256": args.prompt_sha256}
        return media.register(root, episode, args.run, args.asset, args.version, args.path, args.source,
                              args.shot, args.cue, origin)
    if args.command == "edit":
        from . import media
        if args.action == "handoff":
            return media.handoff(root, episode, args.run)
        if args.action == "render":
            from .render import roughcut
            return roughcut(root, episode, args.run, args.width, args.height, args.fps)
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
                                    signoff=args.signoff, rights_required=args.rights_required, rights_evidence=args.rights_evidence)
        if args.action == "receipt":
            return delivery.record_publication(root, episode, args.run, args.package, args.receipt, args.decided_by)
        return delivery.retrospect(root, episode, args.run, args.publication, args.source, args.observation, args.next_step, args.decided_by)
    if args.command == "voice":
        if args.action == "synthesize":
            from . import speech
            return speech.synthesize(root, episode, args.run, args.task, args.line, args.sha256, args.voice_name)
        return stages.adopt_voice(root, episode, args.run, args.task, args.sha256, args.decided_by)
    if args.action == "open":
        return stages.open_stage(root, args.stage, episode, args.new_round)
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
    elif run["status"] == "已完成":
        print("已登记 " + run["artifact"]["path"])
    elif run["status"] == "进行中":
        print("本轮约定 " + run["user_reply"])


def _show(command, data):
    if "path" in data:
        print("文件 " + data["path"])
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
            print(f'待核 {item["episode"]} · {affected} · {item["reason"]}')
    elif command == "record" and "project_id" in data:
        print("已恢复作品 " + data["project_id"])
    elif "stage_runs" in data:
        print(data.get("episode") or data.get("title", "作品"))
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
    return 0
