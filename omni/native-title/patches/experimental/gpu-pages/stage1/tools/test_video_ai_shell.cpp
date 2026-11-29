// OMNI_VIDEO_ENHANCE_V1 + OMNI_VIDEO_FSR1_V1 (4 levels): host test of the pure part (engine/entry/OmniVideoEnhance.h).
//   g++ -std=c++17 -Wall -Wextra -I<tree>/engine/entry test_video_enhance_shell.cpp -o t && ./t
#include "OmniVideoEnhance.h"
#include <cstring>
#include <cstdio>

static int fails = 0, n = 0;
#define CHECK(c) do { ++n; if (!(c)) { ++fails; printf("FAIL line %d: %s\n", __LINE__, #c); } } while (0)

int main()
{
    namespace V = OmniVideoEnhance;
    CHECK(V::parse(nullptr) == 0); CHECK(V::parse("") == 0); CHECK(V::parse("junk") == 0); CHECK(V::parse("-1") == 0);
    CHECK(V::parse("1\n") == 1); CHECK(V::parse("  2") == 2); CHECK(V::parse("9") == 8); CHECK(V::parse("7") == 7); CHECK(V::parse("6") == 6); CHECK(V::parse("5") == 5); CHECK(V::parse("3") == 3); CHECK(V::parse("4") == 4); CHECK(V::parse("0") == 0);
    CHECK(V::step(0, 1) == 1); CHECK(V::step(1, 1) == 2); CHECK(V::step(2, 1) == 3); CHECK(V::step(3, 1) == 4); CHECK(V::step(4, 1) == 7); CHECK(V::step(7, 1) == 5); CHECK(V::step(5, 1) == 6); CHECK(V::step(6, 1) == 8); CHECK(V::step(8, 1) == 0); CHECK(V::step(5, -1) == 7);
    CHECK(V::step(0, -1) == 8); CHECK(V::step(3, -1) == 2); CHECK(V::step(2, -1) == 1); CHECK(V::step(9, 1) == 0);
    CHECK(!strcmp(V::settingValue(0), "Off")); CHECK(!strcmp(V::settingValue(1), "Smooth")); CHECK(!strcmp(V::settingValue(2), "Sharp")); CHECK(!strcmp(V::settingValue(3), "FSR"));
    CHECK(!strcmp(V::settingValue(-3), "Off")); CHECK(!strcmp(V::settingValue(4), "RAVU AI")); CHECK(!strcmp(V::settingValue(5), "Anime4K Fast")); CHECK(!strcmp(V::settingValue(6), "Anime4K")); CHECK(!strcmp(V::settingValue(7), "NNEDI3 AI")); CHECK(!strcmp(V::settingValue(8), "ArtCNN")); CHECK(!strcmp(V::settingValue(9), "ArtCNN"));
    CHECK(V::osdTitle(3, true) == "Upscaling: FSR"); CHECK(V::osdTitle(4, false) == "Upscaling: RAVU AI (not saved)");
    for (int l = 0; l < 9; ++l) { CHECK(strlen(V::settingDetail(l)) > 0 && strlen(V::settingDetail(l)) < 80); CHECK(strlen(V::changedNotice(l)) < 80); }
    CHECK(V::kRowId == 8463);
    CHECK(omni_gpu_video_set_enhance == nullptr);   // weak and not linked here: the shell must check it
    printf("VIDEO ENHANCE SHELL TESTS: %d checks, %d failed\n", n, fails);
    return fails ? 1 : 0;
}
