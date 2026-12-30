"""作品外的离线审阅副本。只读核对实际输入，不产生制作决定。"""

import hashlib
import json
import os
from pathlib import Path
import re
import stat

from . import identity, project, special_evidence, storage


def add_commands(top, leaf):
    group = top.add_parser("review", help="离线审阅副本与只读核对").add_subparsers(dest="action", required=True)
    for kind, label in (("board", "交互分镜"), ("cue", "录音提词"), ("watch", "看片审阅"),
                        ("desk", "同一剪辑的连续审阅")):
        p = leaf(group, kind, label + "，输入文件使用作品内相对路径", episodes="required")
        p.add_argument("--version", required=True, help="本次审阅的版本标识，不代表定稿")
        p.add_argument("--out", type=Path, required=True, help="作品外的新目录")
        p.add_argument("--font", help="已核准的本地 OFL 字体（TTF 或 OTF）")
        p.add_argument("--font-license", help="与该字体配套的开源许可全文")
        p.add_argument("--font-bold", help="同一开源字族、共用该许可的粗体原件")
        if kind == "desk":
            p.add_argument("--plan", type=Path, required=True, help="本次核准的审阅时码与来源清单 JSON")
        if kind in ("board", "cue"):
            p.add_argument("--revision", help="本集另存的带台词编号的 Fountain 修订稿，仅试排")
        if kind == "board":
            p.add_argument("--image", action="append", default=[], help="镜号=参考图路径，可重复")
            p.add_argument("--line", action="append", default=[], help="镜号=试排台词编号，供修订稿增补，可重复")
            p.add_argument("--sheet", help="本集已导出的分镜表路径，用于核对批注原值")
            p.add_argument("--notes", type=Path, help="旧分镜批注 JSON，冲突时停止导出")
        else:
            p.add_argument("--video", required=kind in ("watch", "desk"), help="主片路径")
            p.add_argument("--subtitles", help="本集 UTF-8 SRT 或 WebVTT 文件")
        if kind in ("cue", "desk"):
            p.add_argument("--music", help="伴奏文件路径")
        if kind == "cue":
            p.add_argument("--line-ids", action="store_true", help="字幕编号明确为台词编号，须逐条对应")
            p.add_argument("--task", help="仅按本集语音任务选句和排序")
        if kind in ("watch", "desk"):
            p.add_argument("--burned-in", action="store_true", help="片内已有字幕，校对字幕默认在画面外阅读")
            p.add_argument("--compare", help="另一个画幅或剪辑的实际文件")
            p.add_argument("--compare-version", help="对照片版本和画幅标识")
        if kind == "watch":
            p.add_argument("--chapter", action="append", default=[], help="起始毫秒=章节名，可重复")
            p.add_argument("--point", action="append", default=[], help="毫秒=关键点，可重复")
            p.add_argument("--subtitle-frames", help="本集已核定的主片与字幕帧表 JSON")
            p.add_argument("--map", help="绑定两片摘要、依据和对应毫秒的本集 JSON")
    copy = group.add_parser("inspect", help="仅核对离线包清单和副本，不读取作品")
    copy.add_argument("--bundle", type=Path, required=True)
    copy.add_argument("--expect", required=True, help="生成时保留的清单 SHA-256")
    copy.add_argument("--json", action="store_true")
    check = leaf(group, "verify", "复核离线副本、实际作品与来源，仅读取", episodes="required")
    check.add_argument("--bundle", required=True, type=Path, help="已生成的本地审阅目录")
    check.add_argument("--expect", help="生成时取得的清单 SHA-256，交接时建议提供")
    cache = leaf(group, "cache", "只读统计明确指定的本集缓存目录，不删除", episodes="required")
    cache.add_argument("--dir", required=True, help="本集内缓存的作品相对路径")


def _digest(raw):
    return hashlib.sha256(raw).hexdigest()


def _encode(obj):
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()


def read_json(raw):
    def unique(pairs):
        value = dict(pairs)
        if len(value) != len(pairs):
            raise ValueError("JSON 字段不能重复")
        return value
    try:
        result = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=unique)
        if not isinstance(result, dict):
            raise ValueError("需要 JSON 对象")
        _encode(result)
        return result
    except (ValueError, RecursionError) as error:
        raise ValueError("无法识别此 JSON，请核对格式和字段") from error


def _context(root, slot):
    info = project.open_record(root)
    record = project.open_record(root, slot)
    public = storage.safe_target(root, identity.FILE)
    uid = None
    if os.path.lexists(public):
        if public != public.resolve() or not public.is_file():
            raise ValueError("请核实作品的分集身份表")
        rows = identity.validate(storage.read_yaml(public), info["project_id"])
        uid = rows.get(slot, {}).get("episode_id")
    return dict(project_id=info["project_id"], episode=slot, episode_id=uid), record


def _relative(slot, name, *, shared=True):
    special_evidence.validate_evidence(slot, {"input": {"path": name, "sha256": "0"*64}})
    allowed = (f"分集/{slot}/", "系列设定/", "共享素材/") if shared else (f"分集/{slot}/",)
    if not name.startswith(allowed):
        raise ValueError("请选择本集目录内的文件" + ("或作品的系列设定、共享素材" if shared else ""))
    return name


def _unchanged(root, slot, sources):
    checks = special_evidence.inspect_files(root, slot, sources)
    for key, state in checks.items():
        if state != "matched":
            raise ValueError(f"来源已变、缺失或无法核实，旧依据冲突：{sources[key]['path']}")


def _bindings(record, ids):
    """整份剧本取完整外置索引，分镜与任务只取实际使用的正文台词。"""
    index = record.get("dialogue_index", {})
    rows = index.get("lines", {})
    used = rows if ids is None else {key: rows[key] for key in ids if key in rows}
    return {"ids": ids, "sha256": _digest(_encode([index.get("sha256") if used else None, used]))}


def _check_bindings(basis, record):
    if "script" not in basis["sources"]:
        return
    value = basis.get("dialogue")
    ids = value.get("ids") if isinstance(value, dict) else None
    if (ids is not None and (not isinstance(ids, list) or not all(isinstance(k, str) for k in ids))
            or _bindings(record, ids) != value):
        raise ValueError("外置台词编号与原稿的绑定已变化，旧依据失效，请重新审阅")


def _version(label):
    if not label or not label.strip() or not label.isprintable() or re.search(r"[:/\\]", label) or len(label) > 100:
        raise ValueError("请用简短的版本名称，不能包含目录")
    return label


class Snapshot:
    """复制允许的文件至新目录，文本、媒体均按实际读取的原字节留据。"""

    def __init__(self, root, folder, slot):
        self.root, self.folder, self.slot = root, folder, slot
        self.context, self.record = _context(root, slot)
        self.base = f"分集/{slot}/"
        self.sources = {}
        self.media = []

    def read(self, key, name, *, shared=False, copy_to=None):
        _relative(self.slot, name, shared=shared)
        try:
            with special_evidence._open(self.root, name) as (source, _):
                if copy_to is not None:
                    hasher = hashlib.sha256()
                    with copy_to.open("xb") as dest:
                        while chunk := source.read(1024 * 1024):
                            dest.write(chunk)
                            hasher.update(chunk)
                    digest = hasher.hexdigest()
                    raw = None
                else:
                    raw = source.read(32*1024*1024 + 1)
                    if len(raw) > 32*1024*1024:
                        raise ValueError(f"文字或字体过大，无法打包：{name}")
                    digest = _digest(raw)
        except special_evidence._Unstable as exc:
            raise ValueError("输入正在变化，请重新核对") from exc
        if key in self.sources:
            raise ValueError("重复的审阅输入")
        self.sources[key] = dict(path=name, sha256=digest)
        return raw

    def asset(self, key, name, kind, version):
        from .review_media import probe

        suffix = Path(name).suffix.lower()
        if not re.fullmatch(r"\.[a-z0-9]{2,5}", suffix):
            raise ValueError("请指定带明确后缀的媒体文件")
        url = f"media/{len(self.media)+1:03d}{suffix}"
        actual = self.folder / url
        actual.parent.mkdir(exist_ok=True)
        self.read(key, name, shared=kind != "video", copy_to=actual)
        info = probe(actual, kind)
        asset = dict(**self.sources[key], url=url, version=_version(version), kind=kind, **info)
        self.media.append(asset)
        return asset


def _build(root, folder, args):
    from . import review_data, review_page

    snap = Snapshot(root, folder, args.episode)
    data = review_data.prepare(snap, args)
    font = review_page.font_inputs(snap, args)
    basis = dict(**snap.context, mode=args.action, version=_version(args.version),
                 sheet=getattr(args, "sheet", None), sources=snap.sources,
                 selection_sha256=_digest(_encode(data)))
    if "script" in snap.sources:
        ids = None
        if args.action == "board":
            ids = sorted({l["id"] for shot in data["shots"] for l in shot["lines"] if not l["revision"]})
        elif args.task is not None:
            ids = sorted(l["id"] for l in data["lines"])
        basis["dialogue"] = _bindings(snap.record, ids)
    data.update(basis=basis, media=snap.media)
    if getattr(args, "notes", None):
        review_data.check_notes(args.notes, data)
    page = review_page.render(data, font).encode()
    (folder / "index.html").write_bytes(page)
    files = {"index.html": _digest(page)}
    for asset in snap.media:
        files[asset["url"]] = asset["sha256"]
    if font:
        for path in (font["file"], font["license"], *font.get("additional", [])):
            files[path] = _digest((folder / path).read_bytes())
    if args.action == "desk":
        for view in ("board", "cue", "watch"):
            # 只交接视图名，所有页面在同一文档内切换，避免跨本地文件共享存储。
            short = (f'<!doctype html><meta charset="utf-8"><meta http-equiv="refresh" '
                     f'content="0;url=index.html#{view}"><title>幕夏</title>').encode()
            name = view + ".html"
            (folder/name).write_bytes(short)
            files[name] = _digest(short)
    manifest = _encode(dict(schema=1, basis=basis, files=files))
    (folder / "manifest.json").write_bytes(manifest)
    _unchanged(root, args.episode, snap.sources)
    context, record = _context(root, args.episode)
    if context != snap.context:
        raise ValueError("导出期间本集身份变化，请重试")
    _check_bindings(basis, record)
    return dict(path=str(args.out / "index.html"), manifest_sha256=_digest(manifest),
                basis=basis, media=snap.media, font=font and font["file"],
                notice="仅作离线审阅。使用前请复核来源、字体许可与字形覆盖。" if font else
                       "未提供开源字体及许可，仅供结构预览，不能确认用字。")


def _verify(root, args):
    folder = args.bundle.resolve(strict=True)
    if not folder.is_dir() or args.bundle.is_symlink():
        raise ValueError("请选择实际审阅目录")
    def read(name, *, full=False):
        path = folder / name
        if not path.is_file() or path.resolve() != path or path.stat().st_nlink != 1:
            raise ValueError("审阅副本丢失或路径变化")
        if full and path.stat().st_size <= 8*1024*1024:
            return path.read_bytes()
        if full:
            raise ValueError("审阅清单过大")
        with path.open("rb") as stream:
            return hashlib.file_digest(stream, "sha256").hexdigest()
    raw = read("manifest.json", full=True)
    if args.expect is not None and args.expect != _digest(raw):
        raise ValueError("审阅清单与指定摘要不一致")
    manifest = read_json(raw)
    basis, files = manifest.get("basis"), manifest.get("files")
    if (manifest.get("schema") != 1 or not isinstance(basis, dict) or not isinstance(files, dict)
            or "index.html" not in files or not isinstance(basis.get("sources"), dict) or not basis["sources"]):
        raise ValueError("请核对作品、分集或审阅清单")
    for name, digest in files.items():
        if not re.fullmatch(r"(?:index|board|cue|watch)\.html|media/\d+\.[a-z0-9]{2,5}|font(?:-bold)?\.(?:otf|ttf)|OFL\.txt", name) or read(name) != digest:
            raise ValueError(f"审阅副本已变化：{name}")
    if root is None:
        return dict(copies_matched=True, files=len(files), manifest_sha256=_digest(raw),
                    notice="离线副本与指定清单一致，未核作品和当前采用情况")
    context, _ = _context(root, args.episode)
    if any(basis.get(k) != v for k, v in context.items()):
        raise ValueError("请核对作品和分集身份")
    special_evidence.validate_evidence(args.episode, basis["sources"])
    for item in basis["sources"].values():
        _relative(args.episode, item["path"])
    _unchanged(root, args.episode, basis["sources"])
    latest, record = _context(root, args.episode)
    if latest != context:
        raise ValueError("核对期间本集身份已变化")
    _check_bindings(basis, record)
    return dict(matched=True, version=basis.get("version"), files=len(files),
                manifest_sha256=_digest(raw), pinned=args.expect is not None)


def _cache(root, args):
    _context(root, args.episode)
    name = _relative(args.episode, args.dir, shared=False)
    folder = storage.safe_target(root, name)
    if not folder.is_dir() or folder.resolve() != folder:
        raise ValueError("须指定本集实际缓存子目录")
    size = count = 0
    warnings, empty, sizes = [], [], {}

    def failed(error):
        path = Path(error.filename).relative_to(root).as_posix() if error.filename else name
        warnings.append(dict(path=path, reason="目录无法读取"))

    for path, dirs, files in os.walk(folder, onerror=failed, followlinks=False):
        for leaf in dirs.copy() + files:
            item = Path(path) / leaf
            rel = item.relative_to(root).as_posix()
            try:
                _relative(args.episode, rel, shared=False)
                st = item.lstat()
                if item.resolve() != item:
                    raise ValueError
                if leaf in dirs and stat.S_ISDIR(st.st_mode):
                    continue
                if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
                    raise ValueError
                size += st.st_size
                count += 1
                if st.st_size:
                    sizes.setdefault(st.st_size, []).append((rel, storage.file_stamp(st)))
                else:
                    empty.append(rel)
            except (OSError, ValueError, RuntimeError):
                warnings.append(dict(path=rel, reason="私有项、链接或不可读取，已跳过"))
                if leaf in dirs:
                    dirs.remove(leaf)

    # 仅同大小的非空候选需要打开比对。读失败仍保留已统计的体积。
    duplicates = []
    for length, items in sizes.items():
        if len(items) < 2:
            continue
        groups = {}
        for rel, stamp in items:
            try:
                with special_evidence._open(root, rel) as (stream, before):
                    digest = hashlib.file_digest(stream, "sha256").hexdigest()
                    if stamp != before[0] or before[1] != storage.file_stamp(os.fstat(stream.fileno())):
                        raise ValueError
                with special_evidence._open(root, rel) as (_, after):
                    if before != after:
                        raise ValueError
                groups.setdefault(digest, []).append(rel)
            except (OSError, ValueError, special_evidence._Unstable):
                warnings.append(dict(path=rel, reason="无法读取或核对期间变化，未作重复判断"))
        duplicates.extend(dict(sha256=h, bytes_each=length, paths=sorted(paths))
                          for h, paths in groups.items() if len(paths) > 1)
    return dict(directory=name, files=count, bytes=size, skipped=len(warnings), warnings=warnings,
                empty=sorted(empty), duplicates=sorted(duplicates, key=lambda g: g["paths"]),
                notice="仅盘点指定目录。空文件另列，非空同大小文件按摘要比较，未判断用途及在用状态。")


def dispatch(args):
    if args.action == "inspect":
        return _verify(None, args)
    root = storage.project_location(args.project)
    project._episode_id(args.episode)
    if args.action == "cache":
        return _cache(root, args)
    if args.action == "verify":
        return _verify(root, args)
    target = storage.project_location(args.out)
    if (not target.parent.is_dir() or os.path.lexists(args.out)
            or storage._relative_to_existing_root(target, root) is not None
            or any((p / "项目.yaml").exists() for p in target.parents)):
        raise ValueError("请选择作品外的新目录，上一级须已存在")
    return storage.publish_directory(target, {}, verify=lambda folder: _build(root, folder, args))
