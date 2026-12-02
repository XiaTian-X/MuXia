# Fountain 官方语法（中英对照）

> 本文档依据 Fountain 官方网站（https://fountain.io/syntax）的语法规范整理，逐条给出英文原文与中文翻译，并附官网示例代码。Fountain 是一种纯文本编剧格式，核心理念是「让文件看起来就像剧本」（make it look like a screenplay）。
>
> 数据来源：Fountain 官网 Syntax 页面。整理日期：2026-07-22。

本项目的中文剧本写法（强制语法选择、插件兼容性约定、场景编号规则等）见本项目 `标准文档/` 目录的《中文Fountain剧本语法规范.md》，本文档仅作为官方语法的原始参考。

---

## 目录

1. [概述 Overview](#概述-overview)
2. [场景标题 Scene Headings](#场景标题-scene-headings)
3. [动作（场景描述） Action](#动作场景描述-action)
4. [角色 Character](#角色-character)
5. [对白 Dialogue](#对白-dialogue)
6. [括号注释 Parenthetical](#括号注释-parenthetical)
7. [双人对白 Dual Dialogue](#双人对白-dual-dialogue)
8. [歌词 Lyrics](#歌词-lyrics)
9. [转场 Transition](#转场-transition)
10. [居中文本 Centered Text](#居中文本-centered-text)
11. [强调 Emphasis](#强调-emphasis)
12. [标题页 Title Page](#标题页-title-page)
13. [分页符 Page Breaks](#分页符-page-breaks)
14. [标点符号 Punctuation](#标点符号-punctuation)
15. [换行 Line Breaks](#换行-line-breaks)
16. [缩进 Indenting](#缩进-indenting)
17. [笔记 Notes](#笔记-notes)
18. [注释块（废稿区） Boneyard](#注释块废稿区-boneyard)
19. [章节与梗概 Sections and Synopses](#章节与梗概-sections-and-synopses)
20. [错误处理 Error Handling](#错误处理-error-handling)
21. [完整示例 Completed Example](#完整示例-completed-example)
22. [下载 Downloads](#下载-downloads)
23. [更新日志 Changelog](#更新日志-changelog)
24. [附：快速对照表](#附快速对照表)

---

## 概述 Overview

**EN:** Fountain's core philosophy is to "make it look like a screenplay." Basic guidelines dictate that scene headings start with prefixes like `INT` or `EXT`, characters are all-caps, dialogue immediately follows characters, parentheticals use parentheses, and transitions finish with `TO:`. Advanced syntax includes forcing headings with a period (`.`), forcing transitions with a greater-than sign (`>`), and applying emphasis via underscores, single asterisks, or double asterisks.

**中文：** Fountain 的核心理念是「让文件看起来就像剧本」。基本约定为：场景标题以 `INT`、`EXT` 等前缀开头；角色名全部大写；对白紧跟在角色之后；括号注释使用圆括号；转场以 `TO:` 结尾。进阶语法包括：用句点（`.`）强制标记场景标题、用大于号（`>`）强制标记转场，以及用下划线、单星号或双星号表示强调。

> 官网在 How To 页面提供可打印的 PDF 速查表（printable PDF）。

---

## 场景标题 Scene Headings

**EN:** A valid scene heading requires a blank line following it as well as one preceding it, and must start with a recognized prefix (case-insensitive, followed by a space or dot): `INT`, `EXT`, `EST`, `INT./EXT`, `INT/EXT`, `I/E`.

**中文：** 合法的场景标题必须前后各有一个空行，并且以一个可识别的前缀开头（不区分大小写，前缀后接空格或句点）：`INT`（内景）、`EXT`（外景）、`EST`（建立镜头）、`INT./EXT`、`INT/EXT`、`I/E`（内外景兼用）。

**示例 Example:**

```fountain
Steel, in the middle of a heated phone call:

STEEL
They're coming out of the woodwork!
(pause)
No, everybody we've put away!
(pause)
Point Blank Sniper?

.SNIPER SCOPE POV

From what seems like only INCHES AWAY.  _Steel's face FILLS the *Leupold Mark 4* scope_.

ext. brick's pool - day
```

**说明与例外 Notes:**

- **EN:** Headings can be forced with a single leading period (removed in output), which safely allows action or dialogue to start with ellipses. Capitalization is suggested but optional. Scene numbers can be appended using hashtags (e.g., `INT. HOUSE - DAY #1#`). A line preceded by `!` will not parse as a heading.
- **中文：** 可在行首加单个句点强制标记为场景标题（句点在输出时会被移除），这样就能让动作或对白安全地以省略号开头。建议大写但并非强制。可用井号附加场景编号（如 `INT. HOUSE - DAY #1#`）。以 `!` 开头的行不会被解析为场景标题。

---

## 动作（场景描述） Action

**EN:** Any text that does not fit other element definitions becomes scene description (action). The parser honors your line-by-line decision to single or double-space.

**中文：** 任何不符合其他元素定义的文本都会成为场景描述（动作）。解析器会尊重你逐行做出的单倍或双倍行距选择。

**示例 Example:**

```fountain
They drink long and well from the beers.

And then there's a long beat.
Longer than is funny.
Long enough to be depressing.

The men look at each other.

He opens the card. A simple little number inside of which is hand written:

    Scott --
    Jacob Billups
    Palace Hotel, RM 412
    1:00 pm tomorrow
```

**说明与例外 Notes:**

- **EN:** Force action with a leading `!` (useful when all-caps action is followed by more action). Leading tabs and spaces are preserved (tabs become four spaces), except within centered text. Blank lines carry over exactly as written.
- **中文：** 可用行首 `!` 强制标记为动作（当全大写的动作后面还跟着动作时很有用）。行首的制表符与空格会被保留（制表符转为四个空格），居中文本除外。空行会按原样保留。

---

## 角色 Character

**EN:** A character element consists of an all-caps line, requiring a single empty row above it and text immediately below it. Names require a minimum of one letter ("R2D2" is valid; "23" is not).

**中文：** 角色元素由一行全大写文本构成，要求上方有一个空行、下方紧跟文本。角色名至少需包含一个字母（「R2D2」合法；「23」不合法）。

**示例 Example:**

```fountain
STEEL
The man's a myth!

MOM (O. S.)
Luke! Come down for supper!

HANS (on the radio)
What was it you said?
```

**说明与例外 Notes:**

- **EN:** Indentation is permitted but ignored. Character extensions can be upper or lowercase. Force a character with a leading `@` to preserve mixed casing (e.g., `@McCLANE`) or support non-Roman alphabets; the symbol is stripped from output.
- **中文：** 允许缩进但会被忽略。角色扩展说明（extension）可大写或小写。可用行首 `@` 强制标记为角色，以保留大小写混排（如 `@McCLANE`）或支持非罗马字母（如中文）；该符号在输出时会被去除。

---

## 对白 Dialogue

**EN:** Dialogue is any spoken text positioned directly beneath a Character or Parenthetical element.

**中文：** 对白是紧跟在角色或括号注释元素之下的任何台词文本。

**示例 Example:**

```fountain
SANBORN
A good 'ole boy. You know, loves the Army, blood runs green. Country boy. Seems solid.

DAN
Then let's retire them.
_Permanently_.
```

**说明与例外 Notes:**

- **EN:** Manual line breaks and intentional blank rows are fully supported.
- **中文：** 完全支持手动换行和有意保留的空行。

---

## 括号注释 Parenthetical

**EN:** Directional text wrapped in `()` that appears after a Character or Dialogue element.

**中文：** 用 `()` 包裹的提示性文字，出现在角色或对白元素之后。

**示例 Example:**

```fountain
STEEL
(starting the engine)
So much for retirement!
```

---

## 双人对白 Dual Dialogue

**EN:** Simultaneous speech is triggered by placing a caret `^` at the very end of the second speaker's line.

**中文：** 在第二个说话者那一行的末尾放置脱字符 `^`，即可触发同时说话（双人对白）。

**示例 Example:**

```fountain
BRICK
Screw retirement.

STEEL ^
Screw retirement.
```

**说明与例外 Notes:**

- **EN:** Spacing between the name and the caret is ignored.
- **中文：** 角色名与脱字符之间的空格会被忽略。

---

## 歌词 Lyrics

**EN:** Lines beginning with a tilde `~` are parsed as lyrics. The tilde is removed, leaving styling to the specific app.

**中文：** 以波浪号 `~` 开头的行会被解析为歌词。波浪号会被移除，具体样式交由各软件处理。

**示例 Example:**

```fountain
~这里是歌曲第一行
~这里是歌曲第二行
```

> 注：官网此处的原始示例为具体歌曲歌词（受版权保护），本文以占位文本代替；语法要点是每行以 `~` 开头。

**说明与例外 Notes:**

- **EN:** Lyrics are "always forced"; there is no automatic detection.
- **中文：** 歌词「永远需要强制标记」，不存在自动识别。

---

## 转场 Transition

**EN:** A transition must be fully capitalized, bookended by empty lines, and end with `TO:`.

**中文：** 转场必须全部大写、前后各有空行，并以 `TO:` 结尾。

**示例 Example:**

```fountain
Jack begins to argue vociferously in Vietnamese (?), But mercifully we...

CUT TO:

EXT. BRICK'S POOL - DAY

Brick and Steel regard one another. A job well done.

>Burn to White.
```

**说明与例外 Notes:**

- **EN:** Force any transition with a leading `>`. To prevent a line from accidentally becoming a transition, either add a leading period (forcing a Scene Heading) or add spaces after the colon (forcing Action).
- **中文：** 可用行首 `>` 强制标记为转场。若要防止某行被误判为转场，可在行首加句点（强制为场景标题），或在冒号后加空格（强制为动作）。

---

## 居中文本 Centered Text

**EN:** Text wrapped in `>` and `<` is centered and treated as Action.

**中文：** 用 `>` 和 `<` 包裹的文本会居中显示，并按动作处理。

**示例 Example:**

```fountain
>THE END<

> THE END <
```

**说明与例外 Notes:**

- **EN:** Leading whitespace is stripped from centered text, so padding inside the brackets is safe.
- **中文：** 居中文本行首的空白会被去除，因此在括号内侧加空格填充是安全的。

---

## 强调 Emphasis

**EN:** Fountain uses Markdown conventions: `*italics*`, `**bold**`, `***bold italics***`, and `_underline_`. Underscores are strictly reserved for underlining, as screenplays treat it differently than italics.

**中文：** Fountain 采用 Markdown 约定：`*斜体*`、`**粗体**`、`***粗斜体***`、`_下划线_`。下划线严格保留用于下划线效果，因为剧本对下划线与斜体的处理不同。

**示例 Example:**

```fountain
*italics*
**bold**
***bold italics***
_underline_
```

组合用法（取自官网示例剧本）：

```fountain
From what seems like only INCHES AWAY. _Steel's face FILLS the *Leupold Mark 4* scope_.

Steel enters the code on the keypad: **\*9765\***
```

**说明与例外 Notes:**

- **EN:** Escape literal symbols with a backslash (`\`). Surrounding spaces dictate parsing (e.g., `*69 and then *23` will not italicize). Emphasis cannot span across line breaks.
- **中文：** 用反斜杠（`\`）转义字面符号。周围的空格决定解析方式（如 `*69 and then *23` 不会变成斜体）。强调不能跨行。

---

## 标题页 Title Page

**EN:** The title page is placed at the very beginning of the file using `key: value` formatting. Keys may contain spaces but must finish with a colon.

**中文：** 标题页位于文件最开头，采用 `键: 值` 格式。键可以包含空格，但必须以冒号结尾。

**示例 Example:**

```fountain
Title:
    _**BRICK & STEEL**_
    _**FULL RETIRED**_
Credit: Written by
Author: Stu Maschwitz
Source: Story by KTM
Draft date: 1/20/2012
Contact:
    Next Level Productions
    1588 Mission Dr.
    Solvang, CA 93463
```

**说明与例外 Notes:**

- **EN:** Values can sit inline or be indented below the key (via tab or 3+ spaces), permitting multiple values per key. Title, Credit, Author, and Source generally center on the page; Contact and Draft date go bottom-left. Unrecognized keys are retained as metadata. All fields are optional, and a page break is automatically applied after this section.
- **中文：** 值可以写在键的同一行，也可以缩进到键的下方（用制表符或 3 个以上空格），从而允许一个键对应多个值。Title（片名）、Credit（署名）、Author（作者）、Source（来源）通常居中显示；Contact（联系方式）和 Draft date（草稿日期）位于左下角。无法识别的键会作为元数据保留。所有字段均为可选，且本节之后会自动插入分页符。

---

## 分页符 Page Breaks

**EN:** A page break is a line consisting solely of three or more equals signs (`===`).

**中文：** 分页符是仅由三个或更多等号（`===`）构成的一行。

**示例 Example:**

```fountain
The General Lee flies through the air. FREEZE FRAME.

NARRATOR
Shoot, to the Dukes that's about like taking Grandma for a Sunday drive.

>**End of Act One**<

===

>**Act Two**<

The General Lee hangs in the air, right where we left it. The NARRATOR'S voice kicks in.
```

**说明与例外 Notes:**

- **EN:** Ideal for television act breaks or stylized prologue pages.
- **中文：** 非常适合电视剧的幕间分隔，或风格化的序幕页。

---

## 标点符号 Punctuation

**EN:** Because scripts mimic typewriters, Fountain performs no smart-punctuation conversions. However you type your apostrophes, quotes, dashes, and dots is exactly how they will print.

**中文：** 由于剧本模拟打字机效果，Fountain 不做任何智能标点转换。你怎样输入撇号、引号、破折号和句点，就会原样输出。

---

## 换行 Line Breaks

**EN:** Every return keystroke is treated as deliberate spacing.

**中文：** 每一次回车都被视为有意的间距。

**示例 Example:**

```fountain
INT. CASINO - NIGHT

THE DEALER eyes the new player warily.

!SCANNING THE AISLES...
Where is that pit boss?

No luck. He has no choice to deal the cards.

DEALER
Ten.
Four.
Dealer gets a seven.
{two spaces}
Hit or stand sir?

MONKEY
Dude, I'm a monkey.
```

**说明与例外 Notes:**

- **EN:** An all-caps action line followed by standard text will mistakenly parse as Character/Dialogue unless forced with `!`. To leave a genuinely blank line inside a dialogue block, type two spaces on the empty row so it doesn't break into Action.
- **中文：** 一行全大写的动作若后面跟着普通文本，会被误判为「角色/对白」，除非用 `!` 强制标记为动作。若要在对白块内保留一个真正的空行，需在该空行输入两个空格，以免被打断成动作。

---

## 缩进 Indenting

**EN:** Extra whitespace before non-Action elements is discarded, though writers may use it to make the raw text file resemble a printed script.

**中文：** 非动作元素之前的多余空白会被丢弃，不过作者可以用它让纯文本文件看起来更像打印出来的剧本。

**示例 Example:**

```fountain
        CUT TO:

INT. GARAGE - DAY

BRICK and STEEL get into Mom's PORSCHE, Steel at the wheel. They pause for a beat, the gravity of the situation catching up with them.

        BRICK
This is everybody we've ever put away.

        STEEL
    (starting the engine)
So much for retirement!

They speed off. To destiny!
```

**说明与例外 Notes:**

- **EN:** Tabs do not hint formatting to the parser; only Action elements preserve leading whitespace.
- **中文：** 制表符不会向解析器提示格式；只有动作元素会保留行首空白。

---

## 笔记 Notes

**EN:** Wrap annotations in double square brackets `[[ ]]`. They can be placed inline or on standalone rows.

**中文：** 用双方括号 `[[ ]]` 包裹批注。批注可以内嵌在行内，也可以单独成行。

**示例 Example:**

```fountain
INT. TRAILER HOME - DAY

This is the home of THE BOY BAND, AKA DAN and JACK[[Or did we think of actual names for these guys?]]. They too are drinking beer, and counting the take from their last smash-and-grab. Money, drugs, and ridiculous props are strewn about the table.

[[It was supposed to be Vietnamese, right?]]

JACK
(in Vietnamese, subtitled)
*Did you know Brick and Steel are retired?*
```

**说明与例外 Notes:**

- **EN:** Blank lines surrounding a standalone note are deleted during parsing. To keep a blank line inside a multi-line note, type two spaces. This syntax is compatible with standard screenwriting software annotations.
- **中文：** 单独成行的批注，其前后的空行会在解析时被删除。若要在多行批注内保留空行，需输入两个空格。此语法与标准编剧软件的批注兼容。

---

## 注释块（废稿区） Boneyard

**EN:** Enclose discarded text in `/* */` so it is completely ignored in the formatted output.

**中文：** 用 `/* */` 包裹废弃文本，使其在格式化输出中被完全忽略。

**示例 Example:**

```fountain
COGNITO
Everyone's coming after you mate! Scorpio, The Boy Band, Sparrow, Point Blank Sniper...

As he rattles off the long list, Brick and Steel share a look. This is going to be BAD.

CUT TO:
/*
INT. GARAGE - DAY

BRICK and STEEL get into Mom's PORSCHE, Steel at the wheel. They pause for a beat, the gravity of the situation catching up with them.

BRICK
This is everybody we've ever put away.

STEEL
(starting the engine)
So much for retirement!

They speed off. To destiny!

CUT TO:
*/
EXT. PALATIAL MANSION - DAY

An EXTREMELY HANDSOME MAN drinks a beer. Shirtless, unfortunately.
```

**说明与例外 Notes:**

- **EN:** This is the only syntax permitted to span across multiple line breaks.
- **中文：** 这是唯一允许跨越多行的语法。

---

## 章节与梗概 Sections and Synopses

**EN:** Similar to Markdown headers, Sections use one or more `#` symbols to outline structure and can be nested. Synopses are single lines starting with `=` used to summarize a scene or section. Neither prints in the final document.

**中文：** 与 Markdown 标题类似，章节（Section）使用一个或多个 `#` 来勾勒结构，并可嵌套。梗概（Synopsis）是以 `=` 开头的单行文本，用于概括某个场景或章节。两者都不会出现在最终文档中。

**示例 Example:**

```fountain
CUT TO:

# This is a Section

INT. PALACE HALLWAY - NIGHT

# Act

## Sequence

### Scene

# ACT I

= Set up the characters and the story.

EXT. BRICK'S PATIO - DAY

= This scene sets up Brick & Steel's new life as retirees. Warm sun, cold beer, and absolutely nothing to do.

A gorgeous day. The sun is shining. But BRICK BRADDOCK, retired police detective, is sitting quietly, contemplating -- something.
```

**说明与例外 Notes:**

- **EN:** These act purely as organizational tools and allow easy navigation in Markdown-aware writing apps. Applications lacking native support may import them as notes.
- **中文：** 它们纯粹作为组织工具，便于在支持 Markdown 的写作应用中导航。不支持该特性的软件可能会将其作为批注导入。

---

## 错误处理 Error Handling

**EN:** When uncertain, the parser defaults to treating text as Action. Displaying incorrectly formatted writing is preferred over deleting it.

**中文：** 当无法确定时，解析器默认将文本按动作处理。宁可显示格式有误的内容，也不将其删除。

**说明与例外 Notes:**

- **EN:** To prevent massive formatting mistakes, the parser stops searching for closing syntax tags after a double line break. The boneyard is the sole exception to this safeguard.
- **中文：** 为防止大范围的格式错误，解析器在遇到双空行后会停止搜索闭合语法标记。注释块（boneyard）是此保护机制的唯一例外。

---

## 完整示例 Completed Example

**EN:** The official site provides a full sample script ("Brick & Steel") demonstrating every syntax element in practice, alongside a PDF for visual comparison.

**中文：** 官网提供了一个完整示例剧本（《Brick & Steel》），演示了所有语法元素的实际用法，并附有 PDF 供视觉对照。

**示例（节选） Example (excerpt):**

```fountain
Title:
    BRICK & STEEL
    FULL RETIRED
Credit: Written by
Author: Stu Maschwitz
Source: Story by KTM
Draft date: 1/20/2012
Contact:
    Next Level Productions
    1588 Mission Dr.
    Solvang, CA 93463

EXT. BRICK'S PATIO - DAY

A gorgeous day. The sun is shining. But BRICK BRADDOCK, retired police detective, is sitting quietly, contemplating -- something.
```

**说明与例外 Notes:**

- **EN:** The full downloadable script exercises dual dialogue, boneyards, centered text, forced scene headings, and transitions, ending with `> BURN TO PINK.` and `> THE END <`.
- **中文：** 完整可下载的剧本演练了双人对白、注释块、居中文本、强制场景标题与转场，并以 `> BURN TO PINK.` 和 `> THE END <` 结尾。

---

## 下载 Downloads

**EN:** Sample files are offered in `.fountain`, `.pdf`, and `.fdx` formats. Available scripts include *Big Fish* (a full-length feature), *Brick & Steel* (a short demonstrating various elements), and *The Last Birthday Card* (a short demonstrating preserved whitespace in action).

**中文：** 示例文件提供 `.fountain`、`.pdf`、`.fdx` 三种格式。可用剧本包括《Big Fish》（一部长片）、《Brick & Steel》（一部演示多种元素的短片）和《The Last Birthday Card》（一部演示动作中保留空白的短片）。

---

## 更新日志 Changelog

**EN — 1.1 (March 14, 2014):** Introduced forced Characters (`@`), forced Action (`!`), and Lyrics (`~`). Removed the requirement for uppercase character extensions and deprecated using two trailing spaces to force Action.

**中文 — 1.1（2014 年 3 月 14 日）：** 新增强制角色（`@`）、强制动作（`!`）和歌词（`~`）。移除了角色扩展说明必须大写的要求，并弃用「行尾两个空格强制动作」的写法。

**EN — 1.0 (February 7, 2012):** Combined the SPMD and Fountain specifications into a single standard.

**中文 — 1.0（2012 年 2 月 7 日）：** 将 SPMD 与 Fountain 两套规范合并为单一标准。

---

## 附：快速对照表

| 元素 Element | 语法 Syntax | 中文说明 |
|---|---|---|
| 场景标题 Scene Heading | `INT. HOUSE - DAY` 或 `.强制标题` | 前后需空行；前缀 INT/EXT/EST 等 |
| 场景编号 Scene Number | `INT. HOUSE - DAY #1#` | 用井号附加 |
| 动作 Action | 普通文本 或 `!强制动作` | 不符合其他元素的文本 |
| 角色 Character | `STEEL` 或 `@McCLANE` | 全大写，上方空行；`@` 强制 |
| 对白 Dialogue | 角色下方文本 | 紧跟角色或括号注释 |
| 括号注释 Parenthetical | `(starting the engine)` | 圆括号包裹 |
| 双人对白 Dual Dialogue | 第二人行末加 `^` | 同时说话 |
| 歌词 Lyrics | `~歌词行` | 波浪号强制 |
| 转场 Transition | `CUT TO:` 或 `>Burn to White.` | 全大写、以 TO: 结尾；`>` 强制 |
| 居中文本 Centered | `>THE END<` | `>` 与 `<` 包裹 |
| 强调 Emphasis | `*斜体*` `**粗体**` `_下划线_` | Markdown 约定 |
| 标题页 Title Page | `Key: Value` | 文件开头 |
| 分页符 Page Break | `===` | 三个或更多等号 |
| 笔记 Notes | `[[批注]]` | 双方括号 |
| 注释块 Boneyard | `/* ... */` | 唯一可跨行的语法 |
| 章节 Section | `#` `##` `###` | 可嵌套，不输出 |
| 梗概 Synopsis | `= 单行概括` | 不输出 |

---

*最后更新：2026-08-03*
