#!/usr/bin/env python3
"""OMNI_VIDEO_ENHANCE_LIVE_V1: change Video upscaling while a video plays (R2 + R3 in full-screen video cycles the
levels and shows the new one in the video OSD; saved like the settings row), and the levels get their names.
Edits the fork worktree's engine/entry (CRLF files stay CRLF). usage: venlive_edit.py <worktree>"""
import sys
from pathlib import Path

root = Path(sys.argv[1]) / 'engine/entry'
MARK = 'OMNI_VIDEO_ENHANCE_LIVE_V1'


def edit(name, pairs):
    p = root / name
    t = p.read_bytes().decode('utf-8')
    crlf = '\r\n' in t
    t = t.replace('\r\n', '\n')
    if MARK in t:
        print('already', name); return
    for old, new in pairs:
        if t.count(old) != 1:
            sys.exit('%s: anchor found %d times: %r' % (name, t.count(old), old[:90]))
        t = t.replace(old, new, 1)
    p.write_bytes((t.replace('\n', '\r\n') if crlf else t).encode('utf-8'))
    print('edited', name)


edit('OmniVideoEnhance.h', [
    ('{ "Off", "Smooth", "Sharp", "FSR", "AI" };',
     '{ "Off", "Smooth", "Sharp", "FSR", "RAVU AI" };   // OMNI_VIDEO_ENHANCE_LIVE_V1: named levels'),
    ('"RAVU: trained 2x upscaler (1.4x and more; FSR below)" };',
     '"Trained AI upscaler for films and live video (1.4x+)" };'),
    ('"Video upscaling: AI (video shown larger than its size)" };',
     '"Video upscaling: RAVU AI (video shown larger than its size)" };'),
    ('inline const char* failedNotice() { return "Video upscaling: couldn\'t save the setting"; }\n',
     'inline const char* failedNotice() { return "Video upscaling: couldn\'t save the setting"; }\n'
     '// OMNI_VIDEO_ENHANCE_LIVE_V1: the full-screen video OSD line after R2 + R3 ("Upscaling: FSR").\n'
     'inline std::string osdTitle(int level, bool saved) { return std::string("Upscaling: ") + settingValue(level) + (saved ? "" : " (not saved)"); }\n'
     'inline const char* liveHint() { return "R2 + R3 in full-screen video changes it"; }\n'),
    ('#include <cstdlib>\n', '#include <cstdlib>\n#include <string>   // OMNI_VIDEO_ENHANCE_LIVE_V1\n'),
])
edit('OmniVideoEnhanceShell.h', [
    ('static bool omniVenSettingsInput(int b)\n{\n',
     '// OMNI_VIDEO_ENHANCE_LIVE_V1: set + save + push (the settings row and R2 + R3 both use it). true: saved.\n'
     'static bool omniVenSet(int level)\n'
     '{\n'
     '    level = OVEN::clampLevel(level);\n'
     '    bool ok = false;\n'
     '    if (FILE* f = fopen(OVEN::kPath, "w")) { ok = fprintf(f, "%d\\n", level) > 0; ok = (fclose(f) == 0) && ok; }\n'
     '    omniVenLevel = level;   // applies now even if saving failed (said so)\n'
     '    omniVenPush();\n'
     '    fprintf(stderr, "OMNI VIDEOENHANCE: level %d%s\\n", level, ok ? "" : " (save failed)");\n'
     '    fflush(stderr);\n'
     '    return ok;\n'
     '}\n'
     '// R2 + R3 in full-screen video: the next level, for the OSD line. The picture changes on the next frame.\n'
     'static std::string omniVenCycle()\n'
     '{\n'
     '    const int level = OVEN::step(omniVenGet(), 1);\n'
     '    return OVEN::osdTitle(level, omniVenSet(level));\n'
     '}\n'
     'static bool omniVenSettingsInput(int b)\n{\n'),
])
edit('OmniVideoKeysShell.h', [
    ('    if (omniYtTvKeysActive()) return false;   // YouTube TV mode keeps every key as it was\n'
     '    const bool r2 = controller && SDL_GameControllerGetAxis(controller, SDL_CONTROLLER_AXIS_TRIGGERRIGHT) >= OVKY::kR2Held;\n',
     '    const bool r2 = controller && SDL_GameControllerGetAxis(controller, SDL_CONTROLLER_AXIS_TRIGGERRIGHT) >= OVKY::kR2Held;\n'
     '    if (r2 && b == SDL_CONTROLLER_BUTTON_RIGHTSTICK) {   // OMNI_VIDEO_ENHANCE_LIVE_V1: next Video upscaling level (any page)\n'
     '        OVKY::Osd o; o.title = omniVenCycle(); omniVkShow(o);\n'
     '        return true;\n'
     '    }\n'
     '    if (omniYtTvKeysActive()) return false;   // YouTube TV mode keeps every key as it was\n'),
])
edit('OmniControlsHelp.h', [
    ('    { kVideo, { gR3 }, 0, false, "Show position, speed, captions", "Full-screen video", "OmniVideoKeys::plan kInfo" },\n',
     '    { kVideo, { gR3 }, 0, false, "Show position, speed, captions", "Full-screen video", "OmniVideoKeys::plan kInfo" },\n'
     '    { kVideo, { gR2, gR3 }, \'+\', false, "Next video upscaling", "Off, Smooth, Sharp, FSR, RAVU AI; saved", "omniVenCycle (OMNI_VIDEO_ENHANCE_LIVE_V1)" },\n'),
])
