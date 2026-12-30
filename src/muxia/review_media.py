"""离线审阅副本的技术信息。只读单一媒体，不接受播放列表或图像序列。"""
from fractions import Fraction
import json
from pathlib import Path
import shutil
import subprocess

from . import delivery, media


_FORMATS = {
    'video': {ext: delivery._CONTAINERS[ext] for ext in ('.mp4', '.m4v', '.mov', '.mkv', '.webm')},
    'audio': {'.wav': 'wav', '.mp3': 'mp3', '.m4a': 'mov', '.aac': 'aac',
              '.flac': 'flac', '.ogg': 'ogg', '.opus': 'ogg'},
    'image': {'.png': 'png_pipe', '.jpg': 'jpeg_pipe', '.jpeg': 'jpeg_pipe', '.webp': 'webp_pipe'},
}


def frame_at(info: dict, ms: int) -> int | None:
    """零基帧号。声轨超出画面、变帧率或时基无法证实时不外推。"""
    if not info.get('cfr') or not 0 <= ms < info['video_duration_ms']:
        return None
    rate = Fraction(info['fps_text'])
    index = ms * rate.numerator // (1000 * rate.denominator)
    return index if index < info['frames'] else None


def _ms(seconds):
    value = media._number(seconds)
    return max(1, round(value * 1000)) if value and value > 0 else None


def _clock(args, video):
    """逐帧核对播放时间戳，保守要求每个起点和帧长都与同一有理帧率吻合。"""
    cmd = ['ffprobe', '-v', 'error', '-select_streams', 'V:0', '-show_frames',
           '-show_entries', 'frame=media_type,pts,duration,pkt_duration,width,height,pix_fmt',
           '-of', 'compact=p=0:nk=0', *args]
    unit = Fraction(video['time_base'])
    try:
        rate = Fraction(video['avg_frame_rate'])
    except (ValueError, ZeroDivisionError, KeyError):
        rate = 0
    step = 1 / (unit * rate) if rate > 0 and unit > 0 else None
    exact = step is not None and step.denominator == 1
    count, end = 0, 0
    with subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT) as proc:
        bad = False
        for raw in proc.stdout:
            line = raw.decode('utf-8', 'replace').strip()
            if not line:
                continue
            if not line.startswith('media_type=video'):
                # FFprobe 也可能另起一行输出帧附带的 side data。
                if not line.startswith(('side_', 'side_data_type=')):
                    bad = True
                continue
            row = dict(pair.split('=', 1) for pair in line.split('|') if '=' in pair)
            if any(row.get(k) != str(video[k]) for k in ('width', 'height', 'pix_fmt')):
                bad = True
            try:
                pts = int(row.get('pts', ''))
                duration = int(row.get('duration', row.get('pkt_duration', '')))
            except ValueError:
                exact = False
            else:
                if exact and (pts != count * step.numerator or duration != step.numerator):
                    exact = False
                end = max(end, pts + duration)
            count += 1
        if proc.wait() or bad or count == 0:
            raise ValueError('逐帧解码失败或中途改变了画面尺寸、像素格式')
    return dict(frames=count, cfr=exact and count > 1, fps=float(rate) if rate else None,
                fps_text=f'{rate.numerator}/{rate.denominator}' if rate else None,
                video_duration_ms=_ms(video.get('duration')) or _ms(end * unit))


def _transparency(args, video, formats, frames):
    """读取解码后的 alpha 平面。保留高位深，整段全不透明才报告 False。"""
    pix = video['pix_fmt']
    fmt = next((f for f in formats if f['name'] == pix), None)
    if not fmt:
        return None, None
    if not fmt['flags']['alpha']:
        # 某些 WebM 文件另有透明流，默认解码器未必能看到。
        if any(k.lower() == 'alpha_mode' and v == '1' for k, v in video.get('tags', {}).items()):
            return None, None
        return False, False
    bits = fmt['components'][-1]['bit_depth']
    if bits not in (8, 9, 10, 12, 14, 16):
        return True, None
    opaque = ((1 << bits) - 1).to_bytes((bits + 7) // 8, 'big' if pix.endswith('be') else 'little')
    # 灰度与透明度交错存放时，直接抽取可能误读行尾。展开时保留原位深和字节序。
    expanded = {'pal8': 'rgba', 'ya8': 'rgba', 'ya16be': 'rgba64be', 'ya16le': 'rgba64le'}
    filt = f'format={expanded[pix]},alphaextract' if pix in expanded else 'alphaextract'
    cmd = ['ffmpeg', '-nostdin', '-v', 'error', '-xerror', *args[:-1], '-i', args[-1],
           '-map', '0:V:0', '-vf', filt, '-fps_mode', 'passthrough', '-f', 'rawvideo', '-']
    total, transparent = 0, False
    with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as proc:
        while chunk := proc.stdout.read(256 * 1024):
            total += len(chunk)
            if not transparent and chunk.count(opaque) * len(opaque) != len(chunk):
                transparent = True
        if proc.wait() or total != frames * video['width'] * video['height'] * len(opaque):
            return True, None
    return True, transparent


def _inspect(path, kind, args):
    fields = ('format=format_name,duration:stream=codec_type,codec_name,pix_fmt,width,height,'
              'duration,sample_rate,channels,time_base,avg_frame_rate:stream_tags=alpha_mode:'
              'stream_disposition=attached_pic,timed_thumbnails:pixel_format=name:pixel_format_flags=alpha')
    proc = subprocess.run(['ffprobe', '-v', 'error', '-show_pixel_formats', '-show_entries', fields,
                           '-of', 'json', *args], capture_output=True, stdin=subprocess.DEVNULL)
    if proc.returncode or proc.stderr:
        raise ValueError('媒体无法读取或与扩展名不符')
    data = json.loads(proc.stdout)
    streams = data.get('streams', [])
    pictures = [s for s in streams if s['codec_type'] == 'video'
                and not any(s.get('disposition', {}).get(k) for k in ('attached_pic', 'timed_thumbnails'))]
    audio = [s for s in streams if s['codec_type'] == 'audio']
    if len(pictures) != (0 if kind == 'audio' else 1) or (kind == 'audio' and not audio):
        raise ValueError('请提供单一画面流或独立音频，实际媒体流与用途不符')
    info = dict(container=data['format']['format_name'], has_audio=bool(audio), audio_tracks=len(audio))
    if audio:
        track = audio[0]
        info.update(audio_codec=track['codec_name'], channels=track['channels'],
                    sample_rate=int(track['sample_rate']),
                    audio_duration_ms=_ms(track.get('duration')) or media._frame_duration_ms(path, 'audio', track))
        decoded = subprocess.run(['ffmpeg', '-v', 'error', '-nostdin', '-xerror', *args[:-1], '-i', args[-1],
                                  '-map', '0:a', '-f', 'null', '-'], capture_output=True)
        if decoded.returncode:
            raise ValueError('无法完整解码音频')
    if pictures:
        video = pictures[0]
        info.update(width=video['width'], height=video['height'], video_codec=video['codec_name'],
                    pixel_format=video['pix_fmt'])
        clock = _clock(args, video)
        if kind == 'image':
            if clock['frames'] != 1:
                raise ValueError('分镜配图须为静态图片')
        else:
            info.update(clock)
            if not info['video_duration_ms']:
                info['video_duration_ms'] = media._frame_duration_ms(path, 'video', video)
        channel, visible = _transparency(args, video, data['pixel_formats'], clock['frames'])
        info.update(alpha_channel=channel, transparent=visible)
    if kind != 'image':
        info['duration_ms'] = _ms(data['format'].get('duration')) or max(
            info.get('video_duration_ms', 0), info.get('audio_duration_ms', 0))
    return info


def probe(path: Path, kind: str) -> dict:
    """核对审阅目录内已经复制好的单文件。只允许与用途一致的本地解复用器。"""
    demux = _FORMATS.get(kind, {}).get(path.suffix.lower())
    if not demux or path.is_symlink() or not path.is_file():
        raise ValueError('请提供与用途相符的本地视频、音频或静态图片原件')
    for tool in ('ffprobe', 'ffmpeg'):
        if not shutil.which(tool):
            raise ValueError(f'核对审阅媒体需要 {tool}，请检查本机工具')
    args = ['-protocol_whitelist', 'file', '-format_whitelist', demux, str(path.absolute())]
    try:
        return _inspect(path, kind, args)
    except (OSError, KeyError, TypeError, ZeroDivisionError, json.JSONDecodeError) as exc:
        raise ValueError('媒体信息不完整或本机解码工具无法运行') from exc
