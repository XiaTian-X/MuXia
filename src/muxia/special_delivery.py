"""专项只验证本集已审原件是否原样找回。预期值只取自原交付事件。"""
from contextlib import nullcontext
import hashlib

from . import delivery, project, stages, storage
from .special_evidence import inspect_files, validate_evidence


def issue_id(review):
    return "missing-delivery/" + review


def _require(ok, reason):
    if not ok:
        raise storage.RecordError(reason)


def inspect(root, episode, branch, review, *, cache=None, guard=nullcontext):
    """同时核对交付账、独立审查登记和实际文件，不接受调用方指定的路径或摘要。"""
    with guard():
        _, ledger = delivery._ledger(root, episode)
    item = delivery._event(ledger, review, "review")
    movie = item["candidate"]
    last = next(e for e in reversed(ledger["events"]) if e["type"] == "review" and
                (e["candidate"]["path"] == movie["path"] or e["candidate"]["sha256"] == movie["sha256"]))
    _require(last == item and item["verdict"] == "approve", "请核对同路径和同原件的最近有效成片审查")
    record = project.open_record(root, episode)
    run = stages._find_run(record, item["run"])
    _require(run["stage"] == "07" and run["status"] in ("进行中", "已完成") and run.get("user_reply")
             and not run.get("continued_as") and run["final_decider"] == item["decided_by"],
             "交付审查轮次或定稿约定已失效")
    width, height = (item["technical"][k] for k in ("width", "height"))
    _require(width != height and branch == {"version": item["version"],
                                           "entry": "wide" if width > height else "tall"},
             "仅支持审查登记对应版本的横版 wide 或竖版 tall 整片")
    receipt = dict(path=delivery._artifact_name(episode, item),
                   sha256=hashlib.sha256(delivery._artifact_bytes(ledger, item)).hexdigest())
    registration = {"review": receipt}
    original = {"original": {k: movie[k] for k in ("path", "sha256")}}
    _require(inspect_files(root, episode, registration, cache=cache, guard=guard)["review"] == "matched",
             "对应成片审查登记缺失或已变更")
    for value in (receipt, movie):
        stages.require_review_clear(record, value["sha256"])
    status = inspect_files(root, episode, original, cache=cache, guard=guard)["original"]
    if status == "matched":
        # 交付复核会另行读取成片及关联的剪辑依据。
        with guard():
            delivery._current_review(root, episode, ledger, review)
    gap = dict(branch=branch, run=item["run"], review=review, registration=registration, original=original)
    return gap, status


def row_for(episode, gap):
    """从独立的缺件事件派生待办，不改写普通复核快照或把目标当作现有证据。"""
    validate_evidence(episode, gap["registration"])
    validate_evidence(episode, gap["original"])
    _require(set(gap["registration"]) == {"review"} and set(gap["original"]) == {"original"}
             and gap["branch"]["entry"] in ("wide", "tall"), "缺件定位无效")
    delivery._portable_file(episode, gap["original"]["original"]["path"])
    code = issue_id(gap["review"])
    issue = dict(summary="交付原件缺失，须按本版审查登记核对原路径及 SHA-256", refs=["review"])
    return dict(branch=gap["branch"], run=gap["run"], evidence=gap["registration"],
                facts={}, issues={code: issue})


def decision(gap):
    return dict(branch=gap["branch"], issue=issue_id(gap["review"]), actor="ai",
                proof=gap["original"], reason="已按本版审查登记复验原路径、大小和 SHA-256，确认原件找回")
