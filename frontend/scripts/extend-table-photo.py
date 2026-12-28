#!/usr/bin/env python3
# 0127: 把牌桌照片往外延伸(左右各 640px、底下 384px),生成 src/pics/game-table-wide.jpg。
# 用法(在 frontend 目录): python scripts/extend-table-photo.py src/pics/game-table.jpg src/pics/game-table-wide.jpg
# 需要: pip install opencv-python numpy
# 换了 game-table.jpg 就重跑一次;OX / EB 改了的话,components/table/TableScene.tsx 里的常量要一起改。
"""Extend game-table.jpg outward: synthetic wood planks + matched lighting, crossfaded into the photo."""
import sys
import cv2
import numpy as np

src, dst = sys.argv[1], sys.argv[2]
OX, EB = 640, 384  # extra px left/right, extra px at the bottom
img = cv2.imread(src).astype(np.float32)  # BGR
H, W = img.shape[:2]
NW, NH = W + 2 * OX, H + EB
rng = np.random.default_rng(7)

# ── floor colour stats from a clean floor patch (between the bottom chairs) ──
patch = img[905:1024, 445:640]
lum = patch.mean(axis=2)
base = np.median(patch.reshape(-1, 3), axis=0)  # typical plank colour
print("floor base BGR", base.round(1))

# ── plank seams: line up with the photo's planks along its bottom edge ──
band = img[960:1024, :].mean(axis=(0, 2))
band_s = cv2.GaussianBlur(band.reshape(1, -1), (0, 0), 2).ravel()
trend = cv2.GaussianBlur(band.reshape(1, -1), (0, 0), 25).ravel()
d = band_s - trend
seams = [x for x in range(3, W - 3) if d[x] < -4 and d[x] == d[x - 3:x + 4].min()]
# keep a regular spacing estimate
gaps = np.diff(seams)
pitch = float(np.median(gaps[(gaps > 25) & (gaps < 70)])) if len(gaps) else 43.0
print("seams found", len(seams), "pitch", pitch)
xs = [s + OX for s in seams]
# extend seams left/right with jittered pitch
x = (xs[0] if xs else OX) - pitch
while x > -pitch:
    xs.insert(0, x); x -= pitch * rng.uniform(0.9, 1.1)
x = (xs[-1] if xs else OX + W) + pitch
while x < NW + pitch:
    xs.append(x); x += pitch * rng.uniform(0.9, 1.1)
xs = sorted(xs)

# ── synthetic floor ──
floor = np.zeros((NH, NW, 3), np.float32)
grain_noise = rng.normal(0, 1, (NH // 4 + 1, NW // 1)).astype(np.float32)
grain = cv2.resize(grain_noise, (NW, NH), interpolation=cv2.INTER_CUBIC)
grain = cv2.GaussianBlur(grain, (0, 0), sigmaX=1.2, sigmaY=18)
grain = grain / (grain.std() + 1e-6)
fine = cv2.GaussianBlur(rng.normal(0, 1, (NH, NW)).astype(np.float32), (0, 0), sigmaX=0.6, sigmaY=4)
fine = fine / (fine.std() + 1e-6)
for a, b in zip(xs[:-1], xs[1:]):
    a0, b0 = int(max(0, round(a))), int(min(NW, round(b)))
    if b0 <= a0:
        continue
    tone = rng.normal(1.0, 0.09)
    tint = np.array([rng.normal(1, 0.03), rng.normal(1, 0.025), 1.0], np.float32)
    floor[:, a0:b0] = base * tone * tint
    # occasional board end joint
    for _ in range(int(rng.integers(0, 3))):
        yj = int(rng.integers(0, NH))
        floor[max(0, yj - 1):yj + 2, a0:b0] *= 0.55
floor *= (1 + 0.075 * grain[..., None] + 0.03 * fine[..., None])
# seams: thin dark lines, softened
seam_mask = np.zeros((NH, NW), np.float32)
for s in xs:
    si = int(round(s))
    if 0 <= si < NW:
        seam_mask[:, max(0, si - 1):si + 1] = 1
seam_mask = cv2.GaussianBlur(seam_mask, (0, 0), 0.9)
floor *= (1 - 0.55 * seam_mask[..., None])

# ── lighting: warm pool over the table, falling into darkness outward ──
yy, xx = np.mgrid[0:NH, 0:NW].astype(np.float32)
cx, cy = OX + W * 0.5, H * 0.47
rx, ry = W * 0.62, H * 0.66
r = np.sqrt(((xx - cx) / rx) ** 2 + ((yy - cy) / ry) ** 2)
light = np.clip(1.05 - 0.55 * (r - 0.7), 0.12, 1.0) ** 1.6
floor *= light[..., None]

# ── match low-frequency colour to the photo: sample a heavily blurred photo at the nearest border point ──
_pm = np.zeros((H, W), np.float32)
cv2.ellipse(_pm, (70, 990), (190, 165), 0, 0, 360, 1, -1)
_pm = cv2.GaussianBlur(_pm, (0, 0), 20)[..., None]
_floor_tone = img[905:1024, 445:640].reshape(-1, 3).mean(axis=0)
E = cv2.GaussianBlur(img * (1 - _pm) + _floor_tone * _pm, (0, 0), 70)
nx = np.clip(xx - OX, 0, W - 1).astype(np.int32)
ny = np.clip(yy, 0, H - 1).astype(np.int32)
target = E[ny, nx]
F = cv2.GaussianBlur(floor, (0, 0), 70)
ratio = np.clip(target / np.maximum(F, 1), 0.55, 1.8)
dx = np.maximum(OX - xx, xx - (OX + W - 1))
dy = yy - (H - 1)
dout = np.sqrt(np.maximum(dx, 0) ** 2 + np.maximum(dy, 0) ** 2)  # 0 inside the photo
w = np.exp(-dout / 260.0)[..., None]
canvas = floor * (1 + (ratio - 1) * w)

# ── paste the photo, crossfading a thin outer band into the synthetic floor ──
FS, FB = 40, 56
m = np.ones((H, W), np.float32)
m[:, :FS] *= np.linspace(0, 1, FS, dtype=np.float32)[None, :]
m[:, -FS:] *= np.linspace(1, 0, FS, dtype=np.float32)[None, :]
m[-FB:, :] *= np.linspace(1, 0, FB, dtype=np.float32)[:, None]
m = m ** 0.8
# the potted plant in the bottom-left corner sits below the part the table box shows: replace it with floor
pm = np.zeros((H, W), np.float32)
cv2.ellipse(pm, (70, 990), (175, 150), 0, 0, 360, 1, -1)
pm = cv2.GaussianBlur(pm, (0, 0), 22)
m = m * (1 - pm)
m = m[..., None]
region = canvas[0:H, OX:OX + W]
canvas[0:H, OX:OX + W] = img * m + region * (1 - m)

# ── one smooth vignette straddling the seam: photo edges dim a little, the extension falls into darkness ──
din = np.minimum.reduce([xx - OX, (OX + W - 1) - xx, (H - 1) - yy])  # >0 inside, distance to nearest edge
sd = np.where(dout > 0, dout, -np.clip(din, 0, None))  # signed distance (outside positive)
t = np.clip((sd + 140) / 900.0, 0, 1)
V = 1 - 0.72 * (t ** 1.15)
canvas *= V[..., None]
outside_d = dout

# ── farther away = softer + darker (keeps the eye on the table) ──
outside_d = np.maximum.reduce([OX - xx, xx - (OX + W - 1), yy - (H - 1), np.zeros_like(xx)])
blurred = cv2.GaussianBlur(canvas, (0, 0), 3.5)
bw = np.clip(outside_d / 260.0, 0, 1)[..., None]
canvas = canvas * (1 - bw) + blurred * bw
# film grain to match the photo
canvas += rng.normal(0, 2.0, canvas.shape).astype(np.float32) * (outside_d > 0)[..., None]

out = np.clip(canvas, 0, 255).astype(np.uint8)
cv2.imwrite(dst, out, [cv2.IMWRITE_JPEG_QUALITY, 88])
print("wrote", dst, out.shape)
