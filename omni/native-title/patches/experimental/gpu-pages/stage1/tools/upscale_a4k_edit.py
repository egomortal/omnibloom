#!/usr/bin/env python3
"""OMNI_VIDEO_ANIME4K_V1: Video upscaling levels 5 "Anime4K Fast" (Anime4K Upscale CNN x2 S) and 6 "Anime4K" (M), MIT.
Run after ravu_edit.py and venlive_edit.py. Writes eboot/shader/omni_a4k.comp (a4k_gen.py) + its SPIR-V header
OmniA4kShader.h, and edits the V10 shader, OmniGpuVideo.cpp and the shell's names.
usage: a4k_edit.py <worktree> <a4k_gen.py> <Anime4K S.glsl> <Anime4K M.glsl>"""
import os
import json, subprocess, sys
from pathlib import Path

root, gen, sGlsl, mGlsl = Path(sys.argv[1]), sys.argv[2], sys.argv[3], sys.argv[4]
comp = root / 'eboot/shader/omni_yuv_to_rgb_v10.comp'
a4kComp = root / 'eboot/shader/omni_a4k.comp'
cpp = root / 'eboot/engine/media/OmniGpuVideo.cpp'
hdr = root / 'eboot/engine/media/OmniGpuVideoShaderV10.h'
a4kHdr = root / 'eboot/engine/media/OmniA4kShader.h'
entry = root / 'engine/entry'
MARK = 'OMNI_VIDEO_ANIME4K_V1'
SPV2H = (os.environ.get('OMNI_SPV2H') or str(root / 'eboot/tools/spv_to_header.py'))   # OMNI_SPV2H: the build's tools/spv_to_header.py

meta_p = Path('/tmp/omni_a4k_meta.json')
subprocess.run([sys.executable, gen, sGlsl, mGlsl, str(a4kComp), str(meta_p)], check=True)
meta = json.loads(meta_p.read_text())
S, M = meta['S'], meta['M']
NPASS = S['passes'] + M['passes']


def edit(p, pairs):
    t = p.read_bytes().decode('utf-8')
    crlf = '\r\n' in t
    t = t.replace('\r\n', '\n')
    if MARK in t:
        print('already', p.name); return
    for old, new in pairs:
        if t.count(old) != 1:
            sys.exit('%s: anchor found %d times: %r' % (p.name, t.count(old), old[:90]))
        t = t.replace(old, new, 1)
    p.write_bytes((t.replace('\n', '\r\n') if crlf else t).encode('utf-8'))
    print('edited', p.name)


A4K_OK = '(pc.dstW * 5 > pc.srcW * 6 && pc.dstH * 5 > pc.srcH * 6)'   # mpv's WHEN: output > 1.2x the picture, both axes
RAVU_OK = '(0.707106 * float(pc.dstW) > float(pc.srcW) && 0.707106 * float(pc.dstH) > float(pc.srcH))'
V10_FUNCS = '''// OMNI_VIDEO_ANIME4K_V1: levels 5 (Anime4K Fast = Upscale CNN x2 S) and 6 (Anime4K = M), bloc97/Anime4K v4.0.1, MIT
// (Copyright (c) 2019-2021 bloc97; the notice is in omni_a4k.comp). omni_a4k.comp's passes run first (same command
// buffer) and leave the network's 2x residual at the picture's size in binding 4 (4 channels = the 4 sub-pixels of the
// 2x grid, as its Depth-to-Space pass reads them); this shader adds it, bilinear on the 2x grid, to its own bilinear
// enlargement (mpv: MAIN at the 2x position + residual). Only above 1.2x on both axes (mpv's rule); below: FSR.
layout(std430, set = 0, binding = 4) readonly buffer A4kT { uvec2 a4kT[]; };
const int kA4kOutS = %d, kA4kOutM = %d;   // the residual's slot (a4k_gen.py)
float omniA4kResidual(int slot, ivec2 q)   // q: a pixel of the 2x grid
{
    ivec2 s = clamp(q >> 1, ivec2(0), ivec2(pc.srcW, pc.srcH) - 1);
    uvec2 w = a4kT[uint(slot) * uint(pc.srcW * pc.srcH) + uint(s.y * pc.srcW + s.x)];
    vec4 v = vec4(unpackHalf2x16(w.x), unpackHalf2x16(w.y));
    return v[(q.y & 1) * 2 + (q.x & 1)];
}

void main()
''' % (S['out_slot'], M['out_slot'])

edit(comp, [
    ('void main()\n', V10_FUNCS),
    # FSR also stands in for 5 / 6 below 1.2x
    ('(((pc.cpuMode >> 24) & 7) == 4 && !(0.707106 * float(pc.dstW) > float(pc.srcW) && 0.707106 * float(pc.dstH) > float(pc.srcH))))',
     '(((pc.cpuMode >> 24) & 7) == 4 && !' + RAVU_OK + ') || ((((pc.cpuMode >> 24) & 7) == 5 || ((pc.cpuMode >> 24) & 7) == 6) && !' + A4K_OK + '))'),
    ('    bool ravuHere = enhanceLevel == 4 && 0.707106 * float(pc.dstW) > float(pc.srcW) && 0.707106 * float(pc.dstH) > float(pc.srcH);\n',
     '    bool ravuHere = enhanceLevel == 4 && 0.707106 * float(pc.dstW) > float(pc.srcW) && 0.707106 * float(pc.dstH) > float(pc.srcH);\n'
     '    bool a4kHere = (enhanceLevel == 5 || enhanceLevel == 6) && ' + A4K_OK + ';   // OMNI_VIDEO_ANIME4K_V1\n'
     '    float a4kRes = 0.0;\n'),
    ('        Y = ravuHere ? ravuY : enhanceLevel >= 3 ? fsrY',
     '        if (a4kHere) {   // OMNI_VIDEO_ANIME4K_V1: bilinear picture + the network residual (bilinear on the 2x grid)\n'
     '            vec2 p2 = (vec2(o) + 0.5) * ratio * 2.0 - 0.5;\n'
     '            ivec2 g2 = ivec2(2 * pc.srcW, 2 * pc.srcH) - 1;\n'
     '            ivec2 q0 = clamp(ivec2(floor(p2)), ivec2(0), g2), q1 = min(q0 + 1, g2); vec2 f2 = clamp(p2 - vec2(q0), 0.0, 1.0);\n'
     '            int sl = enhanceLevel == 5 ? kA4kOutS : kA4kOutM;\n'
     '            a4kRes = mix(mix(omniA4kResidual(sl, q0), omniA4kResidual(sl, ivec2(q1.x, q0.y)), f2.x),\n'
     '                         mix(omniA4kResidual(sl, ivec2(q0.x, q1.y)), omniA4kResidual(sl, q1), f2.x), f2.y);\n'
     '        }\n'
     '        Y = a4kHere ? bilinear(yPlane, pc.srcW, pc.srcH, lp) : ravuHere ? ravuY : enhanceLevel >= 3 ? fsrY'),
    ('    vec3 rgb = clamp(vec3(yy + pc.crR * cr, yy - pc.cbG * cb - pc.crG * cr, yy + pc.cbB * cb), 0.0, 1.0);\n',
     '    vec3 rgb = clamp(vec3(yy + pc.crR * cr, yy - pc.cbG * cb - pc.crG * cr, yy + pc.cbB * cb), 0.0, 1.0);\n'
     '    rgb = clamp(rgb + vec3(a4kRes), 0.0, 1.0);   // OMNI_VIDEO_ANIME4K_V1 (0 for every other level)\n'),
])

edit(cpp, [
    ('#include "OmniRavuLut.h"   // OMNI_VIDEO_RAVU_V1: binding 3',
     '#include "OmniRavuLut.h"   // OMNI_VIDEO_RAVU_V1: binding 3\n#include "OmniA4kShader.h"   // OMNI_VIDEO_ANIME4K_V1: kOmniA4kSpv (omni_a4k.comp)'),
    ('    Buf ravuLut;    // OMNI_VIDEO_RAVU_V1: binding 3, the RAVU weights (made once at start)\n',
     '    Buf ravuLut;    // OMNI_VIDEO_RAVU_V1: binding 3, the RAVU weights (made once at start)\n'
     '    Buf a4k;        // OMNI_VIDEO_ANIME4K_V1: binding 4, the network tensors (made at the first Anime4K picture, freed when the level changes)\n'
     '    VkShaderModule a4kShader = VK_NULL_HANDLE; VkPipeline a4kPipeline = VK_NULL_HANDLE; bool a4kFailed = false;\n'),
    ('    VkDescriptorSetLayoutBinding bindings[4] {};   // V4: binding 2 = the PQ layer; OMNI_VIDEO_RAVU_V1: binding 3 = the RAVU weights\n    for (int i = 0; i < 4; ++i)',
     '    VkDescriptorSetLayoutBinding bindings[5] {};   // V4: binding 2 = the PQ layer; OMNI_VIDEO_RAVU_V1: binding 3 = the RAVU weights; OMNI_VIDEO_ANIME4K_V1: 4 = tensors\n    for (int i = 0; i < 5; ++i)'),
    ('    dli.bindingCount = 4; dli.pBindings = bindings;', '    dli.bindingCount = 5; dli.pBindings = bindings;'),
    ('    VkDescriptorPoolSize ps { VK_DESCRIPTOR_TYPE_STORAGE_BUFFER, 4 };', '    VkDescriptorPoolSize ps { VK_DESCRIPTOR_TYPE_STORAGE_BUFFER, 5 };'),
    # the passes' set-up, before the descriptor writes (the tensor buffer may be (re)made here)
    ('    VkDescriptorBufferInfo infos[4] = {',
     '    // OMNI_VIDEO_ANIME4K_V1: levels 5 / 6 above 1.2x: the network passes first (their pipeline is made on first use)\n'
     '    int a4kFirst = 0, a4kCount = 0; bool a4kFsr = false;\n'
     '    {\n'
     '        const int e = g.enhance.load(std::memory_order_relaxed);\n'
     '        const bool want = (e == 5 || e == 6) && j.dstW * 5 > j.srcW * 6 && j.dstH * 5 > j.srcH * 6 && !toReadback && !hdrLayer;\n'
     '        if (!want && g.a4k.buffer && e != 5 && e != 6) freeBuf(g.a4k);   // the level changed: give the memory back\n'
     '        if (want && !g.a4kFailed) {\n'
     '            const VkDeviceSize bytes = VkDeviceSize(j.srcW) * VkDeviceSize(j.srcH) * 8u * (e == 5 ? %dU : %dU);\n'
     '            if (!g.a4kPipeline) {\n'
     '                VkShaderModuleCreateInfo ami { VK_STRUCTURE_TYPE_SHADER_MODULE_CREATE_INFO };\n'
     '                ami.codeSize = sizeof kOmniA4kSpv; ami.pCode = kOmniA4kSpv;\n'
     '                VkResult ar = vk.CreateShaderModule(g.device, &ami, nullptr, &g.a4kShader);\n'
     '                VkComputePipelineCreateInfo acp { VK_STRUCTURE_TYPE_COMPUTE_PIPELINE_CREATE_INFO };\n'
     '                acp.stage.sType = VK_STRUCTURE_TYPE_PIPELINE_SHADER_STAGE_CREATE_INFO; acp.stage.stage = VK_SHADER_STAGE_COMPUTE_BIT;\n'
     '                acp.stage.module = g.a4kShader; acp.stage.pName = "main"; acp.layout = g.layout;\n'
     '                const double ta = nowMs();\n'
     '                if (ar == VK_SUCCESS) ar = vk.CreateComputePipelines(g.device, g.cache, 1, &acp, nullptr, &g.a4kPipeline);\n'
     '                if (ar != VK_SUCCESS) { g.a4kPipeline = VK_NULL_HANDLE; g.a4kFailed = true; logLine(true, "Anime4K: pipeline failed (%%d): FSR instead", int(ar)); }\n'
     '                else logLine(true, "Anime4K: pipeline built in %%.1f ms", nowMs() - ta);\n'
     '            }\n'
     '            if (g.a4kPipeline && ensureStage(g.a4k, bytes, false)) { a4kFirst = e == 5 ? %d : %d; a4kCount = e == 5 ? %d : %d; }\n'
     '        }\n'
     '        a4kFsr = (e == 5 || e == 6) && !a4kCount;   // no network for this picture: FSR (set with the level below)\n'
     '    }\n'
     '    VkDescriptorBufferInfo infos[5] = {' % (S['slots'], M['slots'], S['first_pass'], M['first_pass'], S['passes'], M['passes'])),
    ('                                        { g.ravuLut.buffer, 0, VK_WHOLE_SIZE } };   // OMNI_VIDEO_RAVU_V1\n    VkWriteDescriptorSet writes[4] {};\n    for (int i = 0; i < 4; ++i) {',
     '                                        { g.ravuLut.buffer, 0, VK_WHOLE_SIZE },   // OMNI_VIDEO_RAVU_V1\n'
     '                                        { g.a4k.buffer ? g.a4k.buffer : g.ravuLut.buffer, 0, VK_WHOLE_SIZE } };   // OMNI_VIDEO_ANIME4K_V1 (unused: any buffer)\n'
     '    VkWriteDescriptorSet writes[5] {};\n    for (int i = 0; i < 5; ++i) {'),
    ('    g.vk.UpdateDescriptorSets(g.device, 4, writes, 0, nullptr);', '    g.vk.UpdateDescriptorSets(g.device, 5, writes, 0, nullptr);'),
    ('    vk.CmdBindPipeline(sl.cmd, VK_PIPELINE_BIND_POINT_COMPUTE, g.pipeline);\n    vk.CmdBindDescriptorSets(sl.cmd, VK_PIPELINE_BIND_POINT_COMPUTE, g.layout, 0, 1, &g.set, 0, nullptr);\n',
     '    vk.CmdBindDescriptorSets(sl.cmd, VK_PIPELINE_BIND_POINT_COMPUTE, g.layout, 0, 1, &g.set, 0, nullptr);\n'
     '    if (a4kCount) {   // OMNI_VIDEO_ANIME4K_V1: one dispatch per network layer, each waits for the one before\n'
     '        vk.CmdBindPipeline(sl.cmd, VK_PIPELINE_BIND_POINT_COMPUTE, g.a4kPipeline);\n'
     '        VkMemoryBarrier layer { VK_STRUCTURE_TYPE_MEMORY_BARRIER };\n'
     '        layer.srcAccessMask = VK_ACCESS_SHADER_WRITE_BIT; layer.dstAccessMask = VK_ACCESS_SHADER_READ_BIT | VK_ACCESS_SHADER_WRITE_BIT;\n'
     '        for (int k = 0; k < a4kCount; ++k) {\n'
     '            Push pa = pc; pa.hdrMode = a4kFirst + k;   // omni_a4k.comp reads "pass" where V10 has hdrMode\n'
     '            vk.CmdPushConstants(sl.cmd, g.layout, VK_SHADER_STAGE_COMPUTE_BIT, 0, sizeof pa, &pa);\n'
     '            vk.CmdDispatch(sl.cmd, uint32_t(j.srcW + 15) / 16, uint32_t(j.srcH + 7) / 8, 1);\n'
     '            vk.CmdPipelineBarrier(sl.cmd, VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT, VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT, 0, 1, &layer, 0, nullptr, 0, nullptr);\n'
     '        }\n'
     '    }\n'
     '    vk.CmdBindPipeline(sl.cmd, VK_PIPELINE_BIND_POINT_COMPUTE, g.pipeline);\n'),
    ('        freeBuf(g.ravuLut);   // OMNI_VIDEO_RAVU_V1\n',
     '        freeBuf(g.ravuLut);   // OMNI_VIDEO_RAVU_V1\n'
     '        freeBuf(g.a4k);   // OMNI_VIDEO_ANIME4K_V1\n'
     '        if (g.a4kPipeline) vk.DestroyPipeline(g.device, g.a4kPipeline, nullptr);\n'
     '        if (g.a4kShader) vk.DestroyShaderModule(g.device, g.a4kShader, nullptr);\n'),
    ('((e > 4 ? 4 : e) << 24);\n',
     '((e > 6 ? 6 : e) << 24);\n'
     '        if (a4kFsr && (pc.cpuMode >> 24) != 0) pc.cpuMode = (pc.cpuMode & 0x00ffffff) | (3 << 24);   // OMNI_VIDEO_ANIME4K_V1: no network: FSR\n'),
    ('level > 4 ? 4 : level, std::memory_order_relaxed', 'level > 6 ? 6 : level, std::memory_order_relaxed'),
    ('4 AI = RAVU (OMNI_VIDEO_RAVU_V1; shown enlargements only)', '4 RAVU AI (OMNI_VIDEO_RAVU_V1), 5 / 6 Anime4K Fast / Anime4K (OMNI_VIDEO_ANIME4K_V1; shown enlargements only)'),
])

edit(entry / 'OmniVideoEnhance.h', [
    ('// one line: 0..4 (3 = FSR: OMNI_VIDEO_FSR1_V1; 4 = AI: OMNI_VIDEO_RAVU_V1)', '// one line: 0..6 (3 FSR; 4 RAVU AI; 5 / 6 Anime4K Fast / Anime4K: OMNI_VIDEO_ANIME4K_V1)'),
    ('constexpr int kLevels = 5;\n', 'constexpr int kLevels = 7;\n'),
    ('"FSR", "RAVU AI" };', '"FSR", "RAVU AI", "Anime4K Fast", "Anime4K" };'),
    ('"Trained AI upscaler for films and live video (1.4x+)" };',
     '"Trained AI upscaler for films and live video (1.4x+)",\n'
     '                                            "AI for anime and cartoons, lighter network",\n'
     '                                            "AI for anime and cartoons, larger network" };'),
    ('"Video upscaling: RAVU AI (video shown larger than its size)" };',
     '"Video upscaling: RAVU AI (video shown larger than its size)",\n'
     '                                            "Video upscaling: Anime4K Fast (video shown larger than its size)",\n'
     '                                            "Video upscaling: Anime4K (video shown larger than its size)" };'),
])
edit(entry / 'OmniControlsHelp.h', [
    ('"Off, Smooth, Sharp, FSR, RAVU AI; saved"', '"Off, Smooth, Sharp, FSR, RAVU AI, Anime4K Fast, Anime4K; saved"'),
])


def header(compPath, spvPath, hdrPath, name, srcName, prefix):
    subprocess.run(['glslangValidator', '-V', '--target-env', 'vulkan1.1', '-o', str(spvPath), str(compPath)], check=True, stdout=subprocess.DEVNULL)
    subprocess.run(['spirv-val', '--target-env', 'vulkan1.1', str(spvPath)], check=True)
    tmp = Path(str(hdrPath) + '.tmp')
    subprocess.run([sys.executable, SPV2H, str(spvPath), str(tmp), name, srcName], check=True)
    text = tmp.read_text('utf-8')
    if prefix: text = text.replace('// Generated from ' + srcName, prefix + 'Generated from ' + srcName, 1)
    tmp.unlink(); hdrPath.write_text(text, 'utf-8', newline='\n')
    print(hdrPath.name, len(text), 'bytes; spv', spvPath.stat().st_size)


header(comp, Path('/tmp/v10_a4k.spv'), hdr, 'kOmniYuvToRgbSpv', 'omni_yuv_to_rgb_v10.comp', '// OMNI_GPU_VERIFY10_V1. ')
header(a4kComp, Path('/tmp/a4k.spv'), a4kHdr, 'kOmniA4kSpv', 'omni_a4k.comp', '// OMNI_VIDEO_ANIME4K_V1. ')
