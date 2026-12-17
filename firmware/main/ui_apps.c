// Apps page: tiles that open a program or a website on the PC, each with the
// app's own logo. The companion sends the tiles ({"type":"apps"}) and then each
// logo as an "APP1" frame; until a logo arrives the tile shows its fallback icon.
#include <stdio.h>
#include <string.h>

#include "esp_heap_caps.h"
#include "hub_server.h"
#include "icons.h"
#include "ui_internal.h"

#define GAP 14

typedef struct {
    uint8_t *px;            // RGB565 plane, then the A8 plane (PSRAM)
    size_t cap;
    lv_image_dsc_t dsc;
    bool valid;
} logo_t;

static lv_obj_t *s_grid, *s_empty;
static int s_count;
static hub_tile_t s_tiles[HUB_MAX_APPS];
static logo_t s_logo[HUB_MAX_APPS];
static lv_obj_t *s_img[HUB_MAX_APPS], *s_glyph[HUB_MAX_APPS];

static void tile_cb(lv_event_t *e)
{
    int id = (int)(intptr_t)lv_event_get_user_data(e);
    char buf[40];
    snprintf(buf, sizeof(buf), "{\"type\":\"app\",\"id\":%d}", id);
    hub_server_send(buf);
}

// Show the logo when there is one, else the fallback icon.
static void show_logo(int i)
{
    if (i >= s_count || !s_img[i]) return;
    if (s_logo[i].valid) {
        lv_image_set_src(s_img[i], &s_logo[i].dsc);
        lv_obj_remove_flag(s_img[i], LV_OBJ_FLAG_HIDDEN);
        lv_obj_add_flag(s_glyph[i], LV_OBJ_FLAG_HIDDEN);
    } else {
        lv_obj_add_flag(s_img[i], LV_OBJ_FLAG_HIDDEN);
        lv_obj_remove_flag(s_glyph[i], LV_OBJ_FLAG_HIDDEN);
    }
}

void apps_create(lv_obj_t *page)
{
    s_grid = lv_obj_create(page);
    lv_obj_remove_style_all(s_grid);
    lv_obj_set_size(s_grid, LV_PCT(100), LV_PCT(100));
    lv_obj_remove_flag(s_grid, LV_OBJ_FLAG_SCROLLABLE);

    s_empty = lv_obj_create(page);
    lv_obj_remove_style_all(s_empty);
    lv_obj_set_size(s_empty, LV_PCT(100), LV_PCT(100));
    lv_obj_t *icon = ui_label(s_empty, g_icon_80, COL_DIM, ICON_APPS);
    lv_obj_align(icon, LV_ALIGN_CENTER, 0, -40);
    lv_obj_t *msg = ui_label(s_empty, g_font_24, COL_MUTED, "No apps yet");
    lv_obj_align(msg, LV_ALIGN_CENTER, 0, 24);
    lv_obj_t *sub = ui_label(s_empty, g_font_16, COL_DIM, "Add [[apps]] to the companion's config.toml");
    lv_obj_align(sub, LV_ALIGN_CENTER, 0, 56);
}

void apps_refresh(const hub_tile_t *tiles, int n)
{
    // A new list: logos belong to the old tiles until the companion resends them.
    for (int i = 0; i < HUB_MAX_APPS; i++) {
        if (i >= n || strcmp(s_tiles[i].label, tiles[i].label) != 0) s_logo[i].valid = false;
    }
    memcpy(s_tiles, tiles, sizeof(hub_tile_t) * n);
    lv_obj_clean(s_grid);
    memset(s_img, 0, sizeof(s_img));
    memset(s_glyph, 0, sizeof(s_glyph));
    s_count = n;
    if (n == 0) {
        lv_obj_remove_flag(s_empty, LV_OBJ_FLAG_HIDDEN);
        return;
    }
    lv_obj_add_flag(s_empty, LV_OBJ_FLAG_HIDDEN);

    int cols = n <= 4 ? 2 : n <= 6 ? 3 : 4;
    int rows = (n + cols - 1) / cols;
    const int W = CONTENT_W, H = CONTENT_H;
    int tw = (W - (cols - 1) * GAP) / cols;
    int th = (H - (rows - 1) * GAP) / rows;
    const lv_font_t *icon_font = th >= 140 ? g_icon_80 : g_icon_48;
    const lv_font_t *label_font = th >= 120 ? g_font_20 : g_font_16;

    for (int i = 0; i < n; i++) {
        const hub_tile_t *t = &tiles[i];
        lv_obj_t *b = lv_button_create(s_grid);
        lv_obj_remove_style_all(b);
        lv_obj_set_size(b, tw, th);
        lv_obj_set_pos(b, (i % cols) * (tw + GAP), (i / cols) * (th + GAP));
        lv_obj_set_style_radius(b, 16, 0);
        lv_color_t tint = lv_color_hex(t->color);
        lv_obj_set_style_bg_color(b, lv_color_hex(COL_CARD), 0);
        lv_obj_set_style_bg_opa(b, LV_OPA_COVER, 0);
        lv_obj_set_style_border_color(b, lv_color_hex(COL_BORDER), 0);
        lv_obj_set_style_border_width(b, 1, 0);
        lv_obj_set_style_bg_color(b, lv_color_mix(tint, lv_color_hex(COL_CARD), 90), LV_STATE_PRESSED);
        lv_obj_set_style_opa(b, LV_OPA_40, LV_STATE_DISABLED);
        lv_obj_set_style_transform_scale(b, 240, LV_STATE_PRESSED);
        lv_obj_set_style_transform_pivot_x(b, tw / 2, 0);
        lv_obj_set_style_transform_pivot_y(b, th / 2, 0);
        lv_obj_add_event_cb(b, tile_cb, LV_EVENT_CLICKED, (void *)(intptr_t)i);

        lv_obj_t *img = lv_image_create(b);
        lv_obj_align(img, LV_ALIGN_CENTER, 0, -16);
        char glyph[5];
        lv_obj_t *ic = ui_label(b, icon_font, COL_TEXT, ui_icon_by_name(t->icon, glyph));
        lv_obj_set_style_text_color(ic, lv_color_lighten(tint, 140), 0);
        lv_obj_align(ic, LV_ALIGN_CENTER, 0, -16);

        lv_obj_t *lb = ui_label(b, label_font, COL_TEXT, t->label);
        ui_marquee(lb);
        lv_obj_set_width(lb, tw - 16);
        lv_obj_set_style_text_align(lb, LV_TEXT_ALIGN_CENTER, 0);
        lv_obj_align(lb, LV_ALIGN_BOTTOM_MID, 0, -14);
        if (!g_pc_online) lv_obj_add_state(b, LV_STATE_DISABLED);
        s_img[i] = img;
        s_glyph[i] = ic;
        show_logo(i);
    }
}

// px: w*h RGB565 (little endian) followed by w*h alpha bytes.
void apps_set_logo(int i, uint16_t w, uint16_t h, const uint8_t *px)
{
    if (i < 0 || i >= HUB_MAX_APPS) return;
    logo_t *l = &s_logo[i];
    size_t bytes = (size_t)w * h * 3;
    if (bytes > l->cap) {
        uint8_t *p = heap_caps_realloc(l->px, bytes, MALLOC_CAP_SPIRAM);
        if (!p) return;
        l->px = p;
        l->cap = bytes;
    }
    if (l->valid) lv_image_cache_drop(&l->dsc);
    memcpy(l->px, px, bytes);
    memset(&l->dsc, 0, sizeof(l->dsc));
    l->dsc.header.magic = LV_IMAGE_HEADER_MAGIC;
    l->dsc.header.cf = LV_COLOR_FORMAT_RGB565A8;
    l->dsc.header.w = w;
    l->dsc.header.h = h;
    l->dsc.header.stride = w * 2;
    l->dsc.data_size = bytes;
    l->dsc.data = l->px;
    l->valid = true;
    show_logo(i);
}

void apps_set_online(bool online)
{
    uint32_t n = lv_obj_get_child_count(s_grid);
    for (uint32_t i = 0; i < n; i++) {
        lv_obj_t *b = lv_obj_get_child(s_grid, i);
        if (online) lv_obj_remove_state(b, LV_STATE_DISABLED);
        else lv_obj_add_state(b, LV_STATE_DISABLED);
    }
}
