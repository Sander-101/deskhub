// Claude Code work map: what the latest Claude Code session on the PC is doing.
//
// CLAUDE sits in the middle with one station per kind of step around it (You,
// Model, Files, Shell, ...). A station flashes when a step of its kind finishes,
// then stays lit in its colour with a count; red when its latest step failed. The card on the right names the
// session's folder, says whether it works or waits, and lists the latest steps.
// The companion sends {"type":"map",...} from the Claude Code hooks (claude_map.py).
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <time.h>

#include "icons.h"
#include "ui.h"
#include "ui_internal.h"

hub_map_t g_map;

typedef struct {
    const char *name;
    const char *glyph;
    uint32_t color;
} station_t;

// The same order as STATIONS in claude_map.py; You on top, then clockwise.
static const station_t ST[HUB_MAP_STATIONS] = {
    {"You", ICON_PERSON, COL_ACCENT},
    {"Model", ICON_MEMORY, COL_DATA3},
    {"Files", ICON_DESCRIPTION, COL_ACCENT2},
    {"Shell", ICON_TERMINAL, COL_GOOD},
    {"Network", ICON_PUBLIC, COL_CYAN},
    {"Browser", ICON_WEB, 0xff8a5c},
    {"Agents", ICON_ACCOUNT_TREE, 0xf472b6},
    {"Skills", ICON_BOLT, 0xffd166},
    {"Tasks", ICON_CHECKLIST, 0x7dd3fc},
    {"MCP", ICON_EXTENSION, 0xa3e635},
};

#define DOT 52          // station circle
#define CORE 104        // CLAUDE in the middle
#define FLASH_MS 2500   // a station's flash fades over this long
#define REST_OPA 40     // a used station's fill once the flash is over
#define ROW_H 32

static lv_obj_t *s_dot[HUB_MAP_STATIONS], *s_glyph[HUB_MAP_STATIONS], *s_name[HUB_MAP_STATIONS];
static lv_obj_t *s_line[HUB_MAP_STATIONS];
static lv_point_precise_t s_pts[HUB_MAP_STATIONS][2];
static lv_obj_t *s_core, *s_core_lbl;
static lv_obj_t *s_proj, *s_state, *s_steps_cap, *s_hint;
static lv_obj_t *s_row[HUB_MAP_LOG], *s_row_icon[HUB_MAP_LOG], *s_row_name[HUB_MAP_LOG], *s_row_ago[HUB_MAP_LOG];
static int s_rows;                            // rows that fit
static time_t s_seen[HUB_MAP_STATIONS];       // the last `at` shown, to flash only new steps

// ---- flashes ---------------------------------------------------------------

static void opa_cb(void *var, int32_t v)
{
    lv_obj_set_style_bg_opa(var, (lv_opa_t)v, 0);
}

static void flash(lv_obj_t *obj, int32_t from, int32_t to)
{
    lv_anim_delete(obj, opa_cb);
    lv_anim_t a;
    lv_anim_init(&a);
    lv_anim_set_var(&a, obj);
    lv_anim_set_exec_cb(&a, opa_cb);
    lv_anim_set_values(&a, from, to);
    lv_anim_set_duration(&a, FLASH_MS);
    lv_anim_set_path_cb(&a, lv_anim_path_ease_out);
    lv_anim_start(&a);
}

// ---- building --------------------------------------------------------------

static lv_obj_t *circle(lv_obj_t *parent, int size)
{
    lv_obj_t *c = lv_obj_create(parent);
    lv_obj_remove_style_all(c);
    lv_obj_set_size(c, size, size);
    lv_obj_set_style_radius(c, LV_RADIUS_CIRCLE, 0);
    lv_obj_set_style_bg_color(c, lv_color_hex(COL_CARD), 0);
    lv_obj_set_style_bg_opa(c, LV_OPA_COVER, 0);
    lv_obj_set_style_border_color(c, lv_color_hex(COL_BORDER), 0);
    lv_obj_set_style_border_width(c, 2, 0);
    lv_obj_remove_flag(c, LV_OBJ_FLAG_SCROLLABLE | LV_OBJ_FLAG_CLICKABLE);
    return c;
}

void map_page_create(lv_obj_t *page)
{
    // The map on the left, as tall as the page; the card takes the rest.
    int r = SUBVIEW_H / 2 - 40;                 // station ring radius: 180 beside a rail
    int map_w = 2 * (r + 40);
    int cx = map_w / 2, cy = SUBVIEW_H / 2 - 10;  // room for the names under the bottom stations

    lv_obj_t *map = lv_obj_create(page);
    lv_obj_remove_style_all(map);
    lv_obj_set_size(map, map_w, SUBVIEW_H);
    lv_obj_set_pos(map, 0, 0);
    lv_obj_remove_flag(map, LV_OBJ_FLAG_SCROLLABLE | LV_OBJ_FLAG_CLICKABLE);

    for (int i = 0; i < HUB_MAP_STATIONS; i++) {
        float a = (float)(i * 2 * M_PI / HUB_MAP_STATIONS - M_PI / 2);
        float dx = cosf(a), dy = sinf(a);
        int sx = cx + (int)lroundf(r * dx), sy = cy + (int)lroundf(r * dy);

        // A spoke from CLAUDE's edge to the station's.
        s_pts[i][0].x = cx + (CORE / 2 + 4) * dx;
        s_pts[i][0].y = cy + (CORE / 2 + 4) * dy;
        s_pts[i][1].x = sx - (DOT / 2 + 4) * dx;
        s_pts[i][1].y = sy - (DOT / 2 + 4) * dy;
        s_line[i] = lv_line_create(map);
        lv_line_set_points(s_line[i], s_pts[i], 2);
        lv_obj_set_style_line_width(s_line[i], 2, 0);
        lv_obj_set_style_line_rounded(s_line[i], true, 0);
        lv_obj_set_style_line_color(s_line[i], lv_color_hex(COL_BORDER), 0);

        s_dot[i] = circle(map, DOT);
        lv_obj_set_pos(s_dot[i], sx - DOT / 2, sy - DOT / 2);
        s_glyph[i] = ui_label(s_dot[i], g_icon_24, COL_DIM, ST[i].glyph);
        lv_obj_center(s_glyph[i]);

        s_name[i] = ui_label(map, g_font_14, COL_MUTED, ST[i].name);
        lv_obj_set_width(s_name[i], 96);
        lv_obj_set_style_text_align(s_name[i], LV_TEXT_ALIGN_CENTER, 0);
        lv_obj_set_pos(s_name[i], sx - 48, sy + DOT / 2 + 2);
    }

    s_core = circle(map, CORE);
    lv_obj_set_pos(s_core, cx - CORE / 2, cy - CORE / 2);
    lv_obj_set_style_border_width(s_core, 3, 0);
    lv_obj_set_style_bg_opa(s_core, LV_OPA_TRANSP, 0);   // lit up by flash() only
    s_core_lbl = ui_label(s_core, g_font_16, COL_TEXT, "CLAUDE");
    lv_obj_set_style_text_letter_space(s_core_lbl, 2, 0);
    lv_obj_center(s_core_lbl);

    // The session card.
    int card_x = map_w + 12;
    lv_obj_t *card = ui_card(page);
    lv_obj_set_pos(card, card_x, 0);
    lv_obj_set_size(card, CONTENT_W - card_x, SUBVIEW_H);
    int w = CONTENT_W - card_x - 2 * 16 - 2;   // inside the padding and the hairline

    lv_obj_t *cap = ui_caption(card, "SESSION");
    lv_obj_set_pos(cap, 0, 0);
    s_proj = ui_label(card, g_font_24, COL_TEXT, "");
    lv_obj_set_width(s_proj, w);
    ui_marquee(s_proj);
    lv_obj_set_pos(s_proj, 0, 24);
    s_state = ui_label(card, g_font_16, COL_MUTED, "");
    lv_obj_set_pos(s_state, 0, 58);

    s_steps_cap = ui_caption(card, "LATEST STEPS");
    lv_obj_set_pos(s_steps_cap, 0, 100);
    s_hint = ui_label(card, g_font_14, COL_DIM,
                      "Claude Code in a terminal on the PC shows up here. Sessions on the web don't.");
    lv_obj_set_width(s_hint, w);
    lv_label_set_long_mode(s_hint, LV_LABEL_LONG_WRAP);
    lv_obj_set_pos(s_hint, 0, 126);

    s_rows = (SUBVIEW_H - 2 * 16 - 126) / ROW_H;
    if (s_rows > HUB_MAP_LOG) s_rows = HUB_MAP_LOG;
    for (int k = 0; k < s_rows; k++) {
        lv_obj_t *row = lv_obj_create(card);
        lv_obj_remove_style_all(row);
        lv_obj_set_size(row, w, ROW_H);
        lv_obj_set_pos(row, 0, 124 + k * ROW_H);
        lv_obj_remove_flag(row, LV_OBJ_FLAG_SCROLLABLE | LV_OBJ_FLAG_CLICKABLE);
        s_row[k] = row;
        s_row_icon[k] = ui_label(row, g_icon_20, COL_DIM, "");
        lv_obj_align(s_row_icon[k], LV_ALIGN_LEFT_MID, 0, 0);
        s_row_name[k] = ui_label(row, g_font_16, COL_TEXT, "");
        lv_label_set_long_mode(s_row_name[k], LV_LABEL_LONG_DOT);
        lv_obj_set_width(s_row_name[k], w - 28 - 44);
        lv_obj_align(s_row_name[k], LV_ALIGN_LEFT_MID, 28, 0);
        s_row_ago[k] = ui_label(row, g_font_14, COL_DIM, "");
        lv_obj_set_width(s_row_ago[k], 42);
        lv_obj_set_style_text_align(s_row_ago[k], LV_TEXT_ALIGN_RIGHT, 0);
        lv_obj_align(s_row_ago[k], LV_ALIGN_RIGHT_MID, 0, 0);
    }
    map_refresh();
}

// ---- updating --------------------------------------------------------------

static bool clock_set(time_t now)
{
    struct tm tm;
    localtime_r(&now, &tm);
    return tm.tm_year >= 120;   // NTP has run
}

static void fmt_ago(char *buf, size_t n, time_t t, time_t now)
{
    long s = (long)(now - t);
    if (!t || !clock_set(now)) buf[0] = 0;
    else if (s < 5) strlcpy(buf, "now", n);
    else if (s < 60) snprintf(buf, n, "%lds", s);
    else if (s < 3600) snprintf(buf, n, "%ldm", s / 60);
    else snprintf(buf, n, "%ldh", s / 3600);
}

// The station's colour, or red while its latest step is a failed one.
static uint32_t station_color(int i)
{
    return g_map.err[i] ? COL_BAD : ST[i].color;
}

static void station_rest(int i, bool used)
{
    uint32_t c = used ? station_color(i) : COL_BORDER;
    lv_obj_set_style_border_color(s_dot[i], lv_color_hex(c), 0);
    lv_obj_set_style_bg_color(s_dot[i], lv_color_hex(used ? c : COL_CARD), 0);
    if (!lv_anim_get(s_dot[i], opa_cb)) lv_obj_set_style_bg_opa(s_dot[i], used ? REST_OPA : LV_OPA_COVER, 0);
    lv_obj_set_style_text_color(s_glyph[i], lv_color_hex(used ? c : COL_DIM), 0);
    lv_obj_set_style_line_color(s_line[i], lv_color_hex(c), 0);
    lv_obj_set_style_line_opa(s_line[i], used ? LV_OPA_60 : LV_OPA_COVER, 0);
}

static void refresh_rows(void)
{
    time_t now = time(NULL);
    bool any = g_pc_online && g_map.active && g_map.log_count > 0;
    if (any) lv_obj_add_flag(s_hint, LV_OBJ_FLAG_HIDDEN);
    else lv_obj_remove_flag(s_hint, LV_OBJ_FLAG_HIDDEN);
    for (int k = 0; k < s_rows; k++) {
        if (!any || k >= g_map.log_count) {
            lv_obj_add_flag(s_row[k], LV_OBJ_FLAG_HIDDEN);
            continue;
        }
        int st = g_map.log_st[k];
        lv_obj_remove_flag(s_row[k], LV_OBJ_FLAG_HIDDEN);
        if (strcmp(lv_label_get_text(s_row_icon[k]), ST[st].glyph) != 0) lv_label_set_text(s_row_icon[k], ST[st].glyph);
        bool fail = g_map.log_fail[k];
        lv_obj_set_style_text_color(s_row_icon[k], lv_color_hex(fail ? COL_BAD : ST[st].color), 0);
        lv_obj_set_style_text_color(s_row_name[k], lv_color_hex(fail ? COL_BAD : COL_TEXT), 0);
        if (strcmp(lv_label_get_text(s_row_name[k]), g_map.log_name[k]) != 0) lv_label_set_text(s_row_name[k], g_map.log_name[k]);
        char ago[12];
        fmt_ago(ago, sizeof(ago), g_map.log_t[k], now);
        if (strcmp(lv_label_get_text(s_row_ago[k]), ago) != 0) lv_label_set_text(s_row_ago[k], ago);
    }
}

void map_refresh(void)
{
    if (!s_core) return;
    bool on = g_pc_online && g_map.valid && g_map.active;
    // A session on another machine (Remote Control on a server) shows that machine.
    lv_label_set_text(s_core_lbl, on && g_map.device[0] ? g_map.device : "CLAUDE");
    time_t now = time(NULL);
    int newest = -1;
    for (int i = 0; i < HUB_MAP_STATIONS; i++) {
        bool used = on && g_map.count[i] > 0;
        char name[24];
        if (used) snprintf(name, sizeof(name), "%s %d", ST[i].name, g_map.count[i]);
        else strlcpy(name, ST[i].name, sizeof(name));
        if (strcmp(lv_label_get_text(s_name[i]), name) != 0) lv_label_set_text(s_name[i], name);
        // A step that just finished: flash. Older ones (e.g. after a reconnect) just show.
        time_t at = on ? g_map.at[i] : 0;
        bool fresh = at > s_seen[i] && (!clock_set(now) || now - at < 10);
        s_seen[i] = at;
        station_rest(i, used || at);
        if (fresh) {
            lv_obj_set_style_bg_color(s_dot[i], lv_color_hex(station_color(i)), 0);
            flash(s_dot[i], LV_OPA_COVER, REST_OPA);
            if (newest < 0 || at > g_map.at[newest]) newest = i;
        }
    }
    if (newest >= 0) {
        lv_obj_set_style_bg_color(s_core, lv_color_hex(station_color(newest)), 0);
        flash(s_core, LV_OPA_50, LV_OPA_TRANSP);
    }

    // CLAUDE's ring and the state line.
    const char *state = "";
    uint32_t col = COL_BORDER, text = COL_MUTED;
    if (!g_pc_online) {
        state = "PC offline";
    } else if (!on) {
        state = "No Claude Code session";
    } else if (!strcmp(g_map.state, "working")) {
        state = "Working", col = text = COL_GOOD;
    } else if (!strcmp(g_map.state, "permission")) {
        state = "Needs your permission", col = text = COL_ACCENT;
    } else if (!strcmp(g_map.state, "input")) {
        state = "Waiting for you", col = text = COL_ACCENT;
    } else if (!strcmp(g_map.state, "idle")) {
        state = "Finished";
    }
    lv_obj_set_style_border_color(s_core, lv_color_hex(col), 0);
    lv_obj_set_style_text_color(s_state, lv_color_hex(text), 0);
    if (strcmp(lv_label_get_text(s_state), state) != 0) lv_label_set_text(s_state, state);
    const char *proj = on && g_map.project[0] ? g_map.project : "--";
    if (strcmp(lv_label_get_text(s_proj), proj) != 0) lv_label_set_text(s_proj, proj);
    refresh_rows();
}

// Once a second: the "12s" / "3m" next to each step.
void map_tick(void)
{
    if (s_core) refresh_rows();
}

void ui_set_map(const hub_map_t *m)
{
    g_map = *m;
    map_refresh();
}
