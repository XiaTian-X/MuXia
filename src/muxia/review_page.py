"""整合三个离线视图。素材留在相对目录，作品中的文字作为数据处理。"""

import base64
import hashlib
from html import escape
import json
from pathlib import Path
import re
import shutil
import subprocess


def font_inputs(snap, args):
    bold = getattr(args, "font_bold", None)
    if args.font is None and args.font_license is None and bold is None:
        return None
    if not args.font or not args.font_license:
        raise ValueError("开源字体与许可需同时指定 --font 和 --font-license")
    ext = Path(args.font).suffix.lower()
    raw = snap.read("font", args.font, shared=True)
    license_bytes = snap.read("license", args.font_license, shared=True)
    terms = " ".join(license_bytes.decode("utf-8-sig").upper().split())
    if (ext not in (".ttf", ".otf") or raw[:4] != {".ttf": b"\0\1\0\0", ".otf": b"OTTO"}[ext]
            or not re.search(r"SIL OPEN FONT LICENSE,? VERSION 1\.1\b", terms)
            or any(title not in terms for title in ("COPYRIGHT", "PREAMBLE", "DEFINITIONS",
                                                      "PERMISSION & CONDITIONS", "TERMINATION", "DISCLAIMER"))):
        raise ValueError("请提供已核准的单体 TTF / OTF 和相应版权声明及 SIL OFL 1.1 全文")
    (snap.folder / ("font"+ext)).write_bytes(raw)
    (snap.folder / "OFL.txt").write_bytes(license_bytes)
    # file:// 页面不能依赖浏览器允许跨本地文件加载网页字体。
    def face(data, suffix, weight):
        encoded = base64.b64encode(data).decode("ascii")
        return ("@font-face{font-family:ReviewFont;font-weight:"+weight+";src:url(data:font/"
                +suffix[1:]+";base64,"+encoded+")}")

    result = dict(file="font"+ext, license="OFL.txt", path=snap.folder/("font"+ext),
                  css=face(raw, ext, "400"))
    if bold:
        suffix = Path(bold).suffix.lower()
        data = snap.read("font-bold", bold, shared=True)
        if data[:4] != {".ttf": b"\0\1\0\0", ".otf": b"OTTO"}.get(suffix) or data == raw:
            raise ValueError("请提供另一个已核准的同族粗体文件")
        name = "font-bold" + suffix
        (snap.folder/name).write_bytes(data)
        result["additional"] = [name]
        result["css"] += face(data, suffix, "700")
    return result


def _coverage(font, text):
    if not shutil.which("fc-query"):
        return "本机未提供 fc-query，字形覆盖待核。"
    try:
        result = subprocess.run(["fc-query", "--format", "%{charset}", str(font["path"])],
                                stdin=subprocess.DEVNULL, capture_output=True, check=True, timeout=10)
        supported = set()
        for span in result.stdout.split():
            bounds = span.split(b"-")
            lo, hi = int(bounds[0], 16), int(bounds[-1], 16)
            if not 0 <= lo <= hi <= 0x10ffff:
                raise ValueError
            supported.update(range(lo, hi+1))
        if not supported:
            raise ValueError
    except (ValueError, OSError, subprocess.SubprocessError):
        return "未能核对字体字符集，须检查缺字。"
    missing = sorted({ord(c) for c in text if c.isprintable() and ord(c) not in supported})
    if missing:
        sample = " ".join(f"U+{n:04X}" for n in missing[:6])
        return f"可能缺少 {len(missing)} 个字符（{sample} 等），浏览器可能回退，请换用覆盖所需字形的开源字体。"
    return "页面与已选文稿字符初查未见缺字。新批注、复杂排版与实际显示仍需核对。"


CSS = """
:root{--ink:#172f34;--muted:#567076;--accent:#006f65;--line:#d5e1de;--wash:#f0f5f3}
*{box-sizing:border-box}
body{margin:0;background:#f5f7f5;color:var(--ink);font:15px/1.55 ReviewFont,"Noto Sans CJK SC","Source Han Sans SC",sans-serif}
[hidden]{display:none!important}
main{margin:auto;max-width:1240px;padding:22px clamp(12px,2.4vw,32px) 32px}
h1,h2,h3,p{margin:0 0 .75rem}
h1{font-size:clamp(22px,3vw,30px);font-weight:750;letter-spacing:.03em}
h2{font-size:19px}
small,.muted,.warn{font-size:13px}
.muted{color:var(--muted)}
.warn{color:#884818}
a{color:var(--accent)}
.row{display:flex;gap:10px;align-items:center;flex-wrap:wrap}
button,select,textarea,input{font:inherit;color:inherit;accent-color:var(--accent);max-width:100%}
button,select,textarea,input:not([type=checkbox],[type=range],[type=radio]){
 border:1px solid #bacbc9;background:white;border-radius:8px;min-height:40px;padding:7px 11px}
button,select,summary,input[type=range]{cursor:pointer}
button{font-weight:550}
button.primary{background:var(--accent);border-color:var(--accent);color:white}
button:enabled:hover,select:hover{border-color:var(--accent);box-shadow:0 1px 4px #152b310f}
button:enabled:active{transform:translateY(1px)}
button:disabled{opacity:.5;cursor:not-allowed}
:focus-visible{outline:3px solid #da9429;outline-offset:3px}
.panel{background:#fff;border:1px solid var(--line);border-radius:14px;padding:18px;box-shadow:0 2px 5px #17453f05}
.mast{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;
 padding-bottom:14px;margin-bottom:18px;border-bottom:1px solid var(--line);overflow-wrap:anywhere}
.brand{display:flex;align-items:center;gap:9px;color:var(--accent);font-size:13px;font-weight:600;letter-spacing:.1em}
.brand::before{content:"";width:20px;height:17px;border:3px solid currentColor;border-radius:4px;
 background:linear-gradient(90deg,transparent 37%,currentColor 37% 54%,transparent 54%);box-sizing:border-box}
.mast h1{margin:0}.edition{background:#e0efea;border-radius:6px;padding:4px 10px;color:#11554d;font-weight:600}
#evidence{margin-top:18px;font-size:14px;overflow-wrap:anywhere}
#evidence summary{font-weight:650}#evidence[open] summary{margin-bottom:15px}
.source{border-top:1px solid var(--line);padding:12px 0}
.source small{display:block;overflow-wrap:anywhere;font-variant-numeric:tabular-nums}
footer{margin-top:16px;overflow-wrap:anywhere}
footer p{margin-bottom:6px}
@media(max-width:650px){main{padding-top:14px}.panel{padding:12px}.mast{margin-bottom:12px}}
@media print{body{background:white;color:black}main{padding:0}#evidence,footer{display:none}}
"""

COMMON = r"""
'use strict';
const $=id=>document.getElementById(id);
const data=JSON.parse($('snapshot').textContent);
function el(tag,text,cls=''){
  const node=document.createElement(tag);node.textContent=text;node.className=cls;return node;
}
function time(ms){
  const n=Math.max(0,Math.floor(ms)),pad=x=>String(x).padStart(2,'0');
  return pad(Math.floor(n/60000))+':'+pad(Math.floor(n/1000)%60)+'.'+String(n%1000).padStart(3,'0');
}
// 字幕保留原毫秒。已知首帧时选同时落在本句和该帧内的时刻，防止解码器向下舍入。
function captionLanding(c){
  return data.primary?.cfr && Number.isInteger(c.frame)
    ? Math.max(c.start_ms,c.frame*1000/data.primary.fps+0.01) : c.start_ms;
}
function lineLanding(ms){
  const c=data.subtitles?.find(c=>c.start_ms===ms && Number.isInteger(c.frame));
  return c?captionLanding(c):ms;
}
function download(filename,object){
  const blob=new Blob([JSON.stringify(object,null,2)],{type:'application/json'});
  if(blob.size>8*1024*1024){
    alert('本次文件超过 8 MB，无法完整载入，未下载。请先另存长文，再精简批注内容。');
    return false;
  }
  const url=URL.createObjectURL(blob);
  const a=el('a','');a.href=url;
  a.download=[data.basis.episode,data.basis.version,data.basis.selection_sha256.slice(0,8),
    filename.replace(/\.json$/i,''),new Date().toISOString().replace(/[:.]/g,'-')].join('-')
    .replace(/[<>|"?*]/g,'_')+'.json';
  a.click();setTimeout(()=>URL.revokeObjectURL(url),30000);
  return true;
}
if($('fontStatus')){
  Promise.all(['400','700'].map(w=>document.fonts.load(w+' 16px ReviewFont'))).then(results=>{
    const fonts=results.flat();
    if(!fonts.length)throw Error();
    $('fontStatus').textContent='已加载随包字体。';
  }).catch(()=>{$('fontStatus').textContent='随包字体加载失败，当前显示可能使用系统字体。'});
}
"""


def _evidence(data):
    def yes(value):
        return {True: "有", False: "无", None: "待核"}[value]
    output = []
    for item in data["media"]:
        details = []
        if "width" in item:
            details += [f"{item['width']} × {item['height']}", item["video_codec"], item["pixel_format"]]
        if "duration_ms" in item:
            details += [f"时长 {item['duration_ms']} ms", f"音轨 {item['audio_tracks']}"]
        if "frames" in item:
            details += [f"{item['frames']} 帧", str(item["fps_text"] or "未知") + " fps",
                        "固定帧率" if item["cfr"] else "变帧率或未证实固定"]
        if "alpha_channel" in item:
            details += ["透明通道 " + yes(item["alpha_channel"]), "实测非全不透明像素 " + yes(item["transparent"])]
        if item["has_audio"]:
            details += [f"首轨 {item['audio_codec']} · {item['channels']} 声道 · {item['sample_rate']} Hz"]
        output.append('<div class="source"><b>'+escape(item["path"])+"</b><br>"+escape("　/　".join(details))+"</div>")
    for entry in data["basis"]["sources"].values():
        output.append('<div class="source">'+escape(entry["path"])+'<small class="muted">SHA-256　'+entry["sha256"]+"</small></div>")
    return "".join(output)


def render(data, font):
    from . import review_board, review_cue, review_watch, review_progress

    basis = data["basis"]
    views = {
        "board": (review_board.BOARD_HTML, review_board.BOARD_CSS, review_board.BOARD_JS),
        "cue": (review_cue.CUE_HTML, review_cue.CUE_CSS, review_cue.CUE_JS),
        "watch": (review_watch.HTML, review_watch.CSS, review_watch.JS),
    }
    modes = (["board", *(["cue"] if data["lines"] else []), "watch"]
             if basis["mode"] == "desk" else [basis["mode"]])
    label = review_progress.LABELS.get(basis["mode"], data.get("title"))
    encoded = json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":")).replace("<", r"\u003c")
    css = review_progress.CSS
    html = review_progress.shell(data, modes)
    script = COMMON + review_progress.JS
    for mode in modes:
        body, styles, actions = views[mode]
        html += f'<div data-pane="{mode}" hidden>{body}</div>'
        css += styles
        script += "\n(()=>{\n" + actions + "\n})();\n"
    script += "\ndesk.init();"
    if font:
        css += """
        html,body,button,select,option,input,output,textarea,pre,code,kbd,summary,input::placeholder,
        textarea::placeholder{font-family:ReviewFont!important}
        html{font-synthesis:none}h1,h2,h3,b,strong,.primary{font-weight:700}
        """
    script_hash = base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()
    policy = (f"default-src 'none'; script-src 'sha256-{script_hash}'; style-src 'unsafe-inline'; "
              "img-src file: data:; media-src file:; font-src data:; base-uri 'none'; form-action 'none'")
    font_css = font["css"] if font else ""
    title = f"{escape(label)} · {basis['episode']} · {escape(basis['version'])}"
    revision = ('<p class="warn">修订试排 · '+escape(data["revision"])+' · 仅作参考，未据此认定获批</p>'
                if data.get("revision") else "")
    main = f"""
{revision}{html}
<details class="panel" id="evidence"><summary>来源与媒体核对　·　{len(basis['sources'])} 份输入</summary>
<p class="muted">核对生成时选定的原件。review inspect 可单独核对包内文件，review verify 另核作品原件。</p>
{_evidence(data)}</details>
<footer class="muted"><p>本页不会登记批准或修改作品。请保管好副本及导出的意见。</p>"""
    if font:
        coverage = _coverage(font, main + script + encoded + "已加载随包字体。许可及字符覆盖")
        if font.get("additional"):
            bold = _coverage({"path": font["path"].with_name(font["additional"][0])}, main+script+encoded)
            if bold != coverage:
                coverage += " 粗体 · " + bold
        hint = '<span id="fontStatus">正在核对字体。</span> <a href="OFL.txt">字体许可</a>　'+coverage
    else:
        hint = "仅作结构预览。未随包指定开源字体及许可，浏览器可能使用本机字体，不能确认用字。"
    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="{policy}">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title}</title><style>{font_css}{CSS}{css}</style></head>
<body><main>{main}<p class="warn">{hint}</p></footer></main>
<script id="snapshot" type="application/json">{encoded}</script><script>{script}</script></body></html>"""
