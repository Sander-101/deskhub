// Lab alarm: a red bar along the bottom of the screen while something in the lab
// is really broken (a service Down / Auth failed / Misconfigured, a node down,
// backup errors, a failing disk). The companion waits a few minutes before it
// sends one, so a blip never shows.
//   {"type":"lab_alert","id":"3f2a..","text":"Sonarr: Auth failed","more":1}
//   {"type":"lab_alert","clear":true}
// A tap opens the Lab page; X hides the bar until the set of problems changes.
// The Lab tab keeps a red dot either way. On the Lab page itself the bar steps aside.
#include <stdio.h>
#include <string.h>

#include "icons.h"
#include "ui_internal.h"

#define BAR_H 56

static lv_obj_t *s_bar, *s_text;
static char s_id[16], s_dismissed[16];
static bool s_on_lab;

static void update(void)
{
    bool show = s_id[0] && strcmp(s_id, s_dismissed) != 0 && !s_on_lab;
    if (show) {
        lv_obj_remove_flag(s_bar, LV_OBJ_FLAG_HIDDEN);
        lv_obj_move_foreground(s_bar);
    } else {
        lv_obj_add_flag(s_bar, LV_OBJ_FLAG_HIDDEN);
    }
}

static void open_cb(lv_event_t *e)
{
    (void)e;
    ui_show_page(PAGE_LAB);
}

static void close_cb(lv_event_t *e)
{
    lv_event_stop_bubbling(e);
    snprintf(s_dismissed, sizeof(s_dismissed), "%s", s_id);
    update();
}

static void create(void)
{
    s_bar = lv_button_create(lv_screen_active());
    lv_obj_remove_style_all(s_bar);
    lv_obj_set_size(s_bar, CONTENT_W, BAR_H);
    lv_obj_set_pos(s_bar, (g_nav == NAV_LEFT ? RAIL_W : 0) + PAD, PAGE_H - PAD - BAR_H);
    lv_obj_set_style_radius(s_bar, 14, 0);
    lv_obj_set_style_bg_color(s_bar, lv_color_hex(0x3a1414), 0);
    lv_obj_set_style_bg_color(s_bar, lv_color_hex(0x4a1a1a), LV_STATE_PRESSED);
    lv_obj_set_style_bg_opa(s_bar, LV_OPA_COVER, 0);
    lv_obj_set_style_border_color(s_bar, lv_color_hex(COL_BAD), 0);
    lv_obj_set_style_border_width(s_bar, 2, 0);
    lv_obj_set_style_shadow_width(s_bar, 24, 0);
    lv_obj_set_style_shadow_color(s_bar, lv_color_black(), 0);
    lv_obj_set_style_shadow_opa(s_bar, LV_OPA_60, 0);
    lv_obj_remove_flag(s_bar, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_add_event_cb(s_bar, open_cb, LV_EVENT_CLICKED, NULL);

    lv_obj_t *ic = ui_label(s_bar, g_icon_32, COL_BAD, ICON_ERROR);
    lv_obj_align(ic, LV_ALIGN_LEFT_MID, 14, 0);
    s_text = ui_label(s_bar, g_font_20, COL_TEXT, "");
    lv_label_set_long_mode(s_text, LV_LABEL_LONG_DOT);
    lv_obj_set_width(s_text, CONTENT_W - 56 - 64);
    lv_obj_align(s_text, LV_ALIGN_LEFT_MID, 56, 0);

    lv_obj_t *x = lv_button_create(s_bar);
    lv_obj_remove_style_all(x);
    lv_obj_set_size(x, 40, 40);
    lv_obj_align(x, LV_ALIGN_RIGHT_MID, -8, 0);
    lv_obj_set_style_radius(x, 20, 0);
    lv_obj_set_style_bg_color(x, lv_color_hex(0x5a2020), 0);
    lv_obj_set_style_bg_opa(x, LV_OPA_COVER, 0);
    lv_obj_set_ext_click_area(x, 8);
    lv_obj_center(ui_label(x, g_icon_24, COL_TEXT, ICON_CLOSE));
    lv_obj_add_event_cb(x, close_cb, LV_EVENT_CLICKED, NULL);
    lv_obj_add_flag(s_bar, LV_OBJ_FLAG_HIDDEN);
}

void ui_set_lab_alert(const char *id, const char *text, int more)
{
    if (!s_bar) create();
    if (!id || !id[0]) {
        s_id[0] = 0;
        ui_rail_set_badge(PAGE_LAB, 0);
        update();
        return;
    }
    snprintf(s_id, sizeof(s_id), "%s", id);
    char buf[96];
    if (more > 0) snprintf(buf, sizeof(buf), "%s  +%d more", text, more);
    else snprintf(buf, sizeof(buf), "%s", text);
    lv_label_set_text(s_text, buf);
    ui_rail_set_badge(PAGE_LAB, COL_BAD);
    update();
}

void labalert_page_shown(int page)
{
    s_on_lab = page == PAGE_LAB;
    if (s_bar) update();
}
