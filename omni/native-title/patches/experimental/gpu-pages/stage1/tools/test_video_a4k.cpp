// SPDX-License-Identifier: GPL-3.0-or-later
// OMNI_VIDEO_ANIME4K_V1 host test, GPU side: OmniGpuVideo.cpp (built with -DOMNI_GPU_VIDEO_HOST_TEST) on lavapipe converts a
// grey test picture 2x at levels 5 (Anime4K Fast = S) and 6 (Anime4K = M) and writes the Y plane and both results;
// test_video_a4k_ref.py runs the upstream Anime4K networks (weights read from the .glsl files) in numpy and compares.
// Also checks: below 1.2x, levels 5 / 6 are byte-identical to FSR (level 3); switching away frees nothing it still needs.
// Build: clang++ -std=c++17 -O2 -DOMNI_GPU_VIDEO_HOST_TEST -I<ews>/engine/media -I<ews>/engine/fetch test_video_a4k.cpp
//   <ews>/engine/media/OmniGpuVideo.cpp -l:libvulkan.so.1 -pthread -o va4k
// Run: VK_ICD_FILENAMES=/usr/share/vulkan/icd.d/lvp_icd.json ./va4k <out dir>
#include "OmniGpuVideo.h"
#include <cmath>
#include <cstdio>
#include <cstring>
#include <string>
#include <sys/mman.h>
#include <vector>

extern "C" void omni_gpu_video_set_enhance(int level);
static int fails = 0, passes = 0;
static void check(bool ok, const char* what) { printf("%s -> %s\n", what, ok ? "PASS" : "FAIL"); (ok ? passes : fails)++; }
static void note(const char*) {}

struct Pic { int w, h; std::vector<uint8_t> planes; };
static Pic picture(int w, int h)   // grey: a hard edge, thin lines, a ramp, a soft blob (anime-ish shapes)
{
    Pic p { w, h, {} }; const int cw = (w + 1) / 2, ch = (h + 1) / 2;
    p.planes.assign(size_t(w) * h + 2 * size_t(cw) * ch + 64, 128);
    for (int y = 0; y < h; ++y) for (int x = 0; x < w; ++x) {
        double v = 60;
        if (y < h / 3) v = x < w / 2 ? 40 : 220;
        else if (y < 2 * h / 3) v = 16 + (x * 219.0) / (w - 1);
        else { const double d = std::hypot(x - w * 0.7, y - h * 0.83); v = 60 + 150 * std::exp(-d * d / 300.0); if (std::abs(x - (y - 2 * h / 3) * 2) < 1) v = 235; }
        p.planes[size_t(y) * w + x] = uint8_t(std::lround(v));
    }
    return p;
}
struct Layer { uint8_t* px = nullptr; size_t bytes = 0; int w = 0, h = 0, stride = 0; };
static Layer layer(int w, int h)
{
    Layer L; L.w = w; L.h = h; L.stride = (w + 15) / 16 * 16 * 4; L.bytes = size_t(L.stride) * h;
    L.px = static_cast<uint8_t*>(mmap(nullptr, L.bytes, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANON, -1, 0)); return L;
}
static void drop(Layer& L) { OmniGpuVideo::forget(L.px); munmap(L.px, L.bytes); L = Layer {}; }
static bool convertAt(Pic& p, Layer& L, int level)
{
    omni_gpu_video_set_enhance(level);
    OmniGpuVideo::Job j; j.planes = p.planes.data(); j.planesBytes = p.planes.size(); j.srcW = p.w; j.srcH = p.h; j.bps = 1;
    j.dst = L.px; j.dstBytes = L.bytes; j.dstW = L.w; j.dstH = L.h; j.dstStride = L.stride; j.matrix = 1;
    return OmniGpuVideo::convert(j);
}
static void dumpGreen(const Layer& L, const std::string& path)
{
    FILE* f = fopen(path.c_str(), "wb");
    for (int y = 0; y < L.h; ++y) for (int x = 0; x < L.w; ++x) fputc(L.px[size_t(y) * L.stride + size_t(x) * 4 + 1], f);
    fclose(f);
}

int main(int argc, char** argv)
{
    const std::string out = argc > 1 ? argv[1] : ".";
    OmniGpuVideo::setNote(note);
    if (FILE* f = fopen("gpu-video.flag", "w")) fclose(f);
    if (!OmniGpuVideo::preinit()) { printf("preinit failed: no Vulkan\n"); return 2; }
    const int sw = 160, sh = 96;
    Pic p = picture(sw, sh);
    { FILE* f = fopen((out + "/a4k-y.raw").c_str(), "wb"); fwrite(p.planes.data(), 1, size_t(sw) * sh, f); fclose(f); }
    for (int level : { 0, 4, 5, 6, 7, 8 }) {
        Layer L = layer(2 * sw, 2 * sh);
        char what[96]; snprintf(what, sizeof what, "level %d converted the 2x enlargement", level);
        check(convertAt(p, L, level), what);
        dumpGreen(L, out + "/a4k-out" + std::to_string(level) + ".raw");
        drop(L);
    }
    { Layer L = layer(sw, sh); check(convertAt(p, L, 0), "1:1 reference converted"); dumpGreen(L, out + "/a4k-1to1.raw"); drop(L); }
    for (int level : { 5, 6, 7, 8 }) {   // 1.1x: FSR stands in
        Layer a = layer(176, 105), b = layer(176, 105); convertAt(p, a, 3); convertAt(p, b, level);
        bool same = true; for (int y = 0; y < 105 && same; ++y) same = !memcmp(a.px + size_t(y) * a.stride, b.px + size_t(y) * b.stride, 176 * 4);
        char what[96]; snprintf(what, sizeof what, "level %d below 1.2x is byte-identical to FSR", level); check(same, what);
        drop(a); drop(b);
    }
    { Layer a = layer(2 * sw, 2 * sh); check(convertAt(p, a, 6) && convertAt(p, a, 1) && convertAt(p, a, 5), "6 -> 1 -> 5 in a row (tensor buffer freed and made again)"); drop(a); }
    { Layer a = layer(2 * sw, 2 * sh); check(convertAt(p, a, 8) && convertAt(p, a, 7) && convertAt(p, a, 6) && convertAt(p, a, 0) && convertAt(p, a, 8), "8 -> 7 -> 6 -> 0 -> 8 in a row"); drop(a); }
    { Layer a = layer(3 * sw, 3 * sh); check(convertAt(p, a, 8), "3x: ArtCNN converts"); check(convertAt(p, a, 7), "3x: NNEDI3 converts"); dumpGreen(a, out + "/a4k-nn3x.raw"); drop(a); }
    omni_gpu_video_set_enhance(0);
    omni_gpu_video_shutdown();
    printf("ANIME4K GPU TESTS: %d passed, %d failed\n", passes, fails);
    return fails ? 1 : 0;
}
