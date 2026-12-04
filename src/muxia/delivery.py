"""离线成片审查、渠道材料和复盘。技术检测、审查者的陈述和真实平台回执分别登记。"""
import hashlib
import ipaddress
import json
import math
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import re
import shutil
import subprocess
import tempfile
from urllib.parse import urlsplit

import yaml

from . import media, project, stages, storage
from .views import _save_sheet


_CONTAINERS = {".mp4": "mov", ".mov": "mov", ".m4v": "mov", ".mkv": "matroska",
               ".webm": "matroska", ".avi": "avi", ".mxf": "mxf", ".ts": "mpegts", ".mpg": "mpeg"}
_NAMES = {"review": "成片审查", "package": "渠道资料", "publication": "手动发布回执", "retrospective": "复盘"}
_STAGES = {"review": "07", "package": "08", "publication": "08", "retrospective": "09"}


def _portable_file(episode, name, *, cover=False):
    path = PurePosixPath(name)
    parts = path.parts
    if (PureWindowsPath(name).anchor or path.as_posix() != name or any(c in name for c in "\\:\0")
            or any(p.startswith(".") or p.rstrip(" .").casefold() in {"private", "local", "personal", "私密", "私人资料"} for p in parts)
            or len(parts) < 4 or parts[:2] != ("分集", episode)
            or parts[2] not in (("交付", "素材") if cover else ("交付",))
            or parts[3] in ("待发布", "登记")):
        raise ValueError(f"请使用本集交付目录中的实际文件及可携带的作品内路径：{name!r}")
    if not cover and path.suffix.lower() not in _CONTAINERS:
        raise ValueError("成片格式不在已支持的常用视频容器中")
    return path


def _public_locator(value, *, receipt=False):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("请填写可核对的公开编号、出处或作品链接")
    links = re.findall(r"[a-zA-Z][a-zA-Z0-9+.-]*://[^\s]+", value)
    if receipt and not links and not re.fullmatch(r"[\w.-]{1,240}", value):
        raise ValueError("手动发布回执请提供公开作品 ID 或无凭据的作品链接")
    for link in links:
        url = urlsplit(link)
        host = url.hostname
        if (url.scheme not in ("http", "https") or not host or host == "localhost" or host.endswith(".local")
                or url.username is not None or url.password is not None or url.query or url.fragment
                or (receipt and link != value)):
            raise ValueError("请使用可公开的作品编号或不含登录信息、查询串和片段的公开链接")
        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            pass
        else:
            if not address.is_global:
                raise ValueError("本机或内网地址不能作为公开回执")
    if not links and (PureWindowsPath(value).anchor or value.startswith(("~/", "~\\"))):
        raise ValueError("本机绝对位置请另存，交接记录使用公开资料编号")


def _id(ledger, item):
    return media._fingerprint({"project_id": ledger["project_id"], "episode": ledger["episode"],
                               "event": {k: v for k, v in item.items() if k != "id"}})


def _clearances(item):
    if "signoff" in item and "required_signer" not in item:
        raise ValueError("填写具名签核时须同时写明签核人")
    if "rights_evidence" in item and not item["rights_required"]:
        raise ValueError("登记渠道权利凭证时须明确适用的权利证明要求")
    return (("required_signer" not in item or "signoff" in item)
            and (not item["rights_required"] or "rights_evidence" in item))


def _channel(name):
    """频道 ID 区分大小写。通用 YouTube 要求也适用于其具体频道。"""
    name = name.strip()
    if name.casefold() == "youtube":
        return "youtube"
    match = re.fullmatch(r"(?:(?i:youtube):)?(UC[A-Za-z0-9_-]{22})", name)
    return "youtube:" + match[1] if match else name


def _channel_packages(ledger, movie_sha, channel):
    key = _channel(channel)
    names = {key, "youtube"} if key.startswith("youtube:UC") else {key}
    return [e for e in ledger["events"] if e["type"] == "package"
            and e["movie_sha256"] == movie_sha and _channel(e["channel"]) in names]


def _terms(packages):
    signer = next((e["required_signer"] for e in reversed(packages) if "required_signer" in e), None)
    return signer, any(e["rights_required"] for e in packages)


def _require_clearances(package, packages):
    # 通用要求与具体频道要求各自有效。签核人不同须先澄清，不能靠新建另一种名称的包覆盖。
    signers = {_channel(e["channel"]): e["required_signer"] for e in packages if "required_signer" in e}
    _, rights = _terms(packages)
    if (package["status"] != "ready" or not _clearances(package)
            or (rights and not package.get("rights_evidence"))
            or any(name != package.get("required_signer") or not package.get("signoff") for name in signers.values())):
        raise ValueError("该渠道包仍缺适用的具名签核或权利证明，无法发布")


def validate_ledger(data, episode):
    """离线验证公开记录与引用关系；作品记录包可在没有媒体时调用。"""
    storage.validate_data(data, "delivery.json", "交付登记.yaml")
    if data["episode"] != project._episode_id(episode):
        raise ValueError("交付登记的分集与目录不一致")
    index, versions, receipts, channel_terms, reviews = {}, {}, {}, {}, {}
    for item in data["events"]:
        kind, key = item["type"], item["id"]
        if key in index or key != _id(data, item):
            raise ValueError("交付登记有重复编号，或内容与其版本摘要不同")
        if kind == "review":
            movie = item["candidate"]
            _portable_file(episode, movie["path"])
            if "previous_review" in item and item["previous_review"] != reviews.get(movie["sha256"]):
                raise ValueError("重新审查未指向该成片上一条实际结论")
            binding = item.get("binding")
            if binding is not None:
                roughcut = PurePosixPath(movie["path"]).parts[3:4] == ("粗剪",)
                if roughcut != (binding == "roughcut") or roughcut != (item["source"] == "roughcut"):
                    raise ValueError("成片的来源、剪辑绑定与实际登记位置不符")
                if not roughcut and not item.get("edit_note"):
                    raise ValueError("手剪成片必须说明外部导出版本及来源")
                if ("handoff" in item) != (binding == "handoff") or ("edit_sha256" in item) != (binding != "independent"):
                    raise ValueError("手剪绑定需要对应的原始交接证据；独立导出保留自己的来源")
                if binding == "handoff" and item["handoff"]["path"] != _handoff_name(episode, item["handoff"]["sha256"]):
                    raise ValueError("手剪交接文件与本集及其原始摘要不符")
            previous = versions.setdefault(item["version"], (movie["path"], movie["sha256"]))
            if previous != (movie["path"], movie["sha256"]):
                raise ValueError("同一成片版本号对应不同原件，换片请使用新的版本号")
            if not item["silent"] and "audio_codec" not in item["technical"] and item["verdict"] == "approve":
                raise ValueError("拟带声音的版本缺少音频流，不能登记为可交付")
            reviews[movie["sha256"]] = item["id"]
        elif kind == "retrospective":
            if "basis_run" not in item:
                field, typ = ("publication_id","publication") if "publication_id" in item else ("review_id","review")
                if index.get(item[field],{}).get("type") != typ:
                    raise ValueError("复盘引用的发布或审查版本不属于本集")
            _public_locator(item["source"])
            for cost in item.get("costs", []):
                _public_locator(cost["source"])
        else:
            parent_type, field = {"package": ("review", "review_id"), "publication": ("package", "package_id"),
                                  "retrospective": ("publication", "publication_id")}[kind]
            parent = index.get(item[field])
            if not parent or parent["type"] != parent_type:
                raise ValueError(f"{_NAMES[kind]}引用了不存在或不匹配的历史记录")
            if kind == "package":
                if parent["verdict"] != "approve" or reviews[parent["candidate"]["sha256"]] != parent["id"]:
                    raise ValueError("渠道资料须绑定可交付的审查版本")
                movie = parent["candidate"]
                if (item["version"] != parent["version"] or item["movie_sha256"] != movie["sha256"]
                        or item["movie_file"] != "成片" + PurePosixPath(movie["path"]).suffix.lower()):
                    raise ValueError("渠道资料声明的成片与实际审查版本不同")
                if "binding" in parent and parent["binding"] != item.get("binding"):
                    raise ValueError("渠道资料的成片来源与原审查不同")
                if "cover" in item:
                    _portable_file(episode, item["cover"]["path"], cover=True)
                if (item["status"] == "ready") != _clearances(item):
                    raise ValueError("渠道待补项与包状态不符")
                terms_key = (item["channel"], item["movie_sha256"])
                previous_terms = channel_terms.get(terms_key, {})
                if ((previous_terms.get("rights_required") and not item["rights_required"])
                        or (previous_terms.get("required_signer") and "required_signer" not in item)):
                    raise ValueError("本渠道、本版成片已经声明了签核条件，不能省略")
                channel_terms[terms_key] = item
                for field in ("signoff", "rights_evidence"):
                    if field in item:
                        _public_locator(item[field])
            elif kind == "publication":
                if parent["status"] != "ready":
                    raise ValueError("渠道要求尚未满足，不能登记该包为已发布")
                if reviews[parent["movie_sha256"]] != parent["review_id"]:
                    raise ValueError("实际发布登记未对应本版在当时有效的审查结论")
                terms = channel_terms[(parent["channel"], parent["movie_sha256"])]
                if ((terms["rights_required"] and not parent.get("rights_evidence"))
                        or (terms.get("required_signer") and
                            (parent.get("required_signer") != terms["required_signer"] or not parent.get("signoff")))):
                    raise ValueError("该渠道本版新增的签核条件尚未在指定包中满足")
                _public_locator(item["channel_receipt"], receipt=True)
                reference = (parent["channel"], item["channel_receipt"])
                if receipts.setdefault(reference, parent["id"]) != parent["id"]:
                    raise ValueError("同一渠道回执不能登记给不同的待发布版本")
            else:
                _public_locator(item["source"])
        index[key] = item
    return index


def _ledger(root, episode):
    path = media._file(root, f"分集/{episode}/交付登记.yaml")
    pid = project.open_record(root)["project_id"]
    data = storage.read_yaml(path) if path.exists() else {"schema_version": 1, "project_id": pid, "episode": episode, "events": []}
    validate_ledger(data, episode)
    if data["project_id"] != pid:
        raise ValueError("交付登记属于另一个作品")
    return path, data


def _base(root, episode, run_id, kind, decided_by):
    episode = project._episode_id(episode)
    if decided_by not in ("human", "ai"):
        raise ValueError("请登记实际定稿人 human 或 ai")
    media._run(root, episode, run_id, _STAGES[kind], decided_by)
    path, ledger = _ledger(root, episode)
    return path, ledger, {"type": kind, "run": run_id, "decided_by": decided_by}


def _event(ledger, key, kind):
    for event in ledger["events"]:
        if event["id"] == key and event["type"] == kind:
            return event
    raise ValueError(f"本集没有该{_NAMES[kind]}编号")


def _artifact_name(episode, item):
    if item["type"] == "package":
        return f'分集/{episode}/交付/待发布/{item["id"]}/渠道资料.yaml'
    label = "平台发布回执" if item.get("method") == "youtube-api" else _NAMES[item["type"]]
    return f'分集/{episode}/交付/登记/{label}-{item["id"]}.yaml'


def _artifact_bytes(ledger, item):
    public = {"project_id": ledger["project_id"], "episode": ledger["episode"], **item}
    return yaml.safe_dump(public, allow_unicode=True, sort_keys=True).encode("utf-8")


def _add(root, path, ledger, item, *, make_package=None):
    item["id"] = _id(ledger, item)
    exists = any(current["id"] == item["id"] for current in ledger["events"])
    if not exists:
        ledger["events"].append(item)
    validate_ledger(ledger, ledger["episode"])
    relative = _artifact_name(ledger["episode"], item)
    raw = _artifact_bytes(ledger, item)
    artifact = media._file(root, relative)
    created = not artifact.exists()
    if make_package:
        created = make_package(artifact, raw)
    else:
        _save_sheet(root, relative, raw)
    try:
        if not exists:
            storage.atomic_write(path, project._record_bytes(ledger))
    except OSError:
        if created:
            if make_package:
                shutil.rmtree(artifact.parent)
            else:
                artifact.unlink(missing_ok=True)
        raise
    return {**item, "path": relative, "sha256": hashlib.sha256(raw).hexdigest()}


def _source_file(root, episode, relative):
    if PurePosixPath(relative).parts[:3] == ("分集",episode,"素材"):
        return media._source(root,episode,relative)
    return media._file(root,relative)


def _file_info(root, episode, relative, *, cover=False):
    _portable_file(episode, relative, cover=cover)
    path = _source_file(root, episode, relative)
    if not path.is_file():
        raise ValueError(f"本集实际文件尚未放回：{relative}")
    return {"path": relative, "sha256": media._digest(path), "size_bytes": path.stat().st_size}


def _technical(path):
    demux = ["-protocol_whitelist", "file", "-format_whitelist", _CONTAINERS[path.suffix.lower()]]
    proc = subprocess.run(["ffprobe", "-v", "error", *demux, "-show_entries",
                           "format=format_name,duration:stream=codec_type,codec_name,width,height,avg_frame_rate,sample_rate,channels,duration:stream_disposition=attached_pic",
                           "-of", "json", str(path)], capture_output=True, encoding="utf-8", stdin=subprocess.DEVNULL)
    if proc.returncode:
        raise ValueError("ffprobe 无法确认实际视频容器：" + proc.stderr.strip())
    info = json.loads(proc.stdout)
    streams = info.get("streams", [])
    video = next((s for s in streams if s.get("codec_type") == "video" and not s.get("disposition", {}).get("attached_pic")), None)
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    try:
        duration = float(info["format"]["duration"])
        if not video or not math.isfinite(duration) or duration <= 0:
            raise ValueError()
        result = {"container": info["format"]["format_name"], "duration_ms": max(1, round(duration * 1000)),
                  "video_codec": video["codec_name"], "width": video["width"], "height": video["height"],
                  "fps": video["avg_frame_rate"], "decoded": True}
        if audio:
            result.update(audio_codec=audio["codec_name"], channels=audio["channels"], sample_rate=int(audio["sample_rate"]))
        for name, stream in (("video_duration_ms", video), ("audio_duration_ms", audio)):
            value = stream.get("duration") if stream else None
            if value not in (None, "N/A") and math.isfinite(float(value)) and float(value) > 0:
                result[name] = max(1, round(1000 * float(value)))
    except (KeyError, ValueError, TypeError):
        raise ValueError("成片缺少可核对的画面流、采样信息或正时长") from None
    decoded = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-xerror", *demux, "-i", str(path),
                              "-map", "0:v", "-map", "0:a?", "-f", "null", "-"], capture_output=True, encoding="utf-8")
    if decoded.returncode:
        raise ValueError("成片全程声画解码失败：" + decoded.stderr.strip())
    return result


def _cover(root, episode, relative):
    item = _file_info(root, episode, relative, cover=True)
    path = _source_file(root, episode, relative)
    codecs = {".png": "png", ".jpg": "mjpeg", ".jpeg": "mjpeg", ".webp": "webp"}
    codec = codecs.get(path.suffix.lower())
    if not codec:
        raise ValueError("渠道封面请使用 PNG、JPEG 或 WebP 静态图")
    proc = subprocess.run(["ffprobe", "-v", "error", "-protocol_whitelist", "file",
                           "-format_whitelist", "image2,png_pipe,jpeg_pipe,webp_pipe", "-show_entries",
                           "stream=codec_name,width,height", "-of", "json", str(path)],
                          capture_output=True, encoding="utf-8", stdin=subprocess.DEVNULL)
    streams = json.loads(proc.stdout).get("streams", []) if not proc.returncode else []
    if (len(streams) != 1 or streams[0].get("codec_name") != codec
            or not streams[0].get("width") or not streams[0].get("height")):
        raise ValueError("封面文件的实测格式或尺寸不符合静态图要求")
    return item


def _used_selections(edit, choices):
    keys = set()
    for p in edit["placements"]:
        if "selection" in p:
            keys.add((p["selection"], p["object"]))
        else:
            role = "sound" if p["stream"] == "audio" else "picture"
            keys.update(k for k, v in choices.items() if k[0] == role
                        and (v["asset"], v["version"]) == (p["asset"], p["version"]))
    return sorted(keys)


def _edit_basis(root, episode, candidate):
    media.require_edit_clear(root, episode)
    edit = media._edit(root, episode)
    rendered = _render_basis(root, episode, candidate)
    if rendered is not None and "subtitle_sha256" not in rendered:
        edit = {k:v for k,v in edit.items() if k != "subtitles"}
    assets, choices = media._indexes(root, episode, media._ledger(root, episode))
    stale = media.validate_edit(edit, assets, choices, root=root, episode=episode)
    used = sorted({(p["asset"], p["version"]) for p in edit["placements"]})
    keys = _used_selections(edit, choices)
    records = [assets[k] for k in used]
    if rendered is not None:
        if rendered.get("edit") != edit or rendered.get("assets") != records:
            stale.append("导出记录")
        if "subtitle_sha256" in rendered:
            from . import subtitles
            try:
                subtitle_sha = subtitles.track_digest(root, episode, edit)
            except ValueError:
                subtitle_sha = None
            if subtitle_sha != rendered["subtitle_sha256"]:
                stale.append("字幕")
    relevant = [choices.get(k) for k in keys]
    return media._fingerprint({"edit": edit, "assets": records, "selections": relevant}), stale, edit, records


def _handoff_name(episode, digest):
    return f"分集/{episode}/工作单/手剪交接-{digest[:16]}.yaml"


def _bind_handoff(root, episode, relative, current_edit, current_assets):
    if not isinstance(relative, str) or not re.fullmatch(rf'分集/{episode}/工作单/手剪交接-[0-9a-f]{{16}}\.yaml', relative):
        raise ValueError("请指定本集原始的手剪交接文件，使用相对作品根的路径")
    raw = media._file(root, relative).read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    stages.require_review_clear(project.open_record(root, episode), digest)
    if relative != _handoff_name(episode, digest):
        raise ValueError("手剪交接文件已有改动，请核对原始版本")
    sheet = storage.parse_yaml(raw, relative)
    if (not isinstance(sheet, dict) or sheet.get("project_id") != project.open_record(root)["project_id"]
            or sheet.get("episode") != episode or not isinstance(sheet.get("edit"), dict)
            or media._fingerprint(sheet["edit"]) != sheet.get("base_sha256")):
        raise ValueError("原手剪交接件缺少本集可验证的剪辑基础")
    if not sheet["edit"].get("placements") or sheet["edit"] != current_edit:
        raise ValueError("该交接件未锁定本次最终选段。请用 edit receive 回收确认的剪辑，再用 edit handoff 导出最终交接件")
    from . import subtitles
    if subtitles.check(root, episode, current_edit):
        raise ValueError("手剪字幕的台词或声音对点已变化，请先复核")
    old = {"assets": sheet.get("assets"), "selections": sheet.get("selections")}
    storage.validate_data(old, "media.json", relative)
    old_assets, old_picks = media._indexes(root, episode, old)
    _, current_picks = media._indexes(root, episode, media._ledger(root, episode))
    if (any(old_assets.get((a["id"], a["version"])) != a for a in current_assets)
            or any(old_picks.get(k) != current_picks.get(k) for k in _used_selections(current_edit, old_picks))):
        raise ValueError("原手剪交接使用的素材或选条已变动，请确认本次实际导出依据")
    return {"path": relative, "sha256": digest, "size_bytes": len(raw)}


def _render_basis(root, episode, candidate):
    path = PurePosixPath(candidate["path"])
    if path.parts[3:4] != ("粗剪",):
        return None
    if len(path.parts) != 6 or path.name != "粗剪.mp4":
        raise ValueError("粗剪请使用实际导出目录中的粗剪.mp4")
    record = storage.read_yaml(media._file(root, str(path.with_name("导出记录.yaml"))))
    basis = record.get("basis", {}) if isinstance(record, dict) else {}
    if (not isinstance(basis, dict) or media._fingerprint(basis) != path.parent.name
            or basis.get("episode") != episode or basis.get("project_id") != project.open_record(root)["project_id"]
            or record.get("sha256") != candidate["sha256"]):
        raise ValueError("粗剪文件、导出记录或作品身份不一致")
    return basis


def review(root, episode, run, version, path, reviewer, decided_by, verdict,
           picture_evidence, sound_evidence, *, silent=False, edit_note=None, reviewer_name=None, handoff=None):
    with project.project_lock(root):
        ledger_path, ledger, item = _base(root, episode, run, "review", decided_by)
        candidate = _file_info(root, episode, path)
        if verdict == "approve":
            stages.require_review_clear(project.open_record(root, episode), candidate["sha256"])
        movie = media._file(root, path)
        technical = _technical(movie)
        if media._digest(movie) != candidate["sha256"]:
            raise ValueError("成片在检测期间发生变化，请重新核对本次版本")
        roughcut = PurePosixPath(path).parts[3:4] == ("粗剪",)
        binding = "roughcut" if roughcut else "handoff" if handoff is not None else "independent"
        item.update(version=version, candidate=candidate, source="roughcut" if roughcut else "manual", binding=binding,
                    technical=technical, reviewer=reviewer, verdict=verdict,
                    picture_evidence=picture_evidence, sound_evidence=sound_evidence, silent=silent)
        if edit_note is not None:
            item["edit_note"] = edit_note
        if reviewer_name is not None:
            item["reviewer_name"] = reviewer_name
        if not roughcut and not edit_note:
            raise ValueError("手剪成片请明确实际外部导出的版本及来源；绑定幕夏剪辑还须原始交接件")
        if roughcut and handoff is not None:
            raise ValueError("幕夏粗剪使用其自己的导出记录，无需手剪交接件")
        if binding != "independent":
            digest, stale, edit, assets = _edit_basis(root, episode, item["candidate"])
            item["edit_sha256"] = digest
            if handoff is not None:
                item["handoff"] = _bind_handoff(root, episode, handoff, edit, assets)
            if verdict == "approve" and stale:
                raise ValueError("该成片绑定的剪辑或选条已经换版，请先核对、重新导出并审查")
        previous = next((e for e in reversed(ledger["events"])
                         if e["type"] == "review" and e["candidate"]["sha256"] == candidate["sha256"]), None)
        if previous:
            prior_input = {k: v for k, v in previous.items() if k not in ("id", "previous_review")}
            if prior_input != item:
                item["previous_review"] = previous["id"]
            elif "previous_review" in previous:
                item["previous_review"] = previous["previous_review"]
        return _add(root, ledger_path, ledger, item)


def _current_review(root, episode, ledger, key):
    item = _event(ledger, key, "review")
    movie = item["candidate"]
    record = project.open_record(root, episode)
    stages.require_review_clear(record, movie["sha256"])
    stages.require_review_clear(record, hashlib.sha256(_artifact_bytes(ledger, item)).hexdigest())
    last = next(e for e in reversed(ledger["events"])
                if e["type"] == "review" and e["candidate"]["sha256"] == movie["sha256"])
    if last["id"] != key or item["verdict"] != "approve":
        raise ValueError("该成片当前没有对应的有效可交付结论，请核对本版最近一次审查")
    if _file_info(root, episode, movie["path"]) != movie:
        raise ValueError("实际成片已换版，请重新审查指定文件")
    if item.get("binding") == "independent":
        return item
    if item["source"] == "manual" and item.get("binding") != "handoff":
        raise ValueError("历史手剪审查缺少明确的来源绑定，请重新核对实际外部版本")
    digest, stale, edit, assets = _edit_basis(root, episode, item["candidate"])
    if item.get("binding") == "handoff":
        previous = item["handoff"]
        if _bind_handoff(root, episode, previous["path"], edit, assets) != previous:
            raise ValueError("原手剪交接件已换版，请重新核对")
    if digest != item["edit_sha256"] or stale:
        raise ValueError("与审查绑定的剪辑或相关选条已变化，请重新核对本版成片")
    return item


def _package_files(root, episode, item, reviewed, artifact, raw, *, verify_only=False):
    movie = reviewed["candidate"]
    record = project.open_record(root, episode)
    stages.require_review_clear(record, hashlib.sha256(raw).hexdigest())
    files = {item["movie_file"]: movie}
    if "cover" in item:
        stages.require_review_clear(record, item["cover"]["sha256"])
        cover = item["cover"]
        files["封面" + PurePosixPath(cover["path"]).suffix.lower()] = cover
    folder = artifact.parent
    if folder.exists():
        if set(p.name for p in folder.iterdir()) != {artifact.name, *files} or artifact.read_bytes() != raw:
            raise ValueError("原待发布目录的成员或渠道资料已变动，请先核对")
        for name, expected in files.items():
            actual = media._file(root, str((folder / name).relative_to(Path(root).resolve()).as_posix()))
            if not actual.is_file() or media._digest(actual) != expected["sha256"]:
                raise ValueError("待发布目录中的成片或封面与绑定版本不同")
        return False
    if verify_only:
        raise ValueError("待发布目录尚未放回，请核对实际渠道材料")
    folder.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".muxia-package-", dir=folder.parent) as temp:
        ready = Path(temp) / "ready"
        ready.mkdir()
        (ready / artifact.name).write_bytes(raw)
        for name, expected in files.items():
            origin = _source_file(root, episode, expected["path"])
            shutil.copyfile(origin, ready / name)
            if media._digest(ready / name) != expected["sha256"]:
                raise ValueError("复制期间交付文件发生变化，请重新核对")
        ready.rename(folder)
    return True


def _require_approvals(root, episode, ledger, reviewed, package=None):
    """从下游消费的版本查独立分项定稿。核对分项本身时仍可先产出审查报告。"""
    from .work_items import needs_approval
    digests = {reviewed["candidate"]["sha256"], hashlib.sha256(_artifact_bytes(ledger, reviewed)).hexdigest()}
    if reviewed.get("handoff"):
        digests.add(reviewed["handoff"]["sha256"])
    if reviewed.get("edit_sha256"):
        path = media._file(root, f"分集/{episode}/剪辑.yaml")
        if path.is_file():
            digests.add(media._digest(path))
        assets = {(a["id"], a["version"]): a for a in media._ledger(root, episode)["assets"]}
        used = list(media._edit(root, episode)["placements"])
        seen = set()
        while used:
            row = used.pop()
            key = (row["asset"], row["version"])
            if key not in seen:
                seen.add(key)
                digests.add(assets[key]["sha256"])
                used.extend(assets[key].get("layers", []))
    if package is not None:
        digests.add(hashlib.sha256(_artifact_bytes(ledger, package)).hexdigest())
        if package.get("cover"):
            digests.add(package["cover"]["sha256"])
    for run in project.open_record(root, episode)["stage_runs"]:
        for item in run.get("work_items", []):
            if item.get("artifact", {}).get("sha256") in digests and needs_approval(run, item):
                raise ValueError(f'请先由分项定稿人确认 {run["run_id"]} 的 {item["id"]} 交回版本')


def prepare(root, episode, run, review_id, channel, title, description, decided_by, *, cover=None,
            required_signer=None, signoff=None, rights_required=False, rights_evidence=None, disclosure=None):
    with project.project_lock(root):
        ledger_path, ledger, item = _base(root, episode, run, "package", decided_by)
        reviewed = _current_review(root, episode, ledger, review_id)
        _require_approvals(root, episode, ledger, reviewed)
        item.update(review_id=review_id, channel=channel, title=title, description=description, rights_required=rights_required)
        item.update(version=reviewed["version"], movie_sha256=reviewed["candidate"]["sha256"],
                    movie_file="成片" + PurePosixPath(reviewed["candidate"]["path"]).suffix.lower(),
                    binding=reviewed.get("binding", "roughcut"))
        signer, rights = _terms(_channel_packages(ledger, item["movie_sha256"], channel))
        item["rights_required"] = rights_required or rights
        if required_signer is None:
            required_signer = signer
        for key, value in (("required_signer", required_signer), ("signoff", signoff), ("rights_evidence", rights_evidence), ("disclosure", disclosure)):
            if value is not None:
                item[key] = value
        if cover is not None:
            item["cover"] = _cover(root, episode, cover)
        item["status"] = "ready" if _clearances(item) else "awaiting_clearance"
        return _add(root, ledger_path, ledger, item, make_package=lambda dest, raw:
                    _package_files(root, episode, item, reviewed, dest, raw))


def record_publication(root, episode, run, package_id, channel_receipt, decided_by, *, method=None,
                       reconciled_request=None):
    with project.project_lock(root):
        if reconciled_request is None:
            ledger_path, ledger, item = _base(root, episode, run, "publication", decided_by)
        else:
            # 仅补登记既有授权下查实的历史结果。已结束或改分工的轮次不能据此发起新操作。
            from . import publish
            requests = publish.list_requests(root, episode)
            request = publish._get(requests, run, reconciled_request)
            if (method != "youtube-api" or request["state"] not in ("verified", "complete")
                    or not request.get("reconciliation_sha256") or request["package_id"] != package_id
                    or request["decided_by"] != decided_by or publish._video_url(request["video_id"]) != channel_receipt):
                raise ValueError("补登须与本集已核对的原发布委托、频道包和视频编号一致")
            ledger_path, ledger = _ledger(root, episode)
            item = {"type": "publication", "run": run, "decided_by": decided_by}
        package = _event(ledger, package_id, "package")
        _require_clearances(package, _channel_packages(ledger, package["movie_sha256"], package["channel"]))
        if method is None and _channel(package["channel"]) == "youtube":
            for other in ledger["events"]:
                if (other["type"] == "package" and other["movie_sha256"] == package["movie_sha256"]
                        and _channel(other["channel"]).startswith("youtube:UC")
                        and (other.get("required_signer") or other["rights_required"])):
                    raise ValueError("本版有具体频道的签核条件，请用实际频道 ID 准备并登记对应渠道包")
        reviewed = _current_review(root, episode, ledger, package["review_id"])
        _require_approvals(root, episode, ledger, reviewed, package)
        manifest = media._file(root, _artifact_name(episode, package))
        if not manifest.is_file():
            raise ValueError("请先核对实际待发布目录内的本版材料")
        raw = _artifact_bytes(ledger, package)
        _package_files(root, episode, package, reviewed, manifest, raw, verify_only=True)
        _public_locator(channel_receipt, receipt=True)
        if method is not None:
            item["method"] = method
        item.update(package_id=package_id, channel_receipt=channel_receipt)
        return _add(root, ledger_path, ledger, item)


def _lesson(root, episode, event, *, write=False):
    """同一复盘只回填一次。保留人工修订，不用重试覆盖。"""
    if not event.get("lesson"):
        return
    target = media._file(root, "系列设定/系列设定.yaml")
    raw = target.read_bytes() if target.is_file() else None
    series = storage.parse_yaml(raw, target) if raw is not None else {"characters": {}, "world": {}, "facts": {}}
    storage.validate_data(series, "series.json", target)
    entry = {"episode": episode, "retrospective": event["id"], "text": event["lesson"]}
    lessons = series.setdefault("lessons", [])
    existing = [e for e in lessons if (e["episode"], e["retrospective"]) == (episode, event["id"])]
    if existing == [entry]:
        return
    if existing:
        raise ValueError("同一复盘的系列经验已有其他文字或重复记录，请核对原稿和当前设定")
    if not write:
        raise ValueError("复盘指定的系列经验尚未写入，请用原参数重试复盘")
    lessons.append(entry)
    storage.validate_data(series, "series.json", target)
    if raw is not None:
        _save_sheet(root, f"private/系列设定原稿/{hashlib.sha256(raw).hexdigest()}.yaml", raw)
    target.parent.mkdir(parents=True, exist_ok=True)
    if (target.read_bytes() if target.exists() else None) != raw:
        raise ValueError("写入前系列设定已有变化，请核对原稿")
    storage.atomic_write(target, project._record_bytes(series))


def retrospect(root, episode, run, publication_id, source, observation, next_step, decided_by, *,
               review_id=None, basis_run=None, costs=None, hypothesis=None, lesson=None):
    with project.project_lock(root):
        path, ledger, item = _base(root, episode, run, "retrospective", decided_by)
        if sum(v is not None for v in (publication_id,review_id,basis_run)) != 1:
            raise ValueError("请选择一项复盘依据：发布回执、成片审查或实际完成的本集阶段")
        if basis_run is not None:
            from . import stages
            prior = stages._find_run(project.open_record(root,episode),basis_run)
            if prior["status"] != "已完成" or prior["stage"] == "09" or prior["run_id"] == run:
                raise ValueError("复盘须引用本集已完成的制作阶段")
        _public_locator(source)
        details = {"publication_id":publication_id,"review_id":review_id,"basis_run":basis_run,
                   "costs":costs,"hypothesis":hypothesis,"lesson":lesson}
        item.update({key:value for key,value in details.items() if value is not None})
        item.update(source=source, observation=observation, next_step=next_step)
        result = _add(root, path, ledger, item)
        _lesson(root, episode, result, write=True)
        return result


def _written_review(path):
    """用流式 UTF-8 检查文字审稿，避免仅通过改扩展名把影音原件当作文字。"""
    try:
        with path.open(encoding="utf-8-sig") as stream:
            for chunk in iter(lambda: stream.read(65536), ""):
                if any(ord(c) < 32 and c not in "\r\n\t" for c in chunk):
                    return False
    except UnicodeDecodeError:
        return False
    return True


def verify_finish(root, record, run, receipt, decided_by, *, finishing=True):
    """由 stage finish 持锁调用，核对实际影片版本与对应登记。"""
    episode = record.get("episode")
    path = PurePosixPath(receipt["path"])
    if not episode:
        return
    managed = path.parts[:3] == ("分集", episode, "交付") and path.parts[3:4] in (("登记",), ("待发布",))
    _, ledger = _ledger(root, episode)
    if finishing and run["stage"] == "09":
        for event in ledger["events"]:
            if event["run"] == run["run_id"] and event["type"] == "retrospective":
                _lesson(root, episode, event)
    if not managed and run["stage"] not in ("07", "08"):
        return
    movie = path.suffix.lower() in _CONTAINERS or any(
        e["type"] == "review" and e["candidate"]["sha256"] == receipt["sha256"] for e in ledger["events"])
    if not managed and not movie:
        if any(hashlib.sha256(_artifact_bytes(ledger, e)).hexdigest() == receipt["sha256"] for e in ledger["events"]):
            raise ValueError("请使用登记目录中的交付原件，以便核对该版本的实际审查与渠道条件")
        if run["stage"] != "07":
            return
        if path.parts[:4] == ("分集", episode, "交付", "粗剪"):
            raise ValueError("粗剪导出记录不能替代本轮审查，请交回已审成片或审查报告")
        if not _written_review(media._file(root, receipt["path"])):
            raise ValueError("阶段 07 须交回文字审稿，或有本轮实际审查记录的成片")
        return
    if movie and not managed:
        matches = [e for e in ledger["events"] if e["type"] == "review"
                   and e["candidate"]["path"] == receipt["path"] and e["candidate"]["sha256"] == receipt["sha256"]]
        if not matches:
            raise ValueError("直接交影片需要本集、本版及原件位置相符的实际审查")
        if run["stage"] == "07" and (matches[-1]["run"] != run["run_id"] or matches[-1]["decided_by"] != decided_by):
            raise ValueError("直接签核成片需要本轮、本版及定稿人相符的实际审查")
        _current_review(root, episode, ledger, matches[-1]["id"])
        return
    entry = next((e for e in ledger["events"] if _artifact_name(episode, e) == receipt["path"]), None)
    if (not entry or _STAGES[entry["type"]] != run["stage"] or entry["run"] != run["run_id"]
            or entry["decided_by"] != decided_by):
        raise ValueError("该交付文件未登记为本阶段、本轮及当前定稿人的原件")
    raw = _artifact_bytes(ledger, entry)
    if len(raw) != receipt["size_bytes"] or hashlib.sha256(raw).hexdigest() != receipt["sha256"]:
        raise ValueError("交付原件与登记内容不同，请核对该版本")
    if entry["type"] == "review":
        latest = next(e for e in reversed(ledger["events"]) if e["type"] == "review"
                      and e["candidate"]["sha256"] == entry["candidate"]["sha256"])
        if latest["id"] != entry["id"]:
            raise ValueError("该成片已有新的审查结论，请使用本版最近一次报告")
        if entry["verdict"] == "approve":
            _current_review(root, episode, ledger, entry["id"])
    elif entry["type"] == "retrospective":
        _lesson(root, episode, entry)
    elif entry["type"] in ("package", "publication"):
        package = entry if entry["type"] == "package" else _event(ledger, entry["package_id"], "package")
        # 仅交待签材料可以收口。标作已齐备的旧包须满足后来明确的同渠道条件。
        if entry["type"] == "package" and package["status"] == "ready":
            _require_clearances(package, _channel_packages(ledger, package["movie_sha256"], package["channel"]))
        reviewed = _current_review(root, episode, ledger, package["review_id"])
        artifact = media._file(root, _artifact_name(episode, package))
        _package_files(root, episode, package, reviewed, artifact, _artifact_bytes(ledger, package), verify_only=True)


def check(root, episode):
    episode = project._episode_id(episode)
    if not os.path.lexists(media._file(root, f"分集/{episode}/交付登记.yaml")):
        return []
    _, ledger = _ledger(root, episode)
    record = project.open_record(root, episode)
    runs = {r["run_id"]: r for r in record["stage_runs"]}
    latest, by_digest, packages = {}, {}, {}
    pending = []
    for event in ledger["events"]:
        run = runs.get(event["run"])
        if not run or run["stage"] != _STAGES[event["type"]] or not run["user_reply"]:
            raise ValueError("交付记录引用的阶段或用户答复不符")
        if "basis_run" in event:
            prior = runs.get(event["basis_run"])
            if not prior or prior["status"] != "已完成" or prior["stage"] == "09":
                raise ValueError("复盘引用的制作轮次无效")
        deciders = {run["final_decider"], *(r["previous"]["final_decider"] for r in run.get("revisions", []))}
        if event["decided_by"] not in deciders:
            raise ValueError("交付记录的定稿人与阶段约定不符")
        if event["type"] == "review":
            latest[event["candidate"]["path"]] = event
            by_digest[event["candidate"]["sha256"]] = event
        elif event["type"] == "package":
            packages[(_channel(event["channel"]), event["movie_sha256"])] = event
        elif event["type"] == "retrospective" and event.get("lesson"):
            try:
                _lesson(root, episode, event)
            except (OSError, ValueError) as exc:
                pending.append({"episode": episode, "task": event["id"], "reason": str(exc)})
    for item in latest.values():
        if by_digest[item["candidate"]["sha256"]] != item:
            continue
        if item["verdict"] != "approve":
            pending.append({"episode": episode, "task": item["version"], "reason": "本版成片尚未审为可交付"})
            continue
        try:
            _current_review(root, episode, ledger, item["id"])
        except (OSError, ValueError) as exc:
            pending.append({"episode": episode, "task": item["version"], "path": item["candidate"]["path"], "reason": str(exc)})
    for item in packages.values():
        relative = _artifact_name(episode, item)
        folder_file = media._file(root, relative)
        if not folder_file.is_file():
            pending.append({"episode": episode, "path": relative, "reason": "待发布目录尚未放回，需核对渠道资料与实际成片"})
            continue
        raw = _artifact_bytes(ledger, item)
        try:
            reviewed = _current_review(root, episode, ledger, item["review_id"])
            _require_approvals(root, episode, ledger, reviewed, item)
            _require_clearances(item, _channel_packages(ledger, item["movie_sha256"], item["channel"]))
            _package_files(root, episode, item, reviewed, folder_file, raw, verify_only=True)
        except (OSError, ValueError) as exc:
            pending.append({"episode": episode, "path": relative, "reason": str(exc)})
    return pending
