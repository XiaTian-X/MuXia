"""图像、视频和音乐的文字任务、版本及采用记录。文件操作仅发生在作品内。"""
import hashlib
import json
from pathlib import PurePosixPath
import re

from . import project, prompts, stages, storage, views


_KINDS = {"image": "图像", "video": "视频", "music": "音乐与音效"}
_HEX = re.compile(r"[0-9a-f]{64}")
_SPEECH = {"dialogue", "narration", "voiceover", "speech", "对白", "旁白"}
_FIELDS = ("id", "kind", "brief", "purpose", "prompt_text", "settings", "provider", "exact_text", "parameters")
_ROLE = {"first_frame": "首帧", "last_frame": "尾帧", "character": "角色", "style": "风格"}


def _pick(data, keys):
    return {key: data[key] for key in keys if key in data}


def sheet_path(episode, kind, task, digest):
    project._episode_id(episode)
    prompts.validate_task_id(task)
    if kind not in _KINDS or not isinstance(digest, str) or not _HEX.fullmatch(digest):
        raise ValueError("创作工单的类型或 SHA-256 无效")
    return f"分集/{episode}/工作单/创作/{kind}/{task}/{digest}.md"


def sheet_source(raw, episode, kind, task):
    header, _, body = raw.decode("utf-8").partition("\n")
    marker = f"<!-- muxia-creative {episode} {kind} {task} "
    match = re.fullmatch(re.escape(marker) + r"([a-f0-9]{64}) -->", header.removesuffix("\r"))
    if not match or not body.strip():
        raise ValueError(f"{episode} 的创作工单类型、任务 {task}、来源摘要或正文不符")
    return match[1]


def _receipt_problem(root, episode, entry):
    relative = sheet_path(episode, entry["kind"], entry["task"], entry["sha256"])
    path = storage.safe_target(root, relative)
    if path != path.resolve() or not path.is_file():
        return "已采用的创作工单原件缺失或被链接替代"
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != entry["sha256"]:
        return "已采用的创作工单内容发生变化，请核对原版"
    try:
        actual = sheet_source(raw, episode, entry["kind"], entry["task"])
    except ValueError as exc:
        return str(exc)
    if actual != entry["source_sha256"]:
        return "已采用的创作工单来源摘要与登记不符"
    return None


def _shots_for(task, shot_pool):
    result = []
    for sid in task.get("shot_ids", []):
        if sid not in shot_pool:
            raise ValueError(f'{task["id"]} 找不到本集镜头 {sid}')
        source = shot_pool[sid]
        picture = source["picture"]
        shot = {"id": sid, "scene": source["scene"], "intent": picture["intent"]}
        if "references" in picture:
            shot["references"] = [_pick(ref, ("role", "asset", "version")) for ref in picture["references"]]
        if task["kind"] == "video":
            shot.update(_pick(source, ("camera", "planned_duration_s")))
            if "transition_in" in source:
                link = source["transition_in"]
                previous = shot_pool[link["from"]]
                shot["transition_in"] = {"from": link["from"], "kind": link["kind"],
                                         "previous_scene": previous["scene"], "previous_intent": previous["picture"]["intent"]}
        result.append(shot)
    return result


def _cues_for(task, cue_pool, shot_pool):
    cues = []
    for cid in task.get("cue_ids", []):
        if cid not in cue_pool:
            raise ValueError(f'{task["id"]} 找不到声音事件 {cid}')
        source = cue_pool[cid]
        owner = source.get("owner")
        native = source["source"].strip().casefold().replace("-", "_") in prompts._VIDEO_NATIVE
        kind = source["kind"].strip().casefold()
        if task["kind"] == "music":
            if native or kind in _SPEECH or owner not in (None, "music"):
                raise ValueError(f'{cid} 的声音来源或主责不属于音乐与独立音效工单')
        elif owner not in (None, "video") or (not native and owner != "video") or kind in prompts._MUSIC:
            raise ValueError(f'{cid} 须是明确归视频的原生声音，请将后配声音另交相应任务')
        cue = _pick(source, ("id", "kind", "owner", "source", "intent", "line", "line_ids"))
        if "start" in source:
            cue["start"] = _pick(source["start"], ("shot", "offset_s"))
        if "span" in source:
            span = source["span"]
            cue["span"] = _pick(span, ("from_shot", "through_shot"))
            order = list(shot_pool)
            contained = order[order.index(span["from_shot"]):order.index(span["through_shot"]) + 1]
            cue["span_shots"] = [_pick(shot_pool[sid], ("id", "planned_duration_s")) for sid in contained]
        cues.append(cue)
    return cues


def _literal_lines(root, episode, cues):
    ids = {lid for cue in cues for lid in ([cue["line"]] if "line" in cue else cue.get("line_ids", []))}
    if not ids:
        return {}
    from .manuscript import read_dialogue, fact_inputs
    index = read_dialogue(root, episode, ids=ids)
    for lid, facts in fact_inputs(root, episode, ids).items():
        if lid in index:
            index[lid]["facts"] = facts
    missing = ids - index.keys()
    if missing:
        raise ValueError("创作工单的声音事件找不到逐字台词：" + "、".join(sorted(missing)))
    return {key: index[key] for key in sorted(ids)}


def _series_entries(root, rows):
    refs = {(ref["group"], ref["id"]) for row in rows for ref in row.get("series_refs", [])}
    if not refs:
        return {}
    path = prompts._source_path(root, "系列设定/系列设定.yaml")
    source = storage.read_yaml(path)
    selected = {"characters": {}, "world": {}, "facts": {}}
    for group, key in refs:
        if not isinstance(source, dict) or not isinstance(source.get(group), dict) or key not in source[group]:
            raise ValueError(f"系列设定中没有 {group}/{key}")
        selected[group][key] = source[group][key]
    storage.validate_data(selected, "series.json", path)
    return selected


def _upstream_ref(root, episode, ref, image, adopted, record):
    result = {**ref, "image_source_sha256": image["source_sha256"], "state": "planned"}
    result["image_plan"] = _pick(image, ("purpose", "brief", "exact_text", "prompt_text"))
    result["image_plan"]["shots"] = [_pick(shot, ("id", "scene", "intent")) for shot in image["shots"]]
    if not adopted:
        if "sha256" in ref:
            result.update(state="outdated", reason="指定的图像稿版本尚无采用记录")
        return result
    result["adopted_sha256"] = adopted["sha256"]
    problem = stages.review_issue(record, adopted["sha256"]) or _receipt_problem(root, episode, adopted)
    if not problem and ref.get("sha256", adopted["sha256"]) != adopted["sha256"]:
        problem = "指定的图像稿与当前采用版本不同"
    if not problem and adopted["source_sha256"] != image["source_sha256"]:
        problem = "已采用图像稿依据的内容发生变化，首尾帧或参考须重新核对"
    if problem:
        result.update(state="outdated", reason=problem)
    else:
        result["state"] = "adopted_text"
    return result


def load_tasks(root, episode, *, task_id=None, record=None):
    """整集或单任务读取。视频跟踪实际引用的图像稿，以及它在本集的当前采用版本。"""
    episode = project._episode_id(episode)
    relative = f"分集/{episode}/提示词/创作任务.yaml"
    rows, index = prompts.task_scope(root, relative, "creative-tasks.json", task_id)
    prompts.check_other_claims(root, f"分集/{episode}/提示词/语音任务.yaml", rows)
    needed = {row["id"]: row for row in rows}
    for row in rows:
        for ref in row.get("references", []):
            if "task" not in ref:
                continue
            source = index.get(ref["task"])
            if row["kind"] != "video" or source is None or source.get("kind") != "image":
                raise ValueError(f'{row["id"]} 的上游任务 {ref["task"]} 须为本集图像任务，使用它的一方须为视频')
            if source["id"] not in needed:
                storage.validate_data({"tasks": [source]}, "creative-tasks.json", relative)
                needed[source["id"]] = source
    board = {"shots": []}
    if any(row.get("shot_ids") or row.get("cue_ids") for row in needed.values()):
        path = prompts._source_path(root, f"分集/{episode}/分镜.yaml")
        required_cues = {cid for row in needed.values() for cid in row.get("cue_ids", [])}
        board = views.read_storyboard(path, cue_ids=required_cues if task_id else None)
        if board.get("episode", episode) != episode:
            raise ValueError(f"分镜不属于 {episode}")
    shot_pool = {shot["id"]: shot for shot in board["shots"]}
    cue_pool = {cue["id"]: cue for cue in board.get("sound_cues", [])}
    series = _series_entries(root, needed.values())
    if record is None:
        record = project.open_record(root, episode)
    adopted = {(entry["kind"], entry["task"]): entry for entry in record.get("creative_adoptions", [])}
    prepared, claimed = {}, {}
    # 上游仅允许 video 引用 image，先读图像即可求解，无需遍历任意依赖图。
    for row in sorted(needed.values(), key=lambda row: row["kind"] != "image"):
        tid, kind = row["id"], row["kind"]
        if "provider" in row and row["provider"]["name"] != f"craft-{kind}-prompts":
            raise ValueError(f'{tid} 的专业包名称与任务类型 {kind} 不符')
        snapshot = _pick(row, _FIELDS)
        snapshot.update(episode=episode, shots=_shots_for(row, shot_pool), cues=_cues_for(row, cue_pool, shot_pool))
        if "series_refs" in row:
            snapshot["series_refs"] = [{**ref, "entry": series[ref["group"]][ref["id"]]} for ref in row["series_refs"]]
        for cue in snapshot["cues"]:
            if cue["id"] in claimed:
                raise ValueError(f'声音事件 {cue["id"]} 已由 {claimed[cue["id"]]} 主责，请勿重复制作')
            claimed[cue["id"]] = tid
        if snapshot["cues"]:
            snapshot["dialogue"] = _literal_lines(root, episode, snapshot["cues"])
        refs = []
        for ref in row.get("references", []):
            if "task" in ref:
                if kind != "video" or ref["task"] not in prepared:
                    raise ValueError(f'{tid} 的上游须为本集可读取的图像稿')
                refs.append(_upstream_ref(root, episode, ref, prepared[ref["task"]], adopted.get(("image", ref["task"])), record))
            else:
                refs.append(dict(ref))
        snapshot["references"] = refs
        prompts.bind_target(snapshot, row["target"])
        issues = [ref["reason"] for ref in refs if ref.get("state") == "outdated"]
        used_facts = [ref["entry"] for ref in snapshot.get("series_refs", []) if ref["group"] == "facts"]
        for line in snapshot.get("dialogue", {}).values():
            used_facts.extend(line.get("facts", {}).values())
        if any(fact.get("verification") == "pending" for fact in used_facts):
            issues.append("本任务引用的科普事实待核实")
        if snapshot["target"]["mode"] == "platform":
            if not snapshot["ready"]:
                issues.append("平台正文、设置或核对依据尚未按本版摘要确认")
            text = snapshot["target"].get("prepared_text")
            if text and any(word not in text for word in snapshot.get("exact_text", [])):
                issues.append("平台稿未保留全部指定的准确文字")
        elif "prompt_text" in snapshot and any(word not in snapshot["prompt_text"] for word in snapshot.get("exact_text", [])):
            issues.append("交回的通用稿未保留全部指定的准确文字")
        snapshot.update(ready=not issues, issues=issues)
        prepared[tid] = snapshot
    return {row["id"]: prepared[row["id"]] for row in rows}


def _generic_text(task):
    kind = task["kind"]
    parts = [_KINDS[kind] + "用途　" + task["purpose"]] if "purpose" in task else []
    if "brief" in task:
        parts.append(task["brief"])
    for ref in task.get("series_refs", []):
        card = ref["entry"]
        if ref["group"] == "characters":
            details = [card["name"], card.get("appearance", ""), *card.get("traits", []), *card.get("continuity", [])]
        elif ref["group"] == "world":
            details = [card["name"], card["description"], *card.get("constraints", [])]
        else:
            details = [card["claim"]]
        parts.append("系列创作依据　" + "、".join(filter(None, details)))
    for shot in task["shots"]:
        parts.append(f'{shot["id"]} · {shot["scene"]}。{shot["intent"]}')
        if "camera" in shot:
            parts.append("镜头运动与机位　" + shot["camera"])
        if "planned_duration_s" in shot:
            parts.append(f'本镜计划时长 {shot["planned_duration_s"]} 秒。')
        if previous := shot.get("transition_in"):
            parts.append(f'从 {previous["from"]} 的“{previous["previous_intent"]}”以 {previous["kind"]} 衔接本镜。')
        for ref in shot.get("references", []):
            parts.append(f'分镜参考　{ref["role"]} 取 {ref["asset"]}，版本 {ref.get("version", "待确定")}。')
    for exact in task.get("exact_text", []):
        parts.append("画面逐字呈现以下内容，保持拼写、标点与字序。\n" + exact)
    for ref in task["references"]:
        role = _ROLE.get(ref["role"], ref["role"])
        if "task" in ref:
            state = {"planned": "按上游计划预写，实图待交", "adopted_text": "已选图像文字稿，实图另行绑定",
                     "outdated": "图像稿版本待复核，当前只作预写"}[ref["state"]]
            parts.append(f'{role}依据图像任务 {ref["task"]}，{state}。')
            plan = ref["image_plan"]
            descriptions = [plan[key] for key in ("purpose", "brief", "prompt_text") if key in plan]
            descriptions.extend(f'{shot["scene"]}，{shot["intent"]}' for shot in plan["shots"])
            if descriptions:
                parts.append("上游的文字设计　" + "\n".join(descriptions))
            if plan.get("exact_text"):
                parts.append("图像计划要求逐字保留　" + "\n".join(plan["exact_text"]))
        else:
            state = "按计划预写，待提供实物" if ref["status"] == "planned" else "已登记素材版本，执行时核对文件"
            parts.append(f'{role}取 {ref["asset"]}（{ref.get("version", "待定")}），{state}。')
    for cue in task["cues"]:
        parts.append(f'{cue["id"]} · {cue["kind"]}。' + cue.get("intent", ""))
        if start := cue.get("start"):
            parts.append(f'在 {start["shot"]} 镜内第 {start["offset_s"]} 秒起音。')
        if span := cue.get("span"):
            parts.append(f'从 {span["from_shot"]} 延续至 {span["through_shot"]}。')
        for lid in ([cue["line"]] if "line" in cue else cue.get("line_ids", [])):
            line = task["dialogue"][lid]
            parts.append(f'{line["speaker"]}（{lid}）逐字说出\n' + line["text"])
    return "\n".join(parts)


def render(task):
    blocks = [f'# {task["episode"]} · {task["id"]} · {_KINDS[task["kind"]]}工单']
    target = task["target"]
    context = _generic_text(task)
    if target["mode"] == "generic":
        body = task.get("prompt_text", context)
        blocks += ["## 可复制的通用提示词", prompts._verbatim(body)]
        if "prompt_text" in task and context:
            blocks.extend(["## 核对依据", context])
    else:
        blocks.extend([f'目标　{target["platform"]} · {target["model"]} · {target["entry"]}',
                       "## 本次创作依据", context])
        if "prepared_text" in target:
            blocks.extend(["## 已核对的平台输入" if task["ready"] else "## 待核对的平台稿",
                           prompts._verbatim(target["prepared_text"]), "核对依据　" + target["verified_against"]])
        if not task["ready"]:
            blocks.append("本次核对摘要　" + task["basis_sha256"])
    for issue in task["issues"]:
        blocks.append("待核　" + issue)
    for ref in task.get("series_refs", []):
        card = ref["entry"]
        origin = " · ".join(card[k] for k in ("source", "locator", "scope") if k in card)
        blocks.append(f'系列引用　{ref["group"]}/{ref["id"]}' + (f" · {origin}" if origin else ""))
    for ref in task["references"]:
        if "adopted_sha256" in ref:
            blocks.append(f'{ref["task"]} 的当前采用文字稿　{ref["adopted_sha256"]}')
        if "sha256" in ref:
            blocks.append(f'{ref["task"]} 指定的文字稿版本　{ref["sha256"]}')
    if task.get("parameters"):
        blocks.extend(["## 模型参数", prompts._verbatim(json.dumps(task["parameters"], ensure_ascii=False, sort_keys=True))])
    if task.get("settings"):
        blocks.extend(["## 登记设置", "\n".join("- " + x for x in task["settings"])])
    if provider := task.get("provider"):
        blocks.extend(["## 起草来源登记", provider["name"] + " · SHA-256 " + provider["sha256"],
                       "\n".join("- " + path for path in provider["resources"])])
    return "\n\n".join(blocks) + "\n"


def _sheet(root, record, run, task_id):
    if run["stage"] != "04" or run["status"] != "进行中":
        raise ValueError("导出或采用创作工单需要进行中的阶段 04")
    episode = record["episode"]
    task = load_tasks(root, episode, task_id=task_id, record=record)[task_id]
    kind, source = task["kind"], task["source_sha256"]
    header = f"<!-- muxia-creative {episode} {kind} {task_id} {source} -->\n"
    agreement = f'阶段 04 · {episode} · {run["run_id"]} · {run["deliverable"]}\n'
    raw = (header + render(task) + "\n" + agreement).encode("utf-8")
    digest = hashlib.sha256(raw).hexdigest()
    return raw, {"kind": kind, "path": sheet_path(episode, kind, task_id, digest), "sha256": digest,
                 "source_sha256": source, "basis_sha256": task["basis_sha256"], "ready": task["ready"]}


def export_sheet(root, episode, run_id, task_id):
    from .stages import _find_run
    episode = project._episode_id(episode)
    with project.project_lock(root):
        record = project.open_record(root, episode)
        raw, result = _sheet(root, record, _find_run(record, run_id), task_id)
        views._save_sheet(root, result["path"], raw)
        return result


def record_adoption(root, record, run, task_id, digest, decided_by, *, finishing=False):
    raw, result = _sheet(root, record, run, task_id)
    decision = stages.adoption_decision(record, run, result["kind"], task_id, digest, decided_by, finishing=finishing)
    if not result["ready"] or result["sha256"] != digest:
        raise ValueError("创作稿需核对版本与依赖，请先导出并核对当前任务")
    path = storage.safe_target(root, result["path"])
    if path != path.resolve() or not path.is_file() or path.read_bytes() != raw:
        raise ValueError("请先导出并核对该版本的创作工单原件")
    entry = {"kind": result["kind"], "task": task_id, "run_id": run["run_id"], "sha256": digest,
             "source_sha256": result["source_sha256"], **decision}
    history = record.setdefault("creative_adoptions", [])
    prior = next((item for item in reversed(history) if item["task"] == task_id), None)
    if prior != entry:
        history.append(entry)
    return {**entry, "path": result["path"]}


def adopt(root, episode, run_id, task_id, digest, decided_by):
    from .stages import _find_run
    return project.edit_record(root, project._episode_id(episode),
                               lambda record: record_adoption(root, record, _find_run(record, run_id), task_id, digest, decided_by))


def finish_sheet(root, record, run, receipt, decided_by):
    """调用方持有项目锁。04 采用当前稿，其他阶段可以审查交回的特定历史原件。"""
    episode = record["episode"]
    parts = PurePosixPath(receipt["path"]).parts
    if len(parts) != 7:
        raise ValueError("创作工单的定稿路径无效")
    kind, task = parts[-3:-1]
    expected = sheet_path(episode, kind, task, receipt["sha256"])
    if expected != receipt["path"]:
        raise ValueError("创作工单的路径与本集、类型或文件摘要不一致")
    if run["stage"] == "04":
        record_adoption(root, record, run, task, receipt["sha256"], decided_by, finishing=True)
        return
    path = storage.safe_target(root, expected)
    if path != path.resolve():
        raise ValueError("创作工单须为该版本原件")
    raw = path.read_bytes()
    if len(raw) != receipt["size_bytes"] or hashlib.sha256(raw).hexdigest() != receipt["sha256"]:
        raise ValueError("审查期间创作工单有变化，请核对原件")
    source = sheet_source(raw, episode, kind, task)
    for entry in record.get("creative_adoptions", []):
        if ((entry["kind"], entry["task"], entry["sha256"]) == (kind, task, receipt["sha256"])
                and entry["source_sha256"] != source):
            raise ValueError("创作工单来源与该版本的采用记录不符")


def check(root, episode, record):
    tasks = load_tasks(root, episode, record=record)
    pending = []
    selected = {}
    seen = set()
    for entry in record.get("creative_adoptions", []):
        key = (entry["kind"], entry["task"])
        selected[key] = entry
        stamp = (*key, entry["sha256"], entry["source_sha256"])
        if stamp in seen:
            continue
        seen.add(stamp)
        if problem := _receipt_problem(root, episode, entry):
            pending.append({"episode": episode, "task": entry["task"], "path": sheet_path(episode, *key, entry["sha256"]), "reason": problem})
    for (kind, task_id), entry in selected.items():
        current = tasks.get(task_id)
        if not current or current["kind"] != kind or not current["ready"] or current["source_sha256"] != entry["source_sha256"]:
            pending.append({"episode": episode, "task": task_id, "adopted_sha256": entry["sha256"],
                            "reason": "创作工单所用输入或采用的上游版本已改变，请复核该任务"})
    return pending
