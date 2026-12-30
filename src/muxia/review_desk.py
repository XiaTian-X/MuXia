"""把同一剪辑的分镜、读稿、成片装成可连续审阅的副本。"""

from fractions import Fraction
import hashlib
from pathlib import Path
import subprocess

from . import delivery, special_evidence, views
from .review import _digest, _relative, read_json
from .review_data import _marks, validate_sync


def _require(ok, message):
    if not ok:
        raise ValueError(message)


def _title(text):
    _require(isinstance(text, str) and text.strip() and len(text) <= 200 and text.isprintable(),
             "请核对审阅名称、时码标识和说明")
    return text


def _span(row, limit, prior=0):
    start, end = row.get("start_ms"), row.get("end_ms")
    _require(type(start) is int and type(end) is int and prior <= start < end <= limit,
             "镜头或台词越界、重叠或顺序不符")
    return start, end


def apply_frames(snap, video, captions, table):
    """保持原字幕的毫秒值，只在有逐项依据时附加帧号。"""
    _require(video.get("cfr") and captions and isinstance(table, dict)
             and table.get("video_sha256") == video["sha256"]
             and table.get("subtitles_sha256") == snap.sources["subtitles"]["sha256"],
             "字幕帧表须对应本次主片、字幕和已证实的固定帧率")
    pairs = table.get("frames")
    _require(isinstance(pairs, list) and len(pairs) == len(captions), "请逐条核对字幕帧表")
    rate = Fraction(video["fps_text"])
    for row, pair in zip(captions, pairs):
        _require(isinstance(pair, list) and len(pair) == 2 and all(type(n) is int for n in pair)
                 and 0 <= pair[0] < pair[1] <= video["frames"]
                 and all(abs(frame * 1000 / rate - row[key]) <= 1
                         for frame, key in zip(pair, ("start_ms", "end_ms"))),
                 f'字幕 {row["id"]} 的帧号与原时码不符')
        row.update(frame=pair[0], end_frame=pair[1])


def _stills(snap, primary, picks):
    """从已核副本一次解出指定的零基帧。所有路径和选择表达式由程序构造。"""
    if not picks:
        return
    path = snap.folder / primary["url"]
    first = len(snap.media) + 1
    expr = "+".join(f"eq(n,{v})" for v in sorted(picks))
    command = ["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-protocol_whitelist", "file",
               "-format_whitelist", delivery._CONTAINERS[path.suffix], "-i", str(path),
               "-map", "0:V:0", "-vf", f"select='{expr}'", "-fps_mode", "passthrough",
               "-start_number", str(first), str(path.parent / "%03d.png")]
    result = subprocess.run(command, capture_output=True)
    _require(result.returncode == 0, "按帧提取分镜失败，请核对本机媒体工具和原片")
    for i, frame in enumerate(sorted(picks), first):
        url = f"media/{i:03d}.png"
        with (snap.folder / url).open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        picks[frame].update(url=url, sha256=digest)
        snap.media.append(dict(url=url, sha256=digest, path=f"主片第 {frame} 帧",
                               kind="image", has_audio=False))


def _shots(snap, plan, primary):
    path = snap.base + "分镜.yaml"
    snap.read("board", path)
    board = views.read_storyboard(snap.root / path)
    _require(plan.get("board_sha256") == snap.sources["board"]["sha256"]
             and board.get("episode", snap.slot) == snap.slot, "分镜与计划的分集或版本不符")
    rows = plan.get("shots")
    _require(isinstance(rows, list) and rows and len(rows) == len(board["shots"]), "请逐镜提供对应范围")
    shots, picks, last = {}, {}, 0
    methods = {"capture": "实拍", "generate": "生成", "existing": "已有素材", "composite": "合成"}
    for source, row in zip(board["shots"], rows):
        _require(isinstance(row, dict) and row.get("id") == source["id"], "镜头编号或顺序不符")
        start, end = _span(row, primary["duration_ms"], last)
        last = end
        frames = row.get("frames", [])
        _require(isinstance(frames, list) and len(frames) <= 24, "请按镜头选择代表帧")
        selected = []
        for entry in frames:
            _require(isinstance(entry, dict) and type(entry.get("frame")) is int and primary.get("cfr"),
                     "只能在已证实的固定帧率上取帧")
            index = entry["frame"]
            ms = index * 1000 / Fraction(primary["fps_text"])
            _require(0 <= index < primary["frames"] and start <= round(ms) < end
                     and index not in picks and (not selected or index > selected[-1]["frame"]),
                     "代表帧重复、顺序有误或不在本镜范围内")
            picks[index] = dict(frame=index, ms=float(ms), label=_title(entry.get("label", f"第 {index} 帧")))
            selected.append(picks[index])
        shape = {k: source.get(k) for k in ("id", "scene", "camera", "sound", "check")}
        transition = source.get("transition_in")
        if transition:
            transition = {k: transition[k] for k in ("kind", "from")}
        shot = dict(**shape, start_ms=start, end_ms=end, planned_duration_s=(end-start)/1000,
                    intent=source["picture"]["intent"], method=methods[source["picture"]["method"]],
                    transition=transition, lines=[], frames=selected, image=selected[0] if selected else None)
        # 仅覆盖选入审阅的说明，原来的参考资料保留在分镜原件。
        for key in ("intent", "camera", "sound", "check"):
            if key in row:
                shot[key] = _title(row[key])
        if "transition" in row:
            _require(bool(transition), "不能给无衔接的镜头指定转场")
            transition["kind"] = _title(row["transition"])
        shots[shot["id"]] = shot
    return shots, picks


def _lines(rows, shots):
    _require(isinstance(rows, list), "逐句口播须为列表，无口播请留空列表")
    lines, seen, last = [], set(), 0
    for row in rows:
        _require(isinstance(row, dict) and isinstance(row.get("shot"), str) and row["shot"] in shots,
                 "台词引用的镜号不存在")
        shot = shots[row["shot"]]
        start, end = _span(row, shot["end_ms"], max(last, shot["start_ms"]))
        lid = _title(row.get("id"))
        _require(lid not in seen, "审阅台词编号重复")
        seen.add(lid)
        last = end
        line = dict(id=lid, shot=shot["id"], start_ms=start, end_ms=end,
                    text=_title(row.get("text")), speaker=_title(row.get("speaker", "口播")),
                    hint=_title(row["hint"]) if row.get("hint") else "", revision=False)
        lines.append(line)
        shot["lines"].append(line)
    return lines


def prepare_desk(snap, args, primary, other, captions):
    path = args.plan
    _require(not path.is_symlink() and path.is_file() and path.stat().st_size <= 8*1024*1024,
             "请选择独立的本地审阅计划 JSON")
    raw = path.read_bytes()
    plan = read_json(raw)
    _require(all(plan.get(k) == v for k, v in snap.context.items()) and plan.get("version") == args.version
             and plan.get("video_sha256") == primary["sha256"], "审阅计划与作品、集号、版本或主片不符")
    inputs = plan.get("inputs", {})
    special_evidence.validate_evidence(snap.slot, inputs)
    for i, evidence in enumerate(inputs.values()):
        _relative(snap.slot, evidence["path"])
        snap.sources[f"plan-{i}"] = evidence
    if plan.get("subtitle_frames") is not None:
        apply_frames(snap, primary, captions, plan["subtitle_frames"])
    if plan.get("sync") is not None:
        _require(other is not None, "双版映射需要对照片")
        sync = validate_sync(plan["sync"], primary, other)
    else:
        sync = None
    if args.music is not None:
        music = snap.asset("music", args.music, "audio", args.version)
        _require(plan.get("music_sha256") == music["sha256"], "伴奏与审阅计划不符")
    else:
        music = None
        _require(not plan.get("music_sha256"), "本次计划的伴奏未提供")
    if captions or plan.get("subtitles_sha256"):
        _require(captions and plan.get("subtitles_sha256") == snap.sources["subtitles"]["sha256"],
                 "本次计划与字幕版本不符")
    shots, picks = _shots(snap, plan, primary)
    lines = _lines(plan.get("lines"), shots)
    _require(len(picks) <= 1000, "每份审阅最多抽取 1000 张关键帧")
    _stills(snap, primary, picks)
    def markers(group):
        rows = plan.get(group, [])
        _require(isinstance(rows, list) and all(isinstance(r, list) and len(r)==2
                and type(r[0]) is int and _title(r[1]) for r in rows), "时间点须为毫秒、名称对")
        return _marks([f"{ms}={label}" for ms, label in rows], primary["duration_ms"])
    _require(path.read_bytes() == raw, "审阅计划有变化，请重新生成")
    return dict(title=_title(plan.get("title")), plan_sha256=_digest(raw),
                shots=list(shots.values()), lines=lines, revision="", task=None, mixed=bool(music),
                primary=primary, secondary=other, music=music, sync=sync, subtitles=captions,
                chapters=markers("chapters"), points=markers("points"), burned_in=args.burned_in)
