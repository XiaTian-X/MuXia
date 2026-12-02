"""本地准备和排版语音文字工单。调用者负责阶段权限、定稿和文件写入。"""
import hashlib
import json
import os
from pathlib import Path
import re

from . import project, storage
from .screenplay import dialogue_lines
from .views import read_storyboard


_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
_RESERVED = {"private", "local", "personal", "con", "prn", "aux", "nul",
             *(f"{prefix}{n}" for prefix in ("com", "lpt") for n in range(1, 10))}
_MUSIC = {"music", "bgm", "song", "score", "soundtrack", "歌曲", "配乐", "音乐", "纯音乐", "主题曲"}
_VIDEO_NATIVE = {"video", "video_native", "native_video", "video_model", "video_generated",
                 "视频原生", "视频原声", "视频原生声音"}


def validate_task_id(value) -> str:
    if not isinstance(value, str) or not _ID.fullmatch(value) or value.casefold() in _RESERVED:
        raise ValueError(f"工单任务编号无效或为保留名：{value!r}")
    return value


def _source_path(root, relative):
    path = storage.safe_target(root, relative)
    if path != path.resolve():
        raise ValueError(f"语音创作资料须位于所属项目或分集的实际目录，不能从链接代读：{relative}")
    return path


def read_voice_cards(root: Path, *, voice_ids=None) -> dict:
    path = _source_path(root, "系列设定/声音卡.yaml")
    if not os.path.lexists(path):
        return {}
    data = storage.read_yaml(path)
    if voice_ids is not None and isinstance(data, dict) and isinstance(data.get("voices"), dict):
        data = {**data, "voices": {k: v for k, v in data["voices"].items() if k in voice_ids}}
    storage.validate_data(data, "voice-cards.json", path)
    return data["voices"]


def _checksum(data):
    public = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(public.encode("utf-8")).hexdigest()


def _selected_lines(task, script, cards):
    lines = []
    for slot in task.get("lines", []):
        lid = slot["line"]
        if lid not in script:
            raise ValueError(f'{task["id"]} 的台词 {lid} 在本集 Fountain 中不存在')
        row = {**slot, **script[lid]}
        if "voice" in slot:
            vid = slot["voice"]
            if vid not in cards:
                raise ValueError(f'{task["id"]} 引用的声音卡 {vid} 不存在')
            row["voice_card"] = cards[vid]
        lines.append(row)
    return lines


def _selected_cues(task, pool, claimed, lines):
    selected = []
    for cue_id in task.get("cue_ids", []):
        if cue_id not in pool:
            raise ValueError(f'{task["id"]} 在本集分镜中找不到声音事件 {cue_id}')
        if cue_id in claimed:
            raise ValueError(f'声音事件 {cue_id} 已由任务 {claimed[cue_id]} 主责，不能再次分配给 {task["id"]}')
        cue = pool[cue_id]
        kind = cue["kind"].strip().casefold()
        source = cue["source"].strip().casefold().replace("-", "_")
        if kind in _MUSIC or source in _VIDEO_NATIVE or cue.get("owner", "audio") != "audio":
            raise ValueError(f'声音事件 {cue_id} 的分工属于音乐或视频，请核对本次要另配的声音')
        expected = [cue["line"]] if "line" in cue else cue.get("line_ids", [])
        # 分镜中一个声音事件可以用多句；核对它们在本任务的出现次序，不以原文去重。
        ordered = iter(line["line"] for line in lines)
        if any(line_id not in ordered for line_id in expected):
            raise ValueError(f'{task["id"]} 须按事件 {cue_id} 的顺序引用台词：' + "、".join(expected))
        public = {key: cue[key] for key in ("id", "kind", "source", "owner", "line", "line_ids", "intent") if key in cue}
        if "start" in cue:
            public["start"] = {key: cue["start"][key] for key in ("shot", "offset_s")}
        if "span" in cue:
            public["span"] = {key: cue["span"][key] for key in ("from_shot", "through_shot")}
        selected.append(public)
        claimed[cue_id] = task["id"]
    return selected


def task_scope(root, relative, schema, task_id=None):
    """完整检查或定向校验；两者都保护同一任务文件内的身份和唯一主责。"""
    path = _source_path(root, relative)
    data = storage.read_yaml(path) if os.path.lexists(path) else {"tasks": []}
    if not isinstance(data, dict) or not isinstance(data.get("tasks"), list):
        storage.validate_data(data, schema, path)
    tasks = data["tasks"]
    ids = set()
    for row in tasks:
        tid = validate_task_id(row.get("id") if isinstance(row, dict) else None)
        if tid.casefold() in ids:
            raise ValueError(f"工单任务编号重复（忽略大小写）：{tid}")
        ids.add(tid.casefold())
    if task_id is not None:
        validate_task_id(task_id)
        selected = next((row for row in tasks if row["id"] == task_id), None)
        if selected is None:
            raise ValueError(f"本集中没有工单任务 {task_id}")
        storage.validate_data({**data, "tasks": [selected]}, schema, path)
        cues = set(selected.get("cue_ids", []))
        for other in tasks:
            if other is not selected and isinstance(other.get("cue_ids"), list):
                for cid in other["cue_ids"]:
                    if isinstance(cid, str) and cid in cues:
                        raise ValueError(f'声音事件 {cid} 也由任务 {other["id"]} 主责，请核对分工')
        return [selected], {row["id"]: row for row in tasks}
    storage.validate_data(data, schema, path)
    return tasks, {row["id"]: row for row in tasks}


def check_other_claims(root, relative, selected):
    cues = {cid for row in selected for cid in row.get("cue_ids", [])}
    if not cues:
        return
    path = _source_path(root, relative)
    if not os.path.lexists(path):
        return
    data = storage.read_yaml(path)
    if not isinstance(data, dict) or not isinstance(data.get("tasks"), list):
        raise ValueError(f"{relative} 缺少任务列表，无法核对声音主责")
    for other in data["tasks"]:
        if isinstance(other, dict) and isinstance(other.get("cue_ids"), list):
            for cid in other["cue_ids"]:
                if isinstance(cid, str) and cid in cues:
                    raise ValueError(f'{cid} 已由 {relative} 中的 {other.get("id", "未命名任务")} 主责，请勿重复制作')


def bind_target(snapshot, target):
    """输入摘要包含来源和拟用的确切文字；核对基准唯独排除自身。"""
    snapshot["target"] = {key: value for key, value in target.items() if key != "basis_sha256"}
    basis = _checksum(snapshot)
    snapshot["target"] = target
    digest = _checksum(snapshot)
    snapshot.update(basis_sha256=basis, source_sha256=digest,
                    ready=target["mode"] != "platform" or target.get("basis_sha256") == basis)
    return snapshot


def load_voice(root: Path, episode: str, *, task_id=None) -> dict:
    """返回按任务 ID 索引的输入快照。单任务导出仅需该任务依赖，整集检查覆盖全部。"""
    eid = project._episode_id(episode)
    base = f"分集/{eid}"
    tasks, _ = task_scope(root, f"{base}/提示词/语音任务.yaml", "voice-tasks.json", task_id)
    check_other_claims(root, f"{base}/提示词/创作任务.yaml", tasks)
    slots = [line for task in tasks for line in task.get("lines", [])]
    voices = {line["voice"] for line in slots if "voice" in line}
    cards = read_voice_cards(root, voice_ids=voices if task_id else None) if voices or task_id is None else {}
    script = {}
    if slots:
        source = _source_path(root, f"{base}/剧本.fountain")
        script = dialogue_lines(source.read_text(encoding="utf-8-sig"), ids={line["line"] for line in slots})
    cue_pool = {}
    if any(task.get("cue_ids") for task in tasks):
        cue_ids = {cid for task in tasks for cid in task.get("cue_ids", [])}
        board = read_storyboard(_source_path(root, f"{base}/分镜.yaml"), cue_ids=cue_ids if task_id else None)
        if board.get("episode", eid) != eid:
            raise ValueError(f"分镜所属集与目录 {eid} 不一致")
        cue_pool = {cue["id"]: cue for cue in board.get("sound_cues", [])}
    snapshots, claimed = {}, {}
    for task in tasks:
        tid = task["id"]
        lines = _selected_lines(task, script, cards)
        cues = _selected_cues(task, cue_pool, claimed, lines)
        target = task["target"]
        snapshot = {key: task[key] for key in ("id", "language", "anchor", "reference", "settings", "provider") if key in task}
        snapshot.update(episode=eid, lines=lines, cues=cues)
        snapshots[tid] = bind_target(snapshot, target)
    return snapshots


def _verbatim(value):
    # 保留原词和换行，正文自身含 Markdown 围栏时加长外层围栏。
    fence = "`" * max([3] + [len(group) + 1 for group in re.findall(r"`+", value)])
    return f"{fence}text\n{value}\n{fence}"


def render_voice(task: dict) -> str:
    """从 load_voice 的单任务快照生成 Markdown。朗读正文独立于声线与模型设置。"""
    target = task["target"]
    mode = target["mode"]
    label = {"manual": "人工录音台本", "generic": "通用语音与音效提示词", "platform": "平台语音工单"}[mode]
    blocks = [f'# {task["episode"]} · {task["id"]} · {label}']
    if "language" in task:
        blocks.append("任务语言　" + task["language"])
    if "anchor" in task:
        blocks.append("时长或动作落点　" + task["anchor"])
    if mode == "platform":
        blocks.append(f'目标　{target["platform"]} · {target["model"]} · {target["entry"]}')
        if not task["ready"]:
            if "prepared_text" not in target:
                blocks.append("**待适配**　请先登记目标入口实际拟用的正文和核对依据。")
            elif "basis_sha256" not in target:
                blocks.extend(["**待核对的平台稿**", _verbatim(target["prepared_text"]),
                               "核对依据　" + target["verified_against"]])
            else:
                blocks.append("**待重新核对**　原核对记录与本版文字、依据或输入不符。")
            blocks.append("本次核对摘要　" + task["basis_sha256"])
    for row in task["lines"]:
        blocks.extend([f'## {row["line"]} · {row["speaker"]}', "逐字朗读正文", _verbatim(row["text"])])
        direction = [f'用{row["speaker"]}的身份逐字朗读另列正文，保留字词和重复。']
        if "voice_card" in row:
            card = row["voice_card"]
            blocks.append(f'声音卡　{row["voice"]} · {card["description"]}')
            direction.append("保持此角色声线：" + card["description"])
            if "language" in card:
                blocks.append("声音卡语言　" + card["language"])
        language = task.get("language") or row.get("voice_card", {}).get("language")
        if language:
            direction.append("本次朗读语言：" + language)
        for note in row["directions"]:
            where = f'第 {note["after_lines"]} 行后' if note["after_lines"] else "开口前"
            blocks.append(f'剧本演出提示（{where}）　{note["text"]}')
            direction.append(f'{where}按剧本表演：{note["text"]}')
        if "performance" in row:
            blocks.append("本句表演　" + row["performance"])
            direction.append("本句的表演处理：" + row["performance"])
        if mode == "generic":
            if "anchor" in task:
                direction.append("与画面或时间的配合：" + task["anchor"])
            blocks.extend(["可复制的表演提示", _verbatim("\n".join(direction))])
    for cue in task["cues"]:
        blocks.append(f'## 声音事件 {cue["id"]} · {cue["kind"]}')
        if len(task["cues"]) == 1 and not task["lines"]:
            sound = [f'制作一条独立的 {cue["kind"]} 声部。']
        else:
            sound = [f'在本场声音中安排 {cue["kind"]} 声部，与其他角色和动作衔接。']
        if "intent" in cue:
            blocks.append(cue["intent"])
            sound.append(cue["intent"])
        blocks.append("声音来源　" + cue["source"])
        refs = [cue["line"]] if "line" in cue else cue.get("line_ids", [])
        if refs:
            blocks.append("关联台词　" + " → ".join(refs))
            sound.append("按以下顺序使用另列的逐字对白：" + " → ".join(refs))
        if "start" in cue:
            start = cue["start"]
            position = f'在 {start["shot"]} 镜头开始后 {start["offset_s"]} 秒起音。'
            blocks.append("镜内落点　" + position)
            sound.append(position)
        if "span" in cue:
            span = cue["span"]
            extent = f'从 {span["from_shot"]} 延续至 {span["through_shot"]}。'
            blocks.append("跨镜范围　" + extent)
            sound.append(extent)
        if mode == "generic":
            if "anchor" in task:
                sound.append("动作或时长要求：" + task["anchor"])
            blocks.extend(["可复制的声音提示", _verbatim("\n".join(sound))])
    if "reference" in task:
        ref = task["reference"]
        status = "待补" if ref["status"] == "pending" else "已登记可用"
        identity = " · ".join(ref[k] for k in ("asset", "version") if k in ref)
        blocks.append(f'参考用途（{status}）　{ref["purpose"]}' + (f" · {identity}" if identity else ""))
    if task.get("settings"):
        blocks.extend(["## 已登记设置", "\n".join("- " + item for item in task["settings"])])
    if mode == "platform" and task["ready"]:
        blocks.extend(["## 已核对的平台输入", "核对依据　" + target["verified_against"],
                       _verbatim(target["prepared_text"])])
    if "provider" in task:
        provider = task["provider"]
        blocks.extend(["## 起草来源登记", provider["name"] + " · SHA-256 " + provider["sha256"],
                       "\n".join("- " + path for path in provider["resources"])])
    return "\n\n".join(blocks) + "\n"
