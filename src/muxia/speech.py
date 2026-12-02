"""用本机 macOS 声音读取已选通用稿中的一句，作为可试听的候选录音。"""
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

from . import media, project, prompts, storage
from .views import voice_sheet_path, voice_sheet_source


def _speak(text, voice, directory):
    program = shutil.which('say')
    if not program:
        raise ValueError('本机没有可用的 macOS say。可以从语音工单人工录音或用选定平台制作后登记')
    choices = subprocess.run([program, '-v', '?'], check=False, capture_output=True, encoding='utf-8')
    names = {match[1].strip() for match in re.finditer(r'^(.+?)\s+[a-z]{2,3}(?:_[\w-]+)*\s+#',
                                                       choices.stdout, re.MULTILINE)}
    if voice not in names:
        raise ValueError('本机未列出所选声音，请用 say -v "?" 查看可用声音')
    source = directory / '朗读正文.txt'
    source.write_text(text, encoding='utf-8')
    result = subprocess.run([program, '-v', voice, '-o', str(directory / '试读.aiff'), '-f', str(source)],
                            capture_output=True, encoding='utf-8')
    if result.returncode:
        raise ValueError('本机试读失败：' + result.stderr.strip())
    source.unlink()


def synthesize(root, episode, run, task, line, adopted_sha, voice):
    with project.project_lock(root):
        media._run(root, episode, run, '05')
        record = project.open_record(root, episode)
        origin = {'kind': 'voice', 'task': task, 'sha256': adopted_sha}
        selected = media._origin_history(record, origin)
        if not selected or selected[-1]['sha256'] != adopted_sha:
            raise ValueError('请指定本集该语音任务当前采用的文字稿')
        sheet = media._file(root, voice_sheet_path(episode, task, adopted_sha))
        source = prompts.load_voice(root, episode, task_id=task)[task]
        if (media._digest(sheet) != adopted_sha or voice_sheet_source(sheet.read_bytes(), episode, task)
                != source['source_sha256'] or selected[-1]['source_sha256'] != source['source_sha256']):
            raise ValueError('试读所用工单或创作依据已经改变，请先重新核对定稿')
        if source['target']['mode'] != 'generic':
            raise ValueError('本机试读使用明确选择的通用稿；专用稿需按约定入口制作')
        rows = [row for row in source['lines'] if row['line'] == line]
        if len(rows) != 1 or not voice.strip():
            raise ValueError('请指定本任务中唯一的一句台词和本机声音名称')
        basis = {'origin': origin, 'line': line, 'engine': 'macos-say', 'voice': voice}
        key = media._fingerprint(basis)
        relative = f'分集/{episode}/素材/试读/{key}'
        folder = media._file(root, relative)
        audio = media._file(root, relative + '/试读.aiff')
        if folder.exists():
            receipt = storage.read_yaml(media._file(root, relative + '/试读记录.yaml'))
            if receipt.get('basis') != basis or not audio.is_file() or media._digest(audio) != receipt.get('sha256'):
                raise ValueError('已生成的试读或登记发生变化，请先核对原文件')
        else:
            folder.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=folder.parent) as tmp:
                ready = Path(tmp) / 'ready'
                ready.mkdir()
                _speak(rows[0]['text'], voice, ready)
                output = ready / '试读.aiff'
                info = media._probe(output)
                if 'audio' not in info['streams']:
                    raise ValueError('试读没有可用音轨')
                receipt = {'basis': basis, 'sha256': media._digest(output)}
                (ready / '试读记录.yaml').write_bytes(project._record_bytes(receipt))
                ready.rename(folder)
        return media._register(root, episode, run, 'TTS-' + key[:24], 'v1', relative + '/试读.aiff',
                               'generated', origin=origin)
