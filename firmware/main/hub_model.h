// Data shown on the hub. The PC companion fills stats, media, events and
// tiles; the hub fetches weather itself.
#pragma once

#include <stdbool.h>
#include <stdint.h>
#include <time.h>

typedef struct {
    float cpu;          // %
    float cpu_temp;     // °C, < 0 when unknown
    float ram_used;     // GB
    float ram_total;
    bool has_gpu;
    float gpu;          // %
    float gpu_temp;     // °C, < 0 when unknown
    float vram_used;    // GB
    float vram_total;
    float net_down;     // KB/s
    float net_up;
    float disk;         // % used of the system drive
    char cpu_name[48];
    char gpu_name[48];
} hub_stats_t;

typedef struct {
    bool active;
    bool playing;
    bool can_seek;
    bool no_controls;   // display-only source (a Plex player that can't be remote controlled)
    int pos;            // seconds
    int dur;
    uint32_t art_id;    // 0 = no cover
    char title[128];
    char artist[96];
    char album[96];
    char source[32];
} hub_media_t;

// A Plex or Jellyfin server: its own section on the Media page.
typedef struct {
    bool configured;    // false: no server set up, the Media page shows the PC only
    bool online;
    int streams, transcoding;
    char name[32];
    char kind[12];      // "plex" or "jellyfin"
    char version[48];   // "Plex Media Server 1.41.2"
    char library[96];   // "312 movies, 45 shows, 2,104 episodes"
    hub_media_t now;    // the session shown (now.active false: nothing playing)
} hub_server_t;

#define HUB_MAX_EVENTS 16
typedef struct {
    time_t start;
    time_t end;
    bool all_day;
    uint32_t color;     // 0xRRGGBB
    char title[80];
    char location[64];
    char calendar[32];
} hub_event_t;

#define HUB_MAX_TILES 16
#define HUB_MAX_APPS 16   // Apps page tiles (same hub_tile_t)

// Lab page (ORBIIT): Proxmox nodes, every service, a few facts, the fullest storage.
#define HUB_LAB_NODES 4
#define HUB_LAB_SERVICES 36
#define HUB_LAB_FACTS 3
#define HUB_LAB_STORAGE 4
typedef struct {
    char name[16];
    char state[8];
    float cpu, mem;          // %
    char guests[24];         // "9 LXC · 1 VM"
} hub_lab_node_t;
typedef struct {
    char name[20];
    char state[8];
} hub_lab_service_t;
typedef struct {
    char label[20];
    char value[24];
    char state[8];
} hub_lab_fact_t;
typedef struct {
    char name[28];
    float pct;
} hub_lab_storage_t;
typedef struct {
    hub_lab_node_t nodes[HUB_LAB_NODES];
    int node_count;
    hub_lab_service_t services[HUB_LAB_SERVICES];
    int service_count;
    char summary[24];
    bool bad;                // something is broken: the summary turns red
    hub_lab_fact_t facts[HUB_LAB_FACTS];
    int fact_count;
    hub_lab_storage_t storage[HUB_LAB_STORAGE];
    int storage_count;
} hub_lab_t;

// Stats page, Pi-hole view.
#define HUB_PH_STATS 4
#define HUB_PH_HIST 48
#define HUB_PH_TOP 4
typedef struct {
    char label[24];
    char value[16];
    char sub[28];
} hub_ph_stat_t;
typedef struct {
    char name[40];
    char count[12];
} hub_ph_top_t;
typedef struct {
    char blocking[12];      // enabled, disabled, failure, unknown
    int timer;              // seconds until blocking comes back, 0 = none
    hub_ph_stat_t stats[HUB_PH_STATS];
    int stat_count;
    uint16_t hist[HUB_PH_HIST][2];   // all queries, blocked; oldest first
    int hist_count;
    hub_ph_top_t blocked[HUB_PH_TOP], clients[HUB_PH_TOP];
    int blocked_count, client_count;
} hub_pihole_t;

// Stats page, VPN view.
#define HUB_VPN_STATS 4
#define HUB_VPN_HIST 48
#define HUB_VPN_PEERS 12
typedef struct {
    char name[28];
    char sub[40];           // where it is, or why there is nothing to show
    char a[16], b[16];      // right side: download and upload, or when last seen
    char state[6];          // "on", "bad" (a server that can't be read) or ""
} hub_vpn_peer_t;
typedef struct {
    char note[40];          // set: shown instead of everything else
    char view[12];          // the map's area
    struct { char label[16], value[16]; } stats[HUB_VPN_STATS];
    int stat_count;
    char down[12], up[12];  // the last 24 hours
    uint16_t hist[HUB_VPN_HIST][2];  // download, upload in thousandths of the tallest bar; oldest first
    int hist_count;
    hub_vpn_peer_t peers[HUB_VPN_PEERS];
    int peer_count;
} hub_vpn_t;

// GitHub page, Status view: open PRs and CI.
#define HUB_DEV_STATS 3
#define HUB_DEV_ROWS 5
typedef struct {
    char label[20];
    char value[12];
    char sub[32];
    char state[6];
} hub_dev_stat_t;
typedef struct {
    char title[64];
    char meta[48];
    char age[8];
    char state[6];       // ok, bad, warn, run
} hub_dev_row_t;
typedef struct {
    hub_dev_stat_t stats[HUB_DEV_STATS];
    int stat_count;
    hub_dev_row_t prs[HUB_DEV_ROWS], ci[HUB_DEV_ROWS];
    int pr_count, ci_count;
} hub_dev_t;

// Home Assistant page tiles.
#define HUB_MAX_PANEL 12
#define HUB_PANEL_ROWS 6     // lines in a tile's list (windows, a person's place, matches)
typedef struct {
    char label[24];
    char value[64];          // with cols: cells split by \t, a cell's second line after \n
    bool on;                 // lit in the tile's colour (an open window, a live match)
} hub_panel_row_t;
typedef struct {
    char label[24];
    char value[24];
    char icon[20];
    uint32_t color;
    bool on;     // lit in its colour
    bool tap;    // tapping sends it back to the PC
    char detail[8];        // "light", "tv" or "list": a tap opens it instead
    uint8_t bri;           // light: brightness 0-100 %
    uint16_t k, kmin, kmax; // light: white tone now and its range, Kelvin (0 = none)
    uint8_t row_count;
    bool map;              // a person: the companion sends a map picture for the list
    char cols[48];         // a table's column captions, split by \t ("" = caption | value)
    hub_panel_row_t rows[HUB_PANEL_ROWS];
} hub_panel_tile_t;
typedef struct {
    uint32_t color;
    char label[32];
    char icon[32];
} hub_tile_t;

#define HUB_CLAUDE_DAYS 7
#define HUB_CLAUDE_MODELS 4
#define HUB_CLAUDE_POOLS 2
typedef struct {
    char name[16];      // "Gemini" or "Claude/GPT"
    float pct;
    time_t reset;
} hub_quota_pool_t;

typedef struct {
    bool valid;
    char provider[16];   // "claude", "codex" or "antigravity"
    // Plan limits, from Claude Code's status line (Pro/Max only) or Antigravity `agy /usage`.
    bool has_5h, has_7d;
    bool limits_remaining;          // true: pct counts down from 100% remaining (Antigravity)
    float pct_5h, pct_7d;
    time_t reset_5h, reset_7d;
    time_t limits_updated;          // when limits were last measured
    bool needs_signin;              // no limits because Claude Code is signed out on the PC
    int pool_5h_count, pool_7d_count;
    hub_quota_pool_t pools_5h[HUB_CLAUDE_POOLS], pools_7d[HUB_CLAUDE_POOLS];
    // Local estimate of the current five-hour window, from transcripts.
    bool block_active;
    time_t block_reset;
    double block_tokens;
    int block_msgs;
    double today_tokens, today_output, last_hour;
    int today_msgs;
    double days[HUB_CLAUDE_DAYS];   // oldest first, last entry is today
    int model_count;
    char model_name[HUB_CLAUDE_MODELS][16];
    double model_tokens[HUB_CLAUDE_MODELS];
} hub_claude_t;

#define HUB_MAX_PRINTERS 4
#define HUB_MAX_AMS 8
typedef struct {
    bool online;
    char name[32];
    char model[16];
    char state[12];       // IDLE, PREPARE, RUNNING, PAUSE, FINISH, FAILED, OFFLINE...
    char file[64];
    char speed[12];
    char error[48];
    int pct;              // 0-100
    int remaining_min;
    int layer, layers;
    float nozzle, nozzle_target, bed, bed_target, chamber;  // NAN when unknown
    int ams_count;
    uint32_t ams_color[HUB_MAX_AMS];   // 0xRRGGBB
    char ams_type[HUB_MAX_AMS][8];
    bool ams_active[HUB_MAX_AMS];
} hub_printer_t;

#define HUB_HOURS 24
#define HUB_DAYS 6
typedef struct {
    bool valid;
    time_t fetched;
    float temp;
    float feels;
    float wind;
    int humidity;
    int code;           // WMO weather code
    bool is_day;
    time_t hour_t[HUB_HOURS];
    float hour_temp[HUB_HOURS];
    int hour_code[HUB_HOURS];
    int hour_precip[HUB_HOURS];
    time_t day_t[HUB_DAYS];
    float day_hi[HUB_DAYS];
    float day_lo[HUB_DAYS];
    int day_code[HUB_DAYS];
    int day_precip[HUB_DAYS];
} hub_weather_t;

// An agent session waiting for the user (full-screen alert).
typedef struct {
    bool active;
    char id[64];        // session id, echoed back in alert_action
    char kind[16];      // "permission" or "input"
    char agent[16];     // "claude"
    char title[64];
    char detail[128];
    char project[48];
    bool remote;        // on another machine: no "Show on PC"
} hub_alert_t;

// Steam: the game being played and recently played games.
#define HUB_STEAM_RECENT 5
#define HUB_STEAM_FRIENDS 5
typedef struct {
    uint32_t appid;
    char name[48];
    time_t last;        // last played (recent games)
    int total_min;      // total playtime
} hub_game_t;

typedef struct {
    bool valid;         // a steam message has arrived
    bool found;         // Steam is installed on the PC
    bool playing;
    hub_game_t now;     // when playing
    int session_s;      // seconds into this session when the message was sent
    hub_game_t recent[HUB_STEAM_RECENT];
    int recent_count;
    char friend_name[HUB_STEAM_FRIENDS][24];   // friends in a game (Steam Web API, opt-in)
    char friend_game[HUB_STEAM_FRIENDS][32];
    int friend_count;
} hub_steam_t;

// GitHub contribution chart: a level 0-4 per day for the last year, oldest first.
#define HUB_GH_DAYS 378     // 54 weeks: a year plus the partial weeks at both ends
#define HUB_GH_MONTHS 14
#define HUB_GH_REPOS 4
typedef struct {
    bool valid;
    bool accent;            // shades of the accent colour instead of GitHub's greens
    int total;              // contributions in the last year
    int today, week, last_week, streak, best;
    int start_wday;         // weekday of the first day, 0 = Sunday
    int day_count;          // today is level[day_count - 1]
    uint8_t level[HUB_GH_DAYS];
    int month_count;
    int16_t month_col[HUB_GH_MONTHS];   // week column of each month label
    char month_name[HUB_GH_MONTHS][4];
    // For the GitHub page.
    char login[40];
    int longest;            // longest streak in the year, days
    char best_date[8];      // "Nov 19"
    int week_days[7];       // this week, Sunday to today
    int week_day_count;
    int last_week_days[7];
    int commits, prs, reviews, issues;
    int private_count;      // contributions in private repositories (GitHub won't break these down)
    int repo_count;
    char repo_name[HUB_GH_REPOS][32];   // most commits in the year first
    int repo_commits[HUB_GH_REPOS];
} hub_github_t;

// Internet connection: latency, outages, data used and the last speed test.
#define HUB_NET_HIST 60
typedef struct {
    bool valid;
    bool online;
    float latency_ms;        // < 0: unknown
    float jitter_ms;
    int loss_pct;
    int16_t hist[HUB_NET_HIST];   // latency per probe, oldest first; -1 = lost
    int hist_count;
    time_t up_since;
    time_t drop_at;          // last outage (0 = none seen)
    int drop_dur_s;
    double today_bytes, month_bytes;
    bool has_speed, testing;
    float down_mbps, up_mbps, speed_ping_ms;
    time_t speed_at;
    char ip[48];
} hub_net_t;

// Claude Code work map: the latest session on the PC, one entry per station
// (You, Model, Files, Shell, Network, Browser, Agents, Skills, Tasks, MCP).
#define HUB_MAP_STATIONS 10
#define HUB_MAP_LOG 8
typedef struct {
    bool valid;
    bool active;                       // a session ran in the last 30 minutes
    char project[40];                  // its folder name
    char device[16];                   // machine it runs on, "" = the PC (shows "CLAUDE")
    char state[16];                    // "working" | "permission" | "input" | "idle"
    time_t at[HUB_MAP_STATIONS];       // when each station was last used, 0 = not yet
    int count[HUB_MAP_STATIONS];       // how often, this session
    bool err[HUB_MAP_STATIONS];        // the station's latest step failed
    int log_count;                     // latest steps, newest first
    uint8_t log_st[HUB_MAP_LOG];
    char log_name[HUB_MAP_LOG][24];
    time_t log_t[HUB_MAP_LOG];
    bool log_fail[HUB_MAP_LOG];
} hub_map_t;
