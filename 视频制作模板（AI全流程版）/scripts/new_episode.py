#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
new_episode.py — 新建一集
用法: python new_episode.py <项目路径> 第02集 [--title 标题]
动作:
  1. 从模板 _集模板/ 复制集内结构到 02_执行/{集数}/（占位符 第XX集 → 实际集数）
  2. 更新 01_内容/剧集总览/剧集总览.yaml 增加该集条目
集模板源：模板 02_执行/_集模板/（工具层在模板，项目不复制）
退出码: 0=成功, 1=失败
"""
import os, sys, shutil, argparse, re

from _common import create_episode_dirs

# 工具层定位：脚本位于 <模板>/scripts/，模板根 = scripts/..
TEMPLATE_DIR = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))

def main():
    ap = argparse.ArgumentParser(description='新建一集')
    ap.add_argument('project', help='项目路径')
    ap.add_argument('episode', help='集数（如 第02集）')
    ap.add_argument('--title', default=None, help='集标题')
    args = ap.parse_args()

    proj = os.path.abspath(args.project)
    ep_dir = os.path.join(proj, '02_执行', args.episode)
    if os.path.exists(ep_dir):
        print(f'[错误] 集目录已存在: {ep_dir}')
        return 1

    # 集模板源：优先项目内（standalone 自包含），否则模板（轻量项目）
    tpl = os.path.join(proj, '02_执行', '_集模板')
    if not os.path.exists(tpl):
        tpl = os.path.join(TEMPLATE_DIR, '02_执行', '_集模板')
    if not os.path.exists(tpl):
        print(f'[错误] 未找到集模板（项目或模板均无）: {tpl}')
        return 1
    create_episode_dirs(ep_dir)
    copied = []
    for root, dirs, files in os.walk(tpl):
        rel = os.path.relpath(root, tpl)
        dst = ep_dir if rel == '.' else os.path.join(ep_dir, rel)
        os.makedirs(dst, exist_ok=True)
        for f in files:
            if f.endswith(('.yaml', '.yml')):
                shutil.copy2(os.path.join(root, f), os.path.join(dst, f))
                copied.append(os.path.join(dst, f))

    # 占位符替换：第XX集 → 实际集数（状态/成片记录/复盘中的 id、title、文件路径）
    n_repl = 0
    for f in copied:
        with open(f, encoding='utf-8') as fh:
            c = fh.read()
        if '第XX集' in c:
            c = c.replace('第XX集', args.episode)
            with open(f, 'w', encoding='utf-8') as fh:
                fh.write(c)
            n_repl += c.count(args.episode)
    print(f'[OK] 已创建 {args.episode} 目录: {ep_dir}')
    if n_repl:
        print(f'[OK] 占位符「第XX集」已替换为「{args.episode}」（{len(copied)} 个文件）')

    # 更新剧集总览：在 episodes: 块末尾插入（文件尾直接追加会在 episodes 非末键时产生非法 YAML）
    overview = os.path.join(proj, '01_内容', '剧集总览', '剧集总览.yaml')
    if os.path.exists(overview):
        import re as _re
        with open(overview, encoding='utf-8') as f:
            lines = f.read().splitlines()
        if any(_re.search(r'episode\s*:\s*%s\s*$' % _re.escape(args.episode), ln) for ln in lines):
            print(f'[提示] 剧集总览已包含 {args.episode}，跳过登记')
        else:
            idx = None
            for i, ln in enumerate(lines):
                if _re.match(r'^episodes\s*:', ln):
                    idx = i
                    break
            if idx is None:
                lines.append('episodes:')
                idx = len(lines) - 1
            # 定位 episodes 块末尾（下一个顶层键或 EOF 前最后一行块内容）
            j = idx + 1
            last_item = idx
            while j < len(lines):
                s = lines[j]
                if s.strip() and not s[0].isspace() and not s.lstrip().startswith('#'):
                    break  # 下一顶层键
                if s.strip():
                    last_item = j
                j += 1
            entry = [
                f'  - episode: {args.episode}',
                f'    title: {args.title or "（填写标题）"}',
                '    synopsis: （一句话梗概）',
                '    status: 待策划',
                '    depends_on: []',
                '    milestones: []',
            ]
            lines[last_item + 1:last_item + 1] = entry
            with open(overview, 'w', encoding='utf-8') as f:
                f.write('\n'.join(lines) + '\n')
            print(f'[OK] 剧集总览已追加 {args.episode}（episodes 块内插入）')
    return 0

if __name__ == '__main__':
    sys.exit(main())
