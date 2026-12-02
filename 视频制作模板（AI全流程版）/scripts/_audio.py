"""按时间轴、任务和旧项目文件名定位每个镜头的旁白和对白。"""
import os
import re
import subprocess

from _common import load_y


def has_audio_stream(path):
    """检查素材实际是否有可供剪辑的声音流。"""
    try:
        probe = subprocess.run(['ffprobe', '-v', 'error', '-select_streams', 'a:0', '-show_entries',
                                'stream=index', '-of', 'csv=p=0', path], capture_output=True, timeout=30)
        return probe.returncode == 0 and bool(probe.stdout.strip())
    except (OSError, subprocess.TimeoutExpired):
        return False


def requires_native_dialogue(shot, audio, voice, dialogue):
    return bool(shot.get('native_audio') and (shot.get('dialogue_text') or audio.get('dialogue'))
                and not dialogue and (not voice or shot.get('voice_over_text') or audio.get('voice_over')))


def audio_targets(ep):
    targets = {}
    state = load_y(os.path.join(ep, '状态.yaml'), missing_ok=True) or {}
    for shot in state.get('shots') or []:
        voice = (shot.get('audio') or {}).get('voice')
        if isinstance(voice, str) and voice:
            targets.setdefault(shot['id'], {})['voice_over_file'] = voice
    tasks = load_y(os.path.join(ep, '任务.yaml'), missing_ok=True) or {}
    for batch in tasks.get('batches') or []:
        for task in batch.get('tasks') or []:
            key = {'旁白': 'voice_over_file', '对白': 'dialogue_file'}.get(task.get('type'))
            if key and task.get('shot') and task.get('target'):
                targets.setdefault(task['shot'], {})[key] = task['target']
    return targets


def shot_tracks(ep, shot_id, declared, audio, timeline=None, voice_prefix='旁白_', dialogue_prefix='对白_', native=False):
    """返回相对本集的两个路径或 None，显式选用的文件缺失时仍返回该路径供调用方报错。"""
    timeline = timeline or {}
    out = []
    for field, text, prefix in [('voice_over_file', 'voice_over', voice_prefix),
                                ('dialogue_file', 'dialogue', dialogue_prefix)]:
        default = f'资产/音频/{prefix}{shot_id}.wav'
        path = timeline.get(field)
        current_timeline = 'dialogue_file' in timeline
        if field == 'voice_over_file' and not current_timeline and path == f'资产/音频/旁白_{shot_id}.wav':
            path = None  # 旧时间轴为空镜也填了默认名
        if not path:
            path = declared.get(field)
        if path:
            out.append(path)
            continue
        required = audio.get(text) or timeline.get(text + '_text')
        if not required and ((field in timeline and timeline[field] is None) or
                             (text in audio and not audio[text])):
            out.append(None)
            continue
        stems = [default[:-4]]
        if field == 'voice_over_file' and (m := re.fullmatch(r'镜头(\d+)', shot_id)):
            stems.append(f'资产/音频/S01_{m[1]}')
        existing = next((stem + ext for stem in stems for ext in ('.wav', '.mp3', '.m4a', '.aac')
                         if os.path.isfile(os.path.join(ep, stem + ext))), None)
        out.append(existing or (default if required else None))

    voice, dialogue = out
    # 老版 TTS 会将仅有对白的镜头写入旁白文件。
    if dialogue and not (declared.get('dialogue_file') or timeline.get('dialogue_file')
                         or audio.get('voice_over') or timeline.get('voice_over_text')):
        legacy = f'资产/音频/{voice_prefix}{shot_id}.wav'
        if not os.path.isfile(os.path.join(ep, dialogue)) and os.path.isfile(os.path.join(ep, legacy)):
            return legacy, None
    if dialogue and (native or timeline.get('native_audio')) and not (
            declared.get('dialogue_file') or timeline.get('dialogue_file') or os.path.isfile(os.path.join(ep, dialogue))):
        dialogue = None  # 原生对白在源视频的音轨上。
    return voice, dialogue
