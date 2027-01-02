"""内容提示采用设置。只有新建、首次正式答复或明确设置才会固定选择。"""
from contextlib import contextmanager, ExitStack, nullcontext
import json
import logging
import os
from pathlib import Path
import stat
from uuid import uuid4

from . import identity, notice_reader as reader, project, special, special_locations, storage
from .special import _require, digest


TOPIC = "video-notice"
PINS = digest([reader.STANDARD, reader.SKILL_MANIFEST, reader.SOURCE, reader.BUNDLE, 3])
SCHEMA = "notice-policy.json"
WORK = "private/专项核查/采用设置.json"
RIGHTS = ("use", "run", "save", "close")


def _nonce():
    return digest(uuid4().hex)


def _path(root=None):
    if root is None:
        base, name = Path.home().resolve(), ".xia/muxia/video-notice.json"
    else:
        base, name = root, WORK
    path = base / name
    _require(path.resolve() == path and not path.is_symlink(), "专项设置不能使用链接")
    if os.path.lexists(path):
        meta = path.lstat()
        _require(stat.S_ISREG(meta.st_mode) and meta.st_nlink == 1, "请核实本机专项设置原件")
    return path


def _binding(root=None, *, staged=None, pid=None):
    base = root or Path.home().resolve()
    info = (staged or base).stat()
    if root and not pid:
        pid = project.open_record(root)["project_id"]
    name, device = ((str(base), info.st_dev) if staged else
                    special_locations.coordinates(base, info, pid=pid))
    return digest([identity._host(), name, device, info.st_ino,
                   getattr(info, "st_birthtime", None), pid])


def _read(root=None):
    path = _path(root)
    raw = special_locations.policy_bytes(root, path)
    if raw is None:
        return None
    data = json.loads(raw.decode(), object_pairs_hook=special._unique)
    storage.validate_data(data, SCHEMA, path)
    _require(data["scope"] == ("work" if root else "personal") and data["binding"] == _binding(root)
             and data["pins"] == PINS, "采用设置的位置、作品或来源已变，请核实，勿跨机沿用")
    return data


def _ensure_personal_dir(folder):
    # parents=True 只将指定权限用于末级目录。共享的 .xia 也要在首次创建时显式指定。
    for directory in (folder.parent, folder):
        directory.mkdir(mode=0o700, exist_ok=True)
        _require(directory.resolve() == directory, "专项设置不能使用链接")


def _store(root, data, *, creating=False):
    path = _path(root)
    storage.validate_data(data, SCHEMA, path)
    if root is None:
        _ensure_personal_dir(path.parent)
    else:
        path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    raw = (json.dumps(data, ensure_ascii=False, indent=2)+"\n").encode()
    if creating or not special_locations.write_decision(root, _path(root), raw):
        storage.atomic_write(_path(root), raw)


@contextmanager
def personal_lock(*, existing_only=False):
    path = _path().with_suffix(".lock")
    if not existing_only:
        _ensure_personal_dir(path.parent)
    with storage.file_lock(path, existing_only=existing_only):
        yield


def _available(policy, parent=None):
    if not policy or policy["mode"] == "off":
        return {}
    granted = {}
    for key in RIGHTS:
        if key not in policy["grants"] or (parent is not None and (
                key not in parent or policy["parent"].get(key) != parent[key])):
            break
        granted[key] = policy["grants"][key]
    return granted


def _personal(old, mode, keys, **other):
    return dict(schema_version=1, scope="personal", binding=_binding(),
                mode=mode, revision=_nonce(), pins=PINS,
                grants={key: (old or {}).get("grants", {}).get(key) or _nonce() for key in keys}, **other)


def _work(root, old, kind, parent, keys, **creation):
    # 每项授权分别绑定父级代次。关闭再开启，旧集也不能取得新的权限。
    grants = _available(old,parent)
    bound = _binding(root, **creation)
    return dict(schema_version=1, scope="work", binding=bound, kind=kind,
                mode="adopt" if keys else "off", revision=_nonce(), pins=PINS,
                grants={k:grants.get(k) or _nonce() for k in keys}, parent={k:parent[k] for k in keys})


@contextmanager
def _optional_read():
    """仅用于普通创作的采用准备，绝不包住保存、正式查询或创作回调。"""
    try:
        yield
    except (OSError, ValueError, RuntimeError):
        logging.getLogger(__name__).warning(
            "警告：内容提示专项设置或本机绑定无法核实，已跳过本次自动采用。"
            "原设置保留，普通创作继续。核实后请明确选择，不能补套默认。")


def new_work(root, pid, kind):
    """仅 init 的临时新作执行。恢复记录包和新增集均不读取新作默认。"""
    _require(kind in (None, "series", "single"), "请选择系列或独立短片")
    owner = None
    with _optional_read():
        owner = _read()
    if not owner or owner["mode"] != "new":
        return None
    def prepare(staged):
        with ExitStack() as locks:
            data = None
            with _optional_read():
                locks.enter_context(personal_lock())
                _require(_read() == owner, "新作默认已变")
                live = _available(owner)
                data = _work(root, None, kind or "unknown", live, live, staged=staged, pid=pid)
            if data is not None:
                _store(staged, data, creating=True)
                if kind is None:
                    logging.getLogger(__name__).warning(
                        "内容提示尚未确定作品类型。请在分集开工前用 special policy 明确 "
                        "--kind series 或 --kind single 及采用选择。")
    return prepare


def _started(record):
    return any(r.get("user_reply") and not r.get("missing_fields") and r["status"] != "待答"
               for r in record["stage_runs"])


def _empty(root, slot, record):
    folder = root / "分集" / slot
    board = folder / "分镜.yaml"
    # Finder 的目录元数据不算创作材料，不由此忽略同名目录、链接或其他隐藏稿。
    def metadata(path):
        if path.name != ".DS_Store":
            return False
        info = path.lstat()
        return stat.S_ISREG(info.st_mode) and info.st_nlink == 1
    return (not _started(record) and set(record) <= {"schema_version", "episode", "stage_runs"}
            and {p.name for p in folder.iterdir() if not metadata(p)} == {"制作记录.yaml", "分镜.yaml"}
            and not board.is_symlink() and board.is_file()
            and board.read_bytes() == (storage.ROOT / "templates/episode/分镜.yaml").read_bytes())


def _first(run):
    original = (run["revisions"][0]["previous"] if run.get("revisions") else run)
    return digest([run["run_id"], run["stage"], original.get("user_reply"), original.get("mode"),
                   original.get("additional_replies"), original.get("final_decider")])


def _config(kind, keys, choice, run=None):
    lock = dict(parent=keys, kind=kind, pins=PINS, choice=choice)
    if run:
        lock["start"] = _first(run)
    return dict(enabled="use" in keys, allow_save="save" in keys, auto_close_delivery="close" in keys,
                edition=reader.EDITION, source=reader.SOURCE, bundle=reader.BUNDLE, adoption=lock)


def managed(book):
    return "adoption" in (book.config or {})


def _legacy(book):
    if book.config:
        return not managed(book)
    # 兼容已有人用不同短名保留同一试点，不在旁边再建一本。
    for path in book.path.parent.glob("*.json"):
        old = special.Ledger(book.root, book.slot, path.stem)
        if old.config and (path.stem in ("notice","video_notice") or
                           old.config["edition"].endswith("draft.14")):
            return True
    return False


def live(book, *, verify=False):
    """现场许可只取交集，记录中的历史授权不能单独生效。"""
    cfg = book.config
    lock = cfg["adoption"]
    owner, work = _read(), _read(book.root)
    current = _available(work, _available(owner))
    usable = {}
    if (cfg["enabled"] and lock["pins"] == PINS and work and work["kind"] == lock["kind"]
            and (cfg["edition"], cfg["source"], cfg.get("bundle")) == (reader.EDITION,reader.SOURCE,reader.BUNDLE)
            and (lock["kind"] != "single" or project.episode_ids(book.root) == [book.slot])):
        if "start" in lock:
            runs = project.open_record(book.root, book.slot)["stage_runs"]
            if not any(_first(r) == lock["start"] and r["status"] != "待答" for r in runs):
                current = {}
        for key in RIGHTS:
            if key not in current or current[key] != lock["parent"].get(key):
                break
            usable[key] = current[key]
    if verify:
        _require("run" in usable and owner.get("directory") and
                 reader.verify(owner["directory"]) == owner["instance"], "本集未授权运行或正式来源已变")
    return usable, owner


def _flags(keys):
    return dict(enabled="use" in keys, allow_run="run" in keys,
                allow_save="save" in keys, auto_close_delivery="close" in keys)


def _permissions(parent, requested):
    keys = {}
    for name in RIGHTS:
        value = requested.get(name)
        _require(value is None or type(value) is bool, "授权值须明确")
        if value is True:
            _require(name in parent and len(keys) == RIGHTS.index(name), "本项超出已授权的范围")
        if value is not False and name in parent and len(keys) == RIGHTS.index(name):
            keys[name] = parent[name]
    return keys


def _tier(root, slot):
    owner = _read()
    work = _read(root) if root else None
    book = special.Ledger(root, slot, TOPIC) if slot is not None else None
    record = project.open_record(root, slot) if slot is not None else None
    settings = work if root else owner
    live_parent = _available(owner)
    keys = _available(work, live_parent) if root else live_parent
    view = dict(scope="episode" if slot is not None else "work" if root else "personal",
                mode=(settings or {}).get("mode","unset"), kind=(work or {}).get("kind"),
                expect=digest([PINS,_binding(root),owner,work,book and book.head,record,
                               special_locations.epoch(root,slot)]))
    if book:
        view.update(head=book.head, started=not _empty(root,slot,record))
        if managed(book):
            keys, _ = live(book)
            view["mode"] = book.config["adoption"]["choice"]
        else:
            view["mode"] = "legacy" if _legacy(book) else "unlocked"
            keys = {}
    if view["kind"]=="unknown":
        view["warning"] = "作品类型待确认，未固定本集采用。请核实系列或独立短片。"
    if keys:
        view.update(standard=dict(reader.STANDARD), skill_manifest_sha256=reader.SKILL_MANIFEST,
                    protocol=3, source=reader.SOURCE)
    return owner, work, book, dict(view, **_flags(keys))


def settings(root=None, slot=None, *, choice=None, expect=None, kind=None, directory=None,
             run=None, save=None, close=None, confirm=False):
    root = special._root(root) if root is not None else None
    if slot is not None:
        project._episode_id(slot)
        _require(root is not None, "请明确作品")
    flags = dict(run=run, save=save, close=close)
    supplied = any(v is not None for v in flags.values())
    if not choice:
        _require(not (supplied or expect or directory or kind or confirm), "变更设置须显式指定 --set")
        return _tier(root, slot)[-1]
    _require(not root or directory is None, "只在个人设置中指定正式 Skill")
    _require(not kind or (root and slot is None and kind in ("series","single")), "作品类型只在作品级设置")
    _require(choice != "off" or not (supplied or directory), "停用不得附带授权")
    # 所有需要两把锁的入口都先取作品锁，再取个人锁。
    with project.project_lock(root) if root else nullcontext(), personal_lock():
        owner, work, book, view = _tier(root, slot)
        _require(expect == view["expect"], "范围、设置或依据已变，请重读后决定")
        if root is None:
            _require(choice in ("new","manual","off"), "个人请选择新作默认、仅手动或停用")
            old = owner or {}
            if choice == "off":
                data = _personal(owner, choice, {})
            else:
                source = {}
                if directory is not None:
                    path = Path(directory).absolute()
                    source = dict(directory=str(path), instance=reader.verify(path))
                elif "directory" in old:
                    source = {k:old[k] for k in ("directory","instance")}
                changed = source.get("instance") != old.get("instance")
                existing = {} if changed else _available(owner)
                rights = _permissions(dict.fromkeys(RIGHTS,True), _retain(existing,flags))
                _require("run" not in rights or source, "请先核准完整正式 Skill 目录")
                data = _personal(None if changed else owner, choice, rights, **source)
            _store(None, data)
        else:
            _require(choice in ("adopt","inherit","off"), "请选择采用、恢复继承或停用")
            parent = _available(owner)
            if not book:
                kind = kind or (work or {}).get("kind")
                _require(kind in ("series","single"), "请明确作品为系列或独立短片")
                _require((work or {}).get("kind", "unknown") in ("unknown",kind), "类型已固定，不自动迁移")
                off = choice=="off" or (choice=="inherit" and (owner or {}).get("mode")!="new")
                _require(off or parent, "无本机授权，请先核实个人设置")
                # 即使存量作品有冲突，也允许停用已有选择。
                if kind=="single" and not (off and (work or {}).get("kind")=="single"):
                    _require(len(project.episode_ids(root)) <= 1, "已有多个分集，不能按独立短片采用")
                # 恢复继承只选定上级采用的版本，恢复任何已撤权限都须明示。
                flags = _retain(_available(work,parent),flags)
                _store(root, _work(root, work, kind, parent, {} if off else _permissions(parent,flags)))
            else:
                _require(work and work["kind"] in ("series","single"), "请先核准作品级设置和类型")
                _require(view["mode"]!="legacy", "旧试点须保留，不自动迁移")
                _require(choice=="off" or not (view["started"] or book.config) or confirm is True,
                         "已开工或已有设置，须确认 --confirm-current")
                available = _available(work,parent)
                _require(choice=="off" or available, "本机或作品已停用，须重新核准")
                _require(work["kind"]!="single" or project.episode_ids(root)==[slot], "独立短片只能有一个实际槽位")
                flags = _retain(live(book)[0] if book.config else {},flags)
                keys = {} if choice=="off" else _permissions(available,flags)
                special._write_adoption_locked(book, _config(work["kind"],keys,choice))
        return _tier(root,slot)[-1]


def _retain(existing, flags):
    # 撤销上级许可也撤销依赖项。再次开启不补回先前被撤销的许可。
    result = {}
    denied = False
    for key, value in flags.items():
        if value is None:
            value = key in existing and not denied
        result[key] = value
        denied |= not value
    return result


def _prepare_start(locks, root, slot, record, run):
    if not os.path.lexists(root/WORK) or not _empty(root,slot,record):
        return
    work = _read(root)
    _require(work is not None, "开工时作品设置已移走")
    if work["mode"]!="adopt":
        return
    if work["kind"]=="unknown" or (work["kind"]=="single" and project.episode_ids(root)!=[slot]):
        logging.getLogger(__name__).warning(
            "内容提示未固定本集采用。请先核实作品类型和分集范围，已开工集须单独确认。")
        return
    book = special.Ledger(root,slot,TOPIC)
    if book.config or _legacy(book):
        return
    owner = _read()
    available = _available(work, _available(owner))
    if not available:
        return
    locks.enter_context(personal_lock())
    _require(_read() == owner, "开工时个人设置已变")
    return book, _config(work["kind"],available,"inherit",run)


@contextmanager
def starting(root, slot, record, run):
    """已持作品锁。先准备只在本次开工答复落地后才生效的首个配置。"""
    with ExitStack() as locks:
        prepared = None
        with _optional_read():
            prepared = _prepare_start(locks,root,slot,record,run)
        if prepared is None:
            yield
            return
        book, config = prepared
        special._write_adoption_locked(book, config)
        try:
            yield
        except BaseException:
            if book.path.read_bytes() == special.serialize(book) and project.open_record(root,slot)==record:
                book.path.unlink()
            raise
