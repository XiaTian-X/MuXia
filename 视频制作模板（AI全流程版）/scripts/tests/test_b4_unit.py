#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""B4 感知哈希工具单元测试（_common.perceptual_hash / hamming_distance / image_consistency_suspect）

回归用途：验证 B4「关键帧 vs 角色参考图」粗判的底层哈希工具行为正确——
  同图距离0、轻噪声距离小（不存疑）、结构反相距离大（存疑）、读图失败优雅降级。
依赖：**Pillow（可选）**。未安装则整脚本 SKIP（exit 0），不视为失败——与模板「Pillow 可选、缺则降级」原则一致。
路径自适配：SCRIPTS 由 __file__ 推导，子进程用 sys.executable，可在任意检出位置运行。
"""
import os, sys, tempfile, random

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.dirname(TESTS_DIR)          # scripts/tests/ → scripts/
sys.path.insert(0, SCRIPTS)

try:
    from PIL import Image
except ImportError:
    print('=== B4 单元测试 === [SKIP] 未安装 Pillow（可选依赖）→ 跳过；安装：pip install Pillow')
    sys.exit(0)

from _common import perceptual_hash, hamming_distance, image_consistency_suspect, PHASH_SUSPECT_THRESHOLD

tmp = tempfile.mkdtemp(prefix="b4unit_")

def save(img, name):
    p = os.path.join(tmp, name)
    img.save(p)
    return p

# A: 纯灰底 + 一个亮方块（模拟"角色"）
a = Image.new('L', (128, 128), 60)
for x in range(40, 90):
    for y in range(40, 90):
        a.putpixel((x, y), 220)
pA = save(a.convert('RGB'), 'A.png')

# A2: A 的轻微噪声版（应距离很小）
random.seed(1)
a2 = a.copy()
for _ in range(300):
    x, y = random.randrange(128), random.randrange(128)
    a2.putpixel((x, y), min(255, a2.getpixel((x, y)) + random.choice([-8, 8])))
pA2 = save(a2.convert('RGB'), 'A2.png')

# B: A 的结构反相版（亮方块↔暗背景互换）——与 A 差异极大（实测 dHash≈47+，远超阈值）
b = Image.new('L', (128, 128), 220)
for x in range(40, 90):
    for y in range(40, 90):
        b.putpixel((x, y), 30)
pB = save(b.convert('RGB'), 'B.png')

print('=== B4 单元测试 ===')
hA = perceptual_hash(pA)
hA_copy = perceptual_hash(pA)
hA2 = perceptual_hash(pA2)
hB = perceptual_hash(pB)

print(f'perceptual_hash(A) = {hA} (type={type(hA).__name__})')
assert hA is not None, 'FAIL: 哈希不应为 None（Pillow 已装）'

d_same = hamming_distance(hA, hA_copy)
d_noise = hamming_distance(hA, hA2)
d_diff = hamming_distance(hA, hB)
print(f'同图距离       A vs A  = {d_same}  (期望 0)')
print(f'轻噪声距离     A vs A2 = {d_noise}  (期望 小, <阈值{PHASH_SUSPECT_THRESHOLD})')
print(f'异图距离       A vs B  = {d_diff}  (期望 大, >阈值{PHASH_SUSPECT_THRESHOLD})')
assert d_same == 0, f'FAIL: 同图距离应为0，实得 {d_same}'
assert d_noise < PHASH_SUSPECT_THRESHOLD, f'FAIL: 轻噪声应小于阈值，实得 {d_noise}'
assert d_diff > PHASH_SUSPECT_THRESHOLD, f'FAIL: 异图应大于阈值，实得 {d_diff}'

# image_consistency_suspect：一致 vs 存疑
s1, dist1, r1 = image_consistency_suspect(pA, pA2)
s2, dist2, r2 = image_consistency_suspect(pA, pB)
print(f'consistency(A, A2) -> suspect={s1}, dist={dist1}, reason={r1}  (期望 suspect=False)')
print(f'consistency(A, B)  -> suspect={s2}, dist={dist2}, reason={r2}  (期望 suspect=True)')
assert s1 is False, f'FAIL: 轻噪声不应存疑，实得 {s1}'
assert s2 is True, f'FAIL: 异图应存疑，实得 {s2}'

# 读图失败降级（不存在的路径）→ (False, None, 'skip...')
s3, dist3, r3 = image_consistency_suspect(pA, os.path.join(tmp, '不存在.png'))
print(f'consistency(A, 不存在) -> suspect={s3}, dist={dist3}, reason={r3}  (期望 降级 False/None)')
assert s3 is False and dist3 is None, f'FAIL: 读图失败应降级 (False,None)，实得 {(s3,dist3)}'

print()
print('✅ B4 单元测试全部通过')
