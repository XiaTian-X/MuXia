"""按集内台词 ID 和成片毫秒位置交接、核对及排版字幕。"""
import hashlib
import html

from . import media, project, storage
from .views import _save_sheet


def _text_sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _lines(root, episode, ids=None):
    from . import manuscript
    return manuscript.read_dialogue(root, episode, ids=ids)


def _placement_version(placement, pick):
    fields = ("id", "asset", "version", "stream", "timeline_ms", "source_in_ms", "source_out_ms",
              "object", "selection", "sync_to")
    basis = {k: placement[k] for k in fields if k in placement}
    if pick and "sync" in pick:
        basis["sync"] = pick["sync"]
    return media._fingerprint(basis)


def _context(root, episode, edit, rows):
    ids = {r["line"] for r in rows}
    try:
        lines = _lines(root, episode, ids) if ids else {}
    except FileNotFoundError:
        lines = {}
    if lines:
        from . import manuscript
        for lid, facts in manuscript.fact_inputs(root, episode, ids).items():
            if lid in lines and any(f.get("verification") == "pending" for f in facts.values()):
                lines[lid]["fact_pending"] = True
    clips = {p["id"]: p for p in edit["placements"]}
    duration = max((p["timeline_ms"] + p["source_out_ms"] - p["source_in_ms"] for p in clips.values()), default=None)
    choices = {}
    if any(clips.get(r.get("placement"), {}).get("selection") for r in rows):
        choices = {(p["role"], p["object"]): p for p in media._ledger(root, episode)["selections"]}
    return lines, clips, duration, choices


def _bindings(row, context):
    lines, clips, duration, choices = context
    line = lines.get(row["line"])
    if not line:
        raise ValueError(f'剧本中找不到台词 {row["line"]}')
    if row["end_ms"] <= row["start_ms"]:
        raise ValueError("字幕出点须晚于入点")
    if duration is not None and row["end_ms"] > duration:
        raise ValueError("字幕出点超过当前成片时间线")
    bindings = {"text_sha256": _text_sha(line["text"])}
    if "placement" in row:
        clip = clips.get(row["placement"])
        if not clip:
            raise ValueError(f'关联选段 {row["placement"]} 不在本版剪辑中')
        pick = None
        if "selection" in clip:
            pick = choices.get((clip["selection"], clip["object"]))
            if not pick or (pick["asset"], pick["version"]) != (clip["asset"], clip["version"]):
                raise ValueError(f'关联选段 {clip["id"]} 的选条已换版')
            if ("source_in_ms" in pick and (clip["source_in_ms"] < pick["source_in_ms"]
                    or clip["source_out_ms"] > pick["source_out_ms"])):
                raise ValueError(f'关联选段 {clip["id"]} 超出新采用区间')
        bindings["placement_sha256"] = _placement_version(clip, pick)
    return line["text"], bindings


def _inspect(root, episode, edit):
    rows = edit.get("subtitles", [])
    try:
        context = _context(root, episode, edit, rows)
    except (OSError, ValueError):
        # 某句损坏时逐句复查，保留其他时间段的独立结果。
        context = None
    ready, pending, seen = [], [], set()
    for row in rows:
        sid = row["id"]
        if sid in seen:
            raise ValueError(f"字幕编号 {sid} 重复")
        seen.add(sid)
        try:
            current = context if context is not None else _context(root, episode, edit, [row])
            text, bindings = _bindings(row, current)
            if current[0][row["line"]].get("fact_pending"):
                raise ValueError(f'台词 {row["line"]} 的事实依据待核')
            if row.get("text_sha256") != bindings["text_sha256"]:
                raise ValueError("净台词未绑定或已改稿，请核对字幕正文与原时码")
            if row.get("placement_sha256") != bindings.get("placement_sha256"):
                raise ValueError("所绑定选段的素材或时序已变，请重新对点")
            ready.append({**row, "text": text})
        except (OSError, ValueError) as exc:
            pending.append({"episode": episode, "task": sid, "line": row["line"], "reason": str(exc)})
    ready.sort(key=lambda r: r["start_ms"])
    return ready, pending


def check(root, episode, edit):
    return _inspect(root, episode, edit)[1]


def retime(root, episode, old, edit, warnings):
    """仅迁移已核对过的绑定，固定字幕保持原值。仅修改预览副本。"""
    rows = edit.get("subtitles", [])
    if not rows:
        return
    if pending := check(root, episode, old):
        raise ValueError("请先核对旧字幕：" + "、".join(r["task"] + " " + r["reason"] for r in pending))
    before = {p["id"]: p for p in old["placements"]}
    context = _context(root, episode, edit, rows)
    for row in rows:
        name = row["id"]
        if "placement" not in row:
            warnings.append(f"字幕 {name} 无关联选段，保留固定时码，请核对")
            continue
        a, b = before[row["placement"]], context[1][row["placement"]]
        shift = b["timeline_ms"] - a["timeline_ms"]
        old_end = a["timeline_ms"] + a["source_out_ms"] - a["source_in_ms"]
        new_end = b["timeline_ms"] + b["source_out_ms"] - b["source_in_ms"]
        # 关联选段只提供相对位置。字幕的停留时长由编辑者另定。
        was_inside = row["end_ms"] <= old_end
        row["start_ms"] += shift
        row["end_ms"] += shift
        if was_inside and row["end_ms"] > new_end:
            raise ValueError(f"字幕 {name} 将越过缩短后的关联选段，请先核对")
        if new_end != old_end + shift:
            warnings.append(f"字幕 {name} 保留原停留时长，请核对调整后的出点")
        _, bindings = _bindings(row, context)
        row["placement_sha256"] = bindings["placement_sha256"]
    def overlaps(cues):
        active, pairs = [], set()
        for cue in sorted(cues, key=lambda c: c["start_ms"]):
            active = [r for r in active if r["end_ms"] > cue["start_ms"]]
            pairs.update(tuple(sorted((cue["id"], r["id"]))) for r in active)
            active.append(cue)
        return pairs
    if overlaps(rows) - overlaps(old["subtitles"]):
        raise ValueError("调整后出现新的字幕重叠，请核对时码")
    if pending := check(root, episode, edit):
        raise ValueError(pending[0]["reason"])


def handoff(root, episode, edit):
    """手剪者可据此给每句填入出点。制作说明和台词中的隐藏注记留在原稿。"""
    try:
        found = _lines(root, episode)
    except FileNotFoundError:
        found = {}
    if not found and not edit.get("subtitles"):
        return {}
    return {"subtitle_lines": {lid: {"text": line["text"], "text_sha256": _text_sha(line["text"])}
                               for lid, line in found.items()},
            "subtitle_timing": {row["id"]: dict(row) for row in edit.get("subtitles", [])}}


def receive(root, episode, old, edit, envelope):
    """保护旧剪辑器丢失的整列，按交接时的净文核对新行；禁止悄悄更新旧的依据。"""
    if "subtitles" in old and "subtitles" not in edit:
        edit["subtitles"] = [dict(r) for r in old["subtitles"]]
    rows = edit.get("subtitles", [])
    if not rows:
        return
    previous = {r["id"]: r for r in old.get("subtitles", [])}
    for row in rows:
        before = previous.get(row["id"], {})
        if before.get("line") == row["line"] and "placement" in before:
            row.setdefault("placement", before["placement"])
    context = _context(root, episode, edit, rows)
    offered = envelope.get("subtitle_lines", {})
    if not isinstance(offered, dict):
        raise ValueError("交接表的 subtitle_lines 应为带台词编号的映射")
    issued = envelope.get("subtitle_timing", {})
    if not isinstance(issued, dict) or any(not isinstance(v, dict) for v in issued.values()):
        raise ValueError("交接表的字幕原时码无效")
    seen = set()
    for row in rows:
        sid = row["id"]
        if sid in seen:
            raise ValueError(f"字幕编号 {sid} 重复")
        seen.add(sid)
        text, bindings = _bindings(row, context)
        line = offered.get(row["line"])
        before = previous.get(sid, {})
        if line is not None:
            if not isinstance(line, dict) or line.get("text") != text or line.get("text_sha256") != bindings["text_sha256"]:
                raise ValueError(f'字幕 {sid} 所用的交接台词已变化，请重新取得交接单')
        elif before.get("line") != row["line"] or before.get("text_sha256") != bindings["text_sha256"]:
            raise ValueError(f'字幕 {sid} 缺少交接时的原词依据，请重新取得交接单')
        # 旧导出的字幕即使被编辑器剥掉隐藏依据，仍以原依据为准；显式重核用 subtitle set。
        for key, expected in bindings.items():
            original = before.get(key) if before.get("line") == row["line"] else None
            if key == "placement_sha256" and before.get("placement") != row.get("placement"):
                original = None
            if row.get(key, original) not in (None, expected):
                base = issued.get(sid, {})
                retimed = any(base.get(k) != row[k] for k in ("start_ms", "end_ms"))
                if (key != "placement_sha256" or not retimed or base.get("line") != row["line"]
                        or base.get("placement") != row.get("placement")
                        or row.get(key, original) != base.get(key)):
                    raise ValueError(f"字幕 {sid} 的绑定已过期，请核对台词或镜头时间再重新登记")
            row[key] = expected
        if "placement" not in row and "placement_sha256" in row:
            raise ValueError(f"字幕 {sid} 有选段摘要却没有选段编号")


def set_cue(root, episode, run, cue_id, line, start_ms, end_ms, decided_by, *, placement=None, detach=False):
    episode = project._episode_id(episode)
    with project.project_lock(root):
        media._run(root, episode, run, "06", decided_by)
        edit = media._edit(root, episode)
        row = {"id": cue_id, "line": line, "start_ms": start_ms, "end_ms": end_ms}
        if placement is not None:
            row["placement"] = placement
        rows = edit.setdefault("subtitles", [])
        existing = [i for i, r in enumerate(rows) if r["id"] == cue_id]
        if len(existing) > 1:
            raise ValueError(f"字幕编号 {cue_id} 重复")
        original = rows[existing[0]] if existing else None
        if placement is None and not detach and original and "placement" in original:
            row["placement"] = original["placement"]
        if existing:
            rows[existing[0]] = row
        else:
            rows.append(row)
        storage.validate_data(edit, "edit.json")
        _, bindings = _bindings(row, _context(root, episode, edit, [row]))
        row.update(bindings)
        if row != original:
            media._save(root, episode, "剪辑.yaml", edit)
        return row


def remove_cue(root, episode, run, cue_id, decided_by):
    episode = project._episode_id(episode)
    with project.project_lock(root):
        media._run(root, episode, run, "06", decided_by)
        edit = media._edit(root, episode)
        previous = edit.get("subtitles", [])
        rows = [r for r in previous if r["id"] != cue_id]
        if len(rows) != len(previous):
            edit["subtitles"] = rows
            media._save(root, episode, "剪辑.yaml", edit)
        return {"id": cue_id, "removed": len(previous) != len(rows)}


def _timestamp(ms, sep):
    hours, remainder = divmod(ms, 3_600_000)
    minutes, remainder = divmod(remainder, 60_000)
    seconds, millis = divmod(remainder, 1000)
    return f"{hours:02}:{minutes:02}:{seconds:02}{sep}{millis:03}"


def document(root, episode, edit, fmt, *, for_mp4=False):
    if fmt not in ("srt", "vtt"):
        raise ValueError("字幕格式请选择 srt 或 vtt")
    rows, issues = _inspect(root, episode, edit)
    if issues:
        raise ValueError("字幕待核：" + "；".join(r["task"] + " " + r["reason"] for r in issues))
    if not rows:
        raise ValueError("本集尚未登记字幕，请先给台词填写成片入出点")
    blocks = ["WEBVTT"] if fmt == "vtt" else []
    sep = "," if fmt == "srt" else "."
    previous_end = 0
    for number, row in enumerate(rows, 1):
        if for_mp4 and row["start_ms"] < previous_end:
            raise ValueError("单条 MP4 字幕轨不能重叠；可分别导出字幕文件，或重新安排时码")
        previous_end = row["end_ms"]
        heading = row["id"] if fmt == "vtt" else str(number)
        span = _timestamp(row["start_ms"], sep) + " --> " + _timestamp(row["end_ms"], sep)
        blocks.append(heading + "\n" + span + "\n" + html.escape(row["text"], quote=False))
    return ("\n\n".join(blocks) + "\n").encode("utf-8")


def track_digest(root, episode, edit):
    return hashlib.sha256(document(root, episode, edit, "srt", for_mp4=True)).hexdigest()


def export(root, episode, run, fmt):
    episode = project._episode_id(episode)
    with project.project_lock(root):
        media._run(root, episode, run, "06")
        edit = media._edit(root, episode)
        raw = document(root, episode, edit, fmt)
        digest = hashlib.sha256(raw).hexdigest()
        relative = f"分集/{episode}/工作单/字幕/字幕-{digest}.{fmt}"
        _save_sheet(root, relative, raw)
        return {"path": relative, "sha256": digest, "source_sha256": media._fingerprint(edit["subtitles"])}


def add_commands(top, leaf):
    actions = top.add_parser("subtitle", help="按台词与成片时码管理字幕").add_subparsers(dest="action", required=True)
    for name, help_text in (("set", "登记或重新确认一句的成片毫秒入出点"), ("remove", "移除一条字幕"), ("export", "导出已核对的 SRT 或 WebVTT")):
        parser = leaf(actions, name, help_text, episodes="required")
        parser.add_argument("--run", required=True)
        if name != "export":
            parser.add_argument("--id", required=True, help="本集字幕编号")
            parser.add_argument("--decided-by", choices=("human", "ai"), required=True)
        if name == "set":
            parser.add_argument("--line", required=True, help="Fountain 台词编号")
            parser.add_argument("--start-ms", type=int, required=True, help="成片入点（毫秒，含）")
            parser.add_argument("--end-ms", type=int, required=True, help="成片出点（毫秒，不含）")
            anchor = parser.add_mutually_exclusive_group()
            anchor.add_argument("--placement", help="需要跟随的剪辑项编号")
            anchor.add_argument("--detach", action="store_true", help="明确解除原剪辑项绑定")
        if name == "export":
            parser.add_argument("--format", choices=("srt", "vtt"), required=True)


def dispatch(args):
    if args.action == "set":
        return set_cue(args.project, args.episode, args.run, args.id, args.line, args.start_ms, args.end_ms,
                       args.decided_by, placement=args.placement, detach=args.detach)
    if args.action == "remove":
        return remove_cue(args.project, args.episode, args.run, args.id, args.decided_by)
    return export(args.project, args.episode, args.run, args.format)
