"""按作品和集读取工单原件，在本机显示逐行改稿差异。"""
import difflib
import hashlib
import re

from . import creative, media, project, prompts, views


def lines(before, after, left, right):
    return '\n'.join(difflib.unified_diff(before.splitlines(), after.splitlines(),
                                           fromfile=left, tofile=right, lineterm=''))


def _body(document, *, archived):
    # 工单摘要、逐句缓存标记和轮次由外层单独核对，正文以外的变化不伪装成改词。
    if archived:
        _, _, document = document.partition('\n')
        document = re.sub(r'\n阶段 04 · [^\n]+\n?\Z', '', document)
    if document.startswith('<!-- muxia-voice-lines '):
        _, _, document = document.partition('\n')
    return document.strip('\n')


def _saved(root, episode, kind, task, digest, history):
    voice = kind == 'voice'
    name = (views.voice_sheet_path(episode,task,digest) if voice
            else creative.sheet_path(episode,kind,task,digest))
    raw = views.source_file(root,name).read_bytes()
    if hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError('工单原件的摘要已改变，请核对原版')
    source = (views.voice_sheet_source(raw,episode,task) if voice
              else creative.sheet_source(raw,episode,kind,task))
    if any(a['sha256'] == digest and a['source_sha256'] != source for a in history):
        raise ValueError('工单的创作依据与采用记录不同')
    return _body(raw.decode(),archived=True), source


def compare(root, episode, kind, task, before=None, after=None):
    record = project.open_record(root,episode)
    history = media._origin_history(record,{'kind':kind,'task':task})
    if before is None:
        if not history:
            raise ValueError('本任务尚未采用，请用 --from-sha256 指定已导出的基础版本')
        before = history[-1]['sha256']
    left, old_source = _saved(root,episode,kind,task,before,history)
    if after is not None:
        right, new_source = _saved(root,episode,kind,task,after,history)
    else:
        if kind == 'voice':
            current = prompts.load_voice(root,episode,task_id=task)[task]
            rendered = prompts.render_voice(current)
            target = current['target']
            # 正式工单会隐藏过期的平台输入。仅在明确要求比较时显示供核对的草稿。
            if 'basis_sha256' in target and target['basis_sha256'] != current['basis_sha256']:
                rendered += ('\n待重新核对的平台草稿\n' + target['verified_against']
                             + '\n' + prompts._verbatim(target['prepared_text']))
        else:
            current = creative.load_tasks(root,episode,task_id=task,record=record)[task]
            if current['kind'] != kind:
                raise ValueError('当前稿的任务种类与指定工单不同')
            rendered = creative.render(current)
        right, new_source = _body(rendered,archived=False), current['source_sha256']
    diff = lines(left,right,before,after or '当前草稿')
    return {'episode':episode,'kind':kind,'task':task,'from_sha256':before,'to_sha256':after,
            'source_changed':old_source != new_source,'diff':diff}
