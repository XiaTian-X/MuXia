"""从已选的作品原件装配离线视图。时间以毫秒为单位，区间右端不包含。"""

import hashlib
import html
import json
import re

from . import field_notes, manuscript, prompts, screenplay, views
from .review import read_json


def _pairs(values):
    pairs = {}
    for value in values:
        name, sep, text = value.partition("=")
        if not sep or not name or not text.strip() or name in pairs:
            raise ValueError("请使用 编号=内容，且同一编号只指定一次")
        pairs[name] = text
    return pairs


def _lines(snap, revision=None):
    name = revision if revision is not None else snap.base + "剧本.fountain"
    if not name.endswith(".fountain"):
        raise ValueError("请选择本集带稳定台词编号的 Fountain 文件")
    raw = snap.read("revision" if revision else "script", name)
    text = raw.decode("utf-8-sig") if revision else manuscript._annotate(raw, snap.record.get("dialogue_index"))
    return {lid: dict(id=lid, speaker=row["speaker"], text=row["text"], revision=bool(revision),
                      start_ms=None, end_ms=None) for lid, row in screenplay.dialogue_lines(text).items()}


def _board(snap, args):
    name = snap.base + "分镜.yaml"
    snap.read("board", name)
    board = views.read_storyboard(snap.root / name)
    if not board["shots"] or board.get("episode", snap.slot) != snap.slot:
        raise ValueError("请核对本集分镜与镜头清单")
    images, additions = _pairs(args.image), _pairs(args.line)
    ids = {s["id"] for s in board["shots"]}
    if (images.keys() | additions.keys()) - ids:
        raise ValueError("配图或修订台词指向未知镜号")
    if additions and not args.revision:
        raise ValueError("试排增补须明确指定 --revision 修订稿")
    dialogue = _lines(snap) if any(s.get("line_ids") for s in board["shots"]) else {}
    revised = _lines(snap, args.revision) if args.revision is not None else {}
    if args.sheet is not None:
        if args.revision or not args.sheet.startswith(snap.base + "工作单/分镜表-"):
            raise ValueError("仅可按原分镜表核对正文，试排修订须单独审阅")
        raw = snap.read("sheet", args.sheet)
        marker, saved = field_notes._sheet_basis(snap.root, snap.slot, args.sheet)
        _, source, current = views._board_data(snap.root, snap.slot, "storyboard")
        # 本页不审镜次选条。只用原工单冻结的选条依据复算，避免无关选条使分镜失效。
        source["targets"] = saved
        digest = hashlib.sha256(json.dumps(source, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
        run = field_notes._SHEET.fullmatch(args.sheet)[3]
        if (not any(r["run_id"] == run and r["stage"] == "03" for r in snap.record["stage_runs"])
                or f"来源版本 `{digest}`".encode() not in raw
                or any(saved.get(k) != current[k] for k in ("line", "shot", "shot_lines"))):
            raise ValueError("旧分镜工单与本集轮次或现稿冲突，请核对原件")
    else:
        marker = None
    result = []
    shown = set()
    methods = {"capture": "实拍", "generate": "生成", "existing": "已有素材", "composite": "合成"}
    for shot in board["shots"]:
        sid = shot["id"]
        lines = []
        for lid in shot.get("line_ids", []):
            if lid in revised:
                shown.add(lid)
                lines.append(revised[lid])
            elif lid in dialogue:
                lines.append(dialogue[lid])
            else:
                raise ValueError(f"找不到 {sid} 所引用的台词 {lid}")
        if sid in additions:
            lid = additions[sid]
            if lid not in revised or lid in shot.get("line_ids", []):
                raise ValueError("增补台词缺少修订依据或与已有引用重复")
            shown.add(lid)
            lines.append(revised[lid])
        image = snap.asset("image-" + sid, images[sid], "image", args.version) if sid in images else None
        result.append(dict(id=sid, scene=shot["scene"], intent=shot["picture"]["intent"],
                           method=methods[shot["picture"]["method"]], planned_duration_s=shot.get("planned_duration_s"),
                           transition=shot.get("transition_in"),
                           camera=shot.get("camera"), sound=shot.get("sound"), check=shot.get("check"),
                           revision_hint="script_revision" in shot,
                           image=image, lines=lines))
    if args.revision and not shown:
        raise ValueError("修订稿没有命中本次分镜，请用 --line 指明增补落点")
    return dict(shots=result, revision=args.revision or "", sheet_basis=marker)


def check_notes(path, data):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 8*1024*1024:
        raise ValueError("请选择导出的分镜批注 JSON")
    packet = read_json(path.read_bytes())
    notes, observations = packet.get("notes"), packet.get("observations", [])
    if (set(packet) - {"basis", "notes", "observations"} or packet.get("basis") != data["basis"]
            or not isinstance(notes, list) or not isinstance(observations, list) or not (notes or observations)):
        raise ValueError("旧批注与本集、版本或原件冲突，请保留旧稿逐项核对")
    valid = {}
    for shot in data["shots"]:
        for field in ("intent", "camera", "sound", "check"):
            valid["shot", shot["id"], field] = shot[field]
        for line in shot["lines"]:
            valid["line", line["id"], "text"] = line["text"]
        for field in ("transition", "planned_duration_s", "subtitle", "notice"):
            valid["shot", shot["id"], field] = shot.get(field)
    fields = {"target", "object", "field", "base", "comment"}
    for records, keys in ((notes, fields | {"value"}), (observations, fields)):
        for row in records:
            if not isinstance(row, dict) or set(row) != keys:
                raise ValueError("批注格式不正确")
            key = tuple(row[k] for k in ("target", "object", "field"))
            if (not all(isinstance(k, str) for k in key) or key not in valid
                    or not isinstance(row["comment"], str) or not row["comment"].strip() or "\0" in row["comment"]
                    or valid.pop(key) != row["base"] or isinstance(row["base"], bool)):
                raise ValueError("批注目标或原值冲突，请手工复核")
            if "value" in row and (key[2] not in ("intent", "camera", "sound", "check", "text")
                                   or not isinstance(row["value"], str) or not row["value"].strip()
                                   or row["value"] == row["base"] or "\0" in row["value"]):
                raise ValueError("建议值冲突，请手工复核")


def _timestamp(value, sep):
    match = re.fullmatch(r"(\d{2,}):([0-5]\d):([0-5]\d)" + re.escape(sep) + r"(\d{3})", value)
    if not match:
        raise ValueError("请使用幕夏导出的完整时分秒和三位毫秒")
    h, m, s, ms = map(int, match.groups())
    return ((h * 60 + m) * 60 + s) * 1000 + ms


def _subtitles(snap, name, duration):
    if name is None:
        return []
    raw = snap.read("subtitles", name).decode("utf-8-sig").replace("\r\n", "\n").strip()
    blocks = re.split(r"\n(?:[ \t]*\n)+", raw)
    vtt = name.lower().endswith(".vtt")
    if not (vtt and blocks.pop(0) == "WEBVTT" or name.lower().endswith(".srt")) or not blocks:
        raise ValueError("请提供本集的 SRT 或 WebVTT 字幕")
    rows = []
    ids = set()
    for block in blocks:
        lines = block.splitlines()
        numbered = not (vtt and " --> " in lines[0])
        if not numbered:
            lines.insert(0, str(len(rows)+1))
        if len(lines) < 3 or lines[1].count(" --> ") != 1 or lines[0] in ids:
            raise ValueError("字幕须有唯一编号、入出时码及正文")
        start, end = [_timestamp(t, "." if vtt else ",") for t in lines[1].split(" --> ")]
        if start >= end or (duration is not None and end > duration) or (rows and start < rows[-1]["start_ms"]):
            raise ValueError("字幕未按时间排序或超出实际片长")
        ids.add(lines[0])
        rows.append(dict(id=lines[0], start_ms=start, end_ms=end, text=html.unescape("\n".join(lines[2:])),
                         numbered=numbered))
    return rows


def _cue(snap, args, video, captions):
    items = _lines(snap, args.revision)
    selected = list(items)
    if args.task is not None:
        if args.revision:
            raise ValueError("语音任务按本集原稿取词，试排修订须单独指定")
        snap.read("task", snap.base + "提示词/语音任务.yaml")
        task = prompts.load_voice(snap.root, snap.slot, task_id=args.task)[args.task]
        selected = [line["line"] for line in task["lines"]]
        if len(set(selected)) != len(selected):
            raise ValueError("同一句有多份语音备选，须先明确本次选句")
    lines = [items[lid] for lid in selected]
    if not lines:
        raise ValueError("没有可提词的台词，请核对台词编号和说话人")
    if args.line_ids and not captions:
        raise ValueError("核对台词编号时须提供逐句字幕")
    if captions:
        if len(captions) != len(lines):
            raise ValueError("提词时码需与所选台词逐句对应")
        end = 0
        for cap, line in zip(captions, lines):
            if (cap["text"] != line["text"] or cap["start_ms"] < end
                    or (args.line_ids and not cap["numbered"])
                    or ((args.line_ids or cap["id"] in items) and cap["id"] != line["id"])):
                raise ValueError(f"{line['id']} 的字幕原词或入出点无法逐句对应")
            end = cap["end_ms"]
            line.update(start_ms=cap["start_ms"], end_ms=end)
    music = snap.asset("music", args.music, "audio", args.version) if args.music is not None else None
    return dict(lines=lines, primary=video, music=music, revision=args.revision or "", task=args.task)


def _marks(values, duration):
    result = []
    for key, label in _pairs(values).items():
        if not re.fullmatch("0|[1-9][0-9]*", key) or int(key) >= duration:
            raise ValueError("章节或关键点须位于主片内，按非负整数毫秒填写")
        result.append(dict(ms=int(key), label=label))
    return sorted(result, key=lambda row: row["ms"])


def _sync(snap, name, first, second):
    if name is None:
        if first["sha256"] == second["sha256"]:
            end = first["duration_ms"]
            return dict(basis="同一文件内容", points=[[0, 0], [end, end]])
        return None
    mapping = read_json(snap.read("map", name))
    return validate_sync(mapping, first, second)


def validate_sync(mapping, first, second):
    if (not isinstance(mapping, dict) or mapping.get("primary_sha256") != first["sha256"] or mapping.get("secondary_sha256") != second["sha256"]
            or not isinstance(mapping.get("basis"), str) or not mapping["basis"].strip()):
        raise ValueError("两版摘要或对照依据不符，请重新核对实际文件")
    points = mapping.get("points")
    if not isinstance(points, list) or len(points) < 2:
        raise ValueError("同步至少需要两对已经核对的毫秒时码")
    prior = [-1, -1]
    for pair in points:
        if (not isinstance(pair, list) or len(pair) != 2
                or any(type(v) is not int or not prior[i] < v <= clip["duration_ms"]
                       for i, (v, clip) in enumerate(zip(pair, (first, second))))):
            raise ValueError("同步时码须为两片范围内严格递增的毫秒对")
        prior = pair
    return dict(basis=mapping["basis"], points=points)


def prepare(snap, args):
    if args.action == "board":
        return _board(snap, args)
    video = snap.asset("video", args.video, "video", args.version) if args.video is not None else None
    captions = _subtitles(snap, args.subtitles, video and video["duration_ms"])
    if args.action == "cue":
        return _cue(snap, args, video, captions)
    if (args.compare is None) != (args.compare_version is None) or (getattr(args, "map", None) is not None and args.compare is None):
        raise ValueError("对照须同时指定文件和版本，映射须有对照片")
    other = snap.asset("compare", args.compare, "video", args.compare_version) if args.compare is not None else None
    from .review_desk import prepare_desk, apply_frames
    if args.action == "desk":
        return prepare_desk(snap, args, video, other, captions)
    if args.subtitle_frames is not None:
        apply_frames(snap, video, captions, read_json(snap.read("frame_table", args.subtitle_frames)))
    return dict(primary=video, secondary=other, subtitles=captions, burned_in=args.burned_in,
                chapters=_marks(args.chapter, video["duration_ms"]), points=_marks(args.point, video["duration_ms"]),
                sync=_sync(snap, args.map, video, other) if other else None)
