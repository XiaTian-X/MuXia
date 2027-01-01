"""唯一受管缓存是由本工具按每秒 20 格生成的 PCM 波形。隔离只搬这一份文件。"""
from array import array
from pathlib import PurePosixPath
import codecs
import html
from urllib.parse import unquote
import hashlib
import os
import sys
import wave

from . import project, storage
from .library_files import (context, digest, encode, measure, member_directory, metadata, opened, physical,
                            place, preview, relative, require, target)
from .library_inspect import scan, unchanged
from .library_versions import _publish_file

# 引用线索不以通用解析器的扩展名为限。未知文件也按文本核对，无法判断则不搬移。
_BINARY = {'.png', '.jpg', '.jpeg', '.gif', '.webp', '.tif', '.tiff', '.avif', '.heic',
           '.mp4', '.mov', '.mkv', '.m4v', '.webm', '.avi', '.wav', '.flac', '.mp3',
           '.aac', '.aif', '.aiff', '.m4a', '.ogg', '.otf', '.ttf', '.woff', '.woff2',
           '.zip', '.pdf', '.docx'}


def _base(slot):
    return f'分集/{slot}/缓存/幕夏波形/'


def _build(root, slot, name):
    scope, location = context(root, slot)
    relative(name, slot)
    require(name.startswith(f'分集/{slot}/') and name.lower().endswith('.wav')
            and not name.startswith(_base(slot)), '请选择本集 WAV 原件')
    item, before, _ = measure(root, name)
    purpose = 'waveform-pcm16-20hz-v1'
    path = _base(slot) + digest([purpose, scope, name, item]) + '.json'
    peaks = []
    with opened(root, name) as (stream, stamp):
        require(stamp==before, '波形输入已变化')
        with wave.open(stream, 'rb') as audio:
            rate, channels, frames = audio.getframerate(), audio.getnchannels(), audio.getnframes()
            require(audio.getsampwidth()==2 and 20<=rate<=384000 and 1<=channels<=8 and
                    0<frames<=rate*36000, '仅接受 10 小时内 16 位 PCM WAV')
            pos = 0
            while pos < frames:
                stop = min(frames, (len(peaks)+1)*rate//20)
                samples = array('h', audio.readframes(stop-pos))
                require(len(samples)==(stop-pos)*channels, '波形输入不完整')
                if sys.byteorder != 'little':
                    samples.byteswap()
                peaks.append([min(samples),max(samples)])
                pos = stop
    raw = encode(dict(schema=1, scope=scope, purpose=purpose, source=name, source_sha256=item['sha256'],
                      output=path, peaks=peaks))
    return path, raw, [scope, location, name, item, stamp, purpose, path, hashlib.sha256(raw).hexdigest()]


def _wave_references(root, document, expected, path, output_sha, large):
    """只核对已枚举的本地文本。绝对路径或 URL 只作线索，不跟随。"""
    decoder = codecs.getincrementaldecoder('utf-8-sig')()
    tail = ''
    digest_page = hashlib.sha256()
    clues = (PurePosixPath(path).stem, output_sha)
    if large:
        clues += ('幕夏波形', 'waveform-pcm16-20hz-v1')
    with opened(root, document) as (stream, _):
        while True:
            chunk = stream.read(512*1024)
            digest_page.update(chunk)
            text = tail + decoder.decode(chunk, final=not chunk)
            if large and not tail:
                require(text.lstrip().lower().startswith(('<!doctype html','<html')), '无法确认是独立 HTML')
            require('\0' not in text, '页面编码不明')
            check = unquote(html.unescape(text)).lower()
            require(not any(key in check for key in clues), '含波形引用线索')
            if not chunk:
                break
            tail = text[-2048:]
    require(digest_page.hexdigest()==expected, '页面在核对时变化')


def _eligible(root, report, path):
    require(path in report['files'], '未找到已管理的波形缓存')
    for row in report['references']:
        require(row['path']!=path, f"有引用或历史依据，不允许隔离：{row['source']}")
    large = set()
    for warning in report['warnings']:
        if warning.get('inline'):
            continue
        document = warning['path']
        if warning.get('large_html'):
            large.add(document)
        else:
            raise ValueError(f"不允许隔离：{document}（{warning['reason']}）")
    # 调用方可能只写了文件名、转义 URL 或产物摘要。按同一目标再核对，扫描不读取外部地址。
    for document, info in report['files'].items():
        if document == path or PurePosixPath(document).suffix.lower() in _BINARY:
            continue
        try:
            _wave_references(root, document, info['sha256'], path,
                             report['files'][path]['sha256'], document in large)
        except (OSError, ValueError, RuntimeError) as exc:
            raise ValueError(f'不能排除引用：{document}（{exc}）') from exc


def candidates(root, slot, report):
    result = []
    for path in report['files']:
        if not path.startswith(_base(slot)):
            continue
        row = dict(path=path, rebuildable=False, eligible=False)
        try:
            source = metadata(root, path)[0].get('source')
            expected, raw, _ = _build(root, slot, source)
            require(path==expected and hashlib.sha256(raw).hexdigest()==report['files'][path]['sha256'],
                    '重建内容或位置不一致')
            row.update(rebuildable=True, source=source)
            report['files'][path]['roles'] = [r for r in report['files'][path]['roles'] if r!='unknown']+['peaks']
            _eligible(root,report,path)
            row['eligible'] = True
        except (OSError, ValueError, wave.Error, EOFError, RuntimeError) as exc:
            row['reason'] = str(exc) if isinstance(exc,ValueError) else '无法重建，保留'
        result.append(row)
    return result


def _plan(root, args):
    slot = args.episode
    proof = []
    source = getattr(args,'source',None)
    if args.action=='recover':
        bundle = physical(args.bundle)
        record, stamp = metadata(bundle,'receipt.json')
        require(record.get('schema')==1 and record.get('action')=='quarantine', '请选择本工具的隔离目录')
        source = record.get('source')
        proof = [place(bundle),record,stamp]
    path, raw, evidence = _build(root,slot,source)
    dest = storage.safe_target(root,path)
    member_directory(root, dest.parent)
    require(dest==dest.resolve(), '缓存路径不能使用链接')
    if args.action=='quarantine':
        out, location = target(args.out,root)
        require(out.parent.stat().st_dev==dest.stat().st_dev, '隔离目录须同卷')
        item, stamp, _ = measure(root,path)
        require(item['sha256']==evidence[-1], '实物与重新生成的缓存不符')
        report, basis = scan(root,slot)
        _eligible(root,report,path)
        require(report['files'].get(source,{}).get('sha256')==evidence[3]['sha256'], '原件在盘点期间变化')
        proof = [location, basis, stamp, place(dest.parent)]
    else:
        require(not os.path.lexists(dest), '原位已有文件，不能覆盖')
        out = dest
        if args.action=='recover':
            item, stamp, _ = measure(bundle,'waveform.json')
            require(record==_receipt(evidence) and item['sha256']==evidence[-1],
                    '隔离原件、作品、用途或重建依据已变化')
            proof.append(stamp)
        proof.append(place(next(p for p in dest.parents if p.exists())))
    result = preview(args.action, [evidence,proof], args.apply, source=source, output=str(out),
                     cache=path, purpose=evidence[-3], source_sha256=evidence[3]['sha256'],
                     sha256=evidence[-1], notice='仅管理可逐字节重建的波形索引，原始录音不动。')
    return result, evidence, raw, dest, out, proof


def _receipt(evidence):
    return dict(schema=1, action='quarantine', source=evidence[2], purpose=evidence[-3],
                path=evidence[-2], sha256=evidence[-1], origin=digest(evidence))


def process(root,args):
    if args.apply is None:
        return _plan(root,args)[0]
    with project.project_lock(root):
        result, evidence, raw, dest, out, proof = _plan(root,args)
        if args.action=='quarantine':
            # 原位复核全部通过后才创建隔离目录。先落回执，最后同卷移动唯一文件。
            out.mkdir(mode=0o700)
            folder = place(out)
            storage.atomic_write(out/'receipt.json', encode(_receipt(evidence)))
            require(storage.file_stamp((root/args.source).lstat())==evidence[4]
                    and _build(root,args.episode,args.source)[2]==evidence and place(out)==folder
                    and metadata(out,'receipt.json')[0]==_receipt(evidence), '隔离期间原件或回执已变')
            stamps = {}
            require(scan(root,args.episode,inventory=stamps)[1]==proof[1]
                    and unchanged(root,args.episode,stamps), '隔离期间引用或盘点范围已变')
            require(place(dest.parent)==proof[3] and storage.file_stamp(dest.lstat())==proof[2] and
                    place(out)==folder and metadata(out,'receipt.json')[0]==_receipt(evidence)
                    and not os.path.lexists(out/'waveform.json'), '隔离前目标已变化')
            os.rename(dest,out/'waveform.json')
        else:
            dest.parent.mkdir(parents=True,exist_ok=True)
            require(dest.resolve()==dest,'缓存路径变化')
            _publish_file(dest,lambda tmp: storage.atomic_write(tmp,raw))
        return result
