// Status panels: a grid of tiles the companion fills, used by the Home Assistant
// page and the Lab page. Each tile has an icon, a caption, a value and an "on"
// state (lit in its colour); a tile marked "tap" sends its index back to the PC.
//
// {"type":"panel","page":"ha","tiles":[{"label":"Office lamp","value":"On",
//   "icon":"lightbulb","color":"#ffb224","on":true,"tap":true},...]}
#include <stdio.h>
#include <string.h>

#include "hub_server.h"
#include "icons.h"
#include "ui_internal.h"

#define GAP 12

typedef struct {
    const char *name;           // "ha" or "lab", as on the wire
    lv_obj_t *grid, *empty;
    int count;
    hub_panel_tile_t tiles[HUB_MAX_PANEL];
    lv_obj_t *card[HUB_MAX_PANEL], *icon[HUB_MAX_PANEL], *label[HUB_MAX_PANEL], *value[HUB_MAX_PANEL];
} panel_t;

static panel_t s_panels[2] = {{.name = "ha"}, {.name = "lab"}};

static void tap_cb(lv_event_t *e)
{
    int code = (int)(intptr_t)lv_event_get_user_data(e);
    panel_t *p = &s_panels[code >> 8];
    int i = code & 0xff;
    if (i >= p->count || !p->tiles[i].tap) return;
    char buf[64];
    snprintf(buf, sizeof(buf), "{\"type\":\"panel_tap\",\"page\":\"%s\",\"id\":%d}", p->name, i);
    hub_server_send(buf);
}

static void style_tile(panel_t *p, int i)
{
    const hub_panel_tile_t *t = &p->tiles[i];
    lv_color_t tint = lv_color_hex(t->color);
    lv_obj_t *c = p->card[i];
    lv_obj_set_style_bg_color(c, t->on ? lv_color_mix(tint, lv_color_hex(COL_CARD), 60) : lv_color_hex(COL_CARD), 0);
    lv_obj_set_style_border_color(c, t->on ? tint : lv_color_hex(COL_BORDER), 0);
    lv_obj_set_style_border_width(c, t->on ? 2 : 1, 0);
    char glyph[5];
    lv_label_set_text(p->icon[i], ui_icon_by_name(t->icon, glyph));
    lv_obj_set_style_text_color(p->icon[i], t->on ? tint : lv_color_hex(COL_DIM), 0);
    lv_label_set_text(p->label[i], t->label);
    lv_label_set_text(p->value[i], t->value);
    lv_obj_set_style_text_color(p->value[i], lv_color_hex(t->on ? COL_TEXT : COL_MUTED), 0);
}

static void build(panel_t *p, int idx)
{
    lv_obj_clean(p->grid);
    int n = p->count;
    if (n == 0) {
        lv_obj_remove_flag(p->empty, LV_OBJ_FLAG_HIDDEN);
        return;
    }
    lv_obj_add_flag(p->empty, LV_OBJ_FLAG_HIDDEN);
    int cols = n <= 4 ? 2 : n <= 9 ? 3 : 4;
    int rows = (n + cols - 1) / cols;
    int tw = (CONTENT_W - (cols - 1) * GAP) / cols;
    int th = (CONTENT_H - (rows - 1) * GAP) / rows;
    for (int i = 0; i < n; i++) {
        lv_obj_t *c = lv_obj_create(p->grid);
        lv_obj_remove_style_all(c);
        lv_obj_set_size(c, tw, th);
        lv_obj_set_pos(c, (i % cols) * (tw + GAP), (i / cols) * (th + GAP));
        lv_obj_set_style_radius(c, 16, 0);
        lv_obj_set_style_bg_opa(c, LV_OPA_COVER, 0);
        lv_obj_set_style_pad_all(c, 16, 0);
        lv_obj_remove_flag(c, LV_OBJ_FLAG_SCROLLABLE);
        if (p->tiles[i].tap) {
            lv_obj_add_flag(c, LV_OBJ_FLAG_CLICKABLE);
            lv_obj_set_style_transform_scale(c, 240, LV_STATE_PRESSED);
            lv_obj_set_style_transform_pivot_x(c, tw / 2, 0);
            lv_obj_set_style_transform_pivot_y(c, th / 2, 0);
            lv_obj_add_event_cb(c, tap_cb, LV_EVENT_CLICKED, (void *)(intptr_t)(idx << 8 | i));
        } else {
            lv_obj_remove_flag(c, LV_OBJ_FLAG_CLICKABLE);
        }
        p->icon[i] = ui_label(c, th >= 130 ? g_icon_48 : g_icon_32, COL_DIM, "");
        lv_obj_align(p->icon[i], LV_ALIGN_TOP_LEFT, 0, 0);
        p->label[i] = ui_label(c, g_font_16, COL_MUTED, "");
        lv_label_set_long_mode(p->label[i], LV_LABEL_LONG_DOT);
        lv_obj_set_width(p->label[i], tw - 32);
        lv_obj_align(p->label[i], LV_ALIGN_BOTTOM_LEFT, 0, th >= 130 ? -34 : -28);
        p->value[i] = ui_label(c, th >= 130 ? g_font_24 : g_font_20, COL_TEXT, "");
        lv_label_set_long_mode(p->value[i], LV_LABEL_LONG_DOT);
        lv_obj_set_width(p->value[i], tw - 32);
        lv_obj_align(p->value[i], LV_ALIGN_BOTTOM_LEFT, 0, 0);
        p->card[i] = c;
        style_tile(p, i);
    }
}

static void create(lv_obj_t *page, int idx, const char *empty_text)
{
    panel_t *p = &s_panels[idx];
    p->grid = lv_obj_create(page);
    lv_obj_remove_style_all(p->grid);
    lv_obj_set_size(p->grid, LV_PCT(100), LV_PCT(100));
    lv_obj_remove_flag(p->grid, LV_OBJ_FLAG_SCROLLABLE);
    p->empty = lv_obj_create(page);
    lv_obj_remove_style_all(p->empty);
    lv_obj_set_size(p->empty, LV_PCT(100), LV_PCT(100));
    lv_obj_t *msg = ui_label(p->empty, g_font_24, COL_MUTED, empty_text);
    lv_obj_align(msg, LV_ALIGN_CENTER, 0, 0);
}

void ha_page_create(lv_obj_t *page) { create(page, 0, "Waiting for Home Assistant"); }
void lab_page_create(lv_obj_t *page) { create(page, 1, "Waiting for ORBIIT"); }

// Rebuild only when the tiles themselves change (count, label, tap); a new value or
// state just restyles, so a lamp toggle doesn't flash the whole page.
void panel_set(const char *name, const hub_panel_tile_t *tiles, int n)
{
    for (int idx = 0; idx < 2; idx++) {
        panel_t *p = &s_panels[idx];
        if (strcmp(p->name, name) != 0 || !p->grid) continue;
        bool same = n == p->count;
        for (int i = 0; same && i < n; i++) {
            same = strcmp(tiles[i].label, p->tiles[i].label) == 0 && tiles[i].tap == p->tiles[i].tap;
        }
        memcpy(p->tiles, tiles, sizeof(hub_panel_tile_t) * n);
        p->count = n;
        if (same && n) {
            for (int i = 0; i < n; i++) style_tile(p, i);
        } else {
            build(p, idx);
        }
    }
}
