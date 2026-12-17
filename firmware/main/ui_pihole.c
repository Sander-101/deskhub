// Stats page, Pi-hole view: the main Pi-hole's day.
//   top:    four numbers (queries, blocked, blocklist size, clients)
//   middle: the last 24 hours as bars (all queries, the blocked part on top),
//           with the blocking state and a Pause 5 min / Resume button
//   bottom: the most blocked domains and the busiest clients
//
// {"type":"pihole","blocking":"enabled","timer":0,
//  "stats":[{"l":"QUERIES","v":"139,591","sub":"5,804 domains"}],
//  "hist":[[583,64],...], "blocked":[{"n":"sentry.servarr.com","c":"8,107"}],
//  "clients":[{"n":"lappar","c":"38,763"}]}
#include <stdio.h>
#include <string.h>

#include "hub_server.h"
#include "icons.h"
#include "ui_internal.h"

#define GAP 12
#define STAT_H 92
#define CHART_H 130
#define ROW_H 21

static lv_obj_t *s_wait, *s_cards[4];
static lv_obj_t *s_stat_v[HUB_PH_STATS], *s_stat_l[HUB_PH_STATS], *s_stat_sub[HUB_PH_STATS];
static lv_obj_t *s_bars, *s_state, *s_btn, *s_btn_lbl;
static lv_obj_t *s_name[2][HUB_PH_TOP], *s_count[2][HUB_PH_TOP];
static hub_pihole_t s_d;

// The four boxes look like Pi-hole's own dashboard: its colours, a big faded icon.
static const uint32_t BOX_COL[HUB_PH_STATS] = {0x00a65a, 0x00a7d8, 0xf39c12, 0xdd4b39};
static const char *const BOX_ICON[HUB_PH_STATS] = {ICON_PUBLIC, ICON_PAN_TOOL, ICON_PIE_CHART, ICON_LIST};

static void bars_draw_cb(lv_event_t *e)
{
    lv_obj_t *obj = lv_event_get_target(e);
    lv_layer_t *layer = lv_event_get_layer(e);
    lv_area_t box;
    lv_obj_get_coords(obj, &box);
    int n = s_d.hist_count;
    if (n == 0) return;
    int max = 1;
    for (int i = 0; i < n; i++)
        if (s_d.hist[i][0] > max) max = s_d.hist[i][0];
    int w = lv_area_get_width(&box), h = lv_area_get_height(&box);
    int slot = w / n, bw = slot - 2;
    if (bw < 2) bw = 2;
    int x0 = box.x1 + (w - slot * n) / 2;
    lv_draw_rect_dsc_t d;
    lv_draw_rect_dsc_init(&d);
    d.radius = 1;
    d.bg_opa = LV_OPA_COVER;
    for (int i = 0; i < n; i++) {
        int all = s_d.hist[i][0], blk = s_d.hist[i][1];
        int ah = all * h / max, bh = blk * h / max;
        if (all > 0 && ah < 2) ah = 2;
        int x = x0 + i * slot;
        if (ah > 0) {
            lv_area_t a = {x, box.y2 - ah + 1, x + bw - 1, box.y2};
            d.bg_color = lv_color_hex(COL_ACCENT2);
            lv_draw_rect(layer, &d, &a);
        }
        if (bh > 0) {
            lv_area_t a = {x, box.y2 - bh + 1, x + bw - 1, box.y2};
            d.bg_color = lv_color_hex(COL_ACCENT);
            lv_draw_rect(layer, &d, &a);
        }
    }
}

static void btn_cb(lv_event_t *e)
{
    (void)e;
    bool on = strcmp(s_d.blocking, "enabled") == 0;
    hub_server_send(on ? "{\"type\":\"pihole\",\"cmd\":\"pause\"}" : "{\"type\":\"pihole\",\"cmd\":\"resume\"}");
    lv_label_set_text(s_btn_lbl, "...");
}

static lv_obj_t *card(lv_obj_t *view, int x, int y, int w, int h)
{
    lv_obj_t *c = ui_card(view);
    lv_obj_set_size(c, w, h);
    lv_obj_set_pos(c, x, y);
    lv_obj_remove_flag(c, LV_OBJ_FLAG_SCROLLABLE);
    return c;
}

void pihole_view_create(lv_obj_t *view, int h)
{
    const int w = CONTENT_W;
    s_wait = ui_label(view, g_font_24, COL_MUTED, "Waiting for Pi-hole");
    lv_obj_center(s_wait);

    int sw = (w - (HUB_PH_STATS - 1) * GAP) / HUB_PH_STATS;
    lv_obj_t *row = lv_obj_create(view);
    lv_obj_remove_style_all(row);
    lv_obj_set_size(row, w, STAT_H);
    lv_obj_remove_flag(row, LV_OBJ_FLAG_SCROLLABLE);
    s_cards[0] = row;
    for (int i = 0; i < HUB_PH_STATS; i++) {
        lv_obj_t *c = card(row, i * (sw + GAP), 0, sw, STAT_H);
        lv_obj_set_style_bg_color(c, lv_color_hex(BOX_COL[i]), 0);
        lv_obj_set_style_border_width(c, 0, 0);
        // 12 px sides instead of 16: "Percentage blocked" needs 134 px of the 159.
        lv_obj_set_style_pad_hor(c, 12, 0);
        lv_obj_t *ic = ui_label(c, g_icon_48, 0x000000, BOX_ICON[i]);
        lv_obj_set_style_text_opa(ic, LV_OPA_20, 0);
        lv_obj_align(ic, LV_ALIGN_BOTTOM_RIGHT, 4, 8);   // under the number, clear of the title
        s_stat_l[i] = ui_label(c, g_font_14, 0xffffff, "");
        lv_label_set_long_mode(s_stat_l[i], LV_LABEL_LONG_DOT);
        lv_obj_set_width(s_stat_l[i], sw - 24);
        lv_obj_set_pos(s_stat_l[i], 0, 0);
        s_stat_v[i] = ui_label(c, g_font_24, 0xffffff, "");
        lv_obj_set_pos(s_stat_v[i], 0, 22);
        s_stat_sub[i] = ui_label(c, g_font_14, 0xffffff, "");
        lv_obj_set_style_text_opa(s_stat_sub[i], LV_OPA_80, 0);
        lv_label_set_long_mode(s_stat_sub[i], LV_LABEL_LONG_DOT);
        lv_obj_set_width(s_stat_sub[i], sw - 24);
        lv_obj_set_pos(s_stat_sub[i], 0, 52);
    }

    int y = STAT_H + GAP;
    lv_obj_t *ch = card(view, 0, y, w, CHART_H);
    s_cards[1] = ch;
    lv_obj_t *cap = ui_caption(ch, "LAST 24 HOURS");
    lv_obj_set_pos(cap, 0, 0);
    s_btn = lv_button_create(ch);
    lv_obj_remove_style_all(s_btn);
    lv_obj_set_size(s_btn, 128, 32);
    lv_obj_align(s_btn, LV_ALIGN_TOP_RIGHT, 0, -8);
    lv_obj_set_style_radius(s_btn, 16, 0);
    lv_obj_set_style_bg_color(s_btn, lv_color_hex(COL_CARD_HI), 0);
    lv_obj_set_style_bg_color(s_btn, lv_color_hex(COL_PRESSED), LV_STATE_PRESSED);
    lv_obj_set_style_bg_opa(s_btn, LV_OPA_COVER, 0);
    lv_obj_set_ext_click_area(s_btn, 8);
    s_btn_lbl = ui_label(s_btn, g_font_14, COL_TEXT, "");
    lv_obj_center(s_btn_lbl);
    lv_obj_add_event_cb(s_btn, btn_cb, LV_EVENT_CLICKED, NULL);
    s_state = ui_label(ch, g_font_14, COL_GOOD, "");
    lv_obj_align(s_state, LV_ALIGN_TOP_RIGHT, -140, 0);
    s_bars = lv_obj_create(ch);
    lv_obj_remove_style_all(s_bars);
    lv_obj_set_size(s_bars, w - 32, CHART_H - 32 - 30);
    lv_obj_set_pos(s_bars, 0, 30);
    lv_obj_remove_flag(s_bars, LV_OBJ_FLAG_SCROLLABLE | LV_OBJ_FLAG_CLICKABLE);
    lv_obj_add_event_cb(s_bars, bars_draw_cb, LV_EVENT_DRAW_MAIN, NULL);

    y += CHART_H + GAP;
    static const char *caps[2] = {"MOST BLOCKED", "BUSIEST CLIENTS"};
    int lw = (w - GAP) / 2;
    for (int k = 0; k < 2; k++) {
        lv_obj_t *c = card(view, k * (lw + GAP), y, lw, h - y);
        s_cards[2 + k] = c;
        cap = ui_caption(c, caps[k]);
        lv_obj_set_pos(cap, 0, 0);
        for (int i = 0; i < HUB_PH_TOP; i++) {
            s_name[k][i] = ui_label(c, g_font_14, COL_TEXT, "");
            lv_label_set_long_mode(s_name[k][i], LV_LABEL_LONG_DOT);
            lv_obj_set_width(s_name[k][i], lw - 32 - 64);
            lv_obj_set_pos(s_name[k][i], 0, 24 + i * ROW_H);
            s_count[k][i] = ui_label(c, g_font_14, COL_MUTED, "");
            lv_obj_align(s_count[k][i], LV_ALIGN_TOP_RIGHT, 0, 24 + i * ROW_H);
        }
    }
    for (int i = 0; i < 4; i++) lv_obj_add_flag(s_cards[i], LV_OBJ_FLAG_HIDDEN);
}

void pihole_refresh(const hub_pihole_t *d)
{
    if (!s_wait) return;
    s_d = *d;
    lv_obj_add_flag(s_wait, LV_OBJ_FLAG_HIDDEN);
    for (int i = 0; i < 4; i++) lv_obj_remove_flag(s_cards[i], LV_OBJ_FLAG_HIDDEN);
    for (int i = 0; i < HUB_PH_STATS; i++) {
        bool on = i < d->stat_count;
        lv_label_set_text(s_stat_l[i], on ? d->stats[i].label : "");
        lv_label_set_text(s_stat_v[i], on ? d->stats[i].value : "");
        lv_label_set_text(s_stat_sub[i], on ? d->stats[i].sub : "");
    }
    bool enabled = strcmp(d->blocking, "enabled") == 0;
    char t[40];
    if (enabled) snprintf(t, sizeof(t), "Blocking on");
    else if (d->timer > 0) snprintf(t, sizeof(t), "Paused, %d:%02d left", d->timer / 60, d->timer % 60);
    else snprintf(t, sizeof(t), "Blocking %s", d->blocking[0] ? d->blocking : "off");
    lv_label_set_text(s_state, t);
    lv_obj_set_style_text_color(s_state, lv_color_hex(enabled ? COL_GOOD : COL_WARN), 0);
    lv_label_set_text(s_btn_lbl, enabled ? "Pause 5 min" : "Resume");
    lv_obj_set_style_bg_color(s_btn, lv_color_hex(enabled ? COL_CARD_HI : COL_ACCENT), 0);
    lv_obj_set_style_text_color(s_btn_lbl, lv_color_hex(enabled ? COL_TEXT : COL_BG), 0);
    for (int k = 0; k < 2; k++) {
        const hub_ph_top_t *top = k ? d->clients : d->blocked;
        int n = k ? d->client_count : d->blocked_count;
        for (int i = 0; i < HUB_PH_TOP; i++) {
            lv_label_set_text(s_name[k][i], i < n ? top[i].name : "");
            lv_label_set_text(s_count[k][i], i < n ? top[i].count : "");
        }
    }
    lv_obj_invalidate(s_bars);
}
