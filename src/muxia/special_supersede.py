"""旧专项的逐项取代和重开。已用后来版本不代表旧稿得到批准。"""
from contextlib import nullcontext
from datetime import datetime, timezone
from pathlib import PurePosixPath

from . import project, special, stages, storage
from .special import _branch, _require, digest
from .special_evidence import validate_evidence


def _item(book, note):
    _require(book.config and book.config["enabled"] and book.config["allow_save"],
             "仅适用于已启用且允许保存的旧专项")
    _require("adoption" not in book.config, "正式专项不能通过旧版取代入口结项")
    key = _branch(note["branch"])
    item = book.issues.get((key, note["issue"]))
    _require(item, "请核实同版、同入口、同对象的普通专项事项")
    _require("delivery" not in item, "交付缺件必须按原审查号单独核验")
    _require(note["actor"] == "human" and note["reason"].strip() and note["reason"].isprintable(),
             "须登记本人决定和具体理由")
    return item


def _sources(item):
    return {k: item["row"]["evidence"][k] for k in item["item"]["refs"]}


def _decision_sequence(record, topic, note):
    """同一旧事项只认最新决定，换后版名不能复用早先的决定。事项号可含斜线。"""
    old, entry, target = _branch(note["branch"])
    prefix = f"取代/{topic}/{old}/{entry}/{target or ''}/"
    return max((row.get("sequence", 0)
                for run in record["stage_runs"] for row in run.get("assessments", [])
                if row["object"].startswith(prefix)
                and row["object"][len(prefix):].partition("/")[2] == note["issue"]), default=0)


def _conflict(book, note, extra_parent=None):
    """从旧版沿前版和已登记的取代关系向前查，不能倒置版本次序。"""
    old, entry, target = _branch(note["branch"])
    edges = list(book.parents.items())
    if extra_parent:
        edges.append(extra_parent)
    for (key, _), item in book.issues.items():
        if prior := item.get("supersession"):
            edges.append(((prior["by_version"], key[1], key[2]), key[0]))
    parents = {}
    for (version, view, obj), previous in edges:
        if view == entry and (not obj or not target or obj == target):
            parents.setdefault(version, set()).add(previous)
    todo, seen = [old], set()
    while todo:
        current = todo.pop()
        if current == note["by_version"]:
            return True
        if current not in seen:
            seen.add(current)
            todo.extend(parents.get(current, ()))
    return False


def replay(book, event, seq):
    """只依据当时的前缀判断操作对象。原件与制作登记的现状在每次读取时另查。"""
    action = "supersede" if "supersede" in event else "reopen"
    _require(set(event) == {"at", "base", action}, "取代或重开须单独记录")
    note = event[action]
    item = _item(book, note)
    if action == "reopen":
        _require("supersession" in item and note["supersede_revision"] == item["revision"],
                 "只能重开本项最近仍在使用的取代决定")
        item.pop("supersession")
        item.update(status="reopened", revision=seq)
        return
    key = _branch(note["branch"])
    _require("supersession" not in item, "已有取代决定，改用其他版本前请先明确重开")
    _require(item["status"] != "resolved", "原事项已有普通销项决定，请按原流程复核")
    _require(not item.get("withdrawn_basis") and item["rules"] == book.rules_revision
             and special._covers(book.current[key][1], item), "原核查范围已变，请重新核对")
    _require(note["by_version"] not in book.lineage(key), "同版或已知前版不能代替本版")
    _require(not any(e.get("supersede", {}).get("decision") == note["decision"] for e in book.log),
             "已使用过的取代决定不能重用")
    for e in book.log:
        if (prior := e.get("reopen")) and prior["branch"] == note["branch"] and prior["issue"] == note["issue"]:
            _require(note["decision"] > prior.get("decision_through", 0), "重开后须重新登记本人决定")
    validate_evidence(book.slot, note["originals"])
    validate_evidence(book.slot, note["proof"])
    _require({k:v["sha256"] for k,v in note["originals"].items()} ==
             {k:v["sha256"] for k,v in _sources(item).items()}, "不得丢弃或替换旧版事项的依据")
    item.update(status="resolved", supersession=note, revision=seq)


def _registrations(record, topic, note):
    """两条实际登记分别绑定后版画幅和本人逐项决定，不从文件名或文案推断签核。"""
    old, entry, target = _branch(note["branch"])
    new = note["by_version"]
    _require(note["decision"] == _decision_sequence(record, topic, note),
             "同一旧事项已有其他登记，请核准最新的本人决定")
    objects = {"review": f"复核/{new}/{entry}",
               "decision": f"取代/{topic}/{old}/{entry}/{target or ''}/{new}/{note['issue']}"}
    # 保留各对象最后一次有序登记。另一入口的误登若已纠正，不再占用本版影片。
    latest = {}
    for stage in record["stage_runs"]:
        for row in stage.get("assessments", []):
            name = row["object"]
            if row.get("sequence") and (name not in latest or row["sequence"] > latest[name][1]["sequence"]):
                latest[name] = stage["run_id"], row
    proof, selected = {}, {}
    run = None
    for role, name in objects.items():
        _require(name in latest, f"未找到对应登记 {name}")
        rid, row = latest[name]
        _require(row["sequence"] == note[role] and row["verdict"] == "registered"
                 and row["evidence"].strip() and (role != "decision" or row["reviewer"] == "human"),
                 f"请核对最新的实际登记及决定人 {name}")
        _require((run is None or rid == run) and special._valid_run(record, rid), "两项须在同一有效轮次登记")
        run = rid
        ref = row["artifact"]
        _require(ref["path"].startswith(f"分集/{record['episode']}/"), "请登记本集独立原件")
        stages.require_review_clear(record, ref["sha256"])
        proof[role] = {k:ref[k] for k in ("path", "sha256")}
        selected[role] = row
    media = proof["review"]
    _require(note["decision"] > note["review"] and media["sha256"] != proof["decision"]["sha256"]
             and PurePosixPath(media["path"]).suffix.lower() in {".mp4", ".mov", ".mkv", ".webm", ".m4v"},
             "先登记后版影片复核，再单独登记本人决定")
    for _, other in latest.values():
        parts = other["object"].split("/")
        if len(parts) == 3 and parts[0] == "复核" and parts[2] != entry:
            _require(other["artifact"]["sha256"] != media["sha256"], "不能把同一影片登记为不同入口")
    return dict(run=run, proof=proof, assessments=digest(selected))


def inspect_result(book, result, note, record, cache, invalid):
    checks = book._inspect(note["originals"], cache)
    proofs = book._inspect(note["proof"], cache)
    try:
        registration = _registrations(record, book.identity["topic"], note)
        current = all(note[k] == v for k, v in registration.items())
    except (ValueError, OSError):
        current = False
    invalid |= not current or _conflict(book, note) or any(v != "matched" for v in (*checks.values(), *proofs.values()))
    result.update(supersession=note, proof_checks=proofs, original_checks=checks,
                  registrations_current=current, recheck=invalid)
    if invalid:
        result["status"] = "reopened"
    else:
        result["disposition"] = "superseded"
    return result


def _prepare(book, note, originals):
    item = _item(book, note)
    _require(not _conflict(book, note), "同版或已知前版不能代替本版，取代关系不得循环")
    record = project.open_record(book.root, book.slot)
    _require(special._valid_run(record, item["row"]["run"]), "旧轮次无效")
    sources = _sources(item)
    observed = book._inspect(sources, {})
    for pair in originals:
        key, sep, path = pair.partition("=")
        _require(sep and observed.get(key) in ("changed", "missing")
                 and path.startswith(f"分集/{book.slot}/"), "仅可为已变化或缺失的原件指定本集同摘要留底")
        sources[key] = dict(sources[key], path=path)
        observed[key] = "archived"
    registration = _registrations(record, book.identity["topic"], note)
    _require(registration["proof"]["review"]["sha256"] not in
             {v["sha256"] for v in item["row"]["evidence"].values()}, "不能用旧版原件充当后版")
    note.update(originals=sources, **registration)
    checked = inspect_result(book, {}, note, record, {}, False)
    _require(not checked["recheck"], "请核实后版、决定原件及全部原依据的实际内容")
    return observed


def change(root, slot, topic, *, branch, issue, actor, reason, apply=False, expect=None,
           reopen=False, by_version=None, review=None, decision=None, originals=()):
    """只读预览。确认时重取账本、登记和实际文件，持同一作品锁追加一项。"""
    root = special._root(root)
    action = "reopen" if reopen else "supersede"
    _require(apply == (expect is not None), "提交时须同时给出 --apply 和本次预览的 --expect")
    with project.project_lock(root) if apply else nullcontext():
        book = special.Ledger(root, slot, topic)
        note = dict(branch=branch, issue=issue, actor=actor, reason=reason)
        item = _item(book, note)
        if reopen:
            _require("supersession" in item, "本项没有可撤回的取代决定")
            through = _decision_sequence(project.open_record(root, slot), topic, note)
            note.update(supersede_revision=item["revision"],
                        decision_through=max(through, item["supersession"]["decision"]))
            observed = None
        else:
            note.update(by_version=by_version, review=review, decision=decision)
            observed = _prepare(book, note, originals)
        preview = digest([book.head, action, note, observed])
        event = {"base": book._chain, "at": datetime.now(timezone.utc).isoformat(), action: note}
        storage.validate_data(dict(book.document(), log=[*book.log, event], head=digest(event)),
                              special.SCHEMA, book.path)
        book._append(event)
        result = dict(action=action, changed=False, detail=note, sources=observed, expect=preview)
        if apply:
            _require(expect == preview, "确认时依据或决定已变化，请重新预览")
            if not reopen:
                row = book.current[_branch(branch)][1]
                live = book._state(row, issue, item, project.open_record(root, slot), {})
                _require(live.get("disposition") == "superseded", "确认期间取代依据有变化")
            result.update(special._commit(book, special.serialize(book)))
        return result
