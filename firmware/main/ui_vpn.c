// Stats page, VPN view: who is connected to the lab's WireGuard servers.
//   top:    four numbers (connected, download and upload now, the last 24 hours)
//   middle: a map of where they are (a picture from the companion; a tap asks for
//           the next area) and the devices, connected ones first
//   bottom: the last 24 hours as bars, upload on top of download
//
// {"type":"vpn","note":"","view":"Auto","stats":[{"l":"CONNECTED","v":"2 / 7"}],
//  "down":"5.1 GB","up":"1.2 GB","hist":[[640,120],...],
//  "peers":[{"n":"Phone","s":"Paris, FR","a":"1.2 Mb/s","b":"80 kb/s","st":"on"}]}
// and the map as "VPM1" | u16 w | u16 h | RGB565 LE (vpn_set_map).
#include <string.h>

#include "esp_heap_caps.h"
#include "hub_server.h"
#include "icons.h"
#include "ui_internal.h"

#define GAP 12
#define STAT_H 72
#define CHART_H (UI_COMPACT ? 80 : 96)
#define LIST_W 220
#define PAD_IN 12
#define ROW_H 40

static lv_obj_t *s_wait, *s_parts[4];
static lv_obj_t *s_stat_v[HUB_VPN_STATS], *s_stat_l[HUB_VPN_STATS];
static lv_obj_t *s_map, *s_map_wait, *s_area;
static lv_obj_t *s_row[HUB_VPN_PEERS], *s_dot[HUB_VPN_PEERS], *s_name[HUB_VPN_PEERS], *s_sub[HUB_VPN_PEERS];
static lv_obj_t *s_a[HUB_VPN_PEERS], *s_b[HUB_VPN_PEERS];
static lv_obj_t *s_bars, *s_down, *s_up, *s_down_key, *s_up_key;
static hub_vpn_t s_d;

static uint8_t *s_px;
static size_t s_cap;
static lv_image_dsc_t s_dsc;

static void bars_draw_cb(lv_event_t *e)
{
    lv_obj_t *obj = lv_event_get_target(e);
    lv_layer_t *layer = lv_event_get_layer(e);
    lv_area_t box;
    lv_obj_get_coords(obj, &box);
    int n = s_d.hist_count;
    if (n == 0) return;
    int w = lv_area_get_width(&box), h = lv_area_get_height(&box);
    int slot = w / n, bw = slot - 2;
    if (bw < 2) bw = 2;
    int x0 = box.x1 + (w - slot * n) / 2;
    lv_draw_rect_dsc_t d;
    lv_draw_rect_dsc_init(&d);
    d.radius = 1;
    d.bg_opa = LV_OPA_COVER;
    for (int i = 0; i < n; i++) {
        int x = x0 + i * slot;
        int dh = s_d.hist[i][0] * h / 1000, uh = s_d.hist[i][1] * h / 1000;
        if (s_d.hist[i][0] && dh < 1) dh = 1;
        if (dh + uh < 2) {      // quiet: a thin base line, so the day still reads as a day
            lv_area_t a = {x, box.y2 - 1, x + bw - 1, box.y2};
            d.bg_color = lv_color_hex(dh + uh ? COL_ACCENT2 : COL_CARD_HI);
            lv_draw_rect(layer, &d, &a);
            continue;
        }
        if (dh > 0) {
            lv_area_t a = {x, box.y2 - dh + 1, x + bw - 1, box.y2};
            d.bg_color = lv_color_hex(COL_ACCENT2);
            lv_draw_rect(layer, &d, &a);
        }
        if (uh > 0) {
            lv_area_t a = {x, box.y2 - dh - uh + 1, x + bw - 1, box.y2 - dh};
            d.bg_color = lv_color_hex(COL_ACCENT);
            lv_draw_rect(layer, &d, &a);
        }
    }
}

static void map_cb(lv_event_t *e)
{
    (void)e;
    hub_server_send("{\"type\":\"vpn\",\"cmd\":\"map\"}");
    lv_label_set_text(s_area, "...");
}

static lv_obj_t *card(lv_obj_t *view, int x, int y, int w, int h)
{
    lv_obj_t *c = ui_card(view);
    lv_obj_set_size(c, w, h);
    lv_obj_set_pos(c, x, y);
    lv_obj_set_style_pad_all(c, PAD_IN, 0);
    return c;
}

static lv_obj_t *dot_label(lv_obj_t *parent, int w)
{
    lv_obj_t *l = ui_label(parent, g_font_14, COL_TEXT, "");
    lv_label_set_long_mode(l, LV_LABEL_LONG_DOT);
    lv_obj_set_size(l, w, lv_font_get_line_height(g_font_14));
    return l;
}

static void create_stats(lv_obj_t *view)
{
    static const char *const icons[HUB_VPN_STATS] = {ICON_HUB, ICON_ARROW_DOWNWARD, ICON_ARROW_UPWARD, ICON_SCHEDULE};
    static const uint32_t cols[HUB_VPN_STATS] = {COL_GOOD, COL_ACCENT2, COL_ACCENT, COL_MUTED};
    lv_obj_t *row = lv_obj_create(view);
    lv_obj_remove_style_all(row);
    lv_obj_set_size(row, CONTENT_W, STAT_H);
    lv_obj_remove_flag(row, LV_OBJ_FLAG_SCROLLABLE);
    s_parts[0] = row;
    int sw = (CONTENT_W - (HUB_VPN_STATS - 1) * GAP) / HUB_VPN_STATS;
    for (int i = 0; i < HUB_VPN_STATS; i++) {
        lv_obj_t *c = card(row, i * (sw + GAP), 0, sw, STAT_H);
        lv_obj_t *ic = ui_label(c, g_icon_20, cols[i], icons[i]);
        lv_obj_align(ic, LV_ALIGN_TOP_RIGHT, 0, -2);
        s_stat_l[i] = ui_label(c, g_font_14, COL_MUTED, "");
        lv_obj_set_pos(s_stat_l[i], 0, -2);
        s_stat_v[i] = ui_label(c, g_font_24, COL_TEXT, "");
        lv_obj_align(s_stat_v[i], LV_ALIGN_BOTTOM_LEFT, 0, 3);
    }
}

static void create_map(lv_obj_t *view, int y, int w, int h)
{
    // The picture comes with its own rounded corners, so the frame needs none.
    lv_obj_t *box = lv_obj_create(view);
    lv_obj_remove_style_all(box);
    lv_obj_set_size(box, w, h);
    lv_obj_set_pos(box, 0, y);
    lv_obj_remove_flag(box, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_add_flag(box, LV_OBJ_FLAG_CLICKABLE);
    lv_obj_add_event_cb(box, map_cb, LV_EVENT_CLICKED, NULL);
    s_parts[1] = box;
    s_map_wait = ui_label(box, g_font_16, COL_MUTED, "Waiting for the map");
    lv_obj_center(s_map_wait);
    s_map = lv_image_create(box);
    lv_obj_center(s_map);

    lv_obj_t *chip = lv_obj_create(box);
    lv_obj_remove_style_all(chip);
    lv_obj_set_size(chip, 104, 30);
    lv_obj_align(chip, LV_ALIGN_TOP_RIGHT, -8, 8);
    lv_obj_set_style_radius(chip, 15, 0);
    lv_obj_set_style_bg_color(chip, lv_color_hex(COL_BG), 0);
    lv_obj_set_style_bg_opa(chip, LV_OPA_COVER, 0);
    lv_obj_remove_flag(chip, LV_OBJ_FLAG_SCROLLABLE | LV_OBJ_FLAG_CLICKABLE);
    lv_obj_t *ic = ui_label(chip, g_icon_20, COL_ACCENT, ICON_LAYERS);
    lv_obj_align(ic, LV_ALIGN_LEFT_MID, 10, 0);
    s_area = ui_label(chip, g_font_14, COL_TEXT, "");
    lv_obj_align(s_area, LV_ALIGN_LEFT_MID, 38, 0);
}

static void create_list(lv_obj_t *view, int x, int y, int h)
{
    lv_obj_t *c = card(view, x, y, LIST_W, h);
    s_parts[2] = c;
    lv_obj_add_flag(c, LV_OBJ_FLAG_SCROLLABLE);      // ui_card turned it off
    lv_obj_set_scroll_dir(c, LV_DIR_VER);
    lv_obj_set_scrollbar_mode(c, LV_SCROLLBAR_MODE_ACTIVE);
    int w = LIST_W - 2 * PAD_IN - 2;
    for (int i = 0; i < HUB_VPN_PEERS; i++) {
        lv_obj_t *r = lv_obj_create(c);
        lv_obj_remove_style_all(r);
        lv_obj_set_size(r, w, ROW_H);
        lv_obj_set_pos(r, 0, i * ROW_H);
        lv_obj_remove_flag(r, LV_OBJ_FLAG_SCROLLABLE | LV_OBJ_FLAG_CLICKABLE);
        s_row[i] = r;
        s_dot[i] = lv_obj_create(r);
        lv_obj_remove_style_all(s_dot[i]);
        lv_obj_set_size(s_dot[i], 8, 8);
        lv_obj_set_pos(s_dot[i], 0, 5);
        lv_obj_set_style_radius(s_dot[i], 4, 0);
        lv_obj_set_style_bg_opa(s_dot[i], LV_OPA_COVER, 0);
        s_name[i] = dot_label(r, 10);
        lv_obj_set_pos(s_name[i], 15, 0);
        s_sub[i] = dot_label(r, 10);
        lv_obj_set_style_text_color(s_sub[i], lv_color_hex(COL_MUTED), 0);
        lv_obj_set_pos(s_sub[i], 15, 17);
        s_a[i] = ui_label(r, g_font_14, COL_MUTED, "");
        lv_obj_align(s_a[i], LV_ALIGN_TOP_RIGHT, 0, 0);
        s_b[i] = ui_label(r, g_font_14, COL_ACCENT, "");
        lv_obj_align(s_b[i], LV_ALIGN_TOP_RIGHT, 0, 17);
    }
}

static void create_chart(lv_obj_t *view, int y)
{
    lv_obj_t *c = card(view, 0, y, CONTENT_W, CHART_H);
    s_parts[3] = c;
    lv_obj_t *cap = ui_caption(c, "LAST 24 HOURS");
    lv_obj_set_pos(cap, 0, -2);
    s_up = ui_label(c, g_font_14, COL_MUTED, "");
    s_up_key = ui_label(c, g_font_14, COL_ACCENT, "\xE2\x80\xA2");
    s_down = ui_label(c, g_font_14, COL_MUTED, "");
    s_down_key = ui_label(c, g_font_14, COL_ACCENT2, "\xE2\x80\xA2");
    s_bars = lv_obj_create(c);
    lv_obj_remove_style_all(s_bars);
    lv_obj_set_size(s_bars, CONTENT_W - 2 * PAD_IN - 2, CHART_H - 2 * PAD_IN - 2 - 20);
    lv_obj_align(s_bars, LV_ALIGN_BOTTOM_MID, 0, 0);
    lv_obj_remove_flag(s_bars, LV_OBJ_FLAG_SCROLLABLE | LV_OBJ_FLAG_CLICKABLE);
    lv_obj_add_event_cb(s_bars, bars_draw_cb, LV_EVENT_DRAW_MAIN, NULL);
}

void vpn_view_create(lv_obj_t *view, int h)
{
    s_wait = ui_label(view, g_font_24, COL_MUTED, "Waiting for the VPN");
    lv_obj_center(s_wait);
    // The companion draws the map for this space: 440x196, or 528x144 above the dock.
    int y = STAT_H + GAP, mh = h - STAT_H - CHART_H - 2 * GAP, mw = CONTENT_W - LIST_W - GAP;
    create_stats(view);
    create_map(view, y, mw, mh);
    create_list(view, mw + GAP, y, mh);
    create_chart(view, h - CHART_H);
    for (int i = 0; i < 4; i++) lv_obj_add_flag(s_parts[i], LV_OBJ_FLAG_HIDDEN);
}

static void refresh_row(int i, const hub_vpn_peer_t *p)
{
    bool on = strcmp(p->state, "on") == 0, bad = strcmp(p->state, "bad") == 0;
    lv_obj_set_style_bg_color(s_dot[i], lv_color_hex(on ? COL_GOOD : bad ? COL_BAD : COL_DIM), 0);
    lv_label_set_text(s_a[i], p->a);
    lv_label_set_text(s_b[i], p->b);
    lv_obj_set_style_text_color(s_a[i], lv_color_hex(on ? COL_ACCENT2 : COL_MUTED), 0);
    lv_obj_set_style_text_color(s_name[i], lv_color_hex(on || bad ? COL_TEXT : COL_MUTED), 0);
    lv_obj_set_style_text_color(s_sub[i], lv_color_hex(bad ? COL_BAD : COL_MUTED), 0);
    // The name and the place get what the numbers on the right leave.
    lv_obj_update_layout(s_row[i]);
    int w = lv_obj_get_width(s_row[i]) - 15;
    lv_obj_set_width(s_name[i], w - (p->a[0] ? lv_obj_get_width(s_a[i]) + 6 : 0));
    lv_obj_set_width(s_sub[i], w - (p->b[0] ? lv_obj_get_width(s_b[i]) + 6 : 0));
    lv_label_set_text(s_name[i], p->name);
    lv_label_set_text(s_sub[i], p->sub);
}

void vpn_refresh(const hub_vpn_t *d)
{
    if (!s_wait) return;
    // Scrolled down, and the first row is another device now: back to the top.
    if (strcmp(s_d.peers[0].name, d->peers[0].name) != 0) lv_obj_scroll_to_y(s_parts[2], 0, LV_ANIM_OFF);
    s_d = *d;
    bool show = !d->note[0];
    if (!show) lv_label_set_text(s_wait, d->note);
    if (show) lv_obj_add_flag(s_wait, LV_OBJ_FLAG_HIDDEN);
    else lv_obj_remove_flag(s_wait, LV_OBJ_FLAG_HIDDEN);
    for (int i = 0; i < 4; i++) {
        if (show) lv_obj_remove_flag(s_parts[i], LV_OBJ_FLAG_HIDDEN);
        else lv_obj_add_flag(s_parts[i], LV_OBJ_FLAG_HIDDEN);
    }
    if (!show) return;
    for (int i = 0; i < HUB_VPN_STATS; i++) {
        lv_label_set_text(s_stat_l[i], i < d->stat_count ? d->stats[i].label : "");
        lv_label_set_text(s_stat_v[i], i < d->stat_count ? d->stats[i].value : "");
    }
    lv_label_set_text(s_area, d->view);
    for (int i = 0; i < HUB_VPN_PEERS; i++) {
        if (i < d->peer_count) {
            lv_obj_remove_flag(s_row[i], LV_OBJ_FLAG_HIDDEN);
            refresh_row(i, &d->peers[i]);
        } else {
            lv_obj_add_flag(s_row[i], LV_OBJ_FLAG_HIDDEN);
        }
    }
    // From the right edge inwards: each text with its colour dot before it.
    lv_label_set_text_fmt(s_up, "Upload %s", d->up);
    lv_label_set_text_fmt(s_down, "Download %s", d->down);
    lv_obj_align(s_up, LV_ALIGN_TOP_RIGHT, 0, -2);
    lv_obj_align_to(s_up_key, s_up, LV_ALIGN_OUT_LEFT_MID, -6, 0);
    lv_obj_align_to(s_down, s_up_key, LV_ALIGN_OUT_LEFT_MID, -18, 0);
    lv_obj_align_to(s_down_key, s_down, LV_ALIGN_OUT_LEFT_MID, -6, 0);
    lv_obj_invalidate(s_bars);
}

void vpn_set_map(uint16_t w, uint16_t h, const uint8_t *rgb565)
{
    if (!s_map) return;
    size_t bytes = (size_t)w * h * 2;
    if (bytes > s_cap) {
        uint8_t *px = heap_caps_realloc(s_px, bytes, MALLOC_CAP_SPIRAM);
        if (!px) return;
        s_px = px;
        s_cap = bytes;
    }
    memcpy(s_px, rgb565, bytes);
    s_dsc = (lv_image_dsc_t){
        .header = {.magic = LV_IMAGE_HEADER_MAGIC, .cf = LV_COLOR_FORMAT_RGB565, .w = w, .h = h, .stride = w * 2},
        .data_size = bytes,
        .data = s_px,
    };
    lv_image_cache_drop(&s_dsc);
    lv_image_set_src(s_map, &s_dsc);
    lv_obj_add_flag(s_map_wait, LV_OBJ_FLAG_HIDDEN);
    lv_obj_invalidate(s_map);
}
