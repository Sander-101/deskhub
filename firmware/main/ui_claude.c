// AI agent usage (Claude Code, Codex or Antigravity, see g_claude.provider):
// plan limits plus token totals from local transcripts, sent by the companion.
#include <stdio.h>
#include <string.h>

#include "icons.h"
#include "ui_internal.h"

#define CARD_W ((CONTENT_W - 2 * 12) / 3)
#define TOP_H (UI_COMPACT ? 150 : 166)
#define HIST_CHART_H (SUBVIEW_H - TOP_H - 12 - 32 - 24 - 32)   // 122 beside a rail
#define SWITCH_H 40
#define CHART_W 400

hub_claude_t g_claude;

// A limit card, all left-aligned: caption, percentage, bar, reset time, then a
// muted line ("as of ...", or what an estimate means).
typedef struct {
    lv_obj_t *bar, *pct, *big, *sub, *reset;
    lv_obj_t *pool_name[HUB_CLAUDE_POOLS], *pool_pct[HUB_CLAUDE_POOLS], *pool_bar[HUB_CLAUDE_POOLS];
    int pool_count;
    int inner_h;
} limit_card_t;

static limit_card_t s_5h, s_7d;
static lv_obj_t *s_today_val[4];
static lv_obj_t *s_chart, *s_day_lbl[HUB_CLAUDE_DAYS], *s_peak;
static lv_chart_series_t *s_ser;
static lv_obj_t *s_model_name[HUB_CLAUDE_MODELS], *s_model_bar[HUB_CLAUDE_MODELS], *s_model_val[HUB_CLAUDE_MODELS];
static lv_obj_t *s_offline, *s_hist;
static int s_models_h, s_models_x;

// Model rows (name, tokens, bar) spread from under the caption down to the
// card's bottom edge. One or two models sit packed under the caption on the
// pitch four would use, so they don't end up far apart.
static void place_model(int i, int count)
{
    const int first = 28, row = 28;   // name on top, its bar 22 px lower
    int slots = count < 3 ? HUB_CLAUDE_MODELS : count;
    int pitch = (s_models_h - first - row) / (slots - 1);
    int y = first + i * pitch;
    lv_obj_set_pos(s_model_name[i], s_models_x, y);
    lv_obj_set_pos(s_model_val[i], s_models_x + lv_obj_get_width(s_model_bar[i]) - 80, y + 2);
    lv_obj_set_pos(s_model_bar[i], s_models_x, y + 22);
}

lv_obj_t *claude_history_card(void)
{
    return s_hist;
}

void ui_fmt_tokens(char *buf, size_t n, double t)
{
    if (t >= 1e9) snprintf(buf, n, "%.1fB", t / 1e9);
    else if (t >= 1e6) snprintf(buf, n, "%.1fM", t / 1e6);
    else if (t >= 1e3) snprintf(buf, n, "%.0fK", t / 1e3);
    else snprintf(buf, n, "%d", (int)t);
}

void ui_fmt_countdown(char *buf, size_t n, time_t reset)
{
    long s = (long)(reset - time(NULL));
    if (reset == 0) {
        buf[0] = 0;   // no reset time reported
    } else if (s <= 0) {
        strlcpy(buf, "Resetting now", n);
    } else if (s >= 86400) {
        struct tm tm;
        char when[24], t[16];
        localtime_r(&reset, &tm);
        strftime(when, sizeof(when), "%a", &tm);
        ui_fmt_clock(t, sizeof(t), reset);
        snprintf(buf, n, "Resets %s %s", when, t);
    } else if (s >= 3600) {
        snprintf(buf, n, "Resets in %ldh %02ldm", s / 3600, (s / 60) % 60);
    } else {
        snprintf(buf, n, "Resets in %ldm", (s + 59) / 60);
    }
}

uint32_t ui_level_color(float pct)
{
    return pct >= 80 ? COL_BAD : pct >= 50 ? COL_WARN : COL_GOOD;
}

uint32_t ui_remaining_color(float pct)
{
    return pct <= 20 ? COL_BAD : pct <= 50 ? COL_WARN : COL_GOOD;
}

static void make_limit_card(lv_obj_t *page, limit_card_t *c, int x, const char *title)
{
    lv_obj_t *card = ui_card(page);
    lv_obj_set_size(card, CARD_W, TOP_H);
    lv_obj_set_pos(card, x, 0);
    const int inner = CARD_W - 32;
    lv_obj_t *t = ui_caption(card, title);
    lv_obj_set_pos(t, 0, 0);

    c->pct = ui_label(card, g_font_28, COL_TEXT, "");
    lv_obj_set_pos(c->pct, 0, 22);
    // Shown instead of the percentage and bar when there is no limit data.
    c->big = ui_label(card, g_font_28, COL_TEXT, "");
    lv_obj_set_pos(c->big, 0, 22);

    c->bar = ui_bar(card, COL_GOOD);
    lv_obj_set_size(c->bar, inner, 8);
    lv_obj_set_pos(c->bar, 0, 62);

    for (int i = 0; i < HUB_CLAUDE_POOLS; i++) {
        c->pool_name[i] = ui_label(card, g_font_14, COL_MUTED, "");
        lv_obj_set_width(c->pool_name[i], inner - 60);
        lv_label_set_long_mode(c->pool_name[i], LV_LABEL_LONG_DOT);
        c->pool_pct[i] = ui_label(card, g_font_16, COL_TEXT, "");
        lv_obj_set_width(c->pool_pct[i], 56);
        lv_obj_set_style_text_align(c->pool_pct[i], LV_TEXT_ALIGN_RIGHT, 0);
        lv_obj_set_x(c->pool_pct[i], inner - 56);
        c->pool_bar[i] = ui_bar(card, COL_GOOD);
        lv_obj_set_size(c->pool_bar[i], inner, 6);
        lv_obj_add_flag(c->pool_name[i], LV_OBJ_FLAG_HIDDEN);
        lv_obj_add_flag(c->pool_pct[i], LV_OBJ_FLAG_HIDDEN);
        lv_obj_add_flag(c->pool_bar[i], LV_OBJ_FLAG_HIDDEN);
    }

    c->reset = ui_label(card, g_font_16, COL_TEXT, "");
    lv_obj_set_width(c->reset, inner);
    lv_label_set_long_mode(c->reset, LV_LABEL_LONG_DOT);
    c->sub = ui_label(card, g_font_14, COL_MUTED, "");
    lv_obj_set_width(c->sub, inner);
    lv_label_set_long_mode(c->sub, LV_LABEL_LONG_DOT);
    lv_obj_update_layout(card);
    c->inner_h = lv_obj_get_content_height(card);
}

// Fill the card's height: caption at the top, the reset line (and the muted line
// under it, when there is one) at the bottom, percentage and bar centred between.
static void place_limit(limit_card_t *c)
{
    const int cap_h = lv_font_get_line_height(g_font_14), pct_h = lv_font_get_line_height(g_font_28);
    const int sub_h = lv_font_get_line_height(g_font_14);
    bool has_sub = lv_label_get_text(c->sub)[0] != 0;
    // Pool rows show their own resets, so with no reset line their space goes to the rows.
    const int reset_h = c->pool_count > 0 && lv_label_get_text(c->reset)[0] == 0 ? 0 : lv_font_get_line_height(g_font_16);
    int sub_y = c->inner_h - sub_h;
    int reset_y = has_sub ? sub_y - reset_h : c->inner_h - reset_h;
    if (c->pool_count > 0) {
        // Rows spread evenly from under the caption to the bottom, equal gaps around each.
        const int row_h = 24;   // label + 6px bar
        int gap = (reset_y - cap_h - c->pool_count * row_h) / (c->pool_count + 1);
        if (gap < 2) gap = 2;
        for (int i = 0; i < c->pool_count; i++) {
            int y = cap_h + gap + i * (row_h + gap);
            lv_obj_set_pos(c->pool_name[i], 0, y + 1);
            lv_obj_set_y(c->pool_pct[i], y);
            lv_obj_set_pos(c->pool_bar[i], 0, y + 18);
        }
    } else {
        int block = pct_h + 6 + 8;   // percentage, gap, bar
        int top = cap_h + (reset_y - cap_h - block) / 2;
        lv_obj_set_y(c->pct, top);
        lv_obj_set_y(c->big, top);
        lv_obj_set_y(c->bar, top + pct_h + 6);
    }
    lv_obj_set_y(c->reset, reset_y);
    lv_obj_set_y(c->sub, sub_y);
}

static void hide_pools(limit_card_t *c)
{
    c->pool_count = 0;
    for (int i = 0; i < HUB_CLAUDE_POOLS; i++) {
        lv_obj_add_flag(c->pool_name[i], LV_OBJ_FLAG_HIDDEN);
        lv_obj_add_flag(c->pool_pct[i], LV_OBJ_FLAG_HIDDEN);
        lv_obj_add_flag(c->pool_bar[i], LV_OBJ_FLAG_HIDDEN);
    }
}

static void show_bar(limit_card_t *c, bool on)
{
    hide_pools(c);
    if (on) {
        lv_obj_remove_flag(c->bar, LV_OBJ_FLAG_HIDDEN);
        lv_obj_remove_flag(c->pct, LV_OBJ_FLAG_HIDDEN);
        lv_obj_add_flag(c->big, LV_OBJ_FLAG_HIDDEN);
    } else {
        lv_obj_add_flag(c->bar, LV_OBJ_FLAG_HIDDEN);
        lv_obj_add_flag(c->pct, LV_OBJ_FLAG_HIDDEN);
        lv_obj_remove_flag(c->big, LV_OBJ_FLAG_HIDDEN);
    }
}

// Short form for a pool row's label ("3h 10m"); empty when no reset was reported.
static void fmt_pool_reset(char *buf, size_t n, time_t reset)
{
    long s = (long)(reset - time(NULL));
    if (reset == 0) buf[0] = 0;
    else if (s <= 0) strlcpy(buf, "now", n);
    else if (s >= 86400) snprintf(buf, n, "%ldd %ldh", s / 86400, (s / 3600) % 24);
    else if (s >= 3600) snprintf(buf, n, "%ldh %02ldm", s / 3600, (s / 60) % 60);
    else snprintf(buf, n, "%ldm", (s + 59) / 60);
}

static void set_limit(limit_card_t *c, float pct, bool remaining);

static void set_pools(limit_card_t *c, const hub_quota_pool_t *pools, int count)
{
    char buf[12], name[64], when[40];
    if (count == 1) {
        // One thin row would leave the card mostly empty; use the big layout instead.
        set_limit(c, pools[0].pct, true);
        char line[64];
        ui_fmt_countdown(when, sizeof(when), pools[0].reset);
        if (when[0]) snprintf(line, sizeof(line), "%s · %s", pools[0].name, when);
        else strlcpy(line, pools[0].name, sizeof(line));
        // Too wide for the card (e.g. "Claude/GPT · Resets Sun 10:59 PM"): the countdown wins.
        if (when[0] && lv_text_get_width(line, strlen(line), g_font_16, 0) > lv_obj_get_width(c->reset))
            strlcpy(line, when, sizeof(line));
        lv_label_set_text(c->reset, line);
        return;
    }
    lv_obj_add_flag(c->bar, LV_OBJ_FLAG_HIDDEN);
    lv_obj_add_flag(c->pct, LV_OBJ_FLAG_HIDDEN);
    lv_obj_add_flag(c->big, LV_OBJ_FLAG_HIDDEN);
    c->pool_count = count;
    for (int i = 0; i < HUB_CLAUDE_POOLS; i++) {
        if (i < count) {
            uint32_t col = ui_remaining_color(pools[i].pct);
            fmt_pool_reset(when, sizeof(when), pools[i].reset);
            if (when[0]) snprintf(name, sizeof(name), "%s · %s", pools[i].name, when);
            else strlcpy(name, pools[i].name, sizeof(name));
            lv_label_set_text(c->pool_name[i], name);
            snprintf(buf, sizeof(buf), "%d%%", (int)(pools[i].pct + 0.5f));
            lv_label_set_text(c->pool_pct[i], buf);
            lv_obj_set_style_text_color(c->pool_pct[i], lv_color_hex(col), 0);
            lv_bar_set_value(c->pool_bar[i], (int)(pools[i].pct + 0.5f), LV_ANIM_ON);
            ui_bar_set_color(c->pool_bar[i], col);
            lv_obj_remove_flag(c->pool_name[i], LV_OBJ_FLAG_HIDDEN);
            lv_obj_remove_flag(c->pool_pct[i], LV_OBJ_FLAG_HIDDEN);
            lv_obj_remove_flag(c->pool_bar[i], LV_OBJ_FLAG_HIDDEN);
        } else {
            lv_obj_add_flag(c->pool_name[i], LV_OBJ_FLAG_HIDDEN);
            lv_obj_add_flag(c->pool_pct[i], LV_OBJ_FLAG_HIDDEN);
            lv_obj_add_flag(c->pool_bar[i], LV_OBJ_FLAG_HIDDEN);
        }
    }
    lv_label_set_text(c->reset, "");   // each pool row carries its own reset
}

static void set_limit(limit_card_t *c, float pct, bool remaining)
{
    char buf[12];
    uint32_t color = remaining ? ui_remaining_color(pct) : ui_level_color(pct);
    show_bar(c, true);
    lv_bar_set_value(c->bar, (int)(pct + 0.5f), LV_ANIM_ON);
    ui_bar_set_color(c->bar, color);
    snprintf(buf, sizeof(buf), "%d%%", (int)(pct + 0.5f));
    lv_label_set_text(c->pct, buf);
    lv_obj_set_style_text_color(c->pct, lv_color_hex(color), 0);
}

// Usage (0) and the Claude Code work map (1) share the page, ORBIIT-style: a
// segmented switcher on top, the map's own rail tab is gone.
static lv_obj_t *s_views[2], *s_switch, *s_seg[2];
static int s_view;

void claude_set_view(int v)
{
    if (!s_views[0]) return;
    s_view = v;
    for (int i = 0; i < 2; i++) {
        if (i == v) lv_obj_remove_flag(s_views[i], LV_OBJ_FLAG_HIDDEN);
        else lv_obj_add_flag(s_views[i], LV_OBJ_FLAG_HIDDEN);
        lv_obj_set_style_bg_opa(s_seg[i], i == v ? LV_OPA_COVER : LV_OPA_TRANSP, 0);
        lv_obj_set_style_text_color(lv_obj_get_child(s_seg[i], 0), lv_color_hex(i == v ? COL_BG : COL_MUTED), 0);
    }
}

// The Work map view exists only while the "map" page is turned on.
void claude_set_map_enabled(bool on)
{
    if (!s_switch) return;
    if (on) lv_obj_remove_flag(s_switch, LV_OBJ_FLAG_HIDDEN);
    else lv_obj_add_flag(s_switch, LV_OBJ_FLAG_HIDDEN);
    if (!on && s_view) claude_set_view(0);
}

static void seg_cb(lv_event_t *e)
{
    claude_set_view((int)(intptr_t)lv_event_get_user_data(e));
}

static lv_obj_t *make_view(lv_obj_t *page)
{
    lv_obj_t *v = lv_obj_create(page);
    lv_obj_remove_style_all(v);
    lv_obj_set_size(v, CONTENT_W, SUBVIEW_H);
    lv_obj_set_pos(v, 0, SUBVIEW_Y);
    lv_obj_remove_flag(v, LV_OBJ_FLAG_SCROLLABLE);
    return v;
}

void claude_create(lv_obj_t *page)
{
    s_switch = lv_obj_create(page);
    lv_obj_remove_style_all(s_switch);
    lv_obj_set_size(s_switch, 2 * 128 + 8, SWITCH_H);
    lv_obj_set_pos(s_switch, 0, 0);
    lv_obj_set_style_radius(s_switch, SWITCH_H / 2, 0);
    lv_obj_set_style_bg_color(s_switch, lv_color_hex(COL_CARD), 0);
    lv_obj_set_style_bg_opa(s_switch, LV_OPA_COVER, 0);
    lv_obj_set_style_border_color(s_switch, lv_color_hex(COL_BORDER), 0);
    lv_obj_set_style_border_width(s_switch, 1, 0);
    lv_obj_remove_flag(s_switch, LV_OBJ_FLAG_SCROLLABLE);
    static const char *labels[2] = {"Usage", "Work map"};
    for (int i = 0; i < 2; i++) {
        lv_obj_t *b = lv_button_create(s_switch);
        lv_obj_remove_style_all(b);
        lv_obj_set_size(b, 128, SWITCH_H - 8);
        lv_obj_set_pos(b, 4 + i * 128, 3);
        lv_obj_set_style_radius(b, (SWITCH_H - 8) / 2, 0);
        lv_obj_set_style_bg_color(b, lv_color_hex(COL_ACCENT), 0);
        lv_obj_set_ext_click_area(b, 6);
        lv_obj_t *l = ui_label(b, g_font_16, COL_MUTED, labels[i]);
        lv_obj_center(l);
        lv_obj_add_event_cb(b, seg_cb, LV_EVENT_CLICKED, (void *)(intptr_t)i);
        s_seg[i] = b;
    }
    s_views[0] = make_view(page);
    s_views[1] = make_view(page);
    map_page_create(s_views[1]);
    claude_set_view(0);
    page = s_views[0];

    make_limit_card(page, &s_5h, 0, "5-HOUR LIMIT");
    make_limit_card(page, &s_7d, CARD_W + 12, "WEEKLY LIMIT");

    lv_obj_t *today = ui_card(page);
    lv_obj_set_size(today, CARD_W, TOP_H);
    lv_obj_set_pos(today, 2 * (CARD_W + 12), 0);
    lv_obj_t *t = ui_caption(today, "TODAY");
    lv_obj_set_pos(t, 0, 0);
    // Rows spread from under the caption to the card's bottom edge.
    lv_obj_update_layout(today);
    const int row_h = lv_font_get_line_height(g_font_16), first = lv_font_get_line_height(g_font_14) + 6;
    const int pitch = (lv_obj_get_content_height(today) - first - row_h) / 3;
    static const char *names[4] = {"Tokens", "Output", "Messages", "Last hour"};
    for (int i = 0; i < 4; i++) {
        lv_obj_t *n = ui_label(today, g_font_16, COL_MUTED, names[i]);
        lv_obj_set_pos(n, 0, first + i * pitch);
        s_today_val[i] = ui_label(today, g_font_16, COL_TEXT, "--");
        lv_obj_set_width(s_today_val[i], 90);
        lv_obj_set_style_text_align(s_today_val[i], LV_TEXT_ALIGN_RIGHT, 0);
        lv_obj_set_pos(s_today_val[i], CARD_W - 32 - 90, first + i * pitch);
    }

    lv_obj_t *hist = ui_card(page);
    s_hist = hist;
    lv_obj_set_size(hist, CONTENT_W, SUBVIEW_H - TOP_H - 12);
    lv_obj_set_pos(hist, 0, TOP_H + 12);
    lv_obj_t *h = ui_caption(hist, "LAST 7 DAYS");
    lv_obj_set_pos(h, 0, 0);
    s_peak = ui_label(hist, g_font_14, COL_DIM, "");
    lv_obj_align(s_peak, LV_ALIGN_TOP_LEFT, CHART_W - 150, 0);
    lv_obj_set_width(s_peak, 150);
    lv_obj_set_style_text_align(s_peak, LV_TEXT_ALIGN_RIGHT, 0);

    s_chart = lv_chart_create(hist);
    lv_obj_set_size(s_chart, CHART_W, HIST_CHART_H);
    lv_obj_set_pos(s_chart, 0, 24);
    lv_chart_set_type(s_chart, LV_CHART_TYPE_BAR);
    lv_chart_set_point_count(s_chart, HUB_CLAUDE_DAYS);
    lv_chart_set_div_line_count(s_chart, 0, 0);
    lv_obj_set_style_bg_opa(s_chart, LV_OPA_TRANSP, 0);
    lv_obj_set_style_border_width(s_chart, 0, 0);
    lv_obj_set_style_pad_all(s_chart, 0, 0);
    lv_obj_set_style_pad_column(s_chart, 14, 0);
    lv_obj_set_style_radius(s_chart, 6, LV_PART_ITEMS);
    lv_obj_set_style_bg_grad_color(s_chart, lv_color_lighten(lv_color_hex(ui_agent_color()), 110), LV_PART_ITEMS);
    lv_obj_set_style_bg_grad_dir(s_chart, LV_GRAD_DIR_VER, LV_PART_ITEMS);
    s_ser = lv_chart_add_series(s_chart, lv_color_hex(ui_agent_color()), LV_CHART_AXIS_PRIMARY_Y);
    for (int i = 0; i < HUB_CLAUDE_DAYS; i++) {
        s_day_lbl[i] = ui_label(hist, g_font_14, COL_MUTED, "");
        lv_obj_set_width(s_day_lbl[i], CHART_W / HUB_CLAUDE_DAYS);
        lv_obj_set_style_text_align(s_day_lbl[i], LV_TEXT_ALIGN_CENTER, 0);
        lv_obj_set_pos(s_day_lbl[i], i * CHART_W / HUB_CLAUDE_DAYS, 24 + HIST_CHART_H + 6);
    }

    const int mx = CHART_W + 28, mw = CONTENT_W - 32 - mx;
    lv_obj_t *mt = ui_caption(hist, "MODELS TODAY");
    lv_obj_set_pos(mt, mx, 0);
    lv_obj_update_layout(hist);
    s_models_h = lv_obj_get_content_height(hist);
    s_models_x = mx;
    for (int i = 0; i < HUB_CLAUDE_MODELS; i++) {
        s_model_name[i] = ui_label(hist, g_font_16, COL_TEXT, "");
        s_model_val[i] = ui_label(hist, g_font_14, COL_MUTED, "");
        lv_obj_set_width(s_model_val[i], 80);
        lv_obj_set_style_text_align(s_model_val[i], LV_TEXT_ALIGN_RIGHT, 0);
        s_model_bar[i] = ui_bar(hist, ui_agent_color());
        lv_obj_set_size(s_model_bar[i], mw, 6);
        place_model(i, 1);
    }

    // In the history card's header, where it can't sit on the chart.
    s_offline = ui_label(hist, g_font_14, COL_DIM, "Start the companion app on your PC");
    lv_obj_align(s_offline, LV_ALIGN_TOP_RIGHT, 0, 0);

    claude_refresh();
}

// Claude Code only reports limits from an interactive session, so they can go
// stale. Show when they were measured once they are old.
static void set_asof(lv_obj_t *label, time_t updated)
{
    char buf[32] = "";
    if (ui_limits_stale(updated)) ui_fmt_asof(buf, sizeof(buf), updated);
    lv_label_set_text(label, buf);
}

static void refresh_limits(void)
{
    const hub_claude_t *c = &g_claude;
    char buf[48], tok[16];

    if (c->pool_5h_count > 0) {
        set_pools(&s_5h, c->pools_5h, c->pool_5h_count);
        set_asof(s_5h.sub, c->limits_updated);
    } else if (!c->has_5h && c->has_7d && strcmp(c->provider, "codex") == 0) {
        // Some Codex plans only have a weekly limit.
        show_bar(&s_5h, false);
        lv_label_set_text(s_5h.big, "--");
        lv_label_set_text(s_5h.sub, "This plan has no 5-hour limit");
        lv_label_set_text(s_5h.reset, "");
    } else if (c->has_5h) {
        set_limit(&s_5h, c->pct_5h, c->limits_remaining);
        set_asof(s_5h.sub, c->limits_updated);
        ui_fmt_countdown(buf, sizeof(buf), c->reset_5h);
        lv_label_set_text(s_5h.reset, buf);
    } else if (c->has_7d && !ui_limits_stale(c->limits_updated)) {
        // The 5-hour window expired; a new one starts at the next prompt. Only
        // said from a recent reading: an old one can't know about prompts since.
        set_limit(&s_5h, c->limits_remaining ? 100 : 0, c->limits_remaining);
        lv_label_set_text(s_5h.sub, "");
        lv_label_set_text(s_5h.reset, "Starts with next prompt");
    } else {
        // No plan data: show the local estimate of the current window.
        show_bar(&s_5h, false);
        if (c->block_active) {
            ui_fmt_tokens(tok, sizeof(tok), c->block_tokens);
            lv_label_set_text(s_5h.big, tok);
            snprintf(buf, sizeof(buf), "tokens, %d messages (estimate)", c->block_msgs);
            lv_label_set_text(s_5h.sub, buf);
            ui_fmt_countdown(buf, sizeof(buf), c->block_reset);
            lv_label_set_text(s_5h.reset, buf);
        } else {
            lv_label_set_text(s_5h.big, c->valid ? "Idle" : "--");
            lv_label_set_text(s_5h.sub, c->valid ? "No active window" : "");
            lv_label_set_text(s_5h.reset, "");
        }
    }

    if (c->pool_7d_count > 0) {
        set_pools(&s_7d, c->pools_7d, c->pool_7d_count);
        set_asof(s_7d.sub, c->limits_updated);
    } else if (c->has_7d) {
        set_limit(&s_7d, c->pct_7d, c->limits_remaining);
        set_asof(s_7d.sub, c->limits_updated);
        ui_fmt_countdown(buf, sizeof(buf), c->reset_7d);
        lv_label_set_text(s_7d.reset, buf);
    } else if (c->valid && strcmp(c->provider, "antigravity") == 0) {
        // agy can answer with only 5-hour pools; then it works and just has no weekly figure.
        bool agy_ok = c->has_5h || c->pool_5h_count > 0;
        show_bar(&s_7d, false);
        lv_label_set_text(s_7d.big, "--");
        lv_label_set_text(s_7d.reset, agy_ok ? "No weekly quota reported" : "Quota needs agy CLI");
        lv_label_set_text(s_7d.sub, agy_ok ? "" : "Install & sign in under Settings");
    } else if (c->needs_signin) {
        show_bar(&s_7d, false);
        lv_label_set_text(s_7d.big, "--");
        lv_label_set_text(s_7d.reset, "Claude Code is signed out");
        lv_label_set_text(s_7d.sub, "Run claude on your PC, then /login");
    } else {
        show_bar(&s_7d, false);
        lv_label_set_text(s_7d.big, "--");
        snprintf(buf, sizeof(buf), "Appears after a %s reply", ui_agent_name());
        lv_label_set_text(s_7d.reset, c->valid ? "No limit data yet" : "");
        lv_label_set_text(s_7d.sub, c->valid ? buf : "");
    }
    place_limit(&s_5h);
    place_limit(&s_7d);
}

void claude_refresh(void)
{
    const hub_claude_t *c = &g_claude;
    // Brand colour of the current agent (it can switch at runtime).
    uint32_t col = ui_agent_color();
    lv_chart_set_series_color(s_chart, s_ser, lv_color_hex(col));
    lv_obj_set_style_bg_grad_color(s_chart, lv_color_lighten(lv_color_hex(col), 110), LV_PART_ITEMS);
    for (int i = 0; i < HUB_CLAUDE_MODELS; i++) ui_bar_set_color(s_model_bar[i], col);
    // Offline, the note takes the header's right side in place of the peak.
    if (g_pc_online) {
        lv_obj_add_flag(s_offline, LV_OBJ_FLAG_HIDDEN);
        lv_obj_remove_flag(s_peak, LV_OBJ_FLAG_HIDDEN);
    } else {
        lv_obj_remove_flag(s_offline, LV_OBJ_FLAG_HIDDEN);
        lv_obj_add_flag(s_peak, LV_OBJ_FLAG_HIDDEN);
    }
    refresh_limits();

    char buf[32];
    double vals[4] = {c->today_tokens, c->today_output, c->today_msgs, c->last_hour};
    for (int i = 0; i < 4; i++) {
        if (!c->valid) strlcpy(buf, "--", sizeof(buf));
        else if (i == 2) snprintf(buf, sizeof(buf), "%d", c->today_msgs);
        else ui_fmt_tokens(buf, sizeof(buf), vals[i]);
        lv_label_set_text(s_today_val[i], buf);
    }

    double peak = 1;
    for (int i = 0; i < HUB_CLAUDE_DAYS; i++) if (c->days[i] > peak) peak = c->days[i];
    // Chart values are in thousandths of the peak so they fit int32.
    lv_chart_set_range(s_chart, LV_CHART_AXIS_PRIMARY_Y, 0, 1000);
    time_t now = time(NULL);
    for (int i = 0; i < HUB_CLAUDE_DAYS; i++) {
        lv_chart_set_value_by_id(s_chart, s_ser, i, (int32_t)(1000 * c->days[i] / peak));
        time_t d = now - (time_t)(HUB_CLAUDE_DAYS - 1 - i) * 86400;
        struct tm tm;
        localtime_r(&d, &tm);
        if (i == HUB_CLAUDE_DAYS - 1) strlcpy(buf, "Today", sizeof(buf));
        else strftime(buf, sizeof(buf), "%a", &tm);
        lv_label_set_text(s_day_lbl[i], buf);
    }
    lv_chart_refresh(s_chart);
    if (c->valid) {
        char tok[16];
        ui_fmt_tokens(tok, sizeof(tok), peak);
        snprintf(buf, sizeof(buf), "peak %s tokens", tok);
        lv_label_set_text(s_peak, buf);
    }

    double top = c->model_count ? c->model_tokens[0] : 1;
    for (int i = 0; i < HUB_CLAUDE_MODELS; i++) {
        bool on = i < c->model_count;
        place_model(i, c->model_count);
        if (on) {
            lv_obj_remove_flag(s_model_name[i], LV_OBJ_FLAG_HIDDEN);
            lv_obj_remove_flag(s_model_val[i], LV_OBJ_FLAG_HIDDEN);
            lv_obj_remove_flag(s_model_bar[i], LV_OBJ_FLAG_HIDDEN);
            lv_label_set_text(s_model_name[i], c->model_name[i]);
            ui_fmt_tokens(buf, sizeof(buf), c->model_tokens[i]);
            lv_label_set_text(s_model_val[i], buf);
            lv_bar_set_value(s_model_bar[i], top > 0 ? (int)(100 * c->model_tokens[i] / top) : 0, LV_ANIM_OFF);
        } else {
            lv_obj_add_flag(s_model_name[i], LV_OBJ_FLAG_HIDDEN);
            lv_obj_add_flag(s_model_val[i], LV_OBJ_FLAG_HIDDEN);
            lv_obj_add_flag(s_model_bar[i], LV_OBJ_FLAG_HIDDEN);
        }
    }
}

void claude_tick(void)
{
    // Countdowns move every second; everything else waits for the companion.
    if (g_claude.valid) refresh_limits();
}
