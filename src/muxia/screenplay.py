"""从 Fountain 的显式台词标记读取原文，保留同句不同位置的身份。"""

import re


LINE_MARK = re.compile(r"^\[\[line:([\w-]+)\]\]$")
NOTE_DELIMITER = re.compile(r"\[\[|\]\]|/\*|\*/")


def _visible_rows(text):
    """给阅读和局部回写共用同一份可见正文、物理行号与原文区间。"""
    closing = []
    fragments = []
    offset = int(text.startswith("\ufeff"))
    for number, physical in enumerate(text[offset:].splitlines(keepends=True), 1):
        line = physical.splitlines()[0]
        newline = (offset + len(line), offset + len(physical))
        if not closing and LINE_MARK.fullmatch(line.strip()):
            yield number, line, [(offset, newline[0])], newline
            offset = newline[1]
            continue
        has_note = bool(closing)
        start = 0
        for token in NOTE_DELIMITER.finditer(line):
            symbol = token.group()
            # Fountain 删除段可含看似有效的台词编号；[[注记]] 内则允许嵌套注记。
            if (not closing and symbol in ("[[", "/*")) or (closing and closing[-1] == "]]" and symbol == "[["):
                if not closing:
                    fragments.append((offset + start, offset + token.start()))
                    note_start = number
                closing.append("]]" if symbol == "[[" else "*/")
                has_note = True
            elif closing and symbol == closing[-1]:
                closing.pop()
                start = token.end()
        if not closing:
            fragments.append((offset + start, newline[0]))
            visible = "".join(text[a:b] for a, b in fragments)
            if visible.strip() or not has_note:
                yield number, visible, fragments, newline
            fragments = []
        offset = newline[1]
    if closing:
        kind = "[[注记]]" if closing[0] == "]]" else "/*删除段*/"
        raise ValueError(f"剧本.fountain 第 {note_start} 行的 {kind} 未闭合")


def _visible_lines(text: str, *, numbered=False):
    for number, line, _, _ in _visible_rows(text):
        yield (number, line) if numbered else line


def dialogue_end(text, lid):
    """返回台词块最后一行的物理行号。隐藏批注和跨行表演说明沿用正文解析规则。"""
    looking = False
    end = None
    for number, visible in _visible_lines(text, numbered=True):
        value = visible.strip()
        marker = LINE_MARK.fullmatch(value)
        if not looking:
            looking = bool(marker and marker[1] == lid)
        elif end is None:
            if value:
                end = number
        elif not value or marker or value.startswith("@"):
            break
        else:
            end = number
    if end is None:
        raise ValueError(f"台词 {lid} 缺少可定位的说话人块")
    return end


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
