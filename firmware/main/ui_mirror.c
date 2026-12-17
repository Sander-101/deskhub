// Mirror page: what the living-room LED panel (the "vaarikas" flight tracker) shows
// right now. The companion forwards the panel's frames as "MIR1" binary frames
// while this page is open; the board blows each pixel up into a square block, so
// the LED look survives and only the small frame crosses Wi-Fi.
#include <string.h>

#include "esp_heap_caps.h"
#include "hub_server.h"
#include "ui_internal.h"

#define MAX_W 128
#define MAX_H 64

static lv_obj_t *s_img, *s_wait;
static lv_image_dsc_t s_dsc;
static uint16_t *s_big;          // the scaled frame, RGB565 (PSRAM)
static size_t s_cap;
static bool s_shown;

void mirror_page_create(lv_obj_t *page)
{
    lv_obj_set_style_bg_color(page, lv_color_black(), 0);
    lv_obj_set_style_bg_opa(page, LV_OPA_COVER, 0);
    s_img = lv_image_create(page);
    lv_obj_center(s_img);
    lv_obj_add_flag(s_img, LV_OBJ_FLAG_HIDDEN);
    s_wait = ui_label(page, g_font_20, COL_DIM, "Waiting for the living-room panel");
    lv_obj_center(s_wait);
}

// px: w*h RGB565 little endian, straight from the panel.
void mirror_set_frame(uint16_t w, uint16_t h, const uint8_t *px)
{
    if (!s_img || w == 0 || h == 0 || w > MAX_W || h > MAX_H) return;
    // The biggest whole-number scale that fits; whole numbers keep every LED square.
    int k = CONTENT_W / w < CONTENT_H / h ? CONTENT_W / w : CONTENT_H / h;
    if (k < 1) k = 1;
    int bw = w * k, bh = h * k;
    size_t bytes = (size_t)bw * bh * 2;
    if (bytes > s_cap) {
        uint16_t *p = heap_caps_realloc(s_big, bytes, MALLOC_CAP_SPIRAM);
        if (!p) return;
        s_big = p;
        s_cap = bytes;
    }
    const uint16_t *src = (const uint16_t *)px;
    for (int y = 0; y < h; y++) {
        uint16_t *row = s_big + (size_t)y * k * bw;
        for (int x = 0; x < w; x++) {
            uint16_t v = src[y * w + x];
            for (int i = 0; i < k; i++) row[x * k + i] = v;
        }
        for (int r = 1; r < k; r++) memcpy(row + (size_t)r * bw, row, (size_t)bw * 2);
    }
    lv_image_cache_drop(&s_dsc);
    memset(&s_dsc, 0, sizeof(s_dsc));
    s_dsc.header.magic = LV_IMAGE_HEADER_MAGIC;
    s_dsc.header.cf = LV_COLOR_FORMAT_RGB565;
    s_dsc.header.w = bw;
    s_dsc.header.h = bh;
    s_dsc.header.stride = bw * 2;
    s_dsc.data_size = bytes;
    s_dsc.data = (const uint8_t *)s_big;
    lv_image_set_src(s_img, &s_dsc);
    lv_obj_invalidate(s_img);
    lv_obj_remove_flag(s_img, LV_OBJ_FLAG_HIDDEN);
    lv_obj_add_flag(s_wait, LV_OBJ_FLAG_HIDDEN);
}

// The companion only fetches frames while someone is looking.
void mirror_set_shown(bool shown)
{
    s_shown = shown;
    hub_server_send(shown ? "{\"type\":\"mirror\",\"on\":true}" : "{\"type\":\"mirror\",\"on\":false}");
}

bool mirror_shown(void)
{
    return s_shown;
}
