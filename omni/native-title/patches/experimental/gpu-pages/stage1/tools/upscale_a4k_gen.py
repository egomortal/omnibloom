#!/usr/bin/env python3
"""OMNI_VIDEO_ANIME4K_V1: generates eboot/shader/omni_a4k.comp from bloc97/Anime4K v4.0.1 (MIT)
glsl/Upscale/Anime4K_Upscale_CNN_x2_S.glsl and _M.glsl. Every conv pass becomes one branch of the shader (push field
"pass"); tensors are 4 channels at the source size, packed as 2 x half2 (uvec2) in one storage buffer, one slot each
(slot k at k * W * H). Slots are reused once a tensor is dead (ping-pong). M's last 4x1x1x56 layer is a plain sum of
mat4 * relu-split(conv_k) over the 7 earlier tensors: each conv pass adds its share into an accumulator slot, so M needs
3 slots, not 8. The Depth-to-Space pass is done by the V10 video shader (it adds the residual to its own enlargement).
usage: a4k_gen.py <S.glsl> <M.glsl> <out .comp> <out .json>"""
import json, re, sys

S_SRC, M_SRC, OUT, META = sys.argv[1:5]


def parse(path):
    lines = open(path, encoding='ascii').read().split('\n')
    passes, cur = [], None
    for ln in lines:
        if ln.startswith('//!DESC'):
            cur = {'desc': ln[8:], 'binds': [], 'save': None, 'defines': [], 'body': [], 'in_hook': False}
            passes.append(cur)
        elif cur is None:
            continue
        elif ln.startswith('//!BIND'):
            cur['binds'].append(ln.split()[1])
        elif ln.startswith('//!SAVE'):
            cur['save'] = ln.split()[1]
        elif ln.startswith('//!'):
            pass
        elif ln.startswith('#define'):
            cur['defines'].append(ln)
        elif ln.startswith('vec4 hook() {'):
            cur['in_hook'] = True
        elif cur['in_hook']:
            if ln == '}':
                cur['in_hook'] = False
            else:
                cur['body'].append(ln)
    return passes


def gen(model, passes, first_pass, slot_base):
    convs = [p for p in passes if 'Depth-to-Space' not in p['desc']]
    assert 'Depth-to-Space' in passes[-1]['desc'] and passes[-1]['binds'] == ['MAIN', 'conv2d_last_tf'], passes[-1]['desc']
    last = convs[-1]
    acc = '1x1x56' in last['desc']          # M: the 1x1 layer folded into the conv passes
    if acc:
        convs = convs[:-1]
        # its terms: "result += mat4(...) * g_<n>;" (first line "vec4 result = ..."), g_<2i> = max(T_i, 0), g_<2i+1> = max(-T_i, 0)
        gmap = {}
        for d in last['defines']:
            m = re.match(r'#define g_(\d+) \(max\((-?)\((\w+)_tex\(\w+_pos\)\), 0\.0\)\)$', d)
            assert m, d
            gmap[int(m.group(1))] = (m.group(3), m.group(2) == '-')
        terms, bias = {}, None
        for b in last['body']:
            b = b.strip()
            m = re.match(r'(?:vec4 result =|result \+=) (mat4\([^)]*\)) \* g_(\d+);$', b)
            if m:
                name, neg = gmap[int(m.group(2))]
                terms.setdefault(name, []).append((m.group(1), neg)); continue
            m = re.match(r'result \+= (vec4\([^)]*\));$', b)
            if m: bias = m.group(1); continue
            assert b == 'return result;', b
        assert bias and len(terms) == len(convs), (len(terms), len(convs))
    # slots: a tensor lives from its pass to the last pass that binds it; the residual (S: conv2d_last_tf) to the end
    names = [p['save'] for p in convs]
    lastUse = {n: max([i for i, p in enumerate(convs) if n in p['binds']] + [i0 for i0, p in enumerate(convs) if p['save'] == n]) for n in names}
    if not acc: lastUse[names[-1]] = len(convs)
    slot, live, free, used = {}, {}, [], 0
    for i, p in enumerate(convs):
        for n in [n for n in live if lastUse[n] < i]:   # dead before this pass reads: its slot is free again
            free.append(live.pop(n))
        if free: s = free.pop(0)
        else: s = used; used += 1
        slot[p['save']] = live[p['save']] = s
        # a pass must not write the slot it reads
        assert all(slot.get(b) != slot[p['save']] for b in p['binds'] if b != 'MAIN'), (p['desc'], slot)
    accSlot = None
    if acc: accSlot = used; used += 1
    out = slot_base + (accSlot if acc else slot[names[-1]])
    code, branches = [], []
    for i, p in enumerate(convs):
        n = first_pass + i
        code.append('// %s %s' % (model, p['desc']))
        for b in p['binds']:
            if b == 'MAIN':
                code.append('#define MAIN_texOff(o) omniA4kMain(pp, o)')
            else:
                code.append('#define %s_texOff(o) omniA4kLoad(%d, pp, o)' % (b, slot_base + slot[b]))
        code += p['defines']
        code.append('vec4 omniA4kPass%d(ivec2 pp)\n{' % n)
        code += p['body']
        code.append('}')
        for b in p['binds']:
            code.append('#undef %s_texOff' % b)
        for d in p['defines']:
            code.append('#undef ' + d.split()[1].split('(')[0])
        store = '        omniA4kStore(%d, pp, v);' % (slot_base + slot[p['save']])
        if acc:
            t = terms[p['save']]
            a = ['        vec4 a = %s;' % (bias if i == 0 else 'omniA4kLoad(%d, pp, vec2(0.0))' % (slot_base + accSlot))]
            for m4, neg in t:
                a.append('        a += %s * max(%sv, 0.0);' % (m4, '-' if neg else ''))
            a.append('        omniA4kStore(%d, pp, a);' % (slot_base + accSlot))
            store += '\n' + '\n'.join(a)
        branches.append('    if (pc.pass == %d) { vec4 v = omniA4kPass%d(pp);\n%s\n    }' % (n, n, store))
    return code, branches, {'model': model, 'first_pass': first_pass, 'passes': len(convs), 'slot_base': slot_base,
                            'slots': used, 'out_slot': out, 'acc': acc, 'slot_of': {k: slot_base + v for k, v in slot.items()}}


sP, mP = parse(S_SRC), parse(M_SRC)
sCode, sBr, sMeta = gen('S', sP, 0, 0)
mCode, mBr, mMeta = gen('M', mP, sMeta['passes'], 0)   # S and M never run in one picture: both start at slot 0

HEAD = '''#version 450
// SPDX-License-Identifier: GPL-3.0-or-later AND MIT
// OMNI_VIDEO_ANIME4K_V1: Anime4K v4.0.1 "Upscale CNN x2" (S and M) as compute passes, GENERATED by tools/a4k_gen.py from
// bloc97/Anime4K glsl/Upscale/Anime4K_Upscale_CNN_x2_S.glsl and _M.glsl (weights and network unchanged). Do not edit.
// Anime4K: MIT License, Copyright (c) 2019-2021 bloc97. Permission is hereby granted, free of charge, to any person
// obtaining a copy of this software and associated documentation files (the "Software"), to deal in the Software without
// restriction, including without limitation the rights to use, copy, modify, merge, publish, distribute, sublicense,
// and/or sell copies of the Software, and to permit persons to whom the Software is furnished to do so, subject to the
// following conditions: The above copyright notice and this permission notice shall be included in all copies or
// substantial portions of the Software. THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND.
// Input: the picture's planar YUV (binding 0, as omni_yuv_to_rgb_v10.comp reads it) turned into RGB 0..1 at its own size
// (chroma bilinear, centre-sited) = mpv's MAIN. Tensors: binding 4, slot k at k * srcW * srcH, 4 channels as 2 half2.
// The push block is the V10 one (same pipeline layout); "pass" sits where V10 has hdrMode.
layout(local_size_x = 16, local_size_y = 8, local_size_z = 1) in;
layout(std430, set = 0, binding = 0) readonly buffer Src { uint src[]; };
layout(std430, set = 0, binding = 4) buffer A4k { uvec2 a4k[]; };
layout(push_constant) uniform P {
    int srcW, srcH, dstW, dstH;
    int dstStrideWords;
    int bps;
    uint srcBase;
    uint dstBase;
    int swapRB;
    float yOff, yMul, cMul;
    float cMid, crR, cbG, crG;
    float cbB;
    int pass;                     // V10: hdrMode
} pc;

float sampleAt(uint planeByte, int w, int h, int x, int y)
{
    x = clamp(x, 0, w - 1); y = clamp(y, 0, h - 1);
    uint i = planeByte + uint(y * w + x) * uint(pc.bps);
    uint word = src[i >> 2];
    if (pc.bps == 2) return float((word >> ((i & 2u) * 8u)) & 0xffffu);
    return float((word >> ((i & 3u) * 8u)) & 0xffu);
}
float bilinearAt(uint planeByte, int w, int h, vec2 p)
{
    vec2 f = floor(p), t = p - f; int x = int(f.x), y = int(f.y);
    return mix(mix(sampleAt(planeByte, w, h, x, y), sampleAt(planeByte, w, h, x + 1, y), t.x),
               mix(sampleAt(planeByte, w, h, x, y + 1), sampleAt(planeByte, w, h, x + 1, y + 1), t.x), t.y);
}
// mpv's MAIN_texOff: the RGB picture at its own size, edges clamped
vec4 omniA4kMain(ivec2 pp, vec2 o)
{
    ivec2 q = clamp(pp + ivec2(o), ivec2(0), ivec2(pc.srcW, pc.srcH) - 1);
    int cw = (pc.srcW + 1) / 2, ch = (pc.srcH + 1) / 2;
    uint yPl = pc.srcBase, uPl = yPl + uint(pc.srcW * pc.srcH * pc.bps), vPl = uPl + uint(cw * ch * pc.bps);
    vec2 cp = (vec2(q) + 0.5) * 0.5 - 0.5;
    float yy = (sampleAt(yPl, pc.srcW, pc.srcH, q.x, q.y) - pc.yOff) * pc.yMul;
    float cb = (bilinearAt(uPl, cw, ch, cp) - pc.cMid) * pc.cMul, cr = (bilinearAt(vPl, cw, ch, cp) - pc.cMid) * pc.cMul;
    return vec4(clamp(vec3(yy + pc.crR * cr, yy - pc.cbG * cb - pc.crG * cr, yy + pc.cbB * cb), 0.0, 1.0), 0.0);
}
vec4 omniA4kLoad(int slot, ivec2 pp, vec2 o)
{
    ivec2 q = clamp(pp + ivec2(o), ivec2(0), ivec2(pc.srcW, pc.srcH) - 1);
    uvec2 w = a4k[uint(slot) * uint(pc.srcW * pc.srcH) + uint(q.y * pc.srcW + q.x)];
    return vec4(unpackHalf2x16(w.x), unpackHalf2x16(w.y));
}
void omniA4kStore(int slot, ivec2 pp, vec4 v)
{
    a4k[uint(slot) * uint(pc.srcW * pc.srcH) + uint(pp.y * pc.srcW + pp.x)] = uvec2(packHalf2x16(v.xy), packHalf2x16(v.zw));
}

'''
body = HEAD + '\n'.join(sCode + [''] + mCode) + '''

void main()
{
    ivec2 pp = ivec2(gl_GlobalInvocationID.xy);
    if (pp.x >= pc.srcW || pp.y >= pc.srcH) return;
''' + '\n'.join(sBr + mBr) + '\n}\n'
open(OUT, 'w', encoding='ascii', newline='\n').write(body)
meta = {'S': sMeta, 'M': mMeta}
open(META, 'w').write(json.dumps(meta, indent=1))
print(json.dumps({k: {x: v[x] for x in ('first_pass', 'passes', 'slots', 'out_slot', 'acc')} for k, v in meta.items()}))
