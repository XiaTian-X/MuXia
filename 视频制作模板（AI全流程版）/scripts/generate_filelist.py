#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
generate_filelist.py — 从状态.yaml 生成 FFmpeg concat 列表（S4 拼接自动化）
用法: python generate_filelist.py <项目路径> [--episode 第01集] [--output filelist.txt]
动作:
  1. 读 状态.yaml shots：取 video 状态为「已通过」且文件存在的镜头
  2. 按分镜 id 顺序（镜头01、镜头02…）生成 FFmpeg concat 列表
  3. 默认将 filelist.txt 写入项目的本集目录。
拼接与混音命令见模板 examples/04_成片与发布.md。
"""
import os, sys, argparse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _common import load_y, find_episode_dir  # noqa: E402

def shot_key(sid):
    """镜头01 → 数字排序键"""
    import re
    m = re.search(r'(\d+)', sid or '')
    return int(m.group(1)) if m else 0


def find_latest_version(ep, video_file):
    """同镜头多版本择优（借鉴 ArcReel 变体择优）：匹配 S{场景}_{镜头}_{代}_OK.mp4 取代次最大
    命名权威：S01_01_02_OK.mp4（第2代）；兼容无代次旧式 S01_01_OK.mp4（视为第 1 代）
    返回 (最新绝对路径, 代次号) 或 (None, 0)"""
    import glob
    import re
    d = os.path.dirname(video_file)
    base = os.path.basename(video_file)          # 如 S01_01_02_OK.mp4 或 S01_01_OK.mp4
    stem = base.rsplit('_OK', 1)[0]              # S01_01_02 / S01_01
    m = re.match(r'^(.*?_\d+)_(\d+)$', stem)     # 带代次：group(1)=S01_01（镜头级前缀）
    prefix = m.group(1) if m else stem           # 无代次：前缀即 S01_01
    if not prefix:
        return None, 0
    pattern = os.path.join(ep, d, prefix + '_*_OK.mp4')
    cands = [p for p in glob.glob(pattern) if os.path.isfile(p)]
    legacy = os.path.join(ep, d, prefix + '_OK.mp4')   # 无代次文件不匹配 *_* 模式，单独纳入
    if os.path.isfile(legacy) and legacy not in cands:
        cands.append(legacy)
    if not cands:
        return None, 0

    def gen(p):
        s = os.path.basename(p).rsplit('_OK', 1)[0]    # S01_01_02 / S01_01
        mm = re.match(r'^.*?_\d+_(\d+)$', s)
        return int(mm.group(1)) if mm else 1           # 无代次旧式视为第 1 代

    best = max(cands, key=gen)
    return best, gen(best)

def main():
    ap = argparse.ArgumentParser(description='从状态生成 concat filelist')
    ap.add_argument('project', help='项目路径')
    ap.add_argument('--episode', default=None, help='集数（默认第一个非模板集）')
    ap.add_argument('--output', default=None, help='输出路径（默认 {集目录}/filelist.txt）')
    ap.add_argument('--latest', action='store_true', help='多版本择优：同镜头存在 S01_01_02_OK.mp4 等多代文件时取最新代次')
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

    lines, missing = [], []
    for s in shots:
        video = (s.get('video') or {})
        f = video.get('file')
        ok = video.get('status') == '已通过' and f and os.path.exists(os.path.join(ep, f))
        if ok:
            chosen = os.path.join(ep, f)
            if args.latest:
                latest, gen = find_latest_version(ep, f)
                if latest and gen > 0:
                    if os.path.abspath(latest) != os.path.abspath(chosen):
                        print(f'  [择优] {s.get("id")}: 状态指向 {f} → 取最新代次 {os.path.relpath(latest, ep)}（第{gen}代）')
                    chosen = latest
            # ffmpeg concat 语法中反斜杠是转义符：Windows 绝对路径统一转正斜杠
            lines.append(f"file '{os.path.abspath(chosen).replace(chr(92), '/')}'")
        elif f:
            missing.append(f"{s.get('id')}: {f}（状态={video.get('status')}）")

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
