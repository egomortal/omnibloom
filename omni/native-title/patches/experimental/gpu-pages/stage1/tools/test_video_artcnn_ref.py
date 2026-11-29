#!/usr/bin/env python3
"""OMNI_VIDEO_HOOKNETS_V1 reference for ArtCNN: runs the network in numpy straight from the upstream .glsl (its own parser:
the shared-memory load lines, the inp_c_x_y taps, M4 literals (column-major) and V4 terms, ReLU on store, the 2x2 / 4x2
texel packing, zero padding outside a tensor, Depth-To-Space) on the Y plane test_video_a4k.cpp wrote, and compares the
result with the GPU's level 8 output at exactly 2x. usage: test_video_artcnn_ref.py <dir> <ArtCNN .glsl> [w h]"""
import re, sys
import numpy as np

d, path = sys.argv[1:3]
W, H = (int(sys.argv[3]), int(sys.argv[4])) if len(sys.argv) > 4 else (160, 96)
src = open(path, encoding='utf-8').read().split('\n')
passes, cur = [], None
for ln in src:
    if ln.startswith('//!DESC'): cur = {'desc': ln, 'meta': {}, 'lines': []}; passes.append(cur)
    elif cur is None: continue
    elif ln.startswith('//!'):
        k, _, v = ln[3:].partition(' '); cur['meta'].setdefault(k, []).append(v.strip())
    else: cur['lines'].append(ln.strip())

tex = {}   # name -> array (Ht, Wt, 4)
y = np.fromfile(d + '/a4k-y.raw', np.uint8).reshape(H, W).astype(float) / 255.0
luma = np.zeros((H, W, 4)); luma[..., 0] = y
tex['LUMA'] = luma


def fetch(name, ty, tx):   # zero outside
    t = tex[name]; h, w = t.shape[:2]
    ok = (ty >= 0) & (ty < h) & (tx >= 0) & (tx < w)
    out = t[np.clip(ty, 0, h - 1), np.clip(tx, 0, w - 1)]
    return np.where(ok[..., None], out, 0.0)


PY, PX = np.meshgrid(np.arange(H), np.arange(W), indexing='ij')
for p in passes:
    if 'Depth-To-Space' in p['desc']: continue
    save = p['meta']['SAVE'][0]
    mw = float(p['meta']['WIDTH'][0].split()[1]); mh = float(p['meta']['HEIGHT'][0].split()[1])
    loads, taps, res, stores, obase = {}, {}, {}, [], None
    for ln in p['lines']:
        m = re.match(r'const ivec2 input_base = \(base \+ ivec2\(x,y\) - offset\) \* ivec2\((\d+), (\d+)\);', ln)
        if m: scale = (int(m.group(1)), int(m.group(2))); continue
        m = re.match(r'inp\[(\d+)\]\[y\]\[x\] = (?:V4|F)\((.*)\);$', ln)
        if m:
            terms = re.findall(r'(\w+)_mul \* texelFetch\(\w+_raw, input_base \+ ivec2\((\d+), (\d+)\), 0\)(\.x)?', m.group(2))
            assert terms, ln
            loads[int(m.group(1))] = [(t[0], int(t[1]), int(t[2])) for t in terms]; continue
        m = re.match(r'const (?:V4|F) (inp_\d+_\d+_\d+) = inp\[(\d+)\]\[local_xy\.y \+ (\d+)\]\[local_xy\.x \+ (\d+)\];', ln)
        if m: taps[m.group(1)] = (int(m.group(2)), int(m.group(4)), int(m.group(3))); continue
        m = re.match(r'V4 (result\d+) = V4\(([^)]*)\);', ln)
        if m: res[m.group(1)] = np.zeros((H, W, 4)) + np.array([float(x) for x in m.group(2).split(',')]); continue
        m = re.match(r'(result\d+) \+= (M4|V4)\(([^)]*)\) \* (inp_\d+_\d+_\d+);', ln)
        if m:
            c, dx, dy = taps[m.group(4)]
            # the tap's value: the load expression of channel group c at the window offset (dx - 1, dy - 1)
            v = 0.0
            for name, a, b in loads[c]:
                v = v + fetch(name, (PY + dy - 1) * scale[1] + b, (PX + dx - 1) * scale[0] + a)
            vals = np.array([float(x) for x in m.group(3).split(',')])
            if m.group(2) == 'M4': res[m.group(1)] += v @ vals.reshape(4, 4)   # column-major: out_i = sum_j col_j[i] * v_j
            else: res[m.group(1)] += vals * v[..., :1]
            continue
        m = re.match(r'const ivec2 output_base = ivec2\(gl_GlobalInvocationID\) \* ivec2\((\d+), (\d+)\);', ln)
        if m: obase = (int(m.group(1)), int(m.group(2))); continue
        m = re.match(r'imageStore\(out_image, output_base \+ ivec2\((\d+), (\d+)\), (max\()?(result\d+)', ln)
        if m: stores.append((int(m.group(1)), int(m.group(2)), bool(m.group(3)), m.group(4))); continue
    out = np.zeros((int(mh * H), int(mw * W), 4))
    for a, b, relu, r in stores:
        v = np.maximum(res[r], 0.0) if relu else res[r]
        out[PY * obase[1] + b, PX * obase[0] + a] = v
    tex[save] = out

last = tex['conv2d_6']
X, Y = np.meshgrid(np.arange(2 * W), np.arange(2 * H))
l2 = np.clip(last[Y // 2, X // 2, (Y % 2) * 2 + (X % 2)], 0, 1)
ref = np.round(np.clip((l2 * 255 - 16) / 219, 0, 1) * 255)
gpu = np.fromfile(d + '/a4k-out8.raw', np.uint8).reshape(2 * H, 2 * W).astype(float)
near = np.fromfile(d + '/a4k-out0.raw', np.uint8).reshape(2 * H, 2 * W).astype(float)
diff = np.abs(gpu - ref)
ok = diff.max() <= 2 and diff.mean() < 0.2 and np.abs(ref - near).mean() > 0.2
print('ArtCNN: GPU vs numpy reference max %d, mean %.4f; differs from nearest by %.2f -> %s'
      % (diff.max(), diff.mean(), np.abs(ref - near).mean(), 'PASS' if ok else 'FAIL'))
sys.exit(0 if ok else 1)
