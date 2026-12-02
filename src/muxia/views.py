"""从本轮约定和实际作品资料生成可批注的工作单。"""

import hashlib
import json
from pathlib import Path
import re
from string import Template

from . import project, storage
from .screenplay import dialogue_lines


def voice_sheet_path(episode, task, digest):
    from .prompts import validate_task_id

    project._episode_id(episode)
    validate_task_id(task)
    if not isinstance(digest, str) or not re.fullmatch(r'[0-9a-f]{64}', digest):
        raise ValueError("请提供导出语音工单时返回的完整 sha256")
    return f"分集/{episode}/工作单/语音/{task}/{digest}.md"


def voice_sheet_source(raw, episode, task):
    header, _, body = raw.decode("utf-8").partition("\n")
    marker = f"<!-- muxia-voice {episode} {task} "
    match = re.fullmatch(re.escape(marker) + r"([a-f0-9]{64}) -->", header.removesuffix("\r"))
    if not match or not body.strip():
        raise ValueError(f"{episode} 的语音工单须有对应集号、任务 {task}、来源摘要和正文")
    return match[1]


def prepare_voice_sheet(root, episode, task_id, run):
    from . import prompts

    task = prompts.load_voice(root, episode, task_id=task_id)[task_id]
    source = task["source_sha256"]
    header = f"<!-- muxia-voice {episode} {task_id} {source} -->\n"
    agreement = f"阶段 04 · {episode} · {run['run_id']} · {run['deliverable']}"
    content = (header + prompts.render_voice(task).rstrip() + "\n\n" + agreement + "\n").encode("utf-8")
    digest = hashlib.sha256(content).hexdigest()
    return content, {"path": voice_sheet_path(episode, task_id, digest), "sha256": digest,
                     "source_sha256": source, "basis_sha256": task["basis_sha256"], "ready": task["ready"]}


def _save_sheet(root, relative, content):
    path = storage.safe_target(root, relative)
    if path != path.resolve():
        raise ValueError("工作单目录或文件是链接，请使用作品内的实际工作单目录")
    if path.exists():
        if path.read_bytes() != content:
            raise ValueError(f"现有工作单已有批注，请先保留或合并人工改动：{relative}")
    else:
        path.parent.mkdir(exist_ok=True, parents=True)
        storage.atomic_write(path, content)


def read_brief(path: Path) -> dict:
    brief = storage.read_yaml(path)
    storage.validate_data(brief, "brief.json", path)
    return brief


def read_storyboard(path: Path, *, cue_ids=None) -> dict:
    board = storage.read_yaml(path)
    if cue_ids is not None and isinstance(board, dict) and isinstance(board.get("sound_cues"), list):
        selected = set(cue_ids)
        board = {**board, "sound_cues": [cue for cue in board["sound_cues"]
                                         if isinstance(cue, dict) and isinstance(cue.get("id"), str)
                                         and cue["id"] in selected]}
    storage.validate_data(board, "storyboard.json", path)
    ids = [shot["id"] for shot in board["shots"]]
    if len(set(ids)) != len(ids):
        raise ValueError(f"{path} 中的镜号须在本集内唯一")
    for shot in board["shots"]:
        if not shot["scene"].strip() or not shot["picture"]["intent"].strip():
            raise ValueError(f"{shot['id']} 缺少场景或画面内容")
        previous = shot.get("transition_in", {}).get("from")
        if previous is not None and (previous not in ids or previous == shot["id"]):
            raise ValueError(f"{shot['id']} 引用了无效的衔接镜头 {previous}")
    cue_ids = set()
    for cue in board.get("sound_cues", []):
        if cue["id"] in cue_ids:
            raise ValueError(f"声音编号 {cue['id']} 重复")
        cue_ids.add(cue["id"])
        span = cue.get("span")
        anchors = [span["from_shot"], span["through_shot"]] if span else []
        if "start" in cue:
            anchors.append(cue["start"]["shot"])
        if any(shot_id not in ids for shot_id in anchors):
            raise ValueError(f"声音 {cue['id']} 的落点引用了本集不存在的镜头")
        if span and ids.index(span["from_shot"]) > ids.index(span["through_shot"]):
            raise ValueError(f"声音 {cue['id']} 的结束镜头在开始镜头之前")
    return board


def _cell(text: str) -> str:
    return text.strip().replace("|", r"\|").replace("\n", "<br>") or "待填写"


def source_file(root, relative):
    path = storage.safe_target(root, relative)
    if path != path.resolve():
        raise ValueError(f"请使用本集或项目内的源文件原件，不能通过链接引用：{relative}")
    return path


def _dialogue(root, episode, shots, additional_line_ids=()):
    line_ids = {lid for shot in shots for lid in shot.get("line_ids", [])}.union(additional_line_ids)
    if not line_ids:
        return {}
    script = source_file(root, f"分集/{episode}/剧本.fountain")
    lines = dialogue_lines(script.read_text(encoding="utf-8-sig"))
    missing = sorted(line_ids - lines.keys())
    if missing:
        raise ValueError("剧本中找不到分镜引用的台词：" + "、".join(missing))
    return {lid: lines[lid] for lid in sorted(line_ids)}


def shot_lines(root: Path, episode: str, shots: list[dict], *, additional_line_ids=()) -> dict[str, str]:
    return {lid: row["speaker"] + "　" + row["text"]
            for lid, row in _dialogue(root, episode, shots, additional_line_ids).items()}


def _board_data(root, episode, kind):
    from .field_notes import sheet_targets

    base = f"分集/{episode}"
    board = read_storyboard(source_file(root, f"{base}/分镜.yaml"))
    if board.get("episode", episode) != episode:
        raise ValueError(f"分镜所属集与目录 {episode} 不一致")
    if not board["shots"]:
        raise ValueError("请先填写分镜.yaml 的 shots，再导出工作单")
    on_set = [s for s in board["shots"] if s["picture"]["method"] in ("capture", "composite")]
    other = [s for s in board["shots"] if s["picture"]["method"] in ("generate", "existing")]
    if kind == "shooting" and not on_set:
        raise ValueError("本集尚无实拍或合成底片镜头，请按实际目标选择工作单")
    shots = board["shots"] if kind == "storyboard" else sorted(on_set, key=lambda s: s.get("shoot_order", float("inf")))
    dialogue = _dialogue(root, episode, shots)
    lines = {lid: row["speaker"] + "　" + row["text"] for lid, row in dialogue.items()}
    rows = []
    methods = {"capture": "实拍", "composite": "合成", "existing": "已有素材", "generate": "生成"}
    for shot in shots:
        fields = [
            shot["id"], shot["scene"], shot["picture"]["intent"],
            "\n".join(filter(None, [shot.get("camera"), shot.get("sound")])),
            "\n".join(f"{lid} · {lines[lid]}" for lid in shot.get("line_ids", [])) or "—", shot.get("check", ""),
        ]
        if kind == "storyboard":
            transition = shot.get("transition_in", {})
            fields.insert(3, methods[shot["picture"]["method"]])
            fields += [f'{shot["planned_duration_s"]} 秒' if "planned_duration_s" in shot else "",
                       " · ".join(transition.get(k, "") for k in ("from", "kind")) if transition else ""]
        rows.append("| " + " | ".join(_cell(f) for f in fields) + " |")
    others = "另行取得的画面：" + "、".join(s["id"] for s in other) if kind == "shooting" and other else ""
    targets = sheet_targets(shots, dialogue)
    source = {"rows": rows, "other_shots": others, "targets": targets}
    return {"shots": "\n".join(rows), "episode": episode, "other_shots": others}, source, targets


def export_sheet(root: Path, run_id: str, kind: str, episode=None, *, task_id=None) -> dict:
    """保存一个由内容标识的版本，保护已经被创作者批注的导出文件。"""
    if kind == "voice" and (not episode or not task_id):
        raise ValueError("导出语音工单需要 --episode 和 --task")
    if kind != "voice" and task_id is not None:
        raise ValueError("--task 仅用于语音工单")
    root = storage.project_location(Path(root))
    with project.project_lock(root):
        info = project.open_record(root)
        record = project.open_record(root, episode) if episode else info
        run = next((r for r in record["stage_runs"] if r["run_id"] == run_id), None)
        expected = {"brief": "01", "storyboard": "03", "shooting": "04", "voice": "04"}.get(kind)
        if expected is None:
            raise ValueError(f"未知工作单类型：{kind}")
        if not run or run["stage"] != expected or run["status"] != "进行中":
            raise ValueError(f"需要当前范围内已答复、进行中的阶段 {expected} 轮次")
        if kind == "voice":
            content, receipt = prepare_voice_sheet(root, episode, task_id, run)
            _save_sheet(root, receipt["path"], content)
            return receipt
        if kind == "brief":
            name = "立项工作单"
            source = read_brief(source_file(root, "立项稿.yaml"))
            source = {k: source[k] for k in ("premise", "audience", "constraints", "target_duration_s") if k in source}
            fields = {
                "premise": _cell(source["premise"]), "audience": _cell(source.get("audience", "")),
                "constraints": _cell("、".join(source.get("constraints", []))),
                "duration": f"{source['target_duration_s']} 秒" if source.get("target_duration_s") else "待填写",
            }
            folder = "工作单"
        else:
            name = "分镜表" if kind == "storyboard" else "拍摄单"
            fields, source, targets = _board_data(root, episode, kind)
            folder = f"分集/{episode}/工作单"
        info_bytes = json.dumps(source, ensure_ascii=False, sort_keys=True).encode()
        source_digest = hashlib.sha256(info_bytes).hexdigest()
        modes = {"human": "人工完成", "collaborative": "人机协作", "ai": "AI 独立"}
        if run["mode"] == "collaborative":
            assignment = f"人工负责{run['human_work']}。AI 负责{run['ai_work']}。交接约定为{run['handoff']}。"
        else:
            assignment = f"本轮约定：{run['user_reply']}"
        template = storage.ROOT / "templates/views" / f"{name}.md"
        content = Template(template.read_text(encoding="utf-8")).substitute(
            fields, title=info["title"], project_id=info["project_id"], run_id=run_id, mode=modes[run["mode"]],
            deliverable=run["deliverable"], assignment=assignment, source_digest=source_digest,
        ).encode("utf-8")
        if kind in ("storyboard", "shooting"):
            from .field_notes import basis_marker

            content += basis_marker(info["project_id"], episode, run_id, kind, targets)
        digest = hashlib.sha256(content).hexdigest()
        relative = f"{folder}/{name}-{run_id}-{digest[:12]}.md"
        _save_sheet(root, relative, content)
        return {"path": relative, "sha256": digest, "source_sha256": source_digest}
