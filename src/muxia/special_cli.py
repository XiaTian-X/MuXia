"""可选专项的本机查阅和显式决定。不会运行作品提供的脚本。"""
from . import project, special


def add_commands(top, leaf):
    group = top.add_parser("special",help="核对本机启用的专项、独立分支和未结事项").add_subparsers(
        dest="action",required=True)
    location = leaf(group, "location", "核对本机专项位置，或确认同卷原目录迁址", episodes="none")
    location.set_defaults(episode=None)
    location.allow_abbrev = False
    prior = location.add_mutually_exclusive_group()
    prior.add_argument("--previous-device", type=int, help="仅限首次恢复，从可信原址记录核实的旧设备号")
    prior.add_argument("--from", dest="source", help="已核准后同卷改址时指定刚腾空的原绝对路径")
    location.add_argument("--apply", action="store_true", help="仅写本机位置凭证，不移动目录或改变授权")
    location.add_argument("--expect", help="原参数预览给出的本次核对值")
    defaults = group.add_parser("defaults", help="只读查看或明确设置本机内容提示默认")
    defaults.set_defaults(project=None, episode=None, kind=None)
    defaults.add_argument("--json", action="store_true")
    defaults.add_argument("--skill-dir", help="已独立核准的正式 0.1.0 完整 Skill 目录")
    defaults.add_argument("--set", choices=("new","manual","off"), help="以后新作采用、仅手动采用或撤销本机授权")
    policy = leaf(group, "policy", "查看或设置作品和特定分集的内容提示采用范围")
    policy.add_argument("--set", choices=("adopt","inherit","off"))
    policy.add_argument("--kind", choices=("series","single"))
    policy.add_argument("--confirm-current", action="store_true", help="明确核准已开工或已锁定的本集")
    for parser in (defaults, policy):
        parser.add_argument("--expect", help="变更前同一层返回的 expect")
        for flag in ("allow-run","allow-save","auto-close-delivery"):
            parser.add_argument("--"+flag, choices=("yes","no"))
    leaf(group, "reference", "只读取得本集实际采用的规范引用", episodes="required")
    review = leaf(group,"notice","按本集授权核查实际依据或复验一份交付原件",episodes="required")
    for flag in ("version","entry","run"):
        review.add_argument("--"+flag,required=True)
    review.add_argument("--target",help="局部对象，整集省略")
    review.add_argument("--previous-version")
    source = review.add_mutually_exclusive_group(required=True)
    source.add_argument("--evidence",action="append",help="本集原件相对作品根的路径，可重复指定")
    source.add_argument("--review",help="仅按第 07 阶段审查编号核实缺件或找回")
    review.add_argument("--apply",action="store_true",help="按已授权的范围保存本次结果")
    review.add_argument("--expect",help="本次预览返回的完整 expect")
    for operation in ("supersede", "reopen"):
        desc = "按本人逐项决定用后版取代旧待核，保留原审核" if operation == "supersede" else "撤回本项的后版取代决定"
        parser = leaf(group, operation, desc, episodes="required")
        parser.allow_abbrev = False
        for flag in ("topic", "version", "entry", "issue", "reason"):
            parser.add_argument("--"+flag, required=True)
        parser.add_argument("--target", help="旧版局部对象，整集省略")
        parser.add_argument("--actor", choices=("human",), required=True, help="仅登记本人明确决定")
        if operation == "supersede":
            parser.add_argument("--by-version", required=True, help="实际取代旧版的后版")
            parser.add_argument("--review", type=int, required=True, help="后版同入口实核的登记序号")
            parser.add_argument("--decision", type=int, required=True, help="同轮本人逐项决定的登记序号")
            parser.add_argument("--original", action="append", default=[], help="旧依据编号=本集同摘要留底路径")
        parser.add_argument("--apply", action="store_true", help="默认只读预览，确认后单项追加")
        parser.add_argument("--expect", help="本次预览返回的完整 expect")
    for name,desc in (("context","只读恢复本集专项核查依据"), ("history","查看各次核查与处理记录"),
                      ("report-missing","按第 07 阶段的成片审查编号登记原件缺失"),
                      ("close-restored","按已授权的技术判据复验并关闭一项原件缺失"),
                      ("configure","按明确授权设置本集专项及保存权限"), ("resolve","按同版实际证据登记销项")):
        parser = leaf(group,name,desc,episodes="required")
        parser.add_argument("--topic",required=name!="context",help="本地专项短名")
        if name not in ("context","history"):
            parser.add_argument("--expect",required=True,help="上次读取的账本 head")
        if name in ("report-missing","close-restored"):
            parser.add_argument("--version",required=True,help="成片审查时登记的版本")
            parser.add_argument("--entry",required=True,choices=("wide","tall"),help="wide 横版，tall 竖版")
            parser.add_argument("--review",required=True,help="本集对应成片审查事件的完整 ID")
        if name in ("context","resolve"):
            parser.add_argument("--version",required=name=="resolve")
            parser.add_argument("--entry",required=name=="resolve")
            parser.add_argument("--target",help="具体镜头或对象，整集省略")
        if name=="configure":
            for flag in ("enabled","allow-save"):
                parser.add_argument("--"+flag,required=True,choices=("yes","no"))
            parser.add_argument("--edition")
            parser.add_argument("--source",help="已核准的规则源 SHA-256")
            parser.add_argument("--auto-close-delivery",choices=("yes","no"),
                                help="另行授权或撤销本集该专项的原件找回自动销项，首次默认关闭")
        if name=="context":
            parser.add_argument("--whole",action="store_true",help="明确回到整集，不沿用局部焦点")
            parser.add_argument("--previous-version",help="只读核对该入口和对象的前版，须同时给版本和入口")
        if name=="resolve":
            parser.add_argument("--issue",required=True)
            parser.add_argument("--actor",choices=("human",),required=True,help="仅登记本人已作出的决定")
            parser.add_argument("--proof",required=True,help="本次核实的作品内相对路径")
            parser.add_argument("--sha256",required=True)
            parser.add_argument("--reason",required=True)
            parser.add_argument("--approval",type=int,help="创作者批准对应的原评审序号")


def dispatch(args):
    root,slot = args.project,args.episode
    if args.action == "location":
        from .special_locations import location
        return location(root, previous_device=args.previous_device, source=args.source,
                        apply=args.apply, expect=args.expect)
    if args.action in ("defaults","policy"):
        from . import notice_policy
        return notice_policy.settings(root,slot,choice=args.set,expect=args.expect,kind=args.kind,
                                      directory=getattr(args,"skill_dir",None),
                                      confirm=getattr(args,"confirm_current",False),
                                      run={"yes":True,"no":False}.get(args.allow_run),
                                      save={"yes":True,"no":False}.get(args.allow_save),
                                      close={"yes":True,"no":False}.get(args.auto_close_delivery))
    if args.action in ("notice","reference"):
        from . import notice
        if args.action=="reference":
            return notice.reference(root,slot)
        return notice.check(root,slot,run=args.run,version=args.version,entry=args.entry,
                            target=args.target,previous=args.previous_version,paths=args.evidence,
                            review=args.review,apply=args.apply,expect=args.expect)
    if args.topic is None:
        if any(v is not None for v in (args.version,args.entry,args.target,args.previous_version)) or args.whole:
            raise ValueError("指定版本、入口或对象时请同时提供 --topic")
        project.open_record(root,slot)
        return dict(episode=slot,topics=special.discover(root,slot))
    if args.action in ("supersede", "reopen"):
        from . import special_supersede
        branch = dict(version=args.version, entry=args.entry)
        if args.target is not None:
            branch["target"] = args.target
        opts = (dict(reopen=True) if args.action == "reopen" else
                dict(by_version=args.by_version, review=args.review, decision=args.decision, originals=args.original))
        return special_supersede.change(root,slot,args.topic,branch=branch,issue=args.issue,actor=args.actor,
                                        reason=args.reason,apply=args.apply,expect=args.expect,**opts)
    book = special.Ledger(root,slot,args.topic)
    if args.action=="context":
        if args.previous_version is not None and not (args.version and args.entry):
            raise ValueError("查前版时须同时给当前版本和入口")
        return special.select(book,version=args.version,entry=args.entry,target=args.target,
                              previous_version=args.previous_version,whole=args.whole)
    if args.action=="history":
        return special.history(book)
    if args.action=="configure":
        return special.configure(book,expect=args.expect,enabled=args.enabled=="yes",
                                 allow_save=args.allow_save=="yes",edition=args.edition,source=args.source,
                                 auto_close_delivery={"yes":True,"no":False}.get(args.auto_close_delivery))
    if args.action in ("report-missing","close-restored"):
        return special.delivery_action(root,slot,args.topic,expect=args.expect,version=args.version,
                                       entry=args.entry,review=args.review,action=args.action)
    branch = dict(version=args.version,entry=args.entry)
    if args.target is not None:
        branch["target"] = args.target
    decision = dict(branch=branch,issue=args.issue,actor=args.actor,reason=args.reason,
                    proof={"original":{"path":args.proof,"sha256":args.sha256}})
    if args.approval is not None:
        decision["approval"] = args.approval
    return special.save(root,slot,args.topic,expect=args.expect,closure=decision)


def show(data):
    if data.get("action") in ("supersede", "reopen"):
        note = data["detail"]
        loc = note["branch"]
        print("已追加" if data["changed"] else "只读预览", loc["version"], loc["entry"],
              loc.get("target","整集"), note["issue"], "·", note["reason"])
        if "by_version" in note:
            print("由",note["by_version"],"取代，未追认旧稿。复核与决定序号",note["review"],note["decision"])
            for group in ("originals", "proof"):
                for key, ref in note[group].items():
                    print("旧依据" if group == "originals" else "取代依据",key,ref["path"],ref["sha256"])
        else:
            print("重开原待核，撤回第", note["supersede_revision"], "次记录中的取代决定")
        if not data["changed"]:
            print("确认时在原命令后加 --apply --expect",data["expect"])
        return
    if "ledgers" in data:
        print("专项位置",data["action"],"· 分集",len(data["episodes"]),"· 已重放账本",data["ledgers"])
        if data["needs_write"]:
            print("请独立核准原件、目录与变更范围后，再以相同参数追加 --apply --expect", data["expect"])
        else:
            print("本机位置已核实。未迁移文件、未写入授权或登记。")
        return
    if data.get("parent_uncertain"):
        print("旧记录的前版归属待核。请核清同一入口和对象，再用 --previous-version 指定前版。")
    if "scope" in data and "mode" in data:
        print("内容提示", data["scope"], data["mode"], data.get("kind") or "")
        if data.get("warning"):
            print(data["warning"])
        for key,title in (("enabled","采用"),("allow_run","运行"),("allow_save","保存"),
                          ("auto_close_delivery","交付原件找回自动销项")):
            print(title, "是" if data[key] else "否")
        print("变更设置用 --expect",data["expect"])
        return
    if "branch" in data and "action" in data:
        branch = data["branch"]
        print(branch["version"],branch["entry"],branch.get("target","整集"),
              "已保存" if data["changed"] else "未写入")
        if "reading" in data:
            print("已核文件",len(data["evidence"]),"份。用 --json 查阅适用条款及待核项目。")
        else:
            print("原件核查",data["observed"],"处理",data["action"] or "保留现状")
        if data.get("expect") and data["allow_save"] and data["action"]:
            print("获准保存时使用 --apply --expect", data["expect"])
        return
    if "topics" in data:
        if not data["topics"]:
            print("本集未启用专项核查。")
        for topic in data["topics"]:
            print("专项",topic.get("topic") or "待核文件",topic["state"])
        return
    if "state" not in data:
        import json
        print(json.dumps(data,ensure_ascii=False,indent=2))
        return
    print("专项",data["topic"],"· 允许保存" if data["allow_save"] else "· 只读")
    print("原件找回自动销项", "已授权" if data["auto_close_delivery"] else "未授权")
    print("当前记录依据",data["head"])
    if data.get("selection")!="current":
        print("未恢复到当前对象的有效记录，原未结范围待核。")
    if data.get("current"):
        row = data["current"]
        loc = row["branch"]
        print(loc["version"],loc["entry"],loc.get("target","整集"),"· 核查记录",row["revision"])
        print("本项待核",len(data["pending"]),"· 关联待核",len(data["related"]))
        if row["changed"] or row["rules_changed"] or row["run_invalid"]:
            print("依据变化或缺失，以下历史仅供追溯。",*row["changed"])
        for fact in row["facts"].values():
            print("已记",fact["summary"])
        for item in row["items"]:
            if item.get("disposition") == "superseded":
                note = item["supersession"]
                print("已由",note["by_version"],"取代，未追认旧稿",item["id"],"·",note["reason"])
    for role in ("pending","related"):
        for item in data.get(role,[]):
            loc = item["branch"]
            if "delivery" in item:
                status = {"missing":"仍缺原件", "matched":"原件已匹配，待单独确认",
                          "changed":"内容不符，核对版本"}.get(item["observed"],"原件或审查依据待核")
                print(loc["version"], loc["entry"], "待复核" if item["recheck"] else "待处理",
                      status, "· 审查编号", item["delivery"]["review"])
                continue
            print("本项" if role=="pending" else "关联待核",loc["version"],loc.get("target","整集"),
                  "重新打开" if item["status"]=="reopened" else "待核",item["id"],item["summary"])
            if "supersession" in item:
                print("取代依据需复核。核实原件和登记，另作决定前先撤回原取代。")
    if data.get("parent_missing"):
        print("缺少前版专项记录，无法确认前版的待核范围。待核数只统计已找回的记录。")
