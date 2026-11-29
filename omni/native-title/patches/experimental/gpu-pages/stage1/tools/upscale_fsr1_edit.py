#!/usr/bin/env python3
"""OMNI_VIDEO_FSR1_V1: add level 3 "FSR" (AMD FidelityFX Super Resolution 1: EASU + RCAS, on luma) to Video upscaling.
Edits the fork tree in place (LF files). usage: fsr1_edit.py <fork root>"""
import os
import subprocess, sys
from pathlib import Path

root = Path(sys.argv[1])
comp = root / 'eboot/shader/omni_yuv_to_rgb_v10.comp'
cpp = root / 'eboot/engine/media/OmniGpuVideo.cpp'
hdr = root / 'eboot/engine/media/OmniGpuVideoShaderV10.h'
pure = root / 'engine/entry/OmniVideoEnhance.h'
MARK = 'OMNI_VIDEO_FSR1_V1'


def edit(p, pairs):
    t = p.read_bytes().decode('utf-8'); crlf = '\r\n' in t; t = t.replace('\r\n', '\n')   # CRLF files stay CRLF
    if MARK in t:
        print('already', p.name); return
    for old, new in pairs:
        if t.count(old) != 1:
            sys.exit('%s: anchor found %d times: %r' % (p.name, t.count(old), old[:80]))
        t = t.replace(old, new, 1)
    p.write_bytes((t.replace('\n', '\r\n') if crlf else t).encode('utf-8'))
    print('edited', p.name)


FSR = r'''// OMNI_VIDEO_FSR1_V1: level 3 "FSR" = AMD FidelityFX Super Resolution 1 on luma: EASU (edge-adaptive 12-tap
// Lanczos-like enlargement, clamped to the 4 nearest source samples) then RCAS (robust contrast-adaptive sharpening,
// 0.2 stops, with its noise guard, clamped to its 5-pixel cross: no halos). Chroma stays bilinear (as Smooth). One pass: each 16x8 workgroup computes EASU for
// its tile plus a 1-pixel border into shared memory, then RCAS reads its 5-tap cross from there.
// Algorithm: AMD FidelityFX FSR 1 (ffx_fsr1.h), Copyright (c) 2021 Advanced Micro Devices, Inc., MIT License:
//   Permission is hereby granted, free of charge, to any person obtaining a copy of this software and associated
//   documentation files (the "Software"), to deal in the Software without restriction, including without limitation
//   the rights to use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of the Software, and
//   to permit persons to whom the Software is furnished to do so, subject to the following conditions: The above
//   copyright notice and this permission notice shall be included in all copies or substantial portions of the
//   Software. THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED.
shared float omniFsrTile[18 * 10];

void omniEasuSet(inout vec2 dir, inout float len, float w, float lA, float lB, float lC, float lD, float lE)
{
    float lenX = max(abs(lD - lC), abs(lC - lB));
    float dirX = lD - lB;
    dir.x += dirX * w;
    lenX = clamp(abs(dirX) / max(lenX, 1e-8), 0.0, 1.0); lenX *= lenX;
    len += lenX * w;
    float lenY = max(abs(lE - lC), abs(lC - lA));
    float dirY = lE - lA;
    dir.y += dirY * w;
    lenY = clamp(abs(dirY) / max(lenY, 1e-8), 0.0, 1.0); lenY *= lenY;
    len += lenY * w;
}
void omniEasuTap(inout float aC, inout float aW, vec2 off, vec2 dir, vec2 len2, float lob, float clp, float c)
{
    vec2 v = vec2(dot(off, dir), dot(off, vec2(-dir.y, dir.x))) * len2;
    float d2 = min(dot(v, v), clp);
    float wB = 0.4 * d2 - 1.0, wA = lob * d2 - 1.0;
    wB *= wB; wA *= wA;
    wB = 1.5625 * wB - 0.5625;
    float w = wB * wA;
    aC += c * w; aW += w;
}
float omniFsrL(uint planeByte, ivec2 b, int dx, int dy, float inv) { return sampleAt(planeByte, pc.srcW, pc.srcH, b.x + dx, b.y + dy) * inv; }
// EASU at p (an output pixel centre in luma pixel-centre space); luma normalised to 0..1 by inv.
float omniEasu(uint pl, vec2 p, float inv)
{
    vec2 fp = floor(p), pp = p - fp; ivec2 i0 = ivec2(fp);
    float b = omniFsrL(pl, i0, 0, -1, inv), c = omniFsrL(pl, i0, 1, -1, inv);
    float e = omniFsrL(pl, i0, -1, 0, inv), f = omniFsrL(pl, i0, 0, 0, inv), g = omniFsrL(pl, i0, 1, 0, inv), h = omniFsrL(pl, i0, 2, 0, inv);
    float i = omniFsrL(pl, i0, -1, 1, inv), j = omniFsrL(pl, i0, 0, 1, inv), k = omniFsrL(pl, i0, 1, 1, inv), l = omniFsrL(pl, i0, 2, 1, inv);
    float n = omniFsrL(pl, i0, 0, 2, inv), o = omniFsrL(pl, i0, 1, 2, inv);
    vec2 dir = vec2(0.0); float len = 0.0;
    omniEasuSet(dir, len, (1.0 - pp.x) * (1.0 - pp.y), b, e, f, g, j);
    omniEasuSet(dir, len, pp.x * (1.0 - pp.y), c, f, g, h, k);
    omniEasuSet(dir, len, (1.0 - pp.x) * pp.y, f, i, j, k, n);
    omniEasuSet(dir, len, pp.x * pp.y, g, j, k, l, o);
    float dirR = dot(dir, dir);
    bool zro = dirR < 1.0 / 32768.0;
    dirR = zro ? 1.0 : inversesqrt(dirR);
    dir.x = zro ? 1.0 : dir.x;
    dir *= dirR;
    len = len * 0.5; len *= len;
    float stretch = dot(dir, dir) / max(abs(dir.x), abs(dir.y));
    vec2 len2 = vec2(1.0 + (stretch - 1.0) * len, 1.0 - 0.5 * len);
    float lob = 0.5 + ((1.0 / 4.0 - 0.04) - 0.5) * len;
    float clp = 1.0 / lob;
    float aC = 0.0, aW = 0.0;
    omniEasuTap(aC, aW, vec2(0.0, -1.0) - pp, dir, len2, lob, clp, b);
    omniEasuTap(aC, aW, vec2(1.0, -1.0) - pp, dir, len2, lob, clp, c);
    omniEasuTap(aC, aW, vec2(-1.0, 1.0) - pp, dir, len2, lob, clp, i);
    omniEasuTap(aC, aW, vec2(0.0, 1.0) - pp, dir, len2, lob, clp, j);
    omniEasuTap(aC, aW, vec2(0.0, 0.0) - pp, dir, len2, lob, clp, f);
    omniEasuTap(aC, aW, vec2(-1.0, 0.0) - pp, dir, len2, lob, clp, e);
    omniEasuTap(aC, aW, vec2(1.0, 1.0) - pp, dir, len2, lob, clp, k);
    omniEasuTap(aC, aW, vec2(2.0, 1.0) - pp, dir, len2, lob, clp, l);
    omniEasuTap(aC, aW, vec2(2.0, 0.0) - pp, dir, len2, lob, clp, h);
    omniEasuTap(aC, aW, vec2(1.0, 0.0) - pp, dir, len2, lob, clp, g);
    omniEasuTap(aC, aW, vec2(1.0, 2.0) - pp, dir, len2, lob, clp, o);
    omniEasuTap(aC, aW, vec2(0.0, 2.0) - pp, dir, len2, lob, clp, n);
    float r = aW != 0.0 ? aC / aW : f;
    return clamp(r, min(min(f, g), min(j, k)), max(max(f, g), max(j, k)));
}
// RCAS on the cross b (up), d (left), e (centre), f (right), h (down); 0..1 values; sharp = exp2(-stops).
float omniRcas(float b, float d, float e, float f, float h, float sharp)
{
    float mn4 = min(min(b, d), min(f, h)), mx4 = max(max(b, d), max(f, h));
    float hitMin = min(mn4, e) / max(4.0 * mx4, 1e-5);
    float hitMax = (1.0 - max(mx4, e)) / min(4.0 * mn4 - 4.0, -1e-5);
    float lobe = max(-(0.25 - 1.0 / 16.0), min(max(-hitMin, hitMax), 0.0)) * sharp;
    float nz = abs(0.25 * (b + d + f + h) - e) / max(max(mx4, e) - min(mn4, e), 1e-5);   // noise guard
    lobe *= 1.0 - 0.5 * clamp(nz, 0.0, 1.0);
    // Omni: clamped to the cross's own range, so sharpening steepens edges without halos (dark/bright rims beside thin
    // lines, up to ~30/255 in the host test without it); FSR's RCAS itself only guards against clipping.
    return clamp((lobe * (b + d + f + h) + e) / (4.0 * lobe + 1.0), min(mn4, e), max(mx4, e));
}

void main()
'''

MAIN_OLD = '''    ivec2 o = ivec2(gl_GlobalInvocationID.xy);
    if (o.x >= pc.dstW || o.y >= pc.dstH) return;
'''
MAIN_NEW = '''    ivec2 o = ivec2(gl_GlobalInvocationID.xy);
    // OMNI_VIDEO_FSR1_V1: level 3 on an enlargement. The condition reads push constants only (the same for the whole
    // dispatch), so every invocation of a workgroup reaches the barrier, out-of-picture ones included (they fill border
    // cells and return after it).
    float fsrY = 0.0;
    if (((pc.cpuMode >> 24) & 3) == 3 && pc.dstW >= pc.srcW && pc.dstH >= pc.srcH && (pc.dstW > pc.srcW || pc.dstH > pc.srcH)) {
        vec2 r = vec2(pc.srcW, pc.srcH) / vec2(pc.dstW, pc.dstH);
        float top = pc.bps == 2 ? 1023.0 : 255.0;
        ivec2 tb = ivec2(gl_WorkGroupID.xy) * ivec2(16, 8) - 1;
        for (uint t = gl_LocalInvocationIndex; t < 180u; t += 128u) {
            ivec2 q = clamp(tb + ivec2(int(t % 18u), int(t / 18u)), ivec2(0), ivec2(pc.dstW, pc.dstH) - 1);
            omniFsrTile[t] = omniEasu(pc.srcBase, (vec2(q) + 0.5) * r - 0.5, 1.0 / top);
        }
        barrier();
        int c = int(gl_LocalInvocationID.y + 1u) * 18 + int(gl_LocalInvocationID.x + 1u);
        fsrY = clamp(omniRcas(omniFsrTile[c - 18], omniFsrTile[c - 1], omniFsrTile[c], omniFsrTile[c + 1], omniFsrTile[c + 18],
                              0.87055056), 0.0, 1.0) * top;   // 0.2 stops (FSR's default)
    }
    if (o.x >= pc.dstW || o.y >= pc.dstH) return;
'''
Y_OLD = '        Y = omniEnhanceLuma(yPlane, pc.srcW, pc.srcH, lp, enhanceLevel);\n'
Y_NEW = '        Y = enhanceLevel == 3 ? fsrY : omniEnhanceLuma(yPlane, pc.srcW, pc.srcH, lp, enhanceLevel);   // OMNI_VIDEO_FSR1_V1\n'

edit(comp, [('void main()\n', FSR), (MAIN_OLD, MAIN_NEW), (Y_OLD, Y_NEW)])
edit(cpp, [
    ('    std::atomic<int> enhance { 0 };   // OMNI_VIDEO_ENHANCE_V1: 0 off, 1 smooth, 2 sharp (shown enlargements only)\n',
     '    std::atomic<int> enhance { 0 };   // OMNI_VIDEO_ENHANCE_V1: 0 off, 1 smooth, 2 sharp, 3 FSR (OMNI_VIDEO_FSR1_V1; shown enlargements only)\n'),
    ('((e > 2 ? 2 : e) << 24)', '((e > 3 ? 3 : e) << 24)'),
    ('// OMNI_VIDEO_ENHANCE_V1: the shell\'s "Video upscaling" (0 off, 1 smooth, 2 sharp). Any thread; read per picture.\n'
     'extern "C" void omni_gpu_video_set_enhance(int level) { OmniGpuVideo::g.enhance.store(level < 0 ? 0 : level > 2 ? 2 : level, std::memory_order_relaxed); }\n',
     '// OMNI_VIDEO_ENHANCE_V1: the shell\'s "Video upscaling" (0 off, 1 smooth, 2 sharp, 3 FSR: OMNI_VIDEO_FSR1_V1). Any thread; read per picture.\n'
     'extern "C" void omni_gpu_video_set_enhance(int level) { OmniGpuVideo::g.enhance.store(level < 0 ? 0 : level > 3 ? 3 : level, std::memory_order_relaxed); }\n'),
])
edit(pure, [
    ('constexpr const char* kPath = "/data/omni/video-enhance.txt";   // one line: 0, 1 or 2\n',
     'constexpr const char* kPath = "/data/omni/video-enhance.txt";   // one line: 0, 1, 2 or 3 (3 = FSR: OMNI_VIDEO_FSR1_V1)\n'),
    ('constexpr int kLevels = 3;\n', 'constexpr int kLevels = 4;\n'),
    ('{ "Off", "Smooth", "Sharp" };', '{ "Off", "Smooth", "Sharp", "FSR" };'),
    ('                                            "Smooth plus extra detail; best for 720p and lower" };',
     '                                            "Smooth plus extra detail; best for 720p and lower",\n'
     '                                            "AMD FSR 1: edge-aware enlargement plus sharpening" };'),
    ('                                            "Video upscaling: Sharp (video shown larger than its size)" };',
     '                                            "Video upscaling: Sharp (video shown larger than its size)",\n'
     '                                            "Video upscaling: FSR (video shown larger than its size)" };'),
])

spv = Path('/tmp/omni_yuv_to_rgb_v10_fsr1.spv')
subprocess.run(['glslangValidator', '-V', '--target-env', 'vulkan1.1', '-o', str(spv), str(comp)], check=True)
subprocess.run(['spirv-val', '--target-env', 'vulkan1.1', str(spv)], check=True)
tmp = Path('/tmp/OmniGpuVideoShaderV10.h.tmp')
subprocess.run([sys.executable, (os.environ.get('OMNI_SPV2H') or str(root / 'eboot/tools/spv_to_header.py')), str(spv), str(tmp), 'kOmniYuvToRgbSpv',
                'omni_yuv_to_rgb_v10.comp'], check=True)
text = tmp.read_text('utf-8').replace('// Generated from omni_yuv_to_rgb_v10.comp',
                                      '// OMNI_GPU_VERIFY10_V1. Generated from omni_yuv_to_rgb_v10.comp', 1)
hdr.write_text(text, 'utf-8', newline='\n')
print('header regenerated', len(text))
