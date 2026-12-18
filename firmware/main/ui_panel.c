// Status panels: a grid of tiles the companion fills, used by the Home Assistant
// page and the Lab page. Each tile has an icon, a caption, a value and an "on"
// state (lit in its colour); a tile marked "tap" sends its index back to the PC.
//
// {"type":"panel","page":"ha","tiles":[{"label":"Office lamp","value":"On",
//   "icon":"lightbulb","color":"#ffb224","on":true,"tap":true},...]}
//
// A tile with "detail" opens over the page when tapped: "light" (sliders), "tv"
// (a remote), "list" (its "rows", e.g. which window is open or where a person is,
// and a price's "bars" for today and tomorrow) or "games" (the recent Steam games).
#include <stdio.h>
#include <string.h>

#include "esp_heap_caps.h"
#include "hub_server.h"
#include "icons.h"
#include "ui_internal.h"

#define GAP 12

typedef struct {
    const char *name;           // "ha" or "lab", as on the wire
    lv_obj_t *grid, *empty;
    int count;
    hub_panel_tile_t *tiles;    // HUB_MAX_PANEL of them, in PSRAM (each has a list and a chart)
    lv_obj_t *card[HUB_MAX_PANEL], *icon[HUB_MAX_PANEL], *label[HUB_MAX_PANEL], *value[HUB_MAX_PANEL];
} panel_t;

static panel_t s_panels[2] = {{.name = "ha"}, {.name = "lab"}};

static void open_detail(panel_t *p, int i);

static void send_tap(panel_t *p, int i)
{
    char buf[64];
    snprintf(buf, sizeof(buf), "{\"type\":\"panel_tap\",\"page\":\"%s\",\"id\":%d}", p->name, i);
    hub_server_send(buf);
}

static void tap_cb(lv_event_t *e)
{
    int code = (int)(intptr_t)lv_event_get_user_data(e);
    panel_t *p = &s_panels[code >> 8];
    int i = code & 0xff;
    if (i >= p->count) return;
    if (p->tiles[i].detail[0]) open_detail(p, i);
    else if (p->tiles[i].tap) send_tap(p, i);
}

// ---- detail: a light's sliders, the TV remote or a list, over the whole screen --

static lv_obj_t *s_modal;            // backdrop on the top layer, NULL when closed
static panel_t *s_mp;                // whose tile it shows
static int s_mi;
static lv_obj_t *s_power, *s_bri, *s_bri_val, *s_kel, *s_kel_val;

static void close_detail(void)
{
    // Async: this runs inside the backdrop's or a button's own click event.
    if (s_modal) lv_obj_delete_async(s_modal);
    s_modal = NULL;
}

static void close_cb(lv_event_t *e)
{
    // The backdrop closes on a tap outside the card; the card itself eats its taps.
    if (lv_event_get_target(e) == lv_event_get_current_target(e)) close_detail();
}

static void power_cb(lv_event_t *e)
{
    (void)e;
    send_tap(s_mp, s_mi);
}

static void slider_cb(lv_event_t *e)
{
    lv_obj_t *sl = lv_event_get_target(e);
    int v = lv_slider_get_value(sl);
    bool bri = sl == s_bri;
    char txt[16];
    snprintf(txt, sizeof(txt), bri ? "%d %%" : "%d K", v);
    lv_label_set_text(bri ? s_bri_val : s_kel_val, txt);
    if (lv_event_get_code(e) != LV_EVENT_RELEASED) return;
    char buf[96];
    snprintf(buf, sizeof(buf), "{\"type\":\"ha_set\",\"id\":%d,\"%s\":%d}", s_mi,
             bri ? "brightness_pct" : "color_temp_kelvin", v);
    hub_server_send(buf);
}

static void key_cb(lv_event_t *e)
{
    const char *key = lv_event_get_user_data(e);
    char buf[96];
    snprintf(buf, sizeof(buf), "{\"type\":\"ha_key\",\"id\":%d,\"key\":\"%s\"}", s_mi, key);
    hub_server_send(buf);
}

static lv_obj_t *round_button(lv_obj_t *parent, int w, int h, const char *glyph, const lv_font_t *font,
                              const char *key)
{
    lv_obj_t *b = lv_button_create(parent);
    lv_obj_remove_style_all(b);
    lv_obj_set_size(b, w, h);
    lv_obj_set_style_radius(b, h / 2 > 20 ? 20 : h / 2, 0);
    lv_obj_set_style_bg_color(b, lv_color_hex(COL_CARD_HI), 0);
    lv_obj_set_style_bg_opa(b, LV_OPA_COVER, 0);
    lv_obj_set_style_bg_color(b, lv_color_hex(COL_ACCENT), LV_STATE_PRESSED);
    lv_obj_t *l = ui_label(b, font, COL_TEXT, glyph);
    lv_obj_center(l);
    if (key) lv_obj_add_event_cb(b, key_cb, LV_EVENT_CLICKED, (void *)key);
    return b;
}

static lv_obj_t *slider(lv_obj_t *card, int y, const char *caption, int lo, int hi, int v, lv_obj_t **val)
{
    lv_obj_t *c = ui_caption(card, caption);
    lv_obj_set_pos(c, 0, y);
    *val = ui_label(card, g_font_16, COL_TEXT, "");
    lv_obj_align(*val, LV_ALIGN_TOP_RIGHT, 0, y - 2);
    lv_obj_t *sl = lv_slider_create(card);
    lv_obj_set_size(sl, 520, 14);
    lv_obj_set_pos(sl, 12, y + 34);
    lv_slider_set_range(sl, lo, hi);
    lv_slider_set_value(sl, v < lo ? lo : v > hi ? hi : v, LV_ANIM_OFF);
    lv_obj_set_style_bg_color(sl, lv_color_hex(COL_CARD_HI), LV_PART_MAIN);
    lv_obj_set_style_bg_opa(sl, LV_OPA_COVER, LV_PART_MAIN);
    lv_obj_set_style_bg_color(sl, lv_color_hex(COL_ACCENT), LV_PART_INDICATOR);
    lv_obj_set_style_bg_color(sl, lv_color_white(), LV_PART_KNOB);
    lv_obj_set_style_pad_all(sl, 8, LV_PART_KNOB);
    lv_obj_set_ext_click_area(sl, 20);
    lv_obj_add_event_cb(sl, slider_cb, LV_EVENT_VALUE_CHANGED, NULL);
    lv_obj_add_event_cb(sl, slider_cb, LV_EVENT_RELEASED, NULL);
    return sl;   // the caller stores it, then fills the number in (slider_cb tells them apart by pointer)
}

// Bring the open light's controls in line with Home Assistant (unless a finger is on them).
static void sync_detail(void)
{
    if (!s_modal || !s_power) return;
    const hub_panel_tile_t *t = &s_mp->tiles[s_mi];
    lv_obj_t *l = lv_obj_get_child(s_power, 0);
    lv_label_set_text(l, t->on ? "On" : "Off");
    lv_obj_set_style_bg_color(s_power, lv_color_hex(t->on ? COL_ACCENT : COL_CARD_HI), 0);
    lv_obj_set_style_text_color(l, lv_color_hex(t->on ? COL_BG : COL_TEXT), 0);
    if (s_bri && !lv_slider_is_dragged(s_bri) && t->on && t->bri) {
        lv_slider_set_value(s_bri, t->bri, LV_ANIM_OFF);
        lv_obj_send_event(s_bri, LV_EVENT_VALUE_CHANGED, NULL);
    }
    if (s_kel && !lv_slider_is_dragged(s_kel) && t->k) {
        lv_slider_set_value(s_kel, t->k, LV_ANIM_OFF);
        lv_obj_send_event(s_kel, LV_EVENT_VALUE_CHANGED, NULL);
    }
}

#define INNER_W 566   // the 600 px card less its padding and edge
#define ROW_H 44
#define CHART_H 110   // the tallest bar

// Rows of caption and value down the card from y; returns the y below them.
static int list_rows(lv_obj_t *card, const hub_panel_tile_t *t, int y)
{
    for (int r = 0; r < t->row_count; r++, y += ROW_H) {
        const hub_panel_row_t *row = &t->rows[r];
        lv_obj_t *l = ui_label(card, g_font_16, COL_MUTED, row->label);
        lv_obj_set_pos(l, 0, y + 4);
        lv_obj_t *v = ui_label(card, g_font_20, row->on ? t->color : COL_TEXT, row->value);
        lv_label_set_long_mode(v, LV_LABEL_LONG_DOT);
        lv_obj_set_width(v, INNER_W - 170);
        lv_obj_set_style_text_align(v, LV_TEXT_ALIGN_RIGHT, 0);
        lv_obj_set_pos(v, 170, y);
        if (r + 1 < t->row_count) {
            lv_obj_t *line = lv_obj_create(card);
            lv_obj_remove_style_all(line);
            lv_obj_set_size(line, INNER_W, 1);
            lv_obj_set_pos(line, 0, y + ROW_H - 8);
            lv_obj_set_style_bg_color(line, lv_color_hex(COL_BORDER), 0);
            lv_obj_set_style_bg_opa(line, LV_OPA_COVER, 0);
        }
    }
    return y;
}

// Today and tomorrow, one bar an hour: green the cheapest, red the dearest, amber
// between; the hours gone are faded and this hour is marked.
static void bar_chart(lv_obj_t *card, const hub_panel_tile_t *t, int y)
{
    uint16_t lo = 0xffff, hi = 0;
    for (int b = 0; b < t->bar_count; b++) {
        if (!t->bars[b]) continue;
        if (t->bars[b] < lo) lo = t->bars[b];
        if (t->bars[b] > hi) hi = t->bars[b];
    }
    if (!hi) return;
    const int day_gap = 18, slot = (INNER_W - day_gap) / HUB_PANEL_BARS, bw = slot - 3;
    int top = y + 26;   // under the day captions
    for (int d = 0; d < 2 && d * 24 < t->bar_count; d++) {
        lv_obj_t *c = ui_caption(card, d ? "TOMORROW" : "TODAY");
        lv_obj_set_pos(c, d * (24 * slot + day_gap), y);
    }
    for (int b = 0; b < t->bar_count; b++) {
        int x = b * slot + (b >= 24 ? day_gap : 0);
        if (b % 6 == 0) {
            char h[4];
            snprintf(h, sizeof(h), "%02d", b % 24);
            lv_obj_t *hl = ui_label(card, g_font_14, COL_DIM, h);
            lv_obj_set_pos(hl, x, top + CHART_H + 6);
        }
        if (!t->bars[b]) continue;
        uint32_t col = lo == hi ? COL_ACCENT2 : t->bars[b] == lo ? COL_GOOD : t->bars[b] == hi ? COL_BAD : COL_WARN;
        int h = 8 + (CHART_H - 8) * t->bars[b] / hi;
        lv_obj_t *bar = lv_obj_create(card);
        lv_obj_remove_style_all(bar);
        lv_obj_set_size(bar, bw, h);
        lv_obj_set_pos(bar, x, top + CHART_H - h);
        lv_obj_set_style_radius(bar, 3, 0);
        lv_obj_set_style_bg_color(bar, lv_color_hex(col), 0);
        lv_obj_set_style_bg_opa(bar, b < t->bar_now ? LV_OPA_30 : LV_OPA_COVER, 0);
        if (b == t->bar_now) {
            lv_obj_set_style_border_color(bar, lv_color_white(), 0);
            lv_obj_set_style_border_width(bar, 2, 0);
        }
    }
}

static void game_cb(lv_event_t *e)
{
    uint32_t appid = (uint32_t)(uintptr_t)lv_event_get_user_data(e);
    games_launch(appid);
    close_detail();
}

// The game being played, then the recent games; a tap starts one on the PC.
static int games_list(lv_obj_t *card, int y)
{
    char buf[48];
    if (g_steam.playing) {
        lv_obj_t *c = ui_caption(card, "PLAYING NOW");
        lv_obj_set_pos(c, 0, y);
        lv_obj_t *n = ui_label(card, g_font_24, COL_DATA3, g_steam.now.name);
        lv_label_set_long_mode(n, LV_LABEL_LONG_DOT);
        lv_obj_set_width(n, INNER_W);
        lv_obj_set_pos(n, 0, y + 24);
        y += 70;
    }
    int shown = 0;
    for (int g = 0; g < g_steam.recent_count && shown < 5; g++) {
        const hub_game_t *gm = &g_steam.recent[g];
        if (g_steam.playing && gm->appid == g_steam.now.appid) continue;
        if (!shown) {
            lv_obj_t *c = ui_caption(card, "RECENT  tap to play");
            lv_obj_set_pos(c, 0, y);
            y += 26;
        }
        lv_obj_t *b = lv_button_create(card);
        lv_obj_remove_style_all(b);
        lv_obj_set_size(b, INNER_W, 48);
        lv_obj_set_pos(b, 0, y);
        lv_obj_set_style_radius(b, 12, 0);
        lv_obj_set_style_bg_color(b, lv_color_hex(COL_CARD_HI), 0);
        lv_obj_set_style_bg_opa(b, LV_OPA_COVER, 0);
        lv_obj_set_style_bg_color(b, lv_color_hex(COL_PRESSED), LV_STATE_PRESSED);
        lv_obj_set_style_pad_hor(b, 14, 0);
        lv_obj_add_event_cb(b, game_cb, LV_EVENT_CLICKED, (void *)(uintptr_t)gm->appid);
        lv_obj_t *n = ui_label(b, g_font_20, COL_TEXT, gm->name);
        lv_label_set_long_mode(n, LV_LABEL_LONG_DOT);
        lv_obj_set_width(n, INNER_W - 180);
        lv_obj_align(n, LV_ALIGN_LEFT_MID, 0, 0);
        games_fmt_ago(buf, sizeof(buf), gm->last);
        lv_obj_t *a = ui_label(b, g_font_16, COL_MUTED, buf);
        lv_obj_align(a, LV_ALIGN_RIGHT_MID, 0, 0);
        y += 56;
        shown++;
    }
    if (!g_steam.playing && !shown) {
        lv_obj_t *m = ui_label(card, g_font_20, COL_MUTED, g_steam.valid ? "No recent games" : "Waiting for the PC");
        lv_obj_set_pos(m, 0, y);
        y += 40;
    }
    return y;
}

static void open_detail(panel_t *p, int i)
{
    close_detail();
    s_mp = p;
    s_mi = i;
    s_power = s_bri = s_kel = NULL;
    const hub_panel_tile_t *t = &p->tiles[i];
    bool tv = strcmp(t->detail, "tv") == 0;
    bool list = strcmp(t->detail, "list") == 0, games = strcmp(t->detail, "games") == 0;

    s_modal = lv_obj_create(lv_layer_top());
    lv_obj_remove_style_all(s_modal);
    lv_obj_set_size(s_modal, LV_PCT(100), LV_PCT(100));
    lv_obj_set_style_bg_color(s_modal, lv_color_black(), 0);
    lv_obj_set_style_bg_opa(s_modal, LV_OPA_70, 0);
    lv_obj_add_flag(s_modal, LV_OBJ_FLAG_CLICKABLE);
    lv_obj_add_event_cb(s_modal, close_cb, LV_EVENT_CLICKED, NULL);

    lv_obj_t *card = ui_card(s_modal);
    lv_obj_set_size(card, 600, tv ? 440 : 290);
    lv_obj_center(card);
    lv_obj_add_flag(card, LV_OBJ_FLAG_CLICKABLE);
    lv_obj_remove_flag(card, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_set_style_bg_color(card, lv_color_hex(COL_CARD), LV_STATE_PRESSED);   // a card, not a button

    char glyph[5];
    lv_obj_t *ic = ui_label(card, g_icon_32, list || games ? t->color : COL_ACCENT, ui_icon_by_name(t->icon, glyph));
    lv_obj_set_pos(ic, 0, 0);
    lv_obj_t *title = ui_label(card, g_font_24, COL_TEXT, t->label);
    lv_obj_set_pos(title, 44, 2);
    lv_obj_t *x = round_button(card, 44, 44, ICON_CLOSE, g_icon_24, NULL);
    lv_obj_align(x, LV_ALIGN_TOP_RIGHT, 0, -6);
    lv_obj_add_event_cb(x, (lv_event_cb_t)close_detail, LV_EVENT_CLICKED, NULL);

    if (list || games) {
        int y = list ? list_rows(card, t, 64) : games_list(card, 64);
        if (list && t->bar_count) {
            bar_chart(card, t, y + 10);
            y += 10 + 26 + CHART_H + 28;
        }
        // Grow to the content, up to the screen less a margin; past that it scrolls.
        // y is where a next row would go: less the gap under the last row.
        if (list && !t->bar_count) y -= 14;
        if (games) y -= 8;
        int h = y + 32 + 2;
        if (h > 456) {
            h = 456;
            lv_obj_add_flag(card, LV_OBJ_FLAG_SCROLLABLE);
        }
        lv_obj_set_height(card, h);
        lv_obj_center(card);
        return;
    }

    if (!tv) {
        s_power = lv_button_create(card);
        lv_obj_remove_style_all(s_power);
        lv_obj_set_size(s_power, 120, 44);
        lv_obj_align(s_power, LV_ALIGN_TOP_RIGHT, -60, -6);
        lv_obj_set_style_radius(s_power, 22, 0);
        lv_obj_set_style_bg_opa(s_power, LV_OPA_COVER, 0);
        lv_obj_t *pl = ui_label(s_power, g_font_20, COL_TEXT, "");
        lv_obj_center(pl);
        lv_obj_add_event_cb(s_power, power_cb, LV_EVENT_CLICKED, NULL);
        s_bri = slider(card, 80, "BRIGHTNESS", 1, 100, t->bri ? t->bri : 100, &s_bri_val);
        if (t->kmin && t->kmax > t->kmin) {
            s_kel = slider(card, 180, "WHITE  warm - cold", t->kmin, t->kmax, t->k ? t->k : t->kmin, &s_kel_val);
            lv_obj_set_style_bg_color(s_kel, lv_color_hex(0xffa94d), LV_PART_MAIN);
            lv_obj_set_style_bg_grad_color(s_kel, lv_color_hex(0xcfe3ff), LV_PART_MAIN);
            lv_obj_set_style_bg_grad_dir(s_kel, LV_GRAD_DIR_HOR, LV_PART_MAIN);
            lv_obj_set_style_bg_opa(s_kel, LV_OPA_TRANSP, LV_PART_INDICATOR);
        }
        lv_obj_send_event(s_bri, LV_EVENT_VALUE_CHANGED, NULL);
        if (s_kel) lv_obj_send_event(s_kel, LV_EVENT_VALUE_CHANGED, NULL);
        sync_detail();
        return;
    }

    // TV remote. Keys are Android TV key names; the companion sends them to the
    // tile's remote entity.
    const int B = 76, G = 12;
    int cx = 240, top = 70;   // the d-pad centred between the left column and the right pair
    round_button(card, B, B, ICON_POWER_SETTINGS_NEW, g_icon_32, "POWER");
    lv_obj_set_pos(lv_obj_get_child(card, -1), 0, top);
    round_button(card, B, B, ICON_VOLUME_OFF, g_icon_32, "MUTE");
    lv_obj_set_pos(lv_obj_get_child(card, -1), 0, top + B + G);
    round_button(card, B, B, ICON_ARROW_BACK, g_icon_32, "BACK");
    lv_obj_set_pos(lv_obj_get_child(card, -1), 0, top + 2 * (B + G));
    round_button(card, B, B, ICON_HOME, g_icon_32, "HOME");
    lv_obj_set_pos(lv_obj_get_child(card, -1), 0, top + 3 * (B + G));

    static const struct { const char *g, *key; int dx, dy; } pad[] = {
        {ICON_KEYBOARD_ARROW_UP, "DPAD_UP", 0, -1}, {ICON_KEYBOARD_ARROW_DOWN, "DPAD_DOWN", 0, 1},
        {ICON_KEYBOARD_ARROW_LEFT, "DPAD_LEFT", -1, 0}, {ICON_KEYBOARD_ARROW_RIGHT, "DPAD_RIGHT", 1, 0},
    };
    int py = top + 1 * (B + G) + 20;
    for (int k = 0; k < 4; k++) {
        lv_obj_t *b = round_button(card, B, B, pad[k].g, g_icon_48, pad[k].key);
        lv_obj_set_pos(b, cx - B / 2 + pad[k].dx * (B + G), py + pad[k].dy * (B + G));
    }
    lv_obj_t *ok = round_button(card, B, B, "OK", g_font_20, "DPAD_CENTER");
    lv_obj_set_pos(ok, cx - B / 2, py);
    lv_obj_set_style_bg_color(ok, lv_color_hex(COL_ACCENT), 0);
    lv_obj_set_style_text_color(lv_obj_get_child(ok, 0), lv_color_hex(COL_BG), 0);

    static const struct { const char *t, *key; int col, row; bool icon; } side[] = {
        {ICON_VOLUME_UP, "VOLUME_UP", 0, 0, true}, {ICON_VOLUME_DOWN, "VOLUME_DOWN", 0, 1, true},
        {"CH +", "CHANNEL_UP", 1, 0, false}, {"CH -", "CHANNEL_DOWN", 1, 1, false},
        {ICON_PLAY_ARROW, "MEDIA_PLAY_PAUSE", 0, 2, true}, {"INFO", "INFO", 1, 2, false},
    };
    for (int k = 0; k < 6; k++) {
        lv_obj_t *b = round_button(card, B, B, side[k].t, side[k].icon ? g_icon_32 : g_font_16, side[k].key);
        lv_obj_set_pos(b, 568 - 2 * B - G + side[k].col * (B + G), top + side[k].row * (B + G));
    }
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
        if (p->tiles[i].tap || p->tiles[i].detail[0]) {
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
    p->tiles = heap_caps_calloc(HUB_MAX_PANEL, sizeof(hub_panel_tile_t), MALLOC_CAP_SPIRAM);
    if (!p->tiles) return;   // no grid: panel_set leaves this panel alone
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

// Rebuild only when the tiles themselves change (count, label, tap); a new value or
// state just restyles, so a lamp toggle doesn't flash the whole page.
void panel_set(const char *name, const hub_panel_tile_t *tiles, int n)
{
    for (int idx = 0; idx < 2; idx++) {
        panel_t *p = &s_panels[idx];
        if (strcmp(p->name, name) != 0 || !p->grid) continue;
        bool same = n == p->count;
        for (int i = 0; same && i < n; i++) {
            same = strcmp(tiles[i].label, p->tiles[i].label) == 0 && tiles[i].tap == p->tiles[i].tap &&
                   strcmp(tiles[i].detail, p->tiles[i].detail) == 0;   // whether a tap opens it
        }
        // An open list shows the tile's rows as they were: open it again when they change.
        bool reopen = s_modal && s_mp == p && s_mi < n && strcmp(p->tiles[s_mi].detail, "list") == 0 &&
                      memcmp(&p->tiles[s_mi], &tiles[s_mi], sizeof(hub_panel_tile_t)) != 0;
        memcpy(p->tiles, tiles, sizeof(hub_panel_tile_t) * n);
        p->count = n;
        if (same && n) {
            for (int i = 0; i < n; i++) style_tile(p, i);
        } else {
            if (s_modal && s_mp == p) close_detail();   // its tile may be gone
            build(p, idx);
        }
        if (s_modal && s_mp == p) sync_detail();
        if (reopen && s_modal) open_detail(p, s_mi);
    }
}
