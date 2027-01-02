"""作品本机的可选专项核查。只维护证据和决定，不解释外部规则或执行配置中的程序。"""
from contextlib import nullcontext
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import tempfile

from . import identity, project, special_delivery, special_locations, stages, storage
from .special_evidence import AccessChanged, inspect_files, validate_evidence


SCHEMA = "special-local.json"
TOPIC = re.compile(r"[a-z][a-z0-9_-]{0,47}")


def digest(value):
    raw = json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode()).hexdigest()


def _require(condition, message):
    if not condition:
        raise storage.RecordError(message)


def _unique(pairs):
    result = dict(pairs)
    _require(len(result) == len(pairs), "专项记录含重复键，请保留各份原件并核查")
    return result


def _topic(value):
    _require(isinstance(value, str) and TOPIC.fullmatch(value)
             and not re.fullmatch(r"con|prn|aux|nul|com[1-9]|lpt[1-9]", value), "专项标识须为英文小写短名")
    return value


def _root(root):
    path = Path(root)
    _require(not path.is_symlink() and not getattr(path,"is_junction",lambda:False)(),
             "请使用实际作品目录，专项不能绑定到链接")
    return storage.project_location(path)


def _file_stamp(path):
    try:
        meta = path.lstat()
    except FileNotFoundError:
        return None
    return (meta.st_dev,meta.st_ino,meta.st_size,meta.st_mtime_ns,meta.st_ctime_ns)


def _folder(root, episode):
    path = storage.safe_target(root, f"private/专项核查/{project._episode_id(episode)}")
    for folder in (path.parent.parent, path.parent, path):
        _require(folder.resolve() == folder and not folder.is_symlink()
                 and (not os.path.lexists(folder) or folder.is_dir()), "专项目录不能使用链接或其他文件")
    return path


def _path(root, episode, topic):
    path = _folder(root, episode) / (_topic(topic) + ".json")
    if os.path.lexists(path):
        meta = path.lstat()
        _require(path.resolve() == path and stat.S_ISREG(meta.st_mode) and meta.st_nlink == 1,
                 "专项记录须为本机独立原件")
    return path


def _binding(root, episode, topic):
    record = project.open_record(root)
    overview = identity.overview(root, episode)
    row = overview["episodes"][episode] if overview else {}
    uid = row.get("episode_id")
    if uid:
        _require(row["status"] == "bound", "分集位置待重绑，暂不自动恢复专项")
    pid = digest(["project", record["project_id"]])
    # 没有永久号时仅在已核对的本机原目录内定位。此处绝不登记新身份。
    return dict(project=pid, episode=digest([pid, "id" if uid else "slot", uid or episode]),
                slot=episode, location=identity._location(root, episode), topic=topic)


def _branch(row):
    return row["version"], row["entry"], row.get("target")


def _validate_record(row, binding, config):
    run = row["run"]
    _require(run.isprintable() and run.strip() == run, "请核实专项轮次")
    validate_evidence(binding["slot"], row["evidence"])
    for item in [*row["facts"].values(), *row["issues"].values()]:
        _require(set(item["refs"]) <= row["evidence"].keys(), "核查结论缺少所引用的依据")
        _require(item["summary"].strip() and item["summary"].isprintable(), "核查摘要须为简短的可读结论")
        if item.get("approval_object"):
            _require(item.get("approval_ref") in item["refs"] or ("approval_ref" not in item and len(item["refs"])==1),
                     "请在该事项依据中明确唯一待批准的原件")
    if "record" not in row:
        return
    record = row["record"]
    _require(record["source"] == config["source"] and record["edition"] == config["edition"],
             "专项规则版本不符，请保留历史并重新核查")
    _require(record["digest"] == digest({k:v for k,v in record.items() if k != "digest"}),
             "独立核查快照的摘要不符")
    where = {k: binding[k] for k in ("project","episode")}
    if config.get("adoption",{}).get("kind") == "single":
        del where["episode"]
        _require("episode" not in record["work"], "独立短片不能借用系列分集记录")
    where.update(row["branch"])
    work = record["work"]
    _require(all(work.get(k) == digest(value) for k,value in where.items())
             and ("target" in work) == ("target" in where), "核查快照与项目、分集、版本或入口不符")
    origin = {k:work.get(k) for k in ("project","episode","entry","target","version")}
    _require(record["extent"]["origin"] == digest(origin), "快照复核范围属于其他对象")


def _approval(episode_record, item, decision, sources, run_id):
    name = item.get("approval_object")
    if not name:
        return "approval" not in decision
    src = sources[item.get("approval_ref",item["refs"][0])]
    assessments = [(run["run_id"],r) for run in episode_record["stage_runs"] for r in run.get("assessments", [])
                   if r["object"] == name and r["verdict"] != "registered"
                   and r["artifact"]["path"]==src["path"] and r["artifact"]["sha256"]==src["sha256"]]
    # 批准只认本路径，待核或返工按制作记录沿同字节、同对象传播。
    if not assessments or (src["sha256"], name) in stages._review_blocks(episode_record):
        return False
    run, latest = max(assessments, key=lambda pair:pair[1].get("sequence",0))
    return (run == run_id and latest.get("sequence") == decision.get("approval") and "approval" in decision
            and latest["reviewer"] == decision["actor"] == "human" and latest["verdict"] == "approve"
            and any(proof["path"] == latest["artifact"]["path"]
                    and proof["sha256"] == latest["artifact"]["sha256"] for proof in decision["proof"].values()))


def _valid_run(record, run_id):
    return any(r["run_id"]==run_id and r["status"] in ("进行中","已完成") and r.get("user_reply")
               and not r.get("continued_as") for r in record["stage_runs"])


def _covers(row, state):
    old = state["row"]
    if "delivery" in state:
        # 交付原件有独立的审查登记，不要求普通核查快照重复携带这份依据。
        return row["run"] == old["run"]
    return row["run"]==old["run"] and all(
        row["evidence"].get(k)==old["evidence"][k] for k in state["item"]["refs"])


def _basis(row, item):
    return digest([row["run"],item, {name: row["evidence"][name] for name in item["refs"]}])


class Ledger:
    """每次从历史推导唯一当前项。修订号为事件在本账本中的位置，时间只用于展示。"""
    def __init__(self, root, episode, topic):
        self.open_guard = nullcontext
        self.root = _root(root)
        self.slot = project._episode_id(episode)
        self.path = _path(self.root, self.slot, topic)
        self.identity = _binding(self.root, self.slot, topic)
        self.log, self.current, self.issues, self.parents = [], {}, {}, {}
        self._legacy_parents, self.uncertain = {}, set()
        self.rules_revision, self.review_rules = 0, {}
        self.config, self.focus = None, None
        self._chain = digest(self.identity)
        self.location_epoch = special_locations.epoch(self.root, self.slot)
        self.stamp = _file_stamp(self.path)
        if self.stamp is not None:
            try:
                raw = self.path.read_bytes()
                _require(_file_stamp(self.path)==self.stamp, "读取时专项记录已变化")
                self.original = hashlib.sha256(raw).digest()
                data = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
                storage.validate_data(data, SCHEMA, self.path)
                _require(data["identity"] == self.identity, "账本不属于本分集或原机位置已变")
                for event in data["log"]:
                    self._append(event)
                _require(self._chain == data["head"], "专项历史末项摘要不一致")
            except (ValueError, RecursionError, TypeError, KeyError) as exc:
                raise storage.RecordError("专项记录不一致，保留原件并核对身份、位置和历史，不得覆盖") from exc
        special_locations.check_chain(self.root, self.slot, topic, self.log, self._chain)

    @property
    def head(self):
        """调用方的并发确认值。已固定位置的旧预览不能跨迁址沿用。"""
        return digest([self._chain, self.location_epoch]) if self.location_epoch else self._chain

    def check_delivery_branch(self, branch, run):
        key = _branch(branch)
        if key in self.current:
            _require(self.current[key][1]["run"] == run and self.review_rules[key] == self.rules_revision,
                     "分支已有其他轮次或规则的核查，须先核清实际版本、入口与成片审查轮次")

    def delivery_action_for(self, gap, observed, allow_close):
        """预览与确认都用本次实查结果。相同缺件只在上一次已销项后才能再次登记。"""
        branch = gap["branch"]
        self.check_delivery_branch(branch, gap["run"])
        key = (_branch(branch), special_delivery.issue_id(gap["review"]))
        item = self.issues.get(key)
        if item:
            _require(item.get("delivery") == gap and item["rules"] == self.rules_revision,
                     "已有记录或依据变化，请先核对该事项")
        if observed == "missing" and (not item or item.get("closure")):
            return "report-missing"
        if observed == "matched" and item and not item.get("closure") and allow_close:
            return "close-restored"
        return None

    def _append(self, event):
        _require(event["base"] == self._chain, "专项历史不连续，请核对原分支")
        seq = len(self.log)+1
        if "config" in event:
            if self.config:
                _require(("adoption" in self.config) == ("adoption" in event["config"]),
                         "不允许在旧记录上替换专项采用方式")
            # 仅开关变化不改判规则。切换再切回也不能复活上一轮的决定。
            if any((self.config or {}).get(k)!=event["config"].get(k) for k in ("edition","source","bundle")):
                self.rules_revision = seq
            self.config = event["config"]
            _require(self.config["enabled"] or not self.config["allow_save"], "停用时不能保留自动保存授权")
        _require(self.config is not None, "未找到专项采用设置")
        if self.config.get("auto_close_delivery"):
            _require(self.config["enabled"] and self.config["allow_save"], "停用或只读时不能保留自动销项授权")
        if "supersede" in event or "reopen" in event:
            from . import special_supersede
            special_supersede.replay(self, event, seq)
        if "reviews" in event or "closure" in event or "missing_delivery" in event:
            _require(self.config["enabled"] and self.config["allow_save"], "本集未授权保存专项记录")
        if "missing_delivery" in event:
            _require(set(event) == {"at","base","missing_delivery"}, "须单独登记缺件")
            gap = event["missing_delivery"]
            row = special_delivery.row_for(self.slot, gap)
            key = _branch(row["branch"])
            code = special_delivery.issue_id(gap["review"])
            _require(self.delivery_action_for(gap,"missing",False) == "report-missing",
                     "不能改写其他事项或重复报缺")
            if key not in self.current:
                self.current[key] = (seq, row)
                self.review_rules[key] = self.rules_revision
                if not self.focus:
                    self.focus = row["branch"]
            self.issues[key,code] = dict(item=row["issues"][code], row=row, revision=seq,
                                         delivery=gap, status="pending", rules=self.rules_revision)
        seen = set()
        for row in event.get("reviews", []):
            _validate_record(row, self.identity, self.config)
            key = _branch(row["branch"])
            _require(key not in seen, "同次核查存在同一分支的多份候选")
            seen.add(key)
            parent = row.get("previous_version")
            if parent:
                self._remember_parent(key, parent, event.get("scoped_parents"))
            if key in self.current and "record" in self.current[key][1]:
                _require("record" in row, "续核时不能丢弃已有独立快照")
            self.current[key] = (seq, row)
            self.review_rules[key] = self.rules_revision
            for (owner,code), previous in self.issues.items():
                # 交付登记独立保留。异轮时由 _covers 拦截，回原轮还须按原审查实查。
                if (owner==key and "delivery" not in previous and code not in row["issues"]
                        and not _covers(row,previous)):
                    if previous["status"]=="resolved":
                        previous.update(status="reopened",closure=None)
                        previous.pop("supersession", None)
                    previous["withdrawn_basis"] = True
            for code, item in row["issues"].items():
                old = self.issues.get((key, code))
                basis = _basis(row, item)
                state = dict(item=item,row=row,basis=basis,revision=seq,status="pending",rules=self.rules_revision)
                if old:
                    _require("delivery" not in old, "不能以普通事项改写交付缺件")
                    _require(item.get("approval_object") == old["item"].get("approval_object"),
                             "不能变更既有事项的批准对象")
                    if old["basis"] == basis and old["rules"]==self.rules_revision:
                        state.update(status=old["status"], closure=old.get("closure"))
                        if "supersession" in old:
                            state.update(supersession=old["supersession"], revision=old["revision"])
                    elif old["status"] != "pending":
                        state["status"] = "reopened"
                self.issues[key, code] = state
        # 外部阅读工具的 open 是线索。逐项指回本分支或已登记的适用分支，不替代销项决定。
        for row in event.get("reviews", []):
            key = _branch(row["branch"])
            links = row.get("linked",{})
            opened = set(row.get("record",{}).get("open",[]))
            _require(links.keys() <= opened and not links.keys() & row["issues"].keys(),
                     "关联事项须对应原快照未结项，且不能有双重归属")
            for code in opened:
                link = links.get(code)
                if not link:
                    _require((key,code) in self.issues, "原快照未结项必须保留对应事项或注明关联来源")
                    source = self.issues[key,code]
                else:
                    owner = _branch(link["branch"])
                    _require((owner,link["issue"]) in self.issues and owner != key and owner[1]==key[1]
                             and (not key[2] or not owner[2] or key[2]==owner[2]), "关联未结项的来源不适用")
                    if owner[0] not in self.lineage(key):
                        # 旧写入曾跨画幅借用同名版本关系。保留原文，不让旧关联证明当前前版。
                        _require(not event.get("scoped_parents") and owner[0] in self.lineage(key, legacy=True),
                                 "关联未结项的前版不适用")
                        self.uncertain.add(key)
                    source = self.issues[owner,link["issue"]]
                _require("delivery" not in source, "原件找回不能代替普通快照中的未结事项")
        if "focus" in event:
            _require(_branch(event["focus"]) in seen, "当前入口必须是本次明确复核的分支")
            self.focus = event["focus"]
        if "closure" in event:
            _require(not seen and "config" not in event, "销项必须作为单独的决定")
            note = event["closure"]
            validate_evidence(self.slot, note["proof"])
            key = (_branch(note["branch"]),note["issue"])
            _require(key in self.issues, "本分支无此核查事项")
            _require("supersession" not in self.issues[key], "后版取代须先明确重开，不能直接改成批准")
            gap = self.issues[key].get("delivery")
            if gap:
                _require(note["proof"] == gap["original"] and "approval" not in note,
                         "须以原交付文件本身作为找回证据")
                if note["actor"] == "ai":
                    _require(self.config.get("auto_close_delivery") and note == special_delivery.decision(gap),
                             "未授权或不符合交付缺件的自动销项判据")
            _require(self.issues[key]["rules"]==self.rules_revision and not self.issues[key].get("withdrawn_basis"),
                     "原复核依据已失效，须先在当前规则下重新核查")
            _require(note["reason"].strip() and note["reason"].isprintable(), "请提供实际复核依据")
            self.issues[key].update(status="resolved", closure=note, revision=seq)
        self.log.append(event)
        self._chain = digest(event)

    def parent_for(self, branch):
        return self.parents.get(_branch(branch))

    def check_parent(self, key, parent):
        version, entry, target = key
        _require(self.parents.get(key, parent) == parent, "同分支前版关系冲突")
        # 整片可关联本画幅局部事项，两个方向都不能形成回环。
        work, seen = [parent], set()
        while work:
            current = work.pop()
            _require(current != version, "前版关联不能循环")
            if current not in seen:
                seen.add(current)
                work.extend(v for (other,view,obj),v in self.parents.items()
                            if other==current and view==entry and (not obj or not target or obj==target))

    def _remember_parent(self, key, parent, scoped):
        if not scoped:
            # 旧写入可能把最先确定的前版抄给另一画幅或对象。原关系仅用于重放旧账。
            version = key[0]
            first = self._legacy_parents.setdefault(version, (parent, key))
            _require(first[0] == parent, "旧账前版关系冲突")
            self.lineage(key, legacy=True)
            if first[1] != key:
                self.uncertain.add(key)
                return
        self.check_parent(key, parent)
        self.parents[key] = parent
        self.uncertain.discard(key)

    def lineage(self, key, *, legacy=False):
        version, entry, target = key
        result = []
        while version:
            _require(version not in result, "前版关联不能循环")
            result.append(version)
            version = (self._legacy_parents.get(version,(None,))[0] if legacy
                       else self.parents.get((version,entry,target)))
        return result

    def _inspect(self, evidence, cache):
        return inspect_files(self.root, self.slot, evidence, cache=cache, guard=self.open_guard)

    def _state(self, row, code, state, record, cache):
        item, note = state["item"], state.get("closure")
        sources = {k:state["row"]["evidence"][k] for k in item["refs"]}
        checks = self._inspect(sources,cache)
        # 未再次提到的旧问题仍保留。若其依据已被换版，也不能沿用旧销项。
        invalid = (not _covers(row,state) or bool(state.get("withdrawn_basis")) or
                   state["rules"]!=self.rules_revision or not _valid_run(record,row["run"]))
        result = dict(id=code, branch=state["row"]["branch"], status=state["status"],
                      revision=state["revision"], summary=item["summary"], refs=item["refs"],
                      source_checks=checks, evidence=sources)
        if "supersession" in state:
            from . import special_supersede
            return special_supersede.inspect_result(self, result, state["supersession"], record, cache, invalid)
        invalid |= any(x!="matched" for x in checks.values())
        if gap := state.get("delivery"):
            try:
                actual, observed = special_delivery.inspect(
                    self.root, self.slot, gap["branch"], gap["review"], cache=cache, guard=self.open_guard)
                invalid |= actual != gap
            except AccessChanged:
                raise
            except (OSError, ValueError, RuntimeError):
                observed = "unverified"
            invalid |= observed not in ("missing","matched")
            result.update(delivery=gap, observed=observed)
        if note:
            proof = self._inspect(note["proof"],cache)
            invalid |= any(x!="matched" for x in proof.values()) or not _approval(
                record,item,note,sources,state["row"]["run"])
            result.update(proof_checks=proof, resolution=note)
            if invalid:
                result["status"] = "recheck" if "delivery" in state else "reopened"
        result["recheck"] = invalid
        return result

    def context(self, cache=None):
        """当前读数与长期决定分开返回。缺失、失效和待核都不会自动销项。"""
        data = dict(topic=self.identity["topic"], head=self.head, revision=len(self.log),
                    state="unconfigured", branches=[], focus=None, allow_save=False,
                    auto_close_delivery=bool(self.config and self.config.get("auto_close_delivery")))
        if not self.config:
            return data
        for name in ("allow_save","edition","source","bundle"):
            if name in self.config:
                data[name] = self.config[name]
        if "adoption" in self.config:
            from . import notice_policy
            keys, _ = notice_policy.live(self)
            data.update(notice_policy._flags(keys), kind=self.config["adoption"]["kind"])
            if "use" not in keys:
                return dict(data, state="disabled")
        if not self.config["enabled"]:
            return dict(data,state="disabled")
        data.update(state="active" if self.current else "no_history",focus=self.focus)
        cache = {} if cache is None else cache
        record = project.open_record(self.root, self.slot)
        for key,(seq,row) in self.current.items():
            checks = self._inspect(row["evidence"],cache)
            changed = [k for k,v in checks.items() if v!="matched"]
            issues = [self._state(row,code,item,record,cache)
                      for (where,code),item in self.issues.items() if where==key]
            stale = self.review_rules[key]!=self.rules_revision
            data["branches"].append(dict(**row, revision=seq, checks=checks, changed=changed,
                                         rules_changed=stale, run_invalid=not _valid_run(record,row["run"]),items=issues))
        return data

    def _check_new(self, event):
        cache = {}
        record = project.open_record(self.root, self.slot)
        def verify(evidence):
            for name,state in self._inspect(evidence,cache).items():
                _require(state=="matched",f"原件 {name} 缺失、已变化或无法核对，请重新读取")
        if "closure" in event:
            note = event["closure"]
            key = _branch(note["branch"])
            item = self.issues.get((key,note["issue"]))
            _require(item, "未找到同一对象、同一范围的待核事项")
            if note["actor"] == "ai":
                _require("delivery" in item and self.config.get("auto_close_delivery")
                         and note == special_delivery.decision(item["delivery"]),
                         "AI 只能按已授权的原件找回判据销项")
            row = self.current[key][1]
            _require(_valid_run(record,row["run"]) and _covers(row,item) and not item.get("withdrawn_basis")
                     and item["rules"]==self.rules_revision, "原轮次、规则或事项依据已失效，请先重新核查")
            state = self._state(row,note["issue"],item,record,cache)
            if "delivery" in item:
                _require(not state["recheck"] and state["observed"] == "matched",
                         "原件未按登记恢复或依据已失效，请重新核查")
            _require(state["status"] != "resolved", "本事项已有有效决定，不能重复登记")
            _require(all(v=="matched" for v in state["source_checks"].values()), "先核实已变化的原依据")
            verify(note["proof"])
            _require(_approval(record,item["item"],note,state["evidence"],item["row"]["run"]),
                     "缺少同对象同版本的创作者批准记录")
        for row in event.get("reviews",[]):
            verify(row["evidence"])
            _require(_valid_run(record,row["run"]), "请先核实原轮次和实际答复")

    def document(self):
        return dict(schema_version=1,identity=self.identity,log=self.log,head=self._chain)


def save(root, episode, topic, *, expect, config=None, reviews=None, focus=None, closure=None):
    """一次保存整组变化。调用方须在获准时提供独立的设置或复核结果及读前基线。"""
    _require(closure is None or (isinstance(closure,dict) and closure.get("actor") == "human"),
             "通用销项仅登记本人实际决定。已授权的原件复验请用 close-restored")
    return _save(root, episode, topic, expect=expect, config=deepcopy(config), reviews=deepcopy(reviews),
                 focus=deepcopy(focus), closure=deepcopy(closure))


def delivery_action(root, episode, topic, *, expect, version, entry, review, action):
    """只按指定审查号处理本集原件，不能传入预期字节、自由说明或其他事项。"""
    _require(action in ("report-missing","close-restored"), "未知交付核查操作")
    return _save(root, episode, topic, expect=expect,
                 request=(action, dict(version=version,entry=entry), review))


def _save(root, episode, topic, *, expect, config=None, reviews=None, focus=None, closure=None,
          request=None, settings=None):
    root = _root(root)
    with project.project_lock(root):
        book = Ledger(root,episode,topic)
        from . import notice_policy
        if not notice_policy.managed(book):
            if book.location_epoch and (config is not None or settings is not None):
                with notice_policy.personal_lock():
                    return _update_locked(book, expect, config, reviews, focus, closure, request, settings)
            return _update_locked(book, expect, config, reviews, focus, closure, request, settings)
        _require(config is None and settings is None and reviews is None,
                 "正式采用须通过 policy 设置，复核用 notice，不得以通用入口改写")
        with notice_policy.personal_lock():
            return _update_locked(book, expect, closure=closure, request=request)


def serialize(book):
    return (json.dumps(book.document(),ensure_ascii=False,sort_keys=True,indent=2)+"\n").encode()


def _write_adoption_locked(book, config):
    """仅供持作品锁与个人锁的采用决策调用，不与核查/销项混写。"""
    _require(not book.config or book.config.get("adoption"), "不得覆盖旧专项设置")
    if book.config == config:
        return
    book._append(dict(base=book._chain, at=datetime.now(timezone.utc).isoformat(), config=config))
    storage.validate_data(book.document(), SCHEMA, book.path)
    _commit(book, serialize(book))


def _update_locked(book, expect, config=None, reviews=None, focus=None, closure=None, request=None, settings=None):
    from . import notice_policy, notice_reader
    root, episode, topic = book.root, book.slot, book.identity["topic"]
    def permitted():
        if notice_policy.managed(book):
            keys, _ = notice_policy.live(book, verify=True)
            _require("save" in keys, "已撤销本集保存权限")
            if request and request[0]=="close-restored":
                _require("close" in keys, "已撤销本集自动销项权限")
    permitted()
    _require(expect == book.head, "专项记录或身份已变，请重新读取当前分支后再决定")
    event = {"base":book._chain,"at":datetime.now(timezone.utc).isoformat()}
    if settings is not None:
        config = _settings(book, **settings)
    if config is not None and config != book.config:
        _require(not notice_policy.managed(book) and "adoption" not in config
                 and config.get("source")!=notice_reader.SOURCE and config.get("bundle")!=notice_reader.BUNDLE
                 and (topic!=notice_policy.TOPIC or book.config),
                 "正式专项须通过独立采用设置核准")
        _require(settings is not None or not config.get("auto_close_delivery"),
                 "自动销项须通过独立设置明确授权")
        event["config"] = config
    if request is not None:
        action, branch, review = request
        _require(book.config and book.config["enabled"] and book.config["allow_save"],
                 "本集未启用专项或未授权保存")
        gap, observed = special_delivery.inspect(root, episode, branch, review, guard=book.open_guard)
        planned = book.delivery_action_for(gap, observed, book.config.get("auto_close_delivery"))
        if action == "report-missing":
            _require(observed == "missing", "仅能登记确实缺失的交付原件，现有文件、链接和读失败不能报缺")
            if planned:
                event["missing_delivery"] = gap
        else:
            _require(book.config.get("auto_close_delivery"), "本集未授权自动销项")
            _require(planned == action, "请核实同一审查的未结缺件与实际找回的原件，不能重复销项")
            closure = special_delivery.decision(gap)
    if reviews:
        event["reviews"] = reviews
        if any(isinstance(r,dict) and (r.get("previous_version") or r.get("linked")) for r in reviews):
            event["scoped_parents"] = True
        if focus is not None:
            event["focus"] = focus
    if closure is not None:
        event["closure"] = closure
    if len(event)==2:
        return dict(head=book.head,revision=len(book.log),changed=False)
    # 验结构后再解析任何外来字段。旧记录已在加载时独立校验。
    candidate = dict(book.document(),log=[*book.log,event],head=digest(event))
    storage.validate_data(candidate,SCHEMA,book.path)
    if "reviews" in event or "closure" in event:
        active = event.get("config", book.config) or {}
        _require(active.get("enabled") and active.get("allow_save"), "本集未授权保存专项记录")
    book._check_new(event)
    if "reviews" in event:
        keys = [_branch(r["branch"]) for r in reviews]
        _require(len(keys)==len(set(keys)), "同次核查存在同一分支的多份候选")
        if ("config" not in event and "closure" not in event
                and (focus is None or focus==book.focus)
                and all(book.review_rules.get(k)==book.rules_revision and book.current[k][1]==r
                        and not (k in book.uncertain and r.get("previous_version"))
                        for k,r in zip(keys,reviews))):
            return dict(head=book.head,revision=len(book.log),changed=False)
    book._append(event)
    raw = serialize(book)
    if "missing_delivery" in event:
        _require(special_delivery.inspect(root, episode, branch, review, guard=book.open_guard) == (gap,"missing"),
                 "登记期间原件或审查依据已变化")
    elif closure is not None:
        current = book.issues[_branch(closure["branch"]),closure["issue"]]
        if gap := current.get("delivery"):
            _require(special_delivery.inspect(root, episode, gap["branch"],gap["review"], guard=book.open_guard) == (gap,"matched"),
                     "销项期间原件或审查依据已变化")
    permitted()
    return _commit(book, raw)


def _commit(book, raw):
    root, episode, topic = book.root, book.slot, book.identity["topic"]
    _require(_binding(root,episode,topic)==book.identity and
             special_locations.epoch(root,episode)==book.location_epoch, "分集身份或位置已变，请重新预览")
    path = _path(root,episode,topic)
    _require(_file_stamp(path)==book.stamp,"专项原件在确认期间已变化，请重新核实")
    # 首次答复的自动继承随制作答复一起成功或回滚，后续显式授权另核历史锚点。
    config = book.log[-1].get("config")
    if config and book.location_epoch and "start" not in config.get("adoption", {}):
        path.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
        if special_locations.write_decision(root, _path(root,episode,topic), raw, book=book):
            return dict(head=book.head,revision=len(book.log),changed=True)
    if book.stamp is None:
        path.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
        # 初次建立只允许新增。即使非协作程序同时创建同名文件也不覆盖。
        with tempfile.TemporaryDirectory(dir=path.parent,prefix=".review-") as folder:
            temp = Path(folder)/"new"
            storage.atomic_write(temp,raw)
            os.link(temp,_path(root,episode,topic))
    else:
        _require(hashlib.sha256(path.read_bytes()).digest()==book.original and
                 _file_stamp(path)==book.stamp,"专项原件已被其他程序更改，请重新读取")
        storage.atomic_write(_path(root,episode,topic),raw)
    return dict(head=book.head,revision=len(book.log),changed=True)


def discover(root, episode):
    """只查约定位置。专项损坏不应拦住普通制作，也不能伪装成从未启用。"""
    try:
        root = _root(root)
        directory = _folder(root, episode)
        names = sorted({p.stem for p in directory.glob("*.json")} |
                       set(special_locations.required_topics(root, episode)))
    except (OSError, ValueError, RuntimeError):
        return [{"state":"inconsistent"}]
    found = []
    for name in names:
        try:
            book = Ledger(root,episode,name)
            if (book.config or {}).get("adoption"):
                from . import notice_policy
                keys, _ = notice_policy.live(book)
                found.append(dict(topic=name, state=("active" if book.current else "no_history")
                                  if "use" in keys else "disabled", focus=book.focus,
                                  kind=book.config["adoption"]["kind"], **notice_policy._flags(keys)))
                continue
            if book.config and book.config["enabled"]:
                found.append(dict(topic=name, state="active" if book.current else "no_history",
                                  allow_save=book.config["allow_save"],focus=book.focus))
        except (OSError, ValueError, RuntimeError):
            found.append({"state":"inconsistent","topic":name if TOPIC.fullmatch(name) else None})
    return found


def select(book, *, version=None, entry=None, target=None, previous_version=None, whole=False):
    """明确入口和对象后取唯一核查快照。局部与前版只列来源，不跨对象复用结论。"""
    for field in (version,entry,target,previous_version):
        if field is not None:
            _require(isinstance(field,str) and re.fullmatch(r"[A-Za-z0-9一-鿿][A-Za-z0-9一-鿿_.-]{0,95}",field),
                     "请提供有效的版本、入口和对象标识，不能使用空值")
    data = book.context()
    if data["state"] in ("disabled","unconfigured"):
        return data
    focus = data["focus"] or {}
    _require(not (whole and target is not None), "整集查询不能同时指定局部对象")
    if version is None and entry is None and target is None and not whole:
        target = focus.get("target")
    version = version or focus.get("version")
    entry = entry or focus.get("entry")
    branches = data.pop("branches")
    if not (version and entry):
        return dict(data, selection="choose" if branches else "unknown",
                    available=[b["branch"] for b in branches])
    where = (version,entry,target)
    current = next((r for r in branches if _branch(r["branch"])==where),None)
    previous = book.parents.get(where)
    if previous_version:
        book.check_parent(where,previous_version)
        previous = previous_version
    lineage = book.lineage((previous,entry,target))
    uncertain = any((name,entry,target) in book.uncertain for name in [version,*lineage])
    prior = related = None
    pending, inherited, excluded, affected = [], [], [], []
    for row in branches:
        other, view, obj = _branch(row["branch"])
        if view != entry or other not in [version,*lineage]:
            excluded.append(row["branch"])
            continue
        if other==previous and obj==target:
            prior = row
        if obj != target and target is not None and obj is not None:
            continue
        if other==version and obj is None and target is not None:
            related = row
        if row is not current and (row["changed"] or row["rules_changed"] or row["run_invalid"]):
            affected.append(row["branch"])
        for issue in row["items"]:
            if previous_version and issue.get("disposition") == "superseded":
                from . import special_supersede
                if special_supersede._conflict(book, issue["supersession"], (where, previous_version)):
                    issue.pop("disposition")
                    issue.update(status="reopened", recheck=True)
            if issue["status"]=="resolved":
                continue
            (pending if row is current else inherited).append(issue)
    selected = current if current else prior
    return dict(data, selection="current" if current else "prior" if prior else "unknown",
                requested=dict(version=version,entry=entry,**({"target":target} if target else {})),
                current=current, prior=prior, parent_missing=bool(previous and not prior),
                whole_revision=related and related["revision"], pending=pending, related=inherited,
                excluded=excluded, related_changes=affected,
                parent_uncertain=uncertain,
                needs_recheck=bool(uncertain or not current or selected["changed"] or selected["rules_changed"]
                                   or selected["run_invalid"] or affected
                                   or any(x["recheck"] or x["status"]=="reopened" for x in pending+inherited)))


def history(book):
    events = deepcopy(book.log)
    for event in events:
        event.get("config",{}).pop("local_source",None)
    return dict(head=book.head,revision=len(events),history=events)


def configure(book, *, enabled, allow_save, expect, edition=None, source=None, auto_close_delivery=None):
    return _save(book.root, book.slot, book.identity["topic"], expect=expect,
                 settings=dict(enabled=enabled, allow_save=allow_save, edition=edition, source=source,
                               auto_close_delivery=auto_close_delivery))


def _settings(book, *, enabled, allow_save, edition, source, auto_close_delivery):
    """仅从锁内重读的设置继承，调用者手中的旧配置不能恢复已撤销的许可。"""
    config = dict(book.config or {})
    if edition or source:
        _require(not book.config, "已有来源须由核准的专项提供方核实变更")
        config.update(edition=edition,source=source)
    _require(config.get("source") and config.get("edition"), "初次配置须提供规则版次和完整来源摘要")
    config.update(enabled=enabled,allow_save=allow_save)
    if auto_close_delivery is not None:
        _require(type(auto_close_delivery) is bool, "请明确是否允许自动销项")
    if auto_close_delivery:
        _require(enabled and allow_save, "须先启用专项并允许保存")
        config["auto_close_delivery"] = True
    elif auto_close_delivery is False or not enabled or not allow_save:
        config.pop("auto_close_delivery", None)
    return config
