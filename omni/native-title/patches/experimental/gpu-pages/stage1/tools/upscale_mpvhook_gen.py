#!/usr/bin/env python3
"""OMNI_VIDEO_MPVHOOK_V1: turns an mpv COMPUTE user-shader (LUMA hooks: ArtCNN, NNEDI3) into one standalone Vulkan
compute shader per pass, with the upstream pass code kept as it is and a prelude that provides mpv's API:
  texelFetch(X_raw, p, 0)  -> the tensor X at texel p, 0 outside it (Vulkan robust image access: zero padding)
  HOOKED_tex(HOOKED_pt * v) -> the hooked texture at texel floor(v), clamped to its edge (mpv's sampler)
  X_mul / LUMA_mul          -> 1.0 (our luma is already 0..1)
  imageStore(out_image, p, v) -> the pass's output tensor at texel p (dropped outside it)
Tensors live in binding 4 as uints: COMPONENTS 4 = 2 words (2 x half2), 1 component = 1 word (float bits); slot k starts
at k * srcW * srcH * K words (K = the network's largest words-per-source-pixel). Dead tensors give their slot back.
The source luma is binding 0 (the V10 planar layout). The final Depth-To-Space pass (ArtCNN) is NOT generated: the V10
shader reads the last tensor itself (its "final" record says how).
usage: upscale_mpvhook_gen.py <hook file> <name> <out dir> -> <out dir>/omni_<name>_p<i>.comp + <name>.json"""
import json, re, sys
from pathlib import Path

src, NAME, outDir = Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3])
text = src.read_text('utf-8')
lines = text.split('\n')

# ---- split into passes
passes, cur = [], None
for ln in lines:
    if ln.startswith('//!DESC'):
        cur = {'desc': ln[8:].strip(), 'meta': {}, 'binds': [], 'code': []}; passes.append(cur)
    elif cur is None:
        continue
    elif ln.startswith('//!'):
        k, _, v = ln[3:].partition(' ')
        if k == 'BIND': cur['binds'].append(v.strip())
        else: cur['meta'][k] = v.strip()
    else:
        cur['code'].append(ln)

def rpn(expr, env):
    st = []
    for tok in expr.split():
        if tok in ('*', '/', '+', '-'):
            b, a = st.pop(), st.pop(); st.append({'*': a * b, '/': a / b, '+': a + b, '-': a - b}[tok])
        elif tok in env: st.append(env[tok])
        else: st.append(float(tok))
    assert len(st) == 1, expr
    return st[0]

# texture sizes as multiples of the source size (sx, sy): LUMA starts at 1 x 1; a pass without SAVE replaces it
tex = {'LUMA': (1.0, 1.0, 1)}      # name -> (mult w, mult h, words per texel)
gen, slots, live, free, nslot = [], {}, {}, [], 0
last_use = {}
kept = [p for p in passes if 'Depth-To-Space' not in p['desc']]
dropped = [p for p in passes if 'Depth-To-Space' in p['desc']]
assert len(dropped) <= 1 and (not dropped or passes[-1] is dropped[0])
for i, p in enumerate(kept):
    for b in p['binds']:
        last_use[b if b != 'HOOKED' else 'LUMA@%d' % i] = i
final = None
for i, p in enumerate(kept):
    m = p['meta']
    assert m.get('HOOK') == 'LUMA', p['desc']
    bw, bh, tw, th = [int(x) for x in m['COMPUTE'].split()]
    hooked = tex['LUMA']
    env = {'LUMA.w': hooked[0], 'LUMA.h': hooked[1], 'HOOKED.w': hooked[0], 'HOOKED.h': hooked[1]}
    ow = rpn(m['WIDTH'], env) if 'WIDTH' in m else hooked[0]
    oh = rpn(m['HEIGHT'], env) if 'HEIGHT' in m else hooked[1]
    words = 2 if m.get('COMPONENTS', '1') == '4' else 1
    save = m.get('SAVE', 'LUMA')
    # free the slots of tensors no later pass reads (the hooked LUMA chain counts as read by the next pass that binds it)
    for n in [n for n in live if n != 'LUMA' and last_use.get(n, -1) < i]:
        free.append(live.pop(n))
    s = free.pop(0) if free else None
    if s is None: s = nslot; nslot += 1
    # a pass never writes a slot it reads
    reads = [b for b in p['binds'] if b not in ('HOOKED',)] + (['LUMA'] if 'HOOKED' in p['binds'] else [])
    readSlots = {live.get(b) for b in reads}
    while s in readSlots:
        s2 = nslot; nslot += 1; free.append(s); s = s2
    out = {'name': save, 'slot': s, 'mw': ow, 'mh': oh, 'words': words}
    ins = {}
    for b in p['binds']:
        key = 'LUMA' if b == 'HOOKED' else b
        if key == 'LUMA' and key not in live:
            ins[b] = {'src': True, 'mw': 1.0, 'mh': 1.0, 'words': 1}
        else:
            t = tex[key]; ins[b] = {'src': False, 'slot': live[key], 'mw': t[0], 'mh': t[1], 'words': t[2]}
    p['plan'] = {'out': out, 'ins': ins, 'grid': (bw, bh), 'local': (tw, th)}
    if save == 'LUMA':
        if 'LUMA' in live and live['LUMA'] not in readSlots: free.append(live['LUMA'])
        live['LUMA'] = s
    else:
        live[save] = s
    tex[save] = (ow, oh, words)

K = max(max(p['plan']['out']['mw'] * p['plan']['out']['mh'] * p['plan']['out']['words'] for p in kept), 1)
K = int(round(K))


def find_call(s, head):
    """[(start, end, args)] for head(...) with paren-aware argument splitting."""
    res, i = [], 0
    while True:
        i = s.find(head, i)
        if i < 0: return res
        j = i + len(head); depth = 1; args, cur = [], ''
        while depth:
            ch = s[j]
            if ch == '(': depth += 1
            elif ch == ')':
                depth -= 1
                if not depth: break
            if ch == ',' and depth == 1: args.append(cur); cur = ''
            else: cur += ch
            j += 1
        args.append(cur); res.append((i, j + 1, [a.strip() for a in args])); i = j + 1


def rewrite(code, plan):
    s = '\n'.join(code)
    s = s.replace('#extension GL_EXT_shader_explicit_arithmetic_types_float16 : enable', '// (float16 extension off: fp32 maths)')
    s = s.replace('#ifdef GL_EXT_shader_explicit_arithmetic_types_float16', '#if 0   // (glslang predefines this macro even when the extension is off)')
    for b in plan['ins']:
        key = 'LUMA' if b == 'HOOKED' else b
        for i, j, args in reversed(find_call(s, 'texelFetch(%s_raw, ' % b)):
            pass
        # texelFetch(B_raw, P, 0)
        out, pos = [], 0
        for i, j, args in find_call(s, 'texelFetch('):
            if args[0] != b + '_raw': continue
            assert len(args) == 3 and args[2] == '0', args
            out.append(s[pos:i]); out.append('omniFetch_%s(%s)' % (b, args[1])); pos = j
        out.append(s[pos:]); s = ''.join(out)
        s = re.sub(r'\b%s_mul\b' % b, '1.0', s)
    out, pos = [], 0
    for i, j, args in find_call(s, 'imageStore('):
        assert args[0] == 'out_image', args
        out.append(s[pos:i]); out.append('omniStore(%s, %s)' % (args[1], args[2])); pos = j
    out.append(s[pos:]); s = ''.join(out)
    assert 'out_image' not in s and '_raw' not in s, 'unhandled mpv API left in the pass'
    return s


PRELUDE = '''#version 450
// SPDX-License-Identifier: GPL-3.0-or-later AND {lic}
// OMNI_VIDEO_MPVHOOK_V1: {name} pass {i} "{desc}", GENERATED by tools/upscale_mpvhook_gen.py from {src} (the pass code
// below the prelude is upstream's, unchanged except: mpv's texture API -> the tensor buffer, float16 off). Do not edit.
// {notice}
layout(local_size_x = {tw}, local_size_y = {th}, local_size_z = 1) in;
layout(std430, set = 0, binding = 0) readonly buffer Src {{ uint src[]; }};
layout(std430, set = 0, binding = 4) buffer Tb {{ uint tb[]; }};
layout(push_constant) uniform P {{ int srcW, srcH, dstW, dstH; int dstStrideWords; int bps; uint srcBase; }} pc;
const uint kWordsPerPixel = {K}u;   // a slot = srcW * srcH * this many words
uint omniSlotBase(int slot) {{ return uint(slot) * uint(pc.srcW * pc.srcH) * kWordsPerPixel; }}
float omniLuma(ivec2 q)   // the source luma 0..1 (raw code / 255 or / 1023, as mpv's LUMA texture)
{{
    uint i = pc.srcBase + uint(q.y * pc.srcW + q.x) * uint(pc.bps);
    uint word = src[i >> 2];
    if (pc.bps == 2) return float((word >> ((i & 2u) * 8u)) & 0xffffu) / 1023.0;
    return float((word >> ((i & 3u) * 8u)) & 0xffu) / 255.0;
}}
vec4 omniTensor(int slot, int words, ivec2 dim, ivec2 q)
{{
    uint i = omniSlotBase(slot) + uint(q.y * dim.x + q.x) * uint(words);
    if (words == 2) return vec4(unpackHalf2x16(tb[i]), unpackHalf2x16(tb[i + 1u]));
    return vec4(uintBitsToFloat(tb[i]), 0.0, 0.0, 0.0);
}}
'''


def accessor(b, inp):
    if inp['src']:
        dim = 'ivec2(pc.srcW, pc.srcH)'
        get = 'vec4(omniLuma(q), 0.0, 0.0, 0.0)'
    else:
        dim = 'ivec2(int(%r * float(pc.srcW) + 0.5), int(%r * float(pc.srcH) + 0.5))' % (inp['mw'], inp['mh'])
        get = 'omniTensor(%d, %d, d, q)' % (inp['slot'], inp['words'])
    fetch = ('vec4 omniFetch_{b}(ivec2 q) {{ ivec2 d = {dim}; if (any(lessThan(q, ivec2(0))) || any(greaterThanEqual(q, d))) return vec4(0.0); '
             'return {get}; }}').format(b=b, dim=dim, get=get)
    if b == 'HOOKED':
        fetch += ('\n#define HOOKED_pt vec2(1.0)\n'
                  'vec4 HOOKED_tex(vec2 v) {{ ivec2 d = {dim}; ivec2 q = clamp(ivec2(floor(v)), ivec2(0), d - 1); return {get}; }}').format(dim=dim, get=get)
    return fetch


meta = {'name': NAME, 'K': K, 'slots': nslot, 'passes': []}
outDir.mkdir(parents=True, exist_ok=True)
lic = 'LGPL-3.0-or-later' if 'GNU Lesser' in text else 'MIT'
notice = ('Upstream: Copyright (C) bjin, GNU Lesser General Public License version 3 or later.' if lic != 'MIT' else
          'Upstream: MIT License, ' + next((l.strip('/ ').strip() for l in lines[:20] if 'Copyright' in l), 'see the upstream LICENSE') +
          '. Permission is hereby granted, free of charge, to deal in the Software without restriction, subject to including this notice.')
for i, p in enumerate(kept):
    plan = p['plan']; o = plan['out']
    body = rewrite(p['code'], plan)
    store = ('void omniStore(ivec2 q, vec4 v) {{ ivec2 d = ivec2(int({mw!r} * float(pc.srcW) + 0.5), int({mh!r} * float(pc.srcH) + 0.5)); '
             'if (any(lessThan(q, ivec2(0))) || any(greaterThanEqual(q, d))) return; uint i = omniSlotBase({slot}) + uint(q.y * d.x + q.x) * {words}u; '
             + ('tb[i] = packHalf2x16(v.xy); tb[i + 1u] = packHalf2x16(v.zw); }}' if o['words'] == 2 else 'tb[i] = floatBitsToUint(v.x); }}')).format(**o)
    shader = (PRELUDE.format(lic=lic, name=NAME, i=i, desc=p['desc'], src=src.name, notice=notice, tw=plan['local'][0], th=plan['local'][1], K=K)
              + '\n'.join(accessor(b, inp) for b, inp in plan['ins'].items()) + '\n' + store + '\n'
              + body + '\nvoid main() { hook(); }\n')
    fn = outDir / ('omni_%s_p%d.comp' % (NAME, i))
    fn.write_text(shader, 'utf-8', newline='\n')
    gw, gh = plan['grid']
    meta['passes'].append({'file': fn.name, 'desc': p['desc'], 'out': o, 'grid_block': [gw, gh], 'local': list(plan['local']),
                           'ins': {k: v for k, v in plan['ins'].items()}})
lastOut = kept[-1]['plan']['out']
meta['final'] = {'slot': lastOut['slot'], 'mw': lastOut['mw'], 'mh': lastOut['mh'], 'words': lastOut['words'],
                 'depth_to_space': bool(dropped), 'when': (dropped[0] if dropped else kept[0])['meta'].get('WHEN', '')}
(outDir / (NAME + '.json')).write_text(json.dumps(meta, indent=1))
print(json.dumps({'name': NAME, 'passes': len(kept), 'slots': nslot, 'K': K, 'final': meta['final']}))
