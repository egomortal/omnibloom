#!/usr/bin/env python3
"""OMNI_VIDEO_UPSCALE_BUNDLE_V1: the title build's prep_launch.py copies a FIXED list of engine/media files next to
OmniGpuVideo.cpp before compiling it (OmniGpuVideoShaderV10.h is on it; new headers are not), so the upscalers' generated
headers (OmniRavuLut.h, OmniA4kShader.h, OmniHookNets.h) are appended to OmniGpuVideoShaderV10.h and their #includes
dropped from OmniGpuVideo.cpp. Run last (after upscale_hook_edit.py). usage: upscale_bundle_headers.py <worktree>"""
import sys
from pathlib import Path

media = Path(sys.argv[1]) / 'eboot/engine/media'
v10, cpp = media / 'OmniGpuVideoShaderV10.h', media / 'OmniGpuVideo.cpp'
parts = ['OmniRavuLut.h', 'OmniA4kShader.h', 'OmniHookNets.h']
t = v10.read_text('utf-8')
if 'OMNI_VIDEO_UPSCALE_BUNDLE_V1' in t:
    sys.exit('already bundled')
add = ['', '// ---- OMNI_VIDEO_UPSCALE_BUNDLE_V1: the upscalers\' generated headers, bundled here because prep_launch.py copies a',
       '// fixed file list (this header is on it). Each part as its generator wrote it.']
for name in parts:
    body = (media / name).read_text('utf-8').replace('#pragma once\n', '')
    add += ['// ---- %s' % name, body]
    (media / name).unlink()
v10.write_text(t + '\n'.join(add) + '\n', 'utf-8', newline='\n')
c = cpp.read_text('utf-8')
for line in ('#include "OmniRavuLut.h"   // OMNI_VIDEO_RAVU_V1: binding 3\n',
             '#include "OmniA4kShader.h"   // OMNI_VIDEO_ANIME4K_V1: kOmniA4kSpv (omni_a4k.comp)\n',
             '#include "OmniHookNets.h"   // OMNI_VIDEO_HOOKNETS_V1: NNEDI3 + ArtCNN passes\n'):
    assert c.count(line) == 1, line
    c = c.replace(line, '')
c = c.replace('#include "OmniGpuVideoShaderV10.h"\n',
              '#include "OmniGpuVideoShaderV10.h"   // + the RAVU weights, Anime4K and NNEDI3 / ArtCNN passes (OMNI_VIDEO_UPSCALE_BUNDLE_V1)\n', 1)
cpp.write_text(c, 'utf-8', newline='\n')
print('bundled', parts, 'into', v10.name, v10.stat().st_size, 'bytes')
