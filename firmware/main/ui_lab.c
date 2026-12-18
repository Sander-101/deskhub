// Lab page: the home lab at a glance, from ORBIIT (and the main Pi-hole).
//   top:    one card per Proxmox node: state, CPU and memory bars, guests
//   left:   every service as a dot and a name, coloured by its state
//   right:  backups, disks and DNS facts, then the fullest storage pools
//
// {"type":"lab","nodes":[{"n":"Moon","state":"ok","cpu":4,"mem":23,"guests":"9 LXC"}],
//  "services":[{"n":"Immich","state":"ok"}],"summary":"37 OK",
//  "facts":[{"l":"Backups","v":"18 h ago","state":"ok"}],
//  "storage":[{"n":"data4tb","node":"mars","pct":10.5,"state":"ok"}]}
#include <stdio.h>
#include <string.h>

#include "ui_internal.h"

#define GAP 12
#define NODE_H 118
#define LEFT_W 400
#define ROW_H 20

static lv_obj_t *s_page, *s_wait;
static lv_obj_t *s_node[HUB_LAB_NODES], *s_node_name[HUB_LAB_NODES], *s_node_dot[HUB_LAB_NODES];
static lv_obj_t *s_node_bar[HUB_LAB_NODES][2], *s_node_pct[HUB_LAB_NODES][2], *s_node_sub[HUB_LAB_NODES];
static lv_obj_t *s_svc_card, *s_svc_sum, *s_svc_dot[HUB_LAB_SERVICES], *s_svc_name[HUB_LAB_SERVICES];
static lv_obj_t *s_fact_l[HUB_LAB_FACTS], *s_fact_v[HUB_LAB_FACTS];
static lv_obj_t *s_st_name[HUB_LAB_STORAGE], *s_st_bar[HUB_LAB_STORAGE], *s_st_pct[HUB_LAB_STORAGE];
static lv_obj_t *s_cards[3];

static uint32_t state_color(const char *st)
{
    if (!strcmp(st, "ok")) return COL_GOOD;
    if (!strcmp(st, "warn") || !strcmp(st, "rate")) return COL_WARN;
    if (!strcmp(st, "idle")) return COL_GOOD;   // running, nothing happening: drawn as a ring
    if (!st[0]) return COL_DIM;
    return COL_BAD;   // down, auth, conf
}

static lv_obj_t *dot(lv_obj_t *parent, int d)
{
    lv_obj_t *o = lv_obj_create(parent);
    lv_obj_remove_style_all(o);
    lv_obj_set_size(o, d, d);
    lv_obj_set_style_radius(o, LV_RADIUS_CIRCLE, 0);
    lv_obj_set_style_bg_opa(o, LV_OPA_COVER, 0);
    lv_obj_set_style_bg_color(o, lv_color_hex(COL_DIM), 0);
    return o;
}

static lv_obj_t *bar(lv_obj_t *parent, int w)
{
    lv_obj_t *b = lv_bar_create(parent);
    lv_obj_set_size(b, w, 6);
    lv_bar_set_range(b, 0, 100);
    lv_obj_set_style_bg_color(b, lv_color_hex(COL_CARD_HI), LV_PART_MAIN);
    lv_obj_set_style_bg_opa(b, LV_OPA_COVER, LV_PART_MAIN);
    lv_obj_set_style_radius(b, 3, LV_PART_MAIN);
    lv_obj_set_style_radius(b, 3, LV_PART_INDICATOR);
    return b;
}

static void bar_set(lv_obj_t *b, lv_obj_t *label, float pct)
{
    int v = pct < 0 ? 0 : pct > 100 ? 100 : (int)(pct + 0.5f);
    lv_bar_set_value(b, v, LV_ANIM_OFF);
    lv_obj_set_style_bg_color(b, lv_color_hex(v >= 90 ? COL_BAD : v >= 75 ? COL_WARN : COL_ACCENT2), LV_PART_INDICATOR);
    char t[8];
    snprintf(t, sizeof(t), "%d%%", v);
    lv_label_set_text(label, t);
}

void lab_page_create(lv_obj_t *page)
{
    s_page = page;
    s_wait = ui_label(page, g_font_24, COL_MUTED, "Waiting for ORBIIT");
    lv_obj_center(s_wait);

    int nw = (CONTENT_W - (HUB_LAB_NODES - 1) * GAP) / HUB_LAB_NODES;
    for (int i = 0; i < HUB_LAB_NODES; i++) {
        lv_obj_t *c = ui_card(page);
        lv_obj_set_size(c, nw, NODE_H);
        lv_obj_set_pos(c, i * (nw + GAP), 0);
        lv_obj_add_flag(c, LV_OBJ_FLAG_HIDDEN);
        s_node[i] = c;
        s_node_dot[i] = dot(c, 10);
        lv_obj_set_pos(s_node_dot[i], 0, 6);
        s_node_name[i] = ui_label(c, g_font_20, COL_TEXT, "");
        lv_obj_set_pos(s_node_name[i], 18, -2);
        static const char *keys[2] = {"CPU", "MEM"};
        for (int k = 0; k < 2; k++) {
            lv_obj_t *l = ui_label(c, g_font_14, COL_MUTED, keys[k]);
            lv_obj_set_pos(l, 0, 32 + k * 22);
            s_node_bar[i][k] = bar(c, nw - 32 - 44 - 40);
            lv_obj_set_pos(s_node_bar[i][k], 40, 39 + k * 22);
            s_node_pct[i][k] = ui_label(c, g_font_14, COL_TEXT, "");
            lv_obj_align(s_node_pct[i][k], LV_ALIGN_TOP_RIGHT, 0, 32 + k * 22);
        }
        s_node_sub[i] = ui_label(c, g_font_14, COL_DIM, "");
        lv_obj_set_pos(s_node_sub[i], 0, 76);
    }

    int y = NODE_H + GAP, h = CONTENT_H - y;
    s_svc_card = ui_card(page);
    s_cards[0] = s_svc_card;
    lv_obj_set_size(s_svc_card, LEFT_W, h);
    lv_obj_set_pos(s_svc_card, 0, y);
    lv_obj_t *cap = ui_caption(s_svc_card, "SERVICES");
    lv_obj_set_pos(cap, 0, 0);
    s_svc_sum = ui_label(s_svc_card, g_font_14, COL_MUTED, "");
    lv_obj_align(s_svc_sum, LV_ALIGN_TOP_RIGHT, 0, 0);
    int colw = (LEFT_W - 32) / 3;
    for (int i = 0; i < HUB_LAB_SERVICES; i++) {
        int cx = (i % 3) * colw, cy = 28 + (i / 3) * ROW_H;
        s_svc_dot[i] = dot(s_svc_card, 8);
        lv_obj_set_pos(s_svc_dot[i], cx, cy + 6);
        s_svc_name[i] = ui_label(s_svc_card, g_font_14, COL_TEXT, "");
        lv_label_set_long_mode(s_svc_name[i], LV_LABEL_LONG_DOT);
        lv_obj_set_width(s_svc_name[i], colw - 18);
        lv_obj_set_pos(s_svc_name[i], cx + 14, cy);
        lv_obj_add_flag(s_svc_dot[i], LV_OBJ_FLAG_HIDDEN);
        lv_obj_add_flag(s_svc_name[i], LV_OBJ_FLAG_HIDDEN);
    }

    int rx = LEFT_W + GAP, rw = CONTENT_W - rx;
    int fh = 28 + HUB_LAB_FACTS * 26 + 22;   // caption, rows, card padding
    lv_obj_t *facts = ui_card(page);
    s_cards[1] = facts;
    lv_obj_set_size(facts, rw, fh);
    lv_obj_set_pos(facts, rx, y);
    cap = ui_caption(facts, "AT A GLANCE");
    lv_obj_set_pos(cap, 0, 0);
    for (int i = 0; i < HUB_LAB_FACTS; i++) {
        s_fact_l[i] = ui_label(facts, g_font_14, COL_MUTED, "");
        lv_obj_set_pos(s_fact_l[i], 0, 28 + i * 26);
        s_fact_v[i] = ui_label(facts, g_font_16, COL_TEXT, "");
        lv_obj_align(s_fact_v[i], LV_ALIGN_TOP_RIGHT, 0, 26 + i * 26);
    }

    lv_obj_t *st = ui_card(page);
    s_cards[2] = st;
    lv_obj_set_size(st, rw, h - fh - GAP);
    lv_obj_set_pos(st, rx, y + fh + GAP);
    cap = ui_caption(st, "FULLEST STORAGE");
    lv_obj_set_pos(cap, 0, 0);
    for (int i = 0; i < HUB_LAB_STORAGE; i++) {
        s_st_name[i] = ui_label(st, g_font_14, COL_TEXT, "");
        lv_obj_set_pos(s_st_name[i], 0, 26 + i * 28);
        s_st_pct[i] = ui_label(st, g_font_14, COL_MUTED, "");
        lv_obj_align(s_st_pct[i], LV_ALIGN_TOP_RIGHT, 0, 26 + i * 28);
        s_st_bar[i] = bar(st, rw - 32);
        lv_obj_set_pos(s_st_bar[i], 0, 46 + i * 28);
    }
    for (int i = 0; i < 3; i++) lv_obj_add_flag(s_cards[i], LV_OBJ_FLAG_HIDDEN);
}

void lab_refresh(const hub_lab_t *d)
{
    if (!s_page) return;
    lv_obj_add_flag(s_wait, LV_OBJ_FLAG_HIDDEN);
    for (int i = 0; i < 3; i++) lv_obj_remove_flag(s_cards[i], LV_OBJ_FLAG_HIDDEN);
    for (int i = 0; i < HUB_LAB_NODES; i++) {
        if (i >= d->node_count) {
            lv_obj_add_flag(s_node[i], LV_OBJ_FLAG_HIDDEN);
            continue;
        }
        const hub_lab_node_t *n = &d->nodes[i];
        lv_obj_remove_flag(s_node[i], LV_OBJ_FLAG_HIDDEN);
        lv_label_set_text(s_node_name[i], n->name);
        lv_obj_set_style_bg_color(s_node_dot[i], lv_color_hex(state_color(n->state)), 0);
        bar_set(s_node_bar[i][0], s_node_pct[i][0], n->cpu);
        bar_set(s_node_bar[i][1], s_node_pct[i][1], n->mem);
        lv_label_set_text(s_node_sub[i], n->guests);
    }
    lv_label_set_text(s_svc_sum, d->summary);
    lv_obj_set_style_text_color(s_svc_sum, lv_color_hex(d->bad ? COL_BAD : COL_GOOD), 0);
    for (int i = 0; i < HUB_LAB_SERVICES; i++) {
        bool on = i < d->service_count;
        if (on) {
            lv_label_set_text(s_svc_name[i], d->services[i].name);
            uint32_t c = state_color(d->services[i].state);
            bool idle = !strcmp(d->services[i].state, "idle");
            // Idle (Jellyfin with nobody watching, qBittorrent with nothing to
            // fetch) is a green ring: works, but grey would read as "off".
            lv_obj_set_style_bg_color(s_svc_dot[i], lv_color_hex(c), 0);
            lv_obj_set_style_bg_opa(s_svc_dot[i], idle ? LV_OPA_TRANSP : LV_OPA_COVER, 0);
            lv_obj_set_style_border_color(s_svc_dot[i], lv_color_hex(c), 0);
            lv_obj_set_style_border_width(s_svc_dot[i], idle ? 2 : 0, 0);
            lv_obj_set_style_text_color(s_svc_name[i], lv_color_hex(c == COL_GOOD ? COL_TEXT : c), 0);
            lv_obj_remove_flag(s_svc_dot[i], LV_OBJ_FLAG_HIDDEN);
            lv_obj_remove_flag(s_svc_name[i], LV_OBJ_FLAG_HIDDEN);
        } else {
            lv_obj_add_flag(s_svc_dot[i], LV_OBJ_FLAG_HIDDEN);
            lv_obj_add_flag(s_svc_name[i], LV_OBJ_FLAG_HIDDEN);
        }
    }
    for (int i = 0; i < HUB_LAB_FACTS; i++) {
        bool on = i < d->fact_count;
        lv_label_set_text(s_fact_l[i], on ? d->facts[i].label : "");
        lv_label_set_text(s_fact_v[i], on ? d->facts[i].value : "");
        if (on) lv_obj_set_style_text_color(s_fact_v[i], lv_color_hex(
            !strcmp(d->facts[i].state, "ok") ? COL_TEXT : state_color(d->facts[i].state)), 0);
    }
    for (int i = 0; i < HUB_LAB_STORAGE; i++) {
        bool on = i < d->storage_count;
        if (on) {
            lv_label_set_text(s_st_name[i], d->storage[i].name);
            bar_set(s_st_bar[i], s_st_pct[i], d->storage[i].pct);
            lv_obj_remove_flag(s_st_bar[i], LV_OBJ_FLAG_HIDDEN);
        } else {
            lv_label_set_text(s_st_name[i], "");
            lv_label_set_text(s_st_pct[i], "");
            lv_obj_add_flag(s_st_bar[i], LV_OBJ_FLAG_HIDDEN);
        }
    }
}
