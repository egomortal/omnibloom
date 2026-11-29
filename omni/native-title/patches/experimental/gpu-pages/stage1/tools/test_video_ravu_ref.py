#!/usr/bin/env python3
"""OMNI_VIDEO_RAVU_V1 reference: executes the UPSTREAM ravu-lite-ar-r3.hook kernel text (mpv compute hook) in Python
through a tiny GLSL shim (vec types with swizzles, mix/mod/atan/clamp, the LUT texture with NEAREST filtering), per source
pixel, and compares the 2x result with the GPU's level 4 output of the same grey picture (test_video_a4k.cpp writes
a4k-y.raw and a4k-out4.raw). usage: test_video_ravu_ref.py <dir> <ravu-lite-ar-r3.hook> [w h]"""
import math, re, struct, sys
import numpy as np
np.seterr(all="ignore")

d, hookPath = sys.argv[1:3]
W, H = (int(sys.argv[3]), int(sys.argv[4])) if len(sys.argv) > 4 else (160, 96)
L = open(hookPath).read().split('\n')
ti = L.index('//!TEXTURE ravu_lite_lut3')
lut = np.array(struct.unpack('<%df' % (13 * 288 * 4), bytes.fromhex(L[ti + 4].strip()))).reshape(288, 13, 4)


class V(np.ndarray):
    def __getattr__(self, k):
        idx = {'x': 0, 'y': 1, 'z': 2, 'w': 3}
        if all(c in idx for c in k):
            r = np.asarray(self)[[idx[c] for c in k]]
            return r[0] if len(k) == 1 else r.view(V)
        raise AttributeError(k)

def vec(n):
    def make(*a):
        if len(a) == 1 and np.ndim(a[0]) == 0: return np.full(n, float(a[0])).view(V)
        return np.array([float(x) for x in a]).view(V)
    return make
vec2, vec3, vec4 = vec(2), vec(3), vec(4)
def mix(a, b, t):
    if isinstance(t, (bool, np.bool_)): return b if t else a
    return a * (1 - t) + b * t
def mod(a, b): return a - b * math.floor(a / b)
def atan(y, x): return math.atan2(y, x)
def clamp(v, lo, hi): return np.minimum(np.maximum(v, lo), hi).view(V) if np.ndim(v) else min(max(v, lo), hi)
def floor(v): return math.floor(v)
def sqrt(v): return np.sqrt(np.float64(v))   # GLSL: x / 0 is inf, not an exception
def maxf(a, b): return np.maximum(a, b).view(V) if np.ndim(a) or np.ndim(b) else max(a, b)


def split_top(s):
    out, depth, cur = [], 0, ''
    for ch in s:
        if ch == '(' or ch == '[': depth += 1
        if ch == ')' or ch == ']': depth -= 1
        if ch == ',' and depth == 0: out.append(cur); cur = ''
        else: cur += ch
    return out + [cur]


start = L.index('barrier();') + 1
end = next(i for i in range(start, len(L)) if L[i].startswith('imageStore('))
py = ['def kernel(I, TEX):']   # (the kernel has its own T and D)
for ln in L[start:end]:
    s = ln.strip().rstrip(';')
    s = re.sub(r'inp\[local_pos \+ (\d+)\]', r'I(\1)', s)
    s = re.sub(r'texture\(ravu_lite_lut3, vec2\(([0-9.e-]+), coord_y\)\)', r'TEX(\1, coord_y)', s)
    s = s.replace('max(', 'maxf(')
    s = re.sub(r'\blambda\b', 'lam', s)
    for stmt in s.split(';'):
        stmt = stmt.strip()
        m = re.match(r'(float|vec2|vec3|vec4) (.*)$', stmt)
        parts = split_top(m.group(2)) if m else [stmt]
        for p in parts:
            p = p.strip()
            if not p: continue
            if m and '=' not in p: p += ' = None'
            # GLSL assigns by value: "a *= b" must not change an array another name still holds (cg4_1 = cg4)
            p = re.sub(r'^(\w+) ([*+/-])= (.*)$', r'\1 = \1 \2 (\3)', p)
            py.append('    ' + p)
py.append('    return res')
ns = dict(vec2=vec2, vec3=vec3, vec4=vec4, mix=mix, mod=mod, atan=atan, clamp=clamp, floor=floor, sqrt=sqrt, maxf=maxf, abs=abs)
exec('\n'.join(py), ns)
kernel = ns['kernel']

y = np.fromfile(d + '/a4k-y.raw', np.uint8).reshape(H, W).astype(float) / 255.0
gpu = np.fromfile(d + '/a4k-out4.raw', np.uint8).reshape(2 * H, 2 * W).astype(float)
ref = np.zeros((2 * H, 2 * W))
for sy in range(H):
    for sx in range(W):
        I = lambda k, sx=sx, sy=sy: y[min(max(sy + k % 12 - 2, 0), H - 1), min(max(sx + k // 12 - 2, 0), W - 1)]
        T = lambda X, cy: lut[int(cy * 288), int(X * 13)].view(V)
        r = np.clip(np.asarray(kernel(I, T)), 0, 1)
        # res[0] (0,0), [1] (0,1), [2] (1,0), [3] (1,1): (x, y) offsets, as the hook's imageStores
        for k, (ox, oy) in enumerate(((0, 0), (0, 1), (1, 0), (1, 1))):
            ref[2 * sy + oy, 2 * sx + ox] = r[k]
out = np.round(np.clip((ref * 255 - 16) / 219, 0, 1) * 255)
diff = np.abs(out - gpu)
smooth = np.fromfile(d + '/a4k-out0.raw', np.uint8).reshape(2 * H, 2 * W).astype(float)
ok = diff.max() <= 1 and np.abs(out - smooth).mean() > 0.3
print('RAVU: GPU vs the upstream hook (Python) max %d, mean %.4f; differs from nearest by %.2f on average -> %s'
      % (diff.max(), diff.mean(), np.abs(out - smooth).mean(), 'PASS' if ok else 'FAIL'))
sys.exit(0 if ok else 1)
