// GitHub page, Status view: what needs you right now.
//   top:    three numbers (open PRs, CI runs today, commits today)
//   bottom: open pull requests and the latest CI runs, a coloured mark each
//
// {"type":"dev","stats":[{"v":"2","l":"Open PRs","sub":"labor 2","state":"warn"}],
//  "prs":[{"t":"#539 Lennutracker","m":"labor · checks passed","state":"ok"}],
//  "ci":[{"t":"Testid","m":"labor · main","age":"10m","state":"ok"}]}
#include <stdio.h>
#include <string.h>

#include "icons.h"
#include "ui_internal.h"

#define GAP 12
#define STAT_H 112
#define ROW_H 52

static lv_obj_t *s_wait;
static lv_obj_t *s_stat_card[HUB_DEV_STATS], *s_stat_v[HUB_DEV_STATS], *s_stat_l[HUB_DEV_STATS], *s_stat_sub[HUB_DEV_STATS];
static lv_obj_t *s_list_card[2], *s_list_empty[2];
static lv_obj_t *s_row_icon[2][HUB_DEV_ROWS], *s_row_t[2][HUB_DEV_ROWS], *s_row_m[2][HUB_DEV_ROWS], *s_row_age[2][HUB_DEV_ROWS];

static uint32_t state_color(const char *st)
{
    if (!strcmp(st, "ok")) return COL_GOOD;
    if (!strcmp(st, "bad")) return COL_BAD;
    if (!strcmp(st, "warn") || !strcmp(st, "run")) return COL_WARN;
    return COL_MUTED;
}

static const char *state_icon(const char *st)
{
    if (!strcmp(st, "ok")) return ICON_CHECK_CIRCLE;
    if (!strcmp(st, "bad")) return ICON_ERROR;
    if (!strcmp(st, "run")) return ICON_SYNC;
    if (!strcmp(st, "warn")) return ICON_SCHEDULE;
    return ICON_RADIO_BUTTON_UNCHECKED;
}

void dev_status_create(lv_obj_t *view)
{
    (void)view;
    const int w = CONTENT_W, h = SUBVIEW_H;   // the view isn't laid out yet, so not lv_obj_get_width()
    s_wait = ui_label(view, g_font_24, COL_MUTED, "Waiting for GitHub");
    lv_obj_center(s_wait);

    int sw = (w - (HUB_DEV_STATS - 1) * GAP) / HUB_DEV_STATS;
    for (int i = 0; i < HUB_DEV_STATS; i++) {
        lv_obj_t *c = ui_card(view);
        lv_obj_set_size(c, sw, STAT_H);
        lv_obj_set_pos(c, i * (sw + GAP), 0);
        lv_obj_remove_flag(c, LV_OBJ_FLAG_SCROLLABLE);
        s_stat_card[i] = c;
        s_stat_l[i] = ui_caption(c, "");
        lv_obj_set_pos(s_stat_l[i], 0, 0);
        s_stat_v[i] = ui_label(c, g_font_32, COL_TEXT, "");
        lv_obj_set_pos(s_stat_v[i], 0, 24);
        s_stat_sub[i] = ui_label(c, g_font_14, COL_MUTED, "");
        lv_label_set_long_mode(s_stat_sub[i], LV_LABEL_LONG_DOT);
        lv_obj_set_width(s_stat_sub[i], sw - 32);
        lv_obj_set_pos(s_stat_sub[i], 0, 64);
    }

    static const char *caps[2] = {"PULL REQUESTS", "LATEST CI"};
    int lw = (w - GAP) / 2, ly = STAT_H + GAP;
    for (int k = 0; k < 2; k++) {
        lv_obj_t *c = ui_card(view);
        lv_obj_set_size(c, lw, h - ly);
        lv_obj_set_pos(c, k * (lw + GAP), ly);
        lv_obj_remove_flag(c, LV_OBJ_FLAG_SCROLLABLE);
        s_list_card[k] = c;
        lv_obj_t *cap = ui_caption(c, caps[k]);
        lv_obj_set_pos(cap, 0, 0);
        s_list_empty[k] = ui_label(c, g_font_16, COL_MUTED, k ? "No runs yet" : "Nothing open");
        lv_obj_set_pos(s_list_empty[k], 0, 34);
        for (int i = 0; i < HUB_DEV_ROWS; i++) {
            int y = 30 + i * ROW_H;
            s_row_icon[k][i] = ui_label(c, g_icon_24, COL_MUTED, "");
            lv_obj_set_pos(s_row_icon[k][i], 0, y + 4);
            s_row_t[k][i] = ui_label(c, g_font_16, COL_TEXT, "");
            lv_label_set_long_mode(s_row_t[k][i], LV_LABEL_LONG_DOT);
            lv_obj_set_width(s_row_t[k][i], lw - 32 - 34 - (k ? 40 : 0));
            lv_obj_set_pos(s_row_t[k][i], 34, y);
            s_row_m[k][i] = ui_label(c, g_font_14, COL_MUTED, "");
            lv_label_set_long_mode(s_row_m[k][i], LV_LABEL_LONG_DOT);
            lv_obj_set_width(s_row_m[k][i], lw - 32 - 34);
            lv_obj_set_pos(s_row_m[k][i], 34, y + 22);
            s_row_age[k][i] = ui_label(c, g_font_14, COL_DIM, "");
            lv_obj_align(s_row_age[k][i], LV_ALIGN_TOP_RIGHT, 0, y + 2);
        }
    }
    for (int i = 0; i < HUB_DEV_STATS; i++) lv_obj_add_flag(s_stat_card[i], LV_OBJ_FLAG_HIDDEN);
    for (int k = 0; k < 2; k++) lv_obj_add_flag(s_list_card[k], LV_OBJ_FLAG_HIDDEN);
}

void dev_refresh(const hub_dev_t *d)
{
    if (!s_wait) return;
    lv_obj_add_flag(s_wait, LV_OBJ_FLAG_HIDDEN);
    for (int i = 0; i < HUB_DEV_STATS; i++) {
        if (i >= d->stat_count) {
            lv_obj_add_flag(s_stat_card[i], LV_OBJ_FLAG_HIDDEN);
            continue;
        }
        lv_obj_remove_flag(s_stat_card[i], LV_OBJ_FLAG_HIDDEN);
        lv_label_set_text(s_stat_l[i], d->stats[i].label);
        lv_label_set_text(s_stat_v[i], d->stats[i].value);
        lv_label_set_text(s_stat_sub[i], d->stats[i].sub);
        const char *st = d->stats[i].state;
        lv_obj_set_style_text_color(s_stat_v[i], lv_color_hex(st[0] && strcmp(st, "ok") ? state_color(st) : COL_TEXT), 0);
    }
    for (int k = 0; k < 2; k++) {
        lv_obj_remove_flag(s_list_card[k], LV_OBJ_FLAG_HIDDEN);
        const hub_dev_row_t *rows = k ? d->ci : d->prs;
        int n = k ? d->ci_count : d->pr_count;
        if (n) lv_obj_add_flag(s_list_empty[k], LV_OBJ_FLAG_HIDDEN);
        else lv_obj_remove_flag(s_list_empty[k], LV_OBJ_FLAG_HIDDEN);
        for (int i = 0; i < HUB_DEV_ROWS; i++) {
            bool on = i < n;
            lv_label_set_text(s_row_t[k][i], on ? rows[i].title : "");
            lv_label_set_text(s_row_m[k][i], on ? rows[i].meta : "");
            lv_label_set_text(s_row_age[k][i], on ? rows[i].age : "");
            lv_label_set_text(s_row_icon[k][i], on ? state_icon(rows[i].state) : "");
            if (on) lv_obj_set_style_text_color(s_row_icon[k][i], lv_color_hex(state_color(rows[i].state)), 0);
        }
    }
}
