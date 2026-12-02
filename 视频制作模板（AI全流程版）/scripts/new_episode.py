#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从项目或模板的 _集模板 建立一集，并在剧集总览中登记。"""
import argparse
import os
from pathlib import Path
import shutil
import sys
import tempfile
import textwrap

from _common import create_episode_dirs, file_lock, yaml_or_exit

TEMPLATE_DIR = Path(__file__).resolve().parent.parent


def updated_overview(text, episode, title, yaml):
    """按 YAML 结构定位 episodes，在原文内追加，保留其余字段、注释和换行。"""
    data = yaml.safe_load(text)
    if not isinstance(data, dict):
        raise ValueError('剧集总览须为 YAML 映射')
    episodes = data.get('episodes')
    if episodes is None:
        episodes = []
    if not isinstance(episodes, list) or not all(isinstance(row, dict) for row in episodes):
        raise ValueError('剧集总览 episodes 须为分集条目列表')
    existing = [row for row in episodes if row.get('episode') == episode]
    if len(existing) > 1:
        raise ValueError(f'剧集总览有重复的 {episode} 登记')
    if existing:
        return text, existing[0].get('title') or title

    entry = dict(episode=episode, title=title, synopsis='（一句话梗概）',
                 status='待策划', depends_on=[], milestones=[])
    expected = dict(data, episodes=[*episodes, entry])
    tree = yaml.compose(text)
    nodes = [value for key, value in tree.value if key.value == 'episodes']
    if len(nodes) > 1:
        raise ValueError('剧集总览的 episodes 键重复')
    newline = '\r\n' if '\r\n' in text else '\n'
    dump = dict(allow_unicode=True, sort_keys=False, width=sys.maxsize, line_break=newline)
    if nodes and isinstance(nodes[0], yaml.SequenceNode) and not nodes[0].flow_style:
        node = nodes[0]
        idx = node.end_mark.index
        block = yaml.safe_dump([entry], **dump)
        block = textwrap.indent(block, ' ' * node.start_mark.column)
        if idx and text[idx - 1] not in '\r\n':
            block = newline + block
        updated = text[:idx] + block + text[idx:]
    elif nodes and isinstance(nodes[0], yaml.SequenceNode):
        # 在流式列表的收括号前插入。既有元素可跨行、有注释或尾逗号。
        node = nodes[0]
        idx = node.end_mark.index - 1
        seq_tokens = list(yaml.scan(text[node.start_mark.index:node.end_mark.index]))
        separator = ', ' if episodes and not isinstance(seq_tokens[-3], yaml.FlowEntryToken) else ''
        literal = yaml.safe_dump(entry, default_flow_style=True, **dump).strip()
        updated = text[:idx] + separator + literal + text[idx:]
    elif nodes:
        node = nodes[0]
        literal = yaml.safe_dump([entry], default_flow_style=True, **dump).strip()
        updated = text[:node.start_mark.index] + ' ' + literal + text[node.end_mark.index:]
    elif not tree.flow_style:
        idx = tree.end_mark.index
        block = yaml.safe_dump({'episodes': [entry]}, **dump)
        updated = text[:idx] + newline + block + text[idx:]
    else:
        updated = yaml.safe_dump(expected, **dump)
    # 别名、合并等少见结构可能影响其他字段；以数据等价性保护原总览。
    try:
        exact = yaml.safe_load(updated) == expected
    except yaml.YAMLError:
        exact = False
    if not exact:
        updated = yaml.safe_dump(expected, **dump)
    if yaml.safe_load(updated) != expected:
        raise ValueError('写入校验失败，剧集总览未更改')
    return updated, title


def prepare_episode(template, dest, episode, title, yaml):
    create_episode_dirs(dest)
    for path in template.rglob('*'):
        target = dest / path.relative_to(template)
        if path.is_dir():
            target.mkdir(exist_ok=True)
        elif path.suffix in ('.yaml', '.yml'):
            source = path.read_bytes().decode('utf-8')
            # 替换 YAML 字符串实际值，不把用户输入拼接成 YAML 语法。
            changes = []
            for token in yaml.scan(source):
                if not isinstance(token, yaml.ScalarToken):
                    continue
                value = token.value.replace('第XX集', episode)
                if path.name == '状态.yaml' and token.value == '（填写标题）':
                    value = title
                if value != token.value:
                    quoted = yaml.safe_dump(value, default_style='"', allow_unicode=True,
                                            width=sys.maxsize).strip()
                    changes.append((token.start_mark.index, token.end_mark.index, quoted))
            for start, end, replacement in reversed(changes):
                source = source[:start] + replacement + source[end:]
            yaml.safe_load(source)
            target.write_bytes(source.encode('utf-8'))


def create_episode(project, episode, title, yaml):
    if (not episode or episode.startswith(('.', '_')) or '/' in episode or '\\' in episode
            or os.path.splitdrive(episode)[0]):
        raise ValueError('集号须为单个集目录名，如 第02集')
    overview = project / '01_内容/剧集总览/剧集总览.yaml'
    exec_root = project / '02_执行'
    if not overview.is_file() or not exec_root.is_dir():
        raise ValueError('项目缺少剧集总览或执行目录，请先初始化项目')
    template = exec_root / '_集模板'
    if not template.is_dir():
        template = TEMPLATE_DIR / '02_执行/_集模板'
    if not template.is_dir():
        raise ValueError('未找到集模板')
    dest = exec_root / episode
    with file_lock(overview.parent / '.new_episode.lock'):
        if os.path.lexists(dest):
            raise ValueError(f'集目录已存在: {dest}')
        original = overview.read_bytes()
        text = original.decode('utf-8')
        updated, actual_title = updated_overview(text, episode, title, yaml)
        with tempfile.TemporaryDirectory(dir=exec_root, prefix='_新集-') as ep_tmp, \
                tempfile.TemporaryDirectory(dir=overview.parent, prefix='.总览-') as ov_tmp:
            staged_ep = Path(ep_tmp) / episode
            prepare_episode(template, staged_ep, episode, actual_title, yaml)
            staged_overview = Path(ov_tmp) / 'new.yaml'
            backup = Path(ov_tmp) / 'old.yaml'
            if overview.read_bytes() != original:
                raise ValueError('准备新集时总览已被其他程序修改，请重试')
            if updated != text:
                shutil.copy2(overview, backup)
                shutil.copy2(overview, staged_overview)
                staged_overview.write_bytes(updated.encode('utf-8'))
                os.replace(staged_overview, overview)
            # 先登记后发布目录。中途进程退出后，重试可以沿用预登记条目。
            try:
                os.rename(staged_ep, dest)
            except OSError:
                if updated != text:
                    os.replace(backup, overview)
                raise
    print(f'[OK] {episode} 已建立并登记: {dest}')


def main():
    parser = argparse.ArgumentParser(description='新建一集')
    parser.add_argument('project', help='项目路径')
    parser.add_argument('episode', help='集数（如 第02集）')
    parser.add_argument('--title', default='（填写标题）', help='集标题')
    args = parser.parse_args()
    yaml = yaml_or_exit()
    try:
        create_episode(Path(args.project).resolve(), args.episode, args.title, yaml)
    except (OSError, ValueError, yaml.YAMLError) as exc:
        print(f'[错误] {exc}')
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
