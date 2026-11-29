#!/usr/bin/env python3
"""OMNI_VIDEO_ANIME4K_V1 reference: runs Anime4K's Upscale CNN x2 (S, M) in numpy straight from the upstream .glsl files
(its own parser: mat4 literals are column-major, go_/g_ macros, clamp-to-edge, Depth-to-Space, MAIN bilinear at the 2x
position) on the Y plane test_video_a4k.cpp wrote, and compares with the GPU results (green byte, grey picture).
usage: test_video_a4k_ref.py <dir> <S.glsl> <M.glsl> [w h]"""
import re, sys
import numpy as np

d, sG, mG = sys.argv[1:4]
W, H = (int(sys.argv[4]), int(sys.argv[5])) if len(sys.argv) > 5 else (160, 96)


def passes(path):
    out, cur = [], None
    for ln in open(path).read().split('\n'):
        if ln.startswith('//!DESC'): cur = {'desc': ln, 'binds': [], 'save': None, 'defs': {}, 'terms': [], 'bias': None}; out.append(cur)
        elif cur is None: continue
        elif ln.startswith('//!BIND'): cur['binds'].append(ln.split()[1])
        elif ln.startswith('//!SAVE'): cur['save'] = ln.split()[1]
        elif ln.startswith('#define'):
            m = re.match(r'#define (go?_\d+)(?:\(x_off, y_off\))? \((.*)\)$', ln); assert m, ln
            body = m.group(2)
            neg = body.startswith('max(-')
            name = re.search(r'(\w+)_tex', body).group(1)
            relu = body.startswith('max(')
            cur['defs'][m.group(1)] = (name, neg, relu)
        else:
            s = ln.strip()
            m = re.match(r'(?:vec4 result =|result \+=) mat4\(([^)]*)\) \* (go?_\d+)(?:\(([-0-9.]+), ([-0-9.]+)\))?;$', s)
            if m:
                vals = np.array([float(x) for x in m.group(1).split(',')]).reshape(4, 4).T   # column-major
                dx, dy = (float(m.group(3)), float(m.group(4))) if m.group(3) else (0.0, 0.0)
                cur['terms'].append((vals, m.group(2), int(dx), int(dy))); continue
            m = re.match(r'result \+= vec4\(([^)]*)\);$', s)
            if m: cur['bias'] = np.array([float(x) for x in m.group(1).split(',')])
    return out


def shift(t, dx, dy):   # t[y, x, c] sampled at (x + dx, y + dy), clamp to edge
    ys = np.clip(np.arange(H) + dy, 0, H - 1); xs = np.clip(np.arange(W) + dx, 0, W - 1)
    return t[ys][:, xs]


def run(path, main):
    tensors = {'MAIN': main}
    ps = passes(path)
    for p in ps:
        if 'Depth-to-Space' in p['desc']: continue
        acc = np.zeros((H, W, 4)) + p['bias']
        for m4, g, dx, dy in p['terms']:
            name, neg, relu = p['defs'][g]
            v = shift(tensors[name], dx, dy)
            if relu: v = np.maximum(-v if neg else v, 0.0)
            acc += v @ m4.T
        tensors[p['save']] = acc
    return tensors['conv2d_last_tf']


y = np.fromfile(d + '/a4k-y.raw', np.uint8).reshape(H, W).astype(float)
one = np.fromfile(d + '/a4k-1to1.raw', np.uint8).reshape(H, W).astype(float)
yy = np.clip((y - 16.0) / 219.0, 0, 1)
assert np.abs(np.round(yy * 255) - one).max() <= 1, 'the 1:1 output is not (Y - 16) / 219'
main = np.zeros((H, W, 4)); main[..., 0] = main[..., 1] = main[..., 2] = yy
# MAIN bilinear at the 2x position
X, Y = np.meshgrid(np.arange(2 * W), np.arange(2 * H))
px, py = (X + 0.5) / 2 - 0.5, (Y + 0.5) / 2 - 0.5
x0, y0 = np.floor(px).astype(int), np.floor(py).astype(int); fx, fy = px - x0, py - y0
def at(a, xx, yy_): return a[np.clip(yy_, 0, H - 1), np.clip(xx, 0, W - 1)]
mainUp = (at(yy, x0, y0) * (1 - fx) + at(yy, x0 + 1, y0) * fx) * (1 - fy) + (at(yy, x0, y0 + 1) * (1 - fx) + at(yy, x0 + 1, y0 + 1) * fx) * fy
fails = 0
for lvl, path in ((5, sG), (6, mG)):
    last = run(path, main)
    res = last[Y // 2, X // 2, (Y % 2) * 2 + (X % 2)]
    ref = np.round(np.clip(mainUp + res, 0, 1) * 255)
    gpu = np.fromfile('%s/a4k-out%d.raw' % (d, lvl), np.uint8).reshape(2 * H, 2 * W).astype(float)
    bil = np.round(np.clip(mainUp, 0, 1) * 255)
    diff = np.abs(gpu - ref)
    ok = diff.max() <= 3 and diff.mean() < 0.3 and np.abs(ref - bil).mean() > 0.5
    print('level %d (%s): GPU vs numpy reference max %d, mean %.3f; the network changes the picture by %.2f on average -> %s'
          % (lvl, 'S' if lvl == 5 else 'M', diff.max(), diff.mean(), np.abs(ref - bil).mean(), 'PASS' if ok else 'FAIL'))
    fails += not ok
print('ANIME4K REFERENCE TESTS: %d failed' % fails)
sys.exit(1 if fails else 0)
