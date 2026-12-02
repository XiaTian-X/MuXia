"""从已核对的剪辑表离线导出粗剪，按输入版本保存画面和声轨。"""
from pathlib import Path
import subprocess
import tempfile

from . import media, project, storage


def _command(items, output, width, height, fps, duration):
    seconds = duration / 1000
    cmd = ['ffmpeg', '-hide_banner', '-loglevel', 'error', '-nostdin', '-filter_complex_threads', '1']
    filters = [f'color=c=black:s={width}x{height}:r={fps}:d={seconds}[base]',
               f'anullsrc=r=48000:cl=stereo,atrim=duration={seconds}[silence]']
    picture = 'base'
    sounds = ['silence']
    for index, (row, path) in enumerate(items):
        stream = row['stream']
        if stream == 'image':
            cmd.extend(['-loop', '1', '-framerate', str(fps)])
        cmd.extend([*media.LOCAL_INPUT, '-i', str(path)])
        source = row['source_in_ms'] / 1000
        length = (row['source_out_ms'] - row['source_in_ms']) / 1000
        at = row['timeline_ms'] / 1000
        if stream == 'audio':
            channel = f'a{index}'
            filters.append(f'[{index}:a:0]asetpts=PTS-STARTPTS,atrim=start={source}:duration={length},asetpts=PTS-STARTPTS,'
                           f'aresample=48000,adelay={row["timeline_ms"]}:all=1[{channel}]')
            sounds.append(channel)
        else:
            filters.append(f'[{index}:v:0]setpts=PTS-STARTPTS,trim=start={source}:duration={length},setpts=PTS-STARTPTS,'
                           f'fps={fps},scale={width}:{height}:force_original_aspect_ratio=decrease,'
                           f'pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1,setpts=PTS+{at}/TB[v{index}]')
            filters.append(f'[{picture}][v{index}]overlay=eof_action=pass:repeatlast=0:'
                           f"enable='gte(t,{at})*lt(t,{at+length})'[p{index}]")
            picture = f'p{index}'
    filters.append(''.join('[' + name + ']' for name in sounds) +
                   f'amix=inputs={len(sounds)}:duration=first:normalize=0[aout]')
    return cmd + ['-filter_complex', ';'.join(filters), '-map', f'[{picture}]', '-map', '[aout]',
                  '-t', str(seconds), '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-c:a', 'aac',
                  '-ar', '48000', '-movflags', '+faststart', str(output)]


def roughcut(root, episode, run, width=1280, height=720, fps=25):
    if any(n <= 0 for n in (width, height, fps)) or width % 2 or height % 2:
        raise ValueError('输出宽高须为正偶数，帧率须为正整数')
    with project.project_lock(root):
        media._run(root, episode, run, '06')
        ledger = media._ledger(root, episode)
        assets, choices = media._indexes(root, episode, ledger)
        edit = media._edit(root, episode)
        stale = media.validate_edit(edit, assets, choices, root=root, episode=episode, verify_streams=True)
        if stale or not edit['placements']:
            raise ValueError('请先完成剪辑表并核对选条：' + '、'.join(stale))
        used = {(row['asset'], row['version']) for row in edit['placements']}
        files = {}
        for key in sorted(used):
            asset = assets[key]
            path = media._source(root, episode, asset['path'])
            if not path.is_file() or media._digest(path) != asset['sha256']:
                raise ValueError(f'请放回并核对已登记的素材 {asset["id"]} {asset["version"]}')
            files[key] = path
        basis = {'renderer_version': 2, 'episode': episode, 'project_id': project.open_record(root)['project_id'], 'edit': edit,
                 'width': width, 'height': height, 'fps': fps, 'assets': [assets[key] for key in sorted(used)]}
        digest = media._fingerprint(basis)
        dest = f'分集/{episode}/交付/粗剪/{digest}'
        folder = media._file(root, dest)
        movie = '粗剪.mp4'
        def result(sha):
            return {'path': f'{dest}/{movie}', 'sha256': sha, 'source_sha256': digest}
        if folder.exists():
            receipt = storage.read_yaml(media._file(root, dest + '/导出记录.yaml'))
            original = media._file(root, f'{dest}/{movie}')
            if receipt.get('basis') != basis or not original.is_file() or media._digest(original) != receipt.get('sha256'):
                raise ValueError('既有粗剪文件或导出记录有变动，请先保留并核对原件')
            return result(receipt['sha256'])
        duration = max(p['timeline_ms'] + p['source_out_ms'] - p['source_in_ms'] for p in edit['placements'])
        items = [(p, files[(p['asset'], p['version'])]) for p in edit['placements']]
        folder.parent.mkdir(parents=True, exist_ok=True)
        # 在同一文件系统中渲染并整体发布，媒体字节不经过 Python 内存。
        with tempfile.TemporaryDirectory(prefix='.muxia-render-', dir=folder.parent) as tmp:
            ready = Path(tmp) / 'ready'
            ready.mkdir()
            output = ready / movie
            proc = subprocess.run(_command(items, output, width, height, fps, duration),
                                  capture_output=True, encoding='utf-8')
            if proc.returncode:
                raise ValueError('FFmpeg 导出失败：' + proc.stderr.strip())
            observed = media._probe(output)
            if set(observed['streams']) != {'audio', 'video'} or abs(observed['duration_ms'] - duration) > max(80, 2000 / fps):
                raise ValueError('导出文件的音视频流或实测时长与剪辑表不符')
            if any(media._digest(path) != assets[key]['sha256'] for key, path in files.items()):
                raise ValueError('渲染期间输入素材已变化，请重新核对')
            sha = media._digest(output)
            (ready / '导出记录.yaml').write_bytes(project._record_bytes({'basis': basis, 'sha256': sha, **observed}))
            ready.rename(folder)
        return result(sha)
