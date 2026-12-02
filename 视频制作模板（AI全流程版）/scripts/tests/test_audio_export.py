"""用真实媒体验证空镜、独立对白、时间码及可重试的成片导出。"""
from array import array
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import hashlib
import shutil
import subprocess
import sys
import tempfile

import yaml

SCRIPTS = Path(__file__).resolve().parents[1]


def run(*args, success=True):
    result = subprocess.run(args, capture_output=True)
    assert (result.returncode == 0) == success, result.stdout.decode() + result.stderr.decode()
    return result.stdout


def tone(path, frequency):
    run('ffmpeg', '-nostdin', '-y', '-v', 'error', '-f', 'lavfi', '-i',
        f'sine=frequency={frequency}:sample_rate=48000:duration=1', str(path))


def peak(video, time):
    samples = run('ffmpeg', '-nostdin', '-v', 'error', '-ss', str(time), '-i', str(video),
                  '-t', '0.25', '-map', '0:a', '-ac', '1', '-ar', '16000', '-f', 's16le', 'pipe:1')
    return max(map(abs, array('h', samples)))


def main():
    if not all(shutil.which(tool) for tool in ('ffmpeg', 'ffprobe')):
        print('[SKIP] 需要 FFmpeg 和 ffprobe')
        return
    with tempfile.TemporaryDirectory() as temp:
        project = Path(temp) / "湖边的 Sunny's 试播"
        def tool(script, *options, success=True):
            return run(sys.executable, str(SCRIPTS / (script + '.py')), str(project), *options, success=success)

        tool('init_project')
        ep = project / '02_执行/第01集'
        out = ep / '成片'
        audio = ep / '资产/音频'
        shots = [
            {'id': '镜头01', 'scene': 'SC01', 'duration_s': 5, 'target_duration_bucket': 5, 'audio': {}},
            {'id': '镜头02', 'scene': 'SC01', 'duration_s': 5, 'target_duration_bucket': 5,
             'audio': {'dialogue': '听到了吗？'}},
        ]
        dialogue = '资产/音频/角色A_S01_02.wav'
        (ep/'分镜.yaml').write_text(yaml.safe_dump({'shots': shots}, allow_unicode=True), encoding='utf-8')
        (ep/'任务.yaml').write_text(yaml.safe_dump({'batches': [{'id': '音频', 'tasks': [
            {'type': '对白', 'shot': '镜头02', 'target': dialogue}]}]}, allow_unicode=True), encoding='utf-8')
        for i, color in enumerate(('blue', 'red'), 1):
            run('ffmpeg', '-nostdin', '-v', 'error', '-f', 'lavfi', '-i', f'color=c={color}:s=64x96:r=30:d=5',
                '-c:v', 'mpeg4', str(ep / f'资产/镜头视频/S01_{i:02}_01_OK.mp4'))
        assert dialogue in tool('tts', '--all', '--dry-run').decode()
        assert not (audio/'声音配置.yaml').exists()
        tone(ep / dialogue, 440)
        tool('build_timeline')
        items = yaml.safe_load((ep / '时间轴.yaml').read_bytes())['shots']
        assert items[0]['voice_over_file'] is None and items[1]['start_time_s'] == 5
        assert items[1]['dialogue_file'] == dialogue
        tool('adjust_video_duration')
        tool('edit_episode', '--subtitle')
        v1 = out/'第01集_v1.mp4'
        assert peak(v1, 1) < 20 and peak(v1, 5.25) > 200
        assert (out/'第01集_v1.srt').exists() and peak(v1, 8) < 20
        v1_digest = hashlib.sha256(v1.read_bytes()).digest()

        # 改成第二镜旁白，旧时间轴使用兼容的默认旁白路径。
        shots[1]['audio'] = {'voice_over': '现在开始。'}
        (ep/'分镜.yaml').write_text(yaml.safe_dump({'shots': shots}, allow_unicode=True), encoding='utf-8')
        (ep/'任务.yaml').unlink()
        (ep/dialogue).unlink()
        voice = audio/'旁白_镜头02.wav'
        tone(voice, 880)
        tool('build_timeline')
        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(lambda _: tool('edit_episode'), range(2)))
        assert sorted(p.name for p in out.glob('*.mp4')) == [f'第01集_v{i}.mp4' for i in (1, 2, 3)]
        assert peak(out/'第01集_v2.mp4', 1) < 20 and peak(out/'第01集_v2.mp4', 5.25) > 200
        tool('edit_episode', '--output', v1.name, success=False)
        tool('edit_episode', '--output', v1.name, '--overwrite', success=False)
        voice.unlink()
        # 宽松查找不能用遗留别名冒充时间轴明确选用的文件。
        tone(audio/'S01_02.wav', 440)
        tool('edit_episode', '--output', v1.name, '--overwrite', '--subtitle', success=False)
        tool('check_av_match', success=False)
        assert hashlib.sha256(v1.read_bytes()).digest() == v1_digest
        tone(voice, 660)
        tool('edit_episode', '--output', v1.name, '--overwrite', '--subtitle')
        assert hashlib.sha256(v1.read_bytes()).digest() != v1_digest
        # 第一镜无音轨、第二镜有原生对白，不能由第一段的流布局丢掉后段声音。
        (ep/'时间轴.yaml').unlink()
        (audio/'S01_02.wav').unlink()
        voice.unlink()
        shots[1].update(shot_type='dialogue', audio={'dialogue': '原生声音。'})
        (ep/'分镜.yaml').write_text(yaml.safe_dump({'shots': shots}, allow_unicode=True), encoding='utf-8')
        run('ffmpeg', '-nostdin', '-y', '-v', 'error', '-f', 'lavfi', '-i', 'color=red:s=64x96:r=30:d=5',
            '-f', 'lavfi', '-i', 'sine=frequency=550:duration=5', '-c:v', 'mpeg4', '-c:a', 'aac',
            str(ep/'资产/镜头视频/S01_02_01_OK.mp4'))
        tool('build_timeline')
        tool('edit_episode', '--keep-native-audio')
        native = out/'第01集_v4.mp4'
        assert peak(native, 1) < 20 and peak(native, 5.25) > 100
        # 第二镜同时有外置旁白和原生对白。旁白结束后仍须听得到视频对白。
        shots[1]['audio']['voice_over'] = '这是旁白。'
        (ep/'分镜.yaml').write_text(yaml.safe_dump({'shots': shots}, allow_unicode=True), encoding='utf-8')
        tone(voice, 880)
        tool('build_timeline')
        tool('check_av_match')
        tool('edit_episode')
        assert peak(out/'第01集_v5.mp4', 8) > 200
        run('ffmpeg', '-nostdin', '-y', '-v', 'error', '-f', 'lavfi', '-i', 'color=red:s=64x96:r=30:d=5',
            '-c:v', 'mpeg4', str(ep/'资产/镜头视频/S01_02_01_OK.mp4'))
        assert '原生对白' in tool('check_av_match', success=False).decode()
        tool('edit_episode', success=False)
        print('音轨定位、缺轨阻断、并发导出、旧版保留、显式替换均通过。')


if __name__ == '__main__':
    main()
