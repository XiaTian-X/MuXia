"""跨集审查隔离、重复开表和自定义判定表。全程使用临时目录。"""
import os
from pathlib import Path
import subprocess
import sys
import tempfile

import yaml

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
from _common import media_fingerprint
from pre_deliver_check import check_asset_fingerprint, check_gates, check_redlines, check_review_timeline


def write(path, value):
    path.write_text(yaml.safe_dump(value, allow_unicode=True, sort_keys=False), encoding='utf-8')


def read(path):
    return yaml.safe_load(path.read_text(encoding='utf-8'))


def cli(project, *args, code=0):
    result = subprocess.run([sys.executable, str(SCRIPTS / 'run_gate.py'), str(project), *args],
                            cwd=project, capture_output=True, text=True)
    assert result.returncode == code, (result.returncode, result.stdout, result.stderr)


with tempfile.TemporaryDirectory() as tmp:
    project = Path(tmp) / '两个普通分集'
    records = project / '05_审查/记录'
    records.mkdir(parents=True)
    first = project / '02_执行/第01集'
    second = first.with_name('第02集')
    for ep in (first, second):
        ep.mkdir(parents=True)
        write(ep / '状态.yaml', {'gates': {}})

    # 用另一个 Gate/集的签核、红线、指纹或日期都不能替代本集。
    reviewed = dict(review_completed=True, review_time='2020-03-04 12:00:00',
                    reviewer='human', review_type='human', review_note='核对了本集对应的镜头。')
    first_record = records / '第01集_G2.yaml'
    item = dict(id='G2-1', check='品牌', note='单独查看了本集镜头的关键帧', result='fail')
    write(first_record, dict(episode=first.name, gate='G2', items=[item],
                             asset_fingerprint={'02_执行/第01集/参考.png': {'size': 1, 'sha': '旧版'}},
                             **reviewed))
    assert any('G2 无本集' in msg for msg in check_gates(project, second))
    assert not check_redlines(project, second) and not check_asset_fingerprint(project, second)
    assert check_redlines(project, first) and check_asset_fingerprint(project, first)

    # 本集已登记的任意文件名。生成判定、填草稿、重开和 apply 走同一文件。
    custom = records / '周二策划.yaml'
    options = ('--episode', second.name, '--gate', 'G0', '--record', str(custom.relative_to(project)))
    cli(project, *options)
    draft = read(custom)
    draft['review_note'] = '针对本集任务表逐项检查后的策划记录。'
    for check in draft['items']:
        check.update(result='pass', note='任务.yaml 已标明本集的镜头制作安排')
    write(custom, draft)
    original = custom.read_bytes()
    cli(project, *options)
    assert custom.read_bytes() == original
    cli(project, *options, '--apply', '--reviewer', 'agent')
    signed = custom.read_bytes()
    cli(project, *options)
    assert custom.read_bytes() == signed
    assert not any('G0' in msg for msg in check_gates(project, second))
    # 同一文件不可被别集、别关或别的资产意外复用。
    for request in [('--episode', first.name, '--gate', 'G0'),
                    ('--episode', second.name, '--gate', 'G1'),
                    ('--episode', second.name, '--gate', 'G0', '--asset', '其他镜头')]:
        cli(project, *request, '--record', str(custom), code=1)
        assert custom.read_bytes() == signed
    status = read(second / '状态.yaml')
    assert status['gates']['G0']['records'] == [str(custom.relative_to(project))]
    custom.unlink()
    assert any('G0 已登记的判定表不存在' in msg for msg in check_gates(project, second))
    # 清除旧项目没有的路径引用后，只接受本集汇总中明确对应 G0 的签核条目。
    status['gates']['G0']['records'] = []
    status['gates']['G0'].pop('active_records', None)
    write(second / '状态.yaml', status)
    assert not any('G0' in msg for msg in check_gates(project, second))
    assert any('G2 无本集' in msg for msg in check_gates(project, second))

    # 常规判定表也须保留本来内容；空表不能用汇总或别集签核填补。
    normal = records / '第02集_G0.yaml'
    cli(project, '--episode', second.name, '--gate', 'G0')
    normal.write_bytes(b'')
    cli(project, '--episode', second.name, '--gate', 'G0', code=1)
    assert normal.read_bytes() == b''
    assert any('G0 判定表为空' in msg for msg in check_gates(project, second))
    write(normal, dict(episode=first.name, gate='G0', items=[item], **reviewed))
    assert any('G0 判定表所属集' in msg for msg in check_gates(project, second))

    # 新一代关键帧晚于本集 G2、早于第01集的审查和本集其他关，仍只报第02集 G2。
    media = second / '资产/关键帧/镜头01.png'
    media.parent.mkdir(parents=True)
    media.write_bytes(b'fixture')
    os.utime(media, (1700000000, 1700000000))
    frame = records / '第02集_G2.yaml'
    write(frame, dict(episode=second.name, gate='G2', items=[dict(item, result='pass')],
                      asset_fingerprint=media_fingerprint([str(media)], base=str(project)), **reviewed))
    for target, ep, gate in [(first_record, first, 'G2'), (normal, second, 'G0')]:
        write(target, dict(episode=ep.name, gate=gate, items=[dict(item, result='pass')],
                           **dict(reviewed, review_time='2025-01-01 12:00:00')))
    assert any('G2 审查时间早于' in msg for msg in check_review_timeline(project, second))
    assert not check_asset_fingerprint(project, second)
    media.write_bytes(b'new frame')
    assert check_asset_fingerprint(project, second)
    assert not check_asset_fingerprint(project, first)

    # 逐张检查再整批签核；历史判定表保留，但不能替代本轮签核或污染其他图片。
    third = first.with_name('第03集')
    frame_dir = third / '资产/关键帧'
    frame_dir.mkdir(parents=True)
    write(third / '状态.yaml', {'gates': {}})
    pictures = [frame_dir / f'关键帧{i}.png' for i in (1, 2)]
    for i, pic in enumerate(pictures):
        pic.write_bytes(f'frame {i}'.encode())

    def sign_frames(asset=None, record=None):
        opts = ['--episode', third.name, '--gate', 'G2']
        if asset:
            opts += ['--asset', str(asset.relative_to(third))]
        if record:
            opts += ['--record', str(record)]
        cli(project, *opts)
        if record is None:
            candidates = [f for f in records.glob('第03集_G2*.yaml')
                          if read(f).get('asset') == (str(asset.relative_to(third)) if asset else None)]
            assert len(candidates) == 1
            record = candidates[0]
        form = read(record)
        form['review_note'] = '检查本次指定的关键帧画面并核对分镜与场景基准。'
        for row in form['items']:
            row.update(result='pass', note='已逐项比对分镜.yaml 与本批关键帧画面的构图。')
        write(record, form)
        cli(project, *opts, '--apply', '--reviewer', 'human')
        return record

    first_form = sign_frames(pictures[0])
    assert set(read(first_form)['asset_fingerprint']) == {pictures[0].relative_to(project).as_posix()}
    assert read(third / '状态.yaml')['gates']['G2']['status'] == '执行中'
    assert any('G2 仅有单资产' in msg for msg in check_gates(project, third))
    pictures[1].write_bytes(b'revised frame two')
    assert not check_asset_fingerprint(project, third)
    second_form = sign_frames(pictures[1])
    assert second_form != first_form
    assert not check_asset_fingerprint(project, third)
    assert any('G2 仅有单资产' in msg for msg in check_gates(project, third))
    pictures[0].write_bytes(b'revised frame one')
    assert check_asset_fingerprint(project, third)
    sign_frames(pictures[0], records / '复核第一张.yaml')
    assert first_form.exists() and not check_asset_fingerprint(project, third)

    batch_form = sign_frames()
    assert read(third / '状态.yaml')['gates']['G2']['status'] == '通过'
    assert not any('G2' in msg for msg in check_gates(project, third))
    assert len(read(batch_form)['asset_fingerprint']) == 2
    extra = frame_dir / '新增关键帧.png'
    extra.write_bytes(b'another frame')
    os.utime(extra, (1600000000, 1600000000))
    assert any('G2 新增媒体' in msg for msg in check_review_timeline(project, third))
    sign_frames()
    assert not any('G2' in msg for msg in check_review_timeline(project, third))

    # 老版的单资产标记即使误存全目录指纹且总状态为通过，也只代表签过的那一张。
    old = read(first_form)
    old.pop('asset_key')
    old.pop('review_scope')
    old['asset_fingerprint'] = media_fingerprint([str(p) for p in pictures], base=str(project))
    write(first_form, old)
    write(third / '状态.yaml', {'gates': {'G2': {'status': '通过', 'records': [str(first_form)]}}})
    pictures[1].write_bytes(b'unrelated later change')
    assert not check_asset_fingerprint(project, third)
    assert any('G2 仅有单资产' in msg for msg in check_gates(project, third))

print('双集隔离、判定表续审、单资产复核和整批签核回归通过')
