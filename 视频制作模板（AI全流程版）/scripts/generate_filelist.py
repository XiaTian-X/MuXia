#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
generate_filelist.py — 从状态.yaml 生成 FFmpeg concat 列表（S4 拼接自动化）
用法: python generate_filelist.py <项目路径> [--episode 第01集] [--output filelist.txt] [--latest]
动作:
  1. 读 状态.yaml shots：取 video 状态为「已通过」且文件存在的镜头
  2. 按分镜 id 顺序（镜头01、镜头02…）生成 FFmpeg concat 列表
  3. 默认将 filelist.txt 写入项目的本集目录。
拼接与混音命令见模板 examples/04_成片与发布.md。
"""
import os, sys, argparse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _common import EpisodeMedia, load_y, find_episode_dir  # noqa: E402

def shot_key(sid):
    """镜头01 → 数字排序键"""
    import re
    m = re.search(r'(\d+)', sid or '')
    return int(m.group(1)) if m else 0


def main():
    ap = argparse.ArgumentParser(description='从状态生成 concat filelist')
    ap.add_argument('project', help='项目路径')
    ap.add_argument('--episode', default=None, help='集数（默认第一个非模板集）')
    ap.add_argument('--output', default=None, help='输出路径（默认 {集目录}/filelist.txt）')
    ap.add_argument('--latest', action='store_true', help='仅对未登记文件的已通过镜头，按完整镜头号选最新一代 _OK 文件')
    args = ap.parse_args()

    proj = os.path.abspath(args.project)
    ep = find_episode_dir(proj, args.episode)
    if not ep:
        print('[错误] 未找到集目录'); return 1
    st_path = os.path.join(ep, '状态.yaml')
    if not os.path.exists(st_path):
        print(f'[错误] 未找到状态: {st_path}'); return 1
    st = load_y(st_path)
    shots = sorted(st.get('shots', []), key=lambda s: shot_key(s.get('id')))

    media = EpisodeMedia(ep)
    timeline = load_y(os.path.join(ep, '时间轴.yaml'), missing_ok=True) or {}
    items = {s.get('shot') or s.get('shot_id'): s for s in timeline.get('shots') or []}
    lines, missing, unresolved = [], [], []
    for shot in shots:
        sid = shot.get('id')
        video = shot.get('video') or {}
        if video.get('status') != '已通过':
            missing.append(f'{sid}（状态={video.get("status")}）')
            continue
        try:
            chosen = media.filelist_video(sid, args.latest, items.get(sid))
            if not chosen or not os.path.isfile(chosen):
                raise ValueError(f'{sid} 缺少已采用的源文件：{chosen or "尚未登记"}')
        except ValueError as exc:
            unresolved.append(str(exc))
            continue
        escaped = os.path.abspath(chosen).replace(os.sep, '/').replace("'", "'\\''")
        lines.append(f"file '{escaped}'")

    if unresolved:
        for message in unresolved:
            print(f'[错误] {message}')
        return 1

    if not lines:
        print('[错误] 没有已通过的视频镜头可拼接（检查 状态.yaml shots[].video.status）')
        for m in missing:
            print(f'  - 未就绪 {m}')
        return 1

    out = args.output or os.path.join(ep, 'filelist.txt')
    with open(out, 'w', encoding='utf-8', newline='') as f:
        f.write('\n'.join(lines) + '\n')
    print(f'✅ 已生成 {out}（{len(lines)} 个镜头）')
    if missing:
        print(f'[提示] {len(missing)} 个镜头未就绪（跳过）：')
        for m in missing:
            print(f'  - {m}')
    print()
    print(f'拼接输入清单：{os.path.abspath(out)}')
    print(f'拼接中间视频保存到本集目录：{os.path.join(ep, "成片", "_work", "video_concat.mp4")}')
    print('创建工作目录及运行 FFmpeg 的命令见模板 examples/04_成片与发布.md。')
    return 0

if __name__ == '__main__':
    sys.exit(main())
