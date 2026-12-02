"""从 Fountain 的显式台词标记读取原文，保留同句不同位置的身份。"""

import re


LINE_MARK = re.compile(r"^\[\[line:([\w-]+)\]\]$")
NOTE_DELIMITER = re.compile(r"\[\[|\]\]")


def _visible_lines(text: str):
    """留下显式台词标记和正文；整行注记消失，正文中的空行仍划分段落。"""
    depth = 0
    fragments = []
    for number, line in enumerate(text.removeprefix("\ufeff").splitlines(), 1):
        if not depth and LINE_MARK.fullmatch(line.strip()):
            yield line
            continue
        has_note = depth > 0
        start = 0
        for token in NOTE_DELIMITER.finditer(line):
            if token.group() == "[[":
                if not depth:
                    fragments.append(line[start:token.start()])
                    note_start = number
                depth += 1
                has_note = True
            elif depth:
                depth -= 1
                start = token.end()
        if not depth:
            fragments.append(line[start:])
            visible = "".join(fragments)
            if visible.strip() or not has_note:
                yield visible
            fragments.clear()
    if depth:
        raise ValueError(f"剧本.fountain 第 {note_start} 行的 [[注记]] 未闭合")


def dialogue_lines(text: str, *, ids=None) -> dict[str, dict]:
    """按作者的稳定编号读说话人、可朗读正文和演出提示。位置按已读正文行数计。"""
    lines = list(_visible_lines(text))
    result = {}
    for index, line in enumerate(lines):
        mark = LINE_MARK.fullmatch(line.strip())
        if not mark:
            continue
        line_id = mark.group(1)
        if ids is not None and line_id not in ids:
            continue
        if line_id in result:
            raise ValueError(f"剧本.fountain 中台词标记 {line_id} 重复")
        pos = index + 1
        while pos < len(lines) and not lines[pos].strip():
            pos += 1
        cue = lines[pos].strip() if pos < len(lines) else ""
        if cue.startswith("@"):
            speaker = cue[1:].strip()
        elif cue.isupper():
            speaker = cue
        else:
            speaker = ""
        if not speaker:
            raise ValueError(f"台词 {line_id} 缺少 @说话人 或大写的 Fountain 角色名")
        pos += 1
        dialogue = []
        directions = []
        while pos < len(lines) and lines[pos].strip():
            part = lines[pos].strip()
            if LINE_MARK.fullmatch(part) or part.startswith("@"):
                break
            if ((part.startswith("(") and part.endswith(")"))
                    or (part.startswith("（") and part.endswith("）"))):
                directions.append({"after_lines": len(dialogue), "text": part})
            else:
                dialogue.append(lines[pos])
            pos += 1
        if not dialogue:
            raise ValueError(f"台词 {line_id} 缺少正文")
        result[line_id] = {"speaker": speaker, "text": "\n".join(dialogue), "directions": directions}
    return result


def marked_lines(text: str) -> dict[str, str]:
    """人读拍摄单保留角色与对白的既有排版。"""
    return {line_id: line["speaker"] + "　" + line["text"]
            for line_id, line in dialogue_lines(text).items()}
