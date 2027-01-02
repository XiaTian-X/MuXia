"""正式内容提示核查。每次重取事实和适用规则，永不保存会话回执或正文。"""
from contextlib import contextmanager, ExitStack, nullcontext
from functools import partial
import hashlib

from . import notice_policy as policy, notice_reader as reader, project, special, special_delivery, special_evidence, stages
from .special import _require, digest
from .special_locations import epoch


def reference(root, episode):
    root = special._root(root)
    project._episode_id(episode)
    owner, _, book, before = policy._tier(root,episode)
    _require(policy.managed(book), "本集没有采用正式版")
    # 仅查对现行引用与原件，不要求打开脚本执行权。
    _require(before["enabled"] and owner.get("directory") and
             reader.verify(owner["directory"]) == owner["instance"], "本集已停用或正式来源有变")
    # expect 同时绑定规则来源、两级授权代次、分集身份、制作记录及账本末项。
    _, _, current, after = policy._tier(root,episode)
    _require(after == before and current.stamp == book.stamp, "核对期间采用设置、授权或记录已变，请重新核实")
    return dict(reader.STANDARD)


def _evidence(book, paths):
    result = {}
    for name in paths:
        key = "file-" + digest(name)[:24]
        _require(name.startswith(f"分集/{book.slot}/") and key not in result, "请逐一指定本集实际依据，不重复引用")
        value = dict(path=name, sha256="0"*64)
        special_evidence.validate_evidence(book.slot, {key:value})
        try:
            with special_evidence.open_evidence(book.root,name,book.open_guard) as (stream,_):
                value["sha256"] = hashlib.file_digest(stream,"sha256").hexdigest()
        except (OSError,special_evidence._Unstable) as exc:
            raise ValueError("本集依据缺失或读取不稳定，保留原记录") from exc
        result[key] = value
    _require(result and set(book._inspect(result,{}).values())=={"matched"}, "原件已变化，请重新核查")
    return result


def _row(book, owner, branch, run, evidence, selected, parent, launch_guard):
    series = book.config["adoption"]["kind"] == "series"
    work = dict(branch, project=book.identity["project"])
    if series:
        work["episode"] = book.identity["episode"]
    current = selected["current"] or {}
    prior = selected["prior"] or {}
    response = reader.read(owner["directory"], work=work, stage=run["stage"], series=series,
                           evidence=evidence, previous=current.get("record"), expected=owner["instance"],
                           prior=prior.get("record"), previous_version=parent, launch_guard=launch_guard)
    issues = {code: dict(summary="文件已核，实际使用、内容与相关依据仍需核实",
                         refs=[code.removeprefix("material/")]) for code in response["current_open"]}
    row = dict(branch=branch, run=run["run_id"], evidence=evidence, record=response["record"],
               facts={"files":dict(summary="仅核对本集所列文件及摘要",refs=sorted(evidence))}, issues=issues)
    if parent:
        row["previous_version"] = parent
    # 阅读器保留曾经的 open。只在本次实查材料上建新事项，历史线索须能追到原决定。
    baseline = current if current.get("record") else prior
    for code in set(row["record"]["open"]) - issues.keys():
        _require(code in baseline.get("record",{}).get("open",[]), "未结事项缺少来源，请核对原记录")
        link = baseline.get("linked",{}).get(code, dict(branch=baseline["branch"],issue=code))
        _require((special._branch(link["branch"]),link["issue"]) in book.issues, "未找到关联事项，请核对原记录")
        if link["branch"] != branch:
            _, entry, target = special._branch(branch)
            _require(link["branch"]["version"] in book.lineage((parent,entry,target)),
                     "关联未结项与本支前版不符，请核实来源")
            row.setdefault("linked",{})[code] = link
    return row, response


def check(root, episode, *, run, version, entry, paths=None, target=None, previous=None, review=None,
          apply=False, expect=None):
    """只读预览和一次性落账共用同一路径。技术复验只对点名的交付审查执行。"""
    _require(type(apply) is bool and apply==bool(expect), "仅保存时同时提供 --apply 和本次预览的 --expect")
    _require(bool(review)!=bool(paths) and (not review or (target is None and previous is None)),
             "请单独核实本版整片审查或本轮实际依据")
    root = special._root(root)
    book = special.Ledger(root,episode,policy.TOPIC)
    _require(policy.managed(book), "未固定正式版，请核实本集原有采用设置")
    rights, owner = policy.live(book, verify=True)
    record = project.open_record(root,episode)
    _require(special._valid_run(record, run), "请先核实已开工且有效的本集轮次")
    actual = stages._find_run(record,run)

    @contextmanager
    def access(*, held=False):
        # 仅本次主动核查使用，包括恢复前版、历史证明和交付原件。普通查账不要求运行权限。
        with ExitStack() as locks:
            try:
                if not held:
                    locks.enter_context(project.project_lock(root, existing_only=True))
                    locks.enter_context(policy.personal_lock(existing_only=True))
                _require(book.stamp == special._file_stamp(book.path) and policy.live(book) == (rights, owner)
                         and epoch(root,episode)==book.location_epoch and
                         book.identity==special._binding(root, episode, policy.TOPIC),
                         "核查期间设置或授权已变化，请重读")
            except (OSError, ValueError, RuntimeError) as exc:
                raise special_evidence.AccessChanged("无法核实当前核查权限或协作锁，请重读") from exc
            yield

    book.open_guard = access
    selected = special.select(book, version=version,entry=entry,target=target,previous_version=previous)
    _require("requested" in selected, "本集设置已变，请重读")
    branch = selected["requested"]
    if selected["parent_uncertain"]:
        key = special._branch(branch)
        _require(key in book.uncertain and previous,
                 "旧账前版不明确，请先在原分支用 --previous-version 确认前版")
    reply = dict(branch=branch, run=run, head=book.head, changed=False,
                 pending=selected["pending"], related=selected["related"],
                 needs_recheck=selected["needs_recheck"], parent_missing=selected["parent_missing"],
                 parent_uncertain=selected["parent_uncertain"], **policy._flags(rights))
    evidence = None

    def check_state():
        _require(policy.live(book,verify=True)==(rights,owner)
                 and book.stamp==special._file_stamp(book.path) and record==project.open_record(root,episode)
                 and book.identity==special._binding(root,episode,policy.TOPIC)
                 and epoch(root,episode)==book.location_epoch,
                 "核查期间设置、记录或轮次发生变化，请重读")

    @contextmanager
    def confirmed(*, writing=False):
        with project.project_lock(root,existing_only=not writing), policy.personal_lock(existing_only=not writing):
            check_state()
            # 已持有两层锁，直至启动或完成写入。不得在复验和回读时嵌套取锁。
            book.open_guard = partial(access, held=True)
            try:
                if evidence:
                    _require(set(book._inspect(evidence,{}).values())=={"matched"}, "原件已变化，请重新核查")
                    check_state()
                yield
            finally:
                book.open_guard = access

    changes = {}
    if review:
        gap, observed = special_delivery.inspect(root,episode,branch,review,guard=access)
        _require(gap["run"]==run, "审查不属于本轮")
        action = book.delivery_action_for(gap,observed,"close" in rights)
        if action:
            changes["request"] = (action,branch,review)
        reply.update(action=action, observed=observed, review=review)
        basis = [gap,observed,action]
    else:
        evidence = _evidence(book,paths)
        check_state()
        parent = previous or book.parent_for(branch)
        row, response = _row(book,owner,branch,actual,evidence,selected,parent,confirmed)
        special._validate_record(row,book.identity,book.config)
        reply.update(action="check", reading=response, evidence=evidence)
        # 查看别的分支后重返原件，未发生变化时也不另写一条核查记录。
        changes.update(reviews=[row])
        if book.current.get(special._branch(branch),(None,None))[1] != row:
            changes["focus"] = branch
        basis = row
    with confirmed(writing=apply):
        if review:
            _require(special_delivery.inspect(root,episode,branch,review,guard=book.open_guard)==(gap,observed),
                     "审查或交付原件状态已变化，请重新核查")
        ticket = digest([book.head,rights,run,actual,branch,basis,reply["pending"],reply["related"]])
        if not apply:
            return dict(reply, expect=ticket)
        _require(expect==ticket and "save" in rights, "本次预览已失效或未授权保存")
        if changes:
            reply.update(special._update_locked(book,book.head,**changes))
            # 本次写入已改变旧文件标记。回读仍在双锁内，使用刚核准并提交的账本。
            book.open_guard = nullcontext
            after = special.select(book,**branch)
            reply.update(pending=after["pending"], related=after["related"], needs_recheck=after["needs_recheck"],
                         parent_uncertain=after["parent_uncertain"], parent_missing=after["parent_missing"])
        return reply
