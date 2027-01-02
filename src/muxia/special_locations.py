"""本机专项位置凭证。只映射回已验证的原址，不保存授权、回执或核查内容。"""
from contextvars import ContextVar
from copy import deepcopy
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import stat
import tempfile

from . import identity, location_apfs, project, storage

_SCHEMA = "special-locations.json"
# 预览仅在当前调用栈里按候选位置重放原有验证，不改变现场文件。
_preview = ContextVar("muxia_location_preview", default=None)
_digest = identity._digest


def _need(ok, message="本机位置凭证或物理目录不一致，请核对原址与原件"):
    if not ok:
        raise storage.RecordError(message)


def _private(path, *, folder=False):
    info = path.lstat()
    _need(os.name == "posix" and info.st_uid == os.getuid() and not info.st_mode & 0o077,
          "位置凭证和上级目录须归本人所有，且仅限本人访问")


def _file():
    return Path.home().resolve()/".xia"/"muxia"/"special-locations"/"positions.json"


def _parents(path):
    for p in (path.parent.parent.parent, path.parent.parent, path.parent):
        _need(p.resolve(strict=True) == p and stat.S_ISDIR(p.lstat().st_mode))
        _private(p, folder=True)


def _read_bytes(path):
    info = path.lstat()
    _need(path.resolve(strict=True) == path and stat.S_ISREG(info.st_mode) and info.st_nlink == 1)
    mark = storage.file_stamp(info)
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(path, flags), "rb") as stream:
        handle = storage.file_stamp(os.fstat(stream.fileno()))
        _need(storage.matches_open_file(mark, handle))
        raw = stream.read()
        _need(handle == storage.file_stamp(os.fstat(stream.fileno())) and
              mark == storage.file_stamp(path.lstat()))
    return raw


def _checksum(table):
    return _digest({k:v for k,v in table.items() if k != "checksum"})


@lru_cache(maxsize=2)
def _decode(raw):
    from .special import _unique
    try:
        table = json.loads(raw.decode(), object_pairs_hook=_unique)
        storage.validate_data(table, _SCHEMA)
        _need(table["checksum"] == _checksum(table))
        sites = [r["site"] for r in table["works"].values()]
        _need(len({s["path"] for s in sites}) == len({s["seal"] for s in sites}) == len(sites))
        for row in table["works"].values():
            _need(type(row["revision"]) is int and Path(row["origin"]).is_absolute())
        for site in [*sites, table["home"], *([table["skill"]] if "skill" in table else [])]:
            _need(type(site["device"]) is int and Path(site["path"]).is_absolute())
        return table
    except (ValueError, RecursionError) as exc:
        raise storage.RecordError("本机专项位置凭证损坏，请核实原件，不能自动重置") from exc


def _load():
    path = _file()
    try:
        path.parent.lstat()
    except FileNotFoundError:
        return None
    _parents(path)
    _need(os.path.lexists(path), "本机位置凭证缺失，保留现场并核对原件")
    _private(path)
    return _decode(_read_bytes(path))


def _stamp(path, salt, info=None):
    return location_apfs.fingerprint(path, info or path.lstat(), salt)


def _site(path, device, salt):
    return dict(path=str(path), device=device, seal=_stamp(path, salt))


def _same(site, path, salt, info=None):
    _need(site["path"] == str(path) and site["seal"] == _stamp(path, salt, info))


def _table():
    table = _preview.get() or _load()
    if table:
        _same(table["home"], Path.home().resolve(), table["salt"])
    return table


def _work(table, root, pid, info=None):
    key = _digest(["project", pid])
    row = table["works"].get(key)
    if row:
        _same(row["site"], root, table["salt"], info)
    else:
        _need(not any(r["site"]["path"] == str(root) for r in table["works"].values()),
              "原址对应另一作品，请先核实")
    return row


def coordinates(path, info, *, pid=None, skill=False):
    """供旧摘要算法使用。只替换已证明连续的历史位置，仍取本次原件的其他属性。"""
    table = _table()
    if table:
        if skill:
            site = table.get("skill")
            if site and str(path) == site["path"]:
                _same(site, path, table["salt"], info)
                return str(path), site["device"]
        elif pid is None:
            _same(table["home"], path, table["salt"], info)
            return str(path), table["home"]["device"]
        else:
            row = _work(table, path, pid, info)
            if row:
                return row["origin"], row["site"]["device"]
    return str(path), info.st_dev


def _identity_work(table, root, *, writing=False):
    """记录包可在另一目录还原和独立重绑，不能借用已固定的专项位置。"""
    pid = project.open_record(root)["project_id"]
    row = table["works"].get(_digest(["project", pid]))
    if row and row["site"]["path"] != str(root):
        if writing and root.stat().st_dev == Path.home().stat().st_dev:
            _need(row["site"]["seal"] != _stamp(root, table["salt"]),
                  "原目录已移动，请先核准专项迁址，不能通过分集重绑代替")
        return None
    return _work(table, root, pid)


def episode_coordinates(root, slot, folder, info):
    table = _table()
    if table:
        root = storage.project_location(root)
        row = _identity_work(table, root)
        if row:
            mark = _stamp(folder, table["salt"], info)
            if slot in row["episodes"]:
                _need(mark == row["episodes"][slot], "分集目录已更换，请核实原集")
            return str(Path(row["origin"])/"分集"/slot), row["site"]["device"]
    return str(folder), info.st_dev


def epoch(root=None, slot=None, *, identity_only=False):
    """写入确认另认当前位置代次。不进入历史事件和 record。"""
    table = _table()
    if table:
        if root is None:
            return _digest([table["home"], Path.home().stat().st_dev, table.get("skill")])
        row = (_identity_work(table, root, writing=True) if identity_only
               else _work(table, root, project.open_record(root)["project_id"]))
        if row:
            return _digest([row["site"], row["revision"], root.stat().st_dev, slot])


def _hash(path):
    return hashlib.sha256(_read_bytes(path)).hexdigest() if os.path.lexists(path) else None


def policy_bytes(root, path):
    raw = _read_bytes(path) if os.path.lexists(path) else None
    table = _table()
    if table:
        row = _work(table, root, project.open_record(root)["project_id"]) if root else table
        if row:
            actual = hashlib.sha256(raw).hexdigest() if raw is not None else None
            _need(row["policy"] == actual, "已核准的采用设置缺失、回退或有未完成写入，请核实原件")
    return raw


def write_decision(root, path, raw, *, book=None):
    """持原有锁。先备齐新原件，再推进摘要，最后安装新原件。

    进程中断时，旧授权不能凭旧字节继续使用。已安装的新文件无需额外确认，
    未装完的保留在原件旁。位置凭证不存放设置正文。
    """
    base = _table()
    if not base:
        return False
    table = deepcopy(base)
    row = _work(table, root, project.open_record(root)["project_id"]) if root else table
    if not row:
        return False
    before = _hash(path)
    if book is not None:
        _need(before == (book.original.hex() if book.stamp else None))
        row["history"].setdefault(book.slot, {})[book.identity["topic"]] = book.document()["head"]
    else:
        _need(before == row["policy"], "采用设置已变化，不能覆盖")
        row["policy"] = hashlib.sha256(raw).hexdigest()
        if root is None:
            setting = json.loads(raw)
            if "directory" in setting:
                directory = Path(setting["directory"])
                if table.get("skill",{}).get("path") != str(directory):
                    table["skill"] = _site(directory, directory.stat().st_dev, table["salt"])
    table["checksum"] = _checksum(table)
    _decode(_raw(table))
    prepared = path.with_name("." + path.name + ".pending")
    _need(not os.path.lexists(prepared), "上次授权写入未完成，请保留新旧原件并核对")
    with tempfile.TemporaryDirectory(dir=path.parent, prefix=".prepare-") as tmp:
        ready = Path(tmp)/"new"
        storage.atomic_write(ready, raw)
        ready.chmod(0o600)
        os.link(ready, prepared)
        ready.unlink()
    try:
        _need(_table() == base and _hash(path) == before and _read_bytes(prepared) == raw)
        if root:
            _work(table, root, project.open_record(root)["project_id"])
        storage.atomic_write(_file(), _raw(table))
    except BaseException:
        if _load() == base and _read_bytes(prepared) == raw:
            prepared.unlink()
        raise
    _need(_table() == table and _hash(path) == before and _read_bytes(prepared) == raw)
    if before is None:
        os.link(prepared, path)
        prepared.unlink()
    else:
        os.replace(prepared, path)
    return True


def required_topics(root, slot):
    """按原有账目核对，不让暂时缺失的旧试点被当成从未采用。"""
    table = _table()
    if table:
        row = _work(table, root, project.open_record(root)["project_id"])
        if row:
            return row["history"].get(slot, {})
    return {}


def check_chain(root, slot, topic, log, head):
    """读取也要证明本次历史延续了最近一次位置核准时的记录。"""
    from .special import _path
    topics = required_topics(root, slot)
    _need(all(_path(root, slot, name).is_file() for name in topics), "已核准的专项账本缺失，请先核对原件")
    old = topics.get(topic)
    _need(not old or old == head or any(e["base"] == old for e in log),
          "专项记录缺失或历史回退，请先核对原件")


def _empty_address(old):
    _need(old.is_absolute() and old.resolve() == old, "须指定上次核准的物理绝对路径")
    try:
        old.lstat()
    except FileNotFoundError:
        return
    raise storage.RecordError("原址仍有目录、文件或链接，不能办理迁址")


def _inputs(root, slots, row):
    """只取本次需要的元数据和核查历史。遗漏分集、链接、损坏旧账均须先解决。"""
    from . import notice_policy as policy, notice_reader as reader, special
    old = policy._read()
    work = policy._read(root)
    if old and "directory" in old:
        _need(reader.verify(old["directory"]) == old["instance"], "正式包身份不符")
    local = identity.overview(root)
    if local:
        _need(all(e["status"] in ("bound","unregistered") for e in local["episodes"].values()),
              "请先核实永久分集身份和原位置")
    folder = root/"private"/"专项核查"
    if os.path.lexists(folder):
        _need(folder.resolve() == folder and folder.is_dir())
        for path in folder.iterdir():
            if path.is_dir() or path.is_symlink():
                _need(path.name in slots and not path.is_symlink(), "专项分集与原集不符，请核实")
    heads, history = [], {}
    for slot in slots:
        directory = special._folder(root, slot)
        for p in sorted(directory.glob("*.json")):
            b = special.Ledger(root, slot, p.stem)
            _need(b.path == p and b.stamp is not None)
            heads.append([slot, b.original.hex(), b.stamp])
            history.setdefault(slot, {})[p.stem] = b.document()["head"]
    _need(all(topics.keys() <= history.get(slot, {}).keys()
              for slot, topics in row["history"].items()), "原专项记录缺失，不能确认迁移")
    row["history"] = history
    files = ["项目.yaml", identity.FILE, identity.LOCAL, *[f"分集/{s}/制作记录.yaml" for s in slots]]
    signatures = {name:hashlib.sha256(_read_bytes(root/name)).hexdigest()
                  for name in files if os.path.lexists(root/name)}
    return dict(owner=old, work=work, heads=heads, files=signatures)


def _plan(root, previous_device, source):
    from . import notice_policy as policy
    pid = project.open_record(root)["project_id"]
    slots = project.episode_ids(root)
    for slot in slots:
        project.open_record(root, slot)
    base = _load()
    home = Path.home().resolve()
    dev = root.stat().st_dev
    origin_dev = previous_device if previous_device is not None else dev
    _need(type(origin_dev) is int and origin_dev > 0 and dev == home.stat().st_dev,
          "须为本机同一启动数据卷，原设备号须有明确依据")
    key = _digest(["project", pid])
    if base:
        _same(base["home"], home, base["salt"])
        table = deepcopy(base)
    else:
        salt = _digest(["site", key, str(home), str(root)])[:32]
        table = dict(schema_version=1, salt=salt, home=_site(home, origin_dev, salt), works={},
                     policy=_hash(policy._path()))
    salt = table["salt"]
    row = table["works"].get(key)
    if source is not None:
        _need(previous_device is None and row and str(source) == row["site"]["path"],
              "迁址须先在原址核准位置，再提供上次核准地址")
        _empty_address(Path(source))
        _need(row["site"]["seal"] == _stamp(root, salt), "新位置不是原目录，不能从副本继承")
        _need(row["episodes"].keys() == set(slots), "分集清单已变，请先在核准的原址复核全部分集")
        row["site"]["path"] = str(root)
        row["revision"] += 1
        action = "relocate"
    elif row:
        _need(previous_device is None, "已核准的作品不可重设原设备号")
        _same(row["site"], root, salt)
        action = "verified"
    else:
        row = dict(site=_site(root, origin_dev, salt), origin=str(root), revision=1,
                   episodes={}, history={}, policy=_hash(policy._path(root)))
        table["works"][key] = row
        action = "pin"
    _need(row["episodes"].keys() <= set(slots), "原分集缺失，不能重绑")
    for slot in slots:
        path = root/"分集"/slot
        mark = _stamp(path, salt)
        _need(row["episodes"].setdefault(slot, mark) == mark, "分集目录不是原件")
    token = _preview.set(table)
    try:
        owner = policy._read()
        if owner and "directory" in owner:
            path = Path(owner["directory"])
            if not table.get("skill") or table["skill"]["path"] != str(path):
                table["skill"] = _site(path, origin_dev, salt)
        evidence = _inputs(root, slots, row)
        table["checksum"] = _checksum(table)
        _decode(_raw(table))
    finally:
        _preview.reset(token)
    if previous_device is not None:
        _need(evidence["work"] or evidence["heads"] or identity.LOCAL in evidence["files"],
              "没有可核对旧位置的作品设置或专项记录")
    ticket = _digest([base, table, dev, evidence, previous_device, action])
    return table, dict(action=action, expect=ticket, episodes=slots, ledgers=len(evidence["heads"]),
                       needs_write=base!=table, changed=False, revision=row["revision"])


def _raw(table):
    return (json.dumps(table, ensure_ascii=False, indent=2, sort_keys=True)+"\n").encode()


def location(root, *, previous_device=None, source=None, apply=False, expect=None):
    """不搬移目录，不写跨项目登记。只在原件均能独立复核后固定对应关系。"""
    from . import notice_policy as policy, special
    _need(type(apply) is bool and ((apply and expect) or (not apply and expect is None)),
          "请先只读预览，确认须同时提供 --apply 和本次 --expect")
    given = Path(root).absolute()
    root = special._root(root)
    _need(root == given and root.resolve(strict=True) == root, "请使用无链接的物理路径")
    initial, preview = _plan(root, previous_device, source)
    if not apply:
        return preview
    _need(preview["expect"] == expect, "预览已失效，请核对原件和当前位置")
    dest = _file()
    with project.project_lock(root):
        policy._ensure_personal_dir(dest.parent.parent)
        for folder in (dest.parent.parent.parent, dest.parent.parent):
            _private(folder, folder=True)
        with policy.personal_lock():
            table, view = _plan(root, previous_device, source)
            _need((table, view) == (initial, preview), "预览已失效，请核对原件和当前位置")
            if not view["needs_write"]:
                return view
            with tempfile.TemporaryDirectory(dir=dest.parent.parent, prefix=".location-") as temp:
                staged = Path(temp)/"ready"
                staged.mkdir(mode=0o700)
                ready = staged/dest.name
                storage.atomic_write(ready, _raw(table))
                ready.chmod(0o600)
                _need(_plan(root, previous_device, source) == (table, view), "位置或历史已变，请重新核实")
                if os.path.lexists(dest.parent):
                    _parents(dest)
                    os.replace(ready, dest)
                else:
                    os.rename(staged, dest.parent)
            return dict(view, changed=True, needs_write=False)
