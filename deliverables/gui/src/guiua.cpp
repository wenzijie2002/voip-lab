// guiua.cpp —— 基于 PJSUA-LIB 自实现的 Windows 图形 SIP 客户端
// 计算机网络实验 · 第四章 VoIP · B 档交付物
//
// 设计要点：
//   1. 界面用 Win32 原生控件自绘（不套 pjsua 命令行壳），所有呼叫动作都走 PJSUA-LIB API。
//   2. pjsua 回调运行在工作线程，统一 PostMessage 到 UI 线程后再改控件，避免跨线程操作窗口。
//   3. 提供 --auto-caller / --auto-answer / --hidden 等开关，用定时器驱动同一套控制逻辑，
//      可在无人值守、不点鼠标的情况下完整验证拨号 / 接听 / 通话 / 挂断。
//   4. 可选 --play-wav 注入音频、--record 录制收到的音频，用于媒体收发的客观验证。
//
// 编译：见 build.py / build.bat（VS2022 + Windows SDK，链接现成的 libpjproject 静态库）

#define WIN32_LEAN_AND_MEAN
#ifndef _CRT_SECURE_NO_WARNINGS
#define _CRT_SECURE_NO_WARNINGS
#endif

#include <pjlib.h>
#include <pjlib-util.h>
#include <pjmedia.h>
#include <pjsua-lib/pjsua.h>

#include <windows.h>
#include <commctrl.h>
#include <shellapi.h>
#include <dbt.h>
#include <stdio.h>
#include <share.h>
#include <stdlib.h>
#include <stdarg.h>
#include <string.h>
#include <time.h>

#pragma comment(lib, "comctl32.lib")
#pragma comment(linker, "/manifestdependency:\"type='win32' name='Microsoft.Windows.Common-Controls' version='6.0.0.0' processorArchitecture='*' publicKeyToken='6595b64144ccf1df' language='*'\"")

// ------------------------------------------------------------------ 常量

#define APP_TITLE   L"VoIP 图形客户端 · PJSUA-LIB"
#define WM_APP_LOG      (WM_APP + 1)
#define WM_APP_UI       (WM_APP + 2)

#define TID_REFRESH 1
#define TID_DIAL    2
#define TID_HANGUP  3
#define TID_QUIT    4
#define TID_SHOT    5
#define TID_DEVSCAN 6
#define TID_SELFHP  7

#define IDC_URI     1001
#define IDC_DIAL    1002
#define IDC_ANSWER  1003
#define IDC_HANGUP  1004
#define IDC_MUTE    1005
#define IDC_CONNECT 1006
#define IDC_STATUS  1007
#define IDC_MEDIA   1008
#define IDC_LOG     1009
#define IDC_HINT    1010
#define IDC_ACCOUNT 1011
#define IDC_VIDEO   1012
#define IDC_VIDEO_PANEL 1013

// ------------------------------------------------------------------ 配置

struct Options {
    int  local_port;
    int  rtp_port;
    char ip[64];
    char user[64];
    char domain[128];
    char registrar[128];
    char proxy[128];
    char stun[8][128];
    int  stun_cnt;
    int  use_ice;
    int  use_turn;
    char turn_srv[128];
    char turn_user[64];
    char turn_pass[64];
    int  video;
    int  video_cap_dev;
    int  video_rend_dev;
    int  self_hotplug_ms;
    char uri[256];
    int  auto_caller;
    int  auto_answer;
    int  null_audio;
    int  hidden;
    int  talk_ms;
    int  dial_delay_ms;
    char play_wav[MAX_PATH];
    char record_wav[MAX_PATH];
    char log_path[MAX_PATH];
    char shot_path[MAX_PATH];
    int  shot_delay_ms;
    int  exit_after_ms;
    int  pos_x, pos_y, pos_set;
};

static Options g_opt;

// ------------------------------------------------------------------ 全局

static HWND  g_main       = NULL;
static HWND  g_edit_uri   = NULL;
static HWND  g_btn_dial   = NULL;
static HWND  g_btn_answer = NULL;
static HWND  g_btn_hangup = NULL;
static HWND  g_btn_mute   = NULL;
static HWND  g_chk_video  = NULL;
static HWND  g_video_panel = NULL;
static HWND  g_embedded_video = NULL;
static HWND  g_embedded_preview = NULL;
static HWND  g_static_account = NULL;
static HWND  g_static_status = NULL;
static HWND  g_static_media  = NULL;
static HWND  g_edit_log   = NULL;
static HFONT g_font       = NULL;

static pjsua_acc_id       g_acc          = PJSUA_INVALID_ID;
static pjsua_call_id      g_call         = PJSUA_INVALID_ID;
static int                g_incoming     = 0;
static int                g_muted        = 0;
static int                g_hangup_armed = 0;
static int                g_shutting_down= 0;
static pjsua_player_id    g_player       = PJSUA_INVALID_ID;
static pjsua_conf_port_id g_player_slot  = PJSUA_INVALID_ID;
static pjsua_recorder_id  g_rec          = PJSUA_INVALID_ID;
static pjsua_conf_port_id g_rec_slot     = PJSUA_INVALID_ID;
static int                g_established  = 0;
static int                g_video_on     = 0;
static HDEVNOTIFY         g_notify_cam   = NULL;
static HDEVNOTIFY         g_notify_aud   = NULL;

// 视频窗口嵌入（定义在 refresh_ui 之前使用，先声明）
static void embed_remote_video(void);
static void unembed_video(void);

static CRITICAL_SECTION g_log_cs;
static FILE*            g_logfp = NULL;
static int              g_exit_code = 3;   // 3 = 未完成；结束时按结果改写

// ------------------------------------------------------------------ 小工具

static void cp_pjstr(const pj_str_t* s, char* out, size_t cap)
{
    if (!out || cap == 0) return;
    size_t n = (s && s->ptr) ? (size_t)s->slen : 0;
    if (n >= cap) n = cap - 1;
    if (n) memcpy(out, s->ptr, n);
    out[n] = 0;
}

// 交给 CRT / pjsua 打开的文件路径必须是 ANSI（GBK），否则中文目录会打不开
static void to_ansi(const char* utf8, char* out, int cap)
{
    if (cap <= 0) return;
    out[0] = 0;
    if (!utf8) return;
    wchar_t w[1024];
    if (!MultiByteToWideChar(CP_UTF8, 0, utf8, -1, w, 1024)) return;
    WideCharToMultiByte(CP_ACP, 0, w, -1, out, cap, NULL, NULL);
}

// 反向转换，只用于把 ANSI 路径写进 UTF-8 日志
static void from_ansi(const char* s, char* out, int cap)
{
    if (cap <= 0) return;
    out[0] = 0;
    if (!s) return;
    wchar_t w[1024];
    if (!MultiByteToWideChar(CP_ACP, 0, s, -1, w, 1024)) return;
    WideCharToMultiByte(CP_UTF8, 0, w, -1, out, cap, NULL, NULL);
}

static void widen(const char* s, wchar_t* out, int cap)
{
    if (cap <= 0) return;
    out[0] = 0;
    if (!s) return;
    MultiByteToWideChar(CP_UTF8, 0, s, -1, out, cap);
}

static void app_log(const char* fmt, ...)
{
    char msg[1600];
    va_list ap;
    va_start(ap, fmt);
    vsnprintf_s(msg, sizeof(msg), _TRUNCATE, fmt, ap);
    va_end(ap);

    time_t t = time(NULL);
    struct tm tmv;
    localtime_s(&tmv, &t);
    char ts[16];
    strftime(ts, sizeof(ts), "%H:%M:%S", &tmv);

    EnterCriticalSection(&g_log_cs);
    if (g_logfp) {
        fprintf(g_logfp, "[%s] %s\n", ts, msg);
        fflush(g_logfp);
    }
    LeaveCriticalSection(&g_log_cs);

    if (g_main && !g_shutting_down) {
        char line[1700];
        _snprintf_s(line, sizeof(line), _TRUNCATE, "[%s] %s", ts, msg);
        size_t n = strlen(line) + 1;
        char* heap = (char*)malloc(n);
        if (heap) {
            memcpy(heap, line, n);
            if (!PostMessageW(g_main, WM_APP_LOG, 0, (LPARAM)heap)) free(heap);
        }
    }
}

static void pj_log_writer(int level, const char* data, int len)
{
    PJ_UNUSED_ARG(level);
    EnterCriticalSection(&g_log_cs);
    if (g_logfp && data && len > 0) {
        fwrite(data, 1, (size_t)len, g_logfp);
        fflush(g_logfp);
    }
    LeaveCriticalSection(&g_log_cs);
}

static const wchar_t* state_zh(pjsip_inv_state st)
{
    switch (st) {
    case PJSIP_INV_STATE_NULL:         return L"空闲";
    case PJSIP_INV_STATE_CALLING:      return L"呼叫中";
    case PJSIP_INV_STATE_INCOMING:     return L"来电振铃";
    case PJSIP_INV_STATE_EARLY:        return L"对方振铃";
    case PJSIP_INV_STATE_CONNECTING:   return L"接通中";
    case PJSIP_INV_STATE_CONFIRMED:    return L"通话中";
    case PJSIP_INV_STATE_DISCONNECTED: return L"已挂断";
    default:                           return L"未知";
    }
}

static const wchar_t* media_text(pjsua_call_media_status st)
{
    switch (st) {
    case PJSUA_CALL_MEDIA_NONE:        return L"无";
    case PJSUA_CALL_MEDIA_ACTIVE:      return L"收发中";
    case PJSUA_CALL_MEDIA_LOCAL_HOLD:  return L"本地保持";
    case PJSUA_CALL_MEDIA_REMOTE_HOLD: return L"远端保持";
    case PJSUA_CALL_MEDIA_ERROR:       return L"媒体错误";
    default:                           return L"未知";
    }
}

// ------------------------------------------------------------------ pjsua 回调

static void on_reg_state(pjsua_acc_id acc_id)
{
    pjsua_acc_info info;
    if (pjsua_acc_get_info(acc_id, &info) != PJ_SUCCESS) return;

    char st[160], reason[128];
    cp_pjstr(&info.status_text, reason, sizeof(reason));
    if (info.status == 0) {
        strcpy_s(st, sizeof(st), "未注册");
    } else if (info.status / 100 == 2 && info.expires == 0xFFFFFFFFu) {
        strcpy_s(st, sizeof(st), "已注销");
    } else if (info.status / 100 == 2) {
        _snprintf_s(st, sizeof(st), _TRUNCATE, "已注册（%d %s，%us 后刷新）",
                    (int)info.status, reason, info.expires);
    } else {
        _snprintf_s(st, sizeof(st), _TRUNCATE, "注册失败（%d %s）", (int)info.status, reason);
    }
    app_log("注册状态：%s", st);
    if (g_main) PostMessageW(g_main, WM_APP_UI, 0, 0);
}

static pj_status_t answer_selected_media(pjsua_call_id id)
{
    pjsua_call_setting cs;
    pjsua_call_setting_default(&cs);
#ifdef GUI_WITH_VIDEO
    cs.vid_cnt = g_video_on ? 1 : 0;
#else
    cs.vid_cnt = 0;
#endif
    return pjsua_call_answer2(id, &cs, 200, NULL, NULL);
}

static void on_incoming_call(pjsua_acc_id acc_id, pjsua_call_id call_id, pjsip_rx_data* rdata)
{
    PJ_UNUSED_ARG(acc_id);
    PJ_UNUSED_ARG(rdata);

    pjsua_call_info ci;
    if (pjsua_call_get_info(call_id, &ci) != PJ_SUCCESS) return;

    char remote[256];
    cp_pjstr(&ci.remote_info, remote, sizeof(remote));

    g_call = call_id;
    g_incoming = 1;
    app_log("来电：%s", remote);

    if (g_opt.auto_answer) {
        pj_status_t st = answer_selected_media(call_id);
        app_log("自动接听 → 200 OK（%s）", st == PJ_SUCCESS ? "成功" : "失败");
        g_incoming = 0;
    }
    if (g_main) PostMessageW(g_main, WM_APP_UI, 0, 0);
}

static void on_call_state(pjsua_call_id call_id, pjsip_event* e)
{
    PJ_UNUSED_ARG(e);

    pjsua_call_info ci;
    if (pjsua_call_get_info(call_id, &ci) != PJ_SUCCESS) return;

    char st_text[128], st_reason[128], remote[256];
    cp_pjstr(&ci.state_text, st_text, sizeof(st_text));
    cp_pjstr(&ci.last_status_text, st_reason, sizeof(st_reason));
    cp_pjstr(&ci.remote_info, remote, sizeof(remote));

    char zh[32];
    WideCharToMultiByte(CP_UTF8, 0, state_zh(ci.state), -1, zh, sizeof(zh), NULL, NULL);
    app_log("呼叫状态：%s（%s %d %s）  对端=%s", zh, st_text, (int)ci.last_status, st_reason, remote);

    if (ci.state == PJSIP_INV_STATE_CONFIRMED) {
        app_log("通话已建立");
        g_established = 1;
        if (!g_hangup_armed) {
            g_hangup_armed = 1;
            if (g_opt.talk_ms > 0 && g_main) SetTimer(g_main, TID_HANGUP, (UINT)g_opt.talk_ms, NULL);
        }
    } else if (ci.state == PJSIP_INV_STATE_DISCONNECTED) {
        char dur[32];
        _snprintf_s(dur, sizeof(dur), _TRUNCATE, "%d.%03d s",
                    (int)ci.connect_duration.sec, (int)ci.connect_duration.msec);
        app_log("通话结束，通话时长 %s", dur);
        g_call = PJSUA_INVALID_ID;
        g_incoming = 0;
        g_muted = 0;
#ifdef GUI_WITH_VIDEO
        unembed_video();
#endif
        g_hangup_armed = 0;
        if (g_main) {
            KillTimer(g_main, TID_HANGUP);
            if (g_opt.auto_caller || g_opt.auto_answer) SetTimer(g_main, TID_QUIT, 1500, NULL);
        }
    }
    if (g_main) PostMessageW(g_main, WM_APP_UI, 0, 0);
}

static void on_call_media_state(pjsua_call_id call_id)
{
    pjsua_call_info ci;
    if (pjsua_call_get_info(call_id, &ci) != PJ_SUCCESS) return;

    if (ci.media_status == PJSUA_CALL_MEDIA_ACTIVE) {
        // 双向接声音设备（null 设备时是静音时钟源）
        pjsua_conf_connect(ci.conf_slot, 0);
        if (!g_muted) pjsua_conf_connect(0, ci.conf_slot);

        if (g_player_slot != PJSUA_INVALID_ID) {
            pj_status_t st = pjsua_conf_connect(g_player_slot, ci.conf_slot);
            app_log("音频文件注入通话：slot %d → %d（%s）", g_player_slot, ci.conf_slot,
                    st == PJ_SUCCESS ? "成功" : "失败");
        }
        if (g_rec_slot != PJSUA_INVALID_ID) {
            pj_status_t st = pjsua_conf_connect(ci.conf_slot, g_rec_slot);
            app_log("收到的音频送入录音：slot %d → %d（%s）", ci.conf_slot, g_rec_slot,
                    st == PJ_SUCCESS ? "成功" : "失败");
        }
        app_log("媒体状态：收发中（conf slot %d）", ci.conf_slot);
    } else {
        char st_text[128];
        cp_pjstr(&ci.state_text, st_text, sizeof(st_text));
        app_log("媒体状态：%d（呼叫状态 %s）", (int)ci.media_status, st_text);
    }
    if (g_main) PostMessageW(g_main, WM_APP_UI, 0, 0);
}

// ------------------------------------------------------------------ 操作

static void do_dial(void)
{
    if (g_call != PJSUA_INVALID_ID) {
        app_log("已有通话在进行，忽略拨号");
        return;
    }

    wchar_t wuri[256] = {0};
    GetWindowTextW(g_edit_uri, wuri, 255);
    char uri[256] = {0};
    WideCharToMultiByte(CP_UTF8, 0, wuri, -1, uri, sizeof(uri) - 1, NULL, NULL);

    app_log("界面读取的 URI = \"%s\"（长度 %d）", uri, (int)strlen(uri));
    if (strncmp(uri, "sip:", 4) != 0 && strncmp(uri, "sips:", 5) != 0) {
        app_log("目标 URI 不合法：%s（应以 sip: 开头）", uri);
        if (!g_opt.hidden) {
            MessageBoxW(g_main, L"目标 URI 应以 sip: 开头，例如 sip:b@127.0.0.1:15071",
                        L"参数错误", MB_OK | MB_ICONWARNING);
        }
        return;
    }

    pjsua_call_setting cs;
    pjsua_call_setting_default(&cs);
    cs.aud_cnt = 1;
#ifdef GUI_WITH_VIDEO
    cs.vid_cnt = g_video_on ? 1 : 0;
#else
    cs.vid_cnt = 0;
#endif

    pj_str_t dst = pj_str(uri);
    pjsua_call_id cid = PJSUA_INVALID_ID;
    pj_status_t st = pjsua_call_make_call(g_acc, &dst, &cs, NULL, NULL, &cid);

    if (st == PJ_SUCCESS) {
        g_call = cid;
        app_log("拨号 → %s", uri);
    } else {
        app_log("拨号失败：%s（错误码 %d）", uri, (int)st);
        if (!g_opt.hidden) {
            char err[128];
            _snprintf_s(err, sizeof(err), _TRUNCATE, "拨号失败，错误码 %d", (int)st);
            widen(err, wuri, 256);
            MessageBoxW(g_main, wuri, L"拨号失败", MB_OK | MB_ICONERROR);
        }
    }
    PostMessageW(g_main, WM_APP_UI, 0, 0);
}

static void do_answer(void)
{
    if (g_call == PJSUA_INVALID_ID) return;
    pj_status_t st = answer_selected_media(g_call);
    app_log("接听 → 200 OK（%s）", st == PJ_SUCCESS ? "成功" : "失败");
    if (st == PJ_SUCCESS) g_incoming = 0;
    PostMessageW(g_main, WM_APP_UI, 0, 0);
}

static void do_hangup(void)
{
    if (g_call == PJSUA_INVALID_ID) return;
    pj_status_t st = pjsua_call_hangup(g_call, 0, NULL, NULL);
    app_log("挂断（%s）", st == PJ_SUCCESS ? "成功" : "失败");
}

static void do_mute(void)
{
    if (g_call == PJSUA_INVALID_ID) return;
    pjsua_call_info ci;
    if (pjsua_call_get_info(g_call, &ci) != PJ_SUCCESS) return;

    if (!g_muted) {
        pjsua_conf_disconnect(0, ci.conf_slot);
        g_muted = 1;
        app_log("已静音（本地上行断开）");
    } else {
        pjsua_conf_connect(0, ci.conf_slot);
        g_muted = 0;
        app_log("已取消静音");
    }
    PostMessageW(g_main, WM_APP_UI, 0, 0);
}

// ------------------------------------------------------------------ 截图（证据用）

static int save_bmp(HWND hwnd, const char* path)
{
    RECT rc;
    if (!GetWindowRect(hwnd, &rc)) return 0;
    int w = rc.right - rc.left, h = rc.bottom - rc.top;
    if (w <= 0 || h <= 0) return 0;

    HDC hdc = GetWindowDC(hwnd);
    if (!hdc) return 0;
    HDC mem = CreateCompatibleDC(hdc);
    HBITMAP bmp = CreateCompatibleBitmap(hdc, w, h);
    HGDIOBJ old = SelectObject(mem, bmp);

    // PW_RENDERFULLCONTENT = 2，可渲染未置前的窗口
    BOOL ok = PrintWindow(hwnd, mem, 2);

    BITMAPINFO bi;
    ZeroMemory(&bi, sizeof(bi));
    bi.bmiHeader.biSize = sizeof(BITMAPINFOHEADER);
    bi.bmiHeader.biWidth = w;
    bi.bmiHeader.biHeight = h;      // 正值 = 自下而上，BMP 默认
    bi.bmiHeader.biPlanes = 1;
    bi.bmiHeader.biBitCount = 24;
    bi.bmiHeader.biCompression = BI_RGB;

    DWORD img_size = ((w * 3 + 3) & ~3u) * h;
    BYTE* img = (BYTE*)malloc(img_size);
    int rows = GetDIBits(mem, bmp, 0, h, img, &bi, DIB_RGB_COLORS);

    int result = 0;
    if (ok && rows == h) {
        BITMAPFILEHEADER fh;
        ZeroMemory(&fh, sizeof(fh));
        fh.bfType = 0x4D42;
        fh.bfOffBits = sizeof(fh) + sizeof(BITMAPINFOHEADER);
        fh.bfSize = fh.bfOffBits + img_size;
        FILE* f = fopen(path, "wb");
        if (f) {
            fwrite(&fh, sizeof(fh), 1, f);
            fwrite(&bi.bmiHeader, sizeof(BITMAPINFOHEADER), 1, f);
            fwrite(img, img_size, 1, f);
            fclose(f);
            result = 1;
        }
    }

    free(img);
    SelectObject(mem, old);
    DeleteObject(bmp);
    DeleteDC(mem);
    ReleaseDC(hwnd, hdc);
    return result;
}

// ------------------------------------------------------------------ UI

static HWND make_ctrl(const wchar_t* cls, const wchar_t* text, DWORD style,
                      int x, int y, int w, int h, int id)
{
    HWND ctrl = CreateWindowExW(0, cls, text, WS_CHILD | WS_VISIBLE | style,
                                x, y, w, h, g_main, (HMENU)(INT_PTR)id, GetModuleHandleW(NULL), NULL);
    if (ctrl && g_font) SendMessageW(ctrl, WM_SETFONT, (WPARAM)g_font, TRUE);
    return ctrl;
}

#include "ui_modern.h"

static void append_log_line(const wchar_t* line)
{
    if (!g_edit_log) return;
    int len = GetWindowTextLengthW(g_edit_log);
    SendMessageW(g_edit_log, EM_SETSEL, (WPARAM)len, (LPARAM)len);
    SendMessageW(g_edit_log, EM_REPLACESEL, FALSE, (LPARAM)line);
    SendMessageW(g_edit_log, EM_REPLACESEL, FALSE, (LPARAM)L"\r\n");
    SendMessageW(g_edit_log, EM_SCROLLCARET, 0, 0);
}

static void embed_remote_video(void)
{
    if (!g_video_panel || g_call == PJSUA_INVALID_ID) return;
    pjsua_call_info ci;
    if (pjsua_call_get_info(g_call, &ci) != PJ_SUCCESS) return;

    for (unsigned i = 0; i < ci.media_cnt; ++i) {
        if (ci.media[i].type != PJMEDIA_TYPE_VIDEO) continue;
        pjsua_vid_win_id wid = ci.media[i].stream.vid.win_in;
        if (wid == PJSUA_INVALID_ID) continue;

        pjsua_vid_win_info wi;
        if (pjsua_vid_win_get_info(wid, &wi) != PJ_SUCCESS) continue;
        HWND h = (HWND)wi.hwnd.info.win.hwnd;
        if (!h || h == g_embedded_video || !IsWindow(h)) continue;

        RECT rc;
        GetClientRect(g_video_panel, &rc);
        SetParent(h, g_video_panel);
        SetWindowLongPtrW(h, GWL_STYLE, WS_CHILD | WS_VISIBLE);
        SetWindowPos(h, NULL, 0, 0, rc.right, rc.bottom, SWP_NOZORDER | SWP_SHOWWINDOW);
        g_embedded_video = h;
        app_log("远端视频已嵌入主窗口（窗口 %p）", (void*)h);

        // 另一个窗口是本地预览，嵌到右下角小窗（没有再隐藏）
        pjsua_vid_win_id ids[16];
        unsigned n = 16;
        if (pjsua_vid_enum_wins(ids, &n) == PJ_SUCCESS && g_preview_panel) {
            for (unsigned k = 0; k < n; ++k) {
                pjsua_vid_win_info oi;
                if (pjsua_vid_win_get_info(ids[k], &oi) != PJ_SUCCESS) continue;
                HWND ph = (HWND)oi.hwnd.info.win.hwnd;
                if (!ph || ph == h || ph == g_embedded_preview || !IsWindow(ph)) continue;
                RECT pr;
                GetClientRect(g_preview_panel, &pr);
                SetParent(ph, g_preview_panel);
                SetWindowLongPtrW(ph, GWL_STYLE, WS_CHILD | WS_VISIBLE);
                /* 留 3px 内边距，让面板自身的深色边框露出来，画面才不会"溢"到卡片外 */
                SetWindowPos(ph, HWND_TOP, 3, 3, pr.right - 6, pr.bottom - 6,
                             SWP_NOACTIVATE | SWP_SHOWWINDOW);
                ShowWindow(g_preview_panel, SW_SHOW);
                g_embedded_preview = ph;
                app_log("本地预览已嵌入右下角（窗口 %p）", (void*)ph);
            }
        }
        break;
    }
}

static void unembed_video(void)
{
    if (g_embedded_preview && IsWindow(g_embedded_preview)) {
        SetParent(g_embedded_preview, NULL);
        ShowWindow(g_embedded_preview, SW_HIDE);
    }
    g_embedded_preview = NULL;
    if (g_preview_panel) ShowWindow(g_preview_panel, SW_HIDE);
    if (g_embedded_video && IsWindow(g_embedded_video)) {
        SetParent(g_embedded_video, NULL);
        ShowWindow(g_embedded_video, SW_HIDE);
    }
    g_embedded_video = NULL;
    if (g_video_panel) InvalidateRect(g_video_panel, NULL, TRUE);
}


// ------------------------------------------------------------------ 设备枚举

static void on_cam_change(void);

static void on_device_change(WPARAM wp)
{
    app_log("收到设备变更通知（%s），稍后刷新列表",
            wp == DBT_DEVICEARRIVAL ? "接入" : "移除");
    if (g_main) SetTimer(g_main, TID_DEVSCAN, 600, NULL);   /* 防抖：一次插拔会连来多条 */
}

static void register_device_notify(HWND hwnd)
{
    /* 摄像头与音频设备的设备接口类 GUID（ks.h / ksmedia.h 里的常量，这里直接写值） */
    static const GUID ksc_capture = { 0x65E8773D, 0x8F56, 0x11D0,
                                      { 0xA3, 0xB9, 0x00, 0xA0, 0xC9, 0x22, 0x31, 0x96 } };
    static const GUID ksc_audio   = { 0x6994AD04, 0x93EF, 0x11D0,
                                      { 0xA3, 0xCC, 0x00, 0xA0, 0xC9, 0x22, 0x31, 0x96 } };

    DEV_BROADCAST_DEVICEINTERFACE_W f;
    ZeroMemory(&f, sizeof(f));
    f.dbcc_size = sizeof(f);
    f.dbcc_devicetype = DBT_DEVTYP_DEVICEINTERFACE;

    f.dbcc_classguid = ksc_capture;
    g_notify_cam = RegisterDeviceNotificationW(hwnd, &f, DEVICE_NOTIFY_WINDOW_HANDLE);
    f.dbcc_classguid = ksc_audio;
    g_notify_aud = RegisterDeviceNotificationW(hwnd, &f, DEVICE_NOTIFY_WINDOW_HANDLE);

    app_log("设备通知注册：摄像头 %s，音频 %s",
            g_notify_cam ? "成功" : "失败", g_notify_aud ? "成功" : "失败");
}

static void enum_devices(void)
{
    bool mic_removed = false;
    static int last_mic = -1, last_cam = -1;

    wchar_t prevMic[128] = L"";
    wchar_t prevCam[160] = L"";
    int micCnt = 0, camCnt = 0;

    /* 记住当前选中的设备名字：pjsua 的设备 ID 是按位置排的，
       重新枚举后可能整体错位，只有名字是稳定的 */
    if (g_combo_mic) {
        int sel = (int)SendMessageW(g_combo_mic, CB_GETCURSEL, 0, 0);
        if (sel >= 0) SendMessageW(g_combo_mic, CB_GETLBTEXT, sel, (LPARAM)prevMic);

        SendMessageW(g_combo_mic, CB_RESETCONTENT, 0, 0);
        pjmedia_aud_dev_info ai[32];
        unsigned n = 32;
        if (pjsua_enum_aud_devs(ai, &n) == PJ_SUCCESS) {
            for (unsigned i = 0; i < n; ++i) {
                if (ai[i].input_count == 0) continue;
                wchar_t wname[128];
                widen(ai[i].name, wname, 128);
                int idx = (int)SendMessageW(g_combo_mic, CB_ADDSTRING, 0, (LPARAM)wname);
                SendMessageW(g_combo_mic, CB_SETITEMDATA, idx, (LPARAM)i);
            }
        }
        micCnt = (int)SendMessageW(g_combo_mic, CB_GETCOUNT, 0, 0);
        int want = 0;
        if (prevMic[0]) {
            want = (int)SendMessageW(g_combo_mic, CB_FINDSTRINGEXACT, (WPARAM)-1, (LPARAM)prevMic);
            if (want == CB_ERR) {
                want = 0;
                mic_removed = true;
                app_log("原麦克风已移除，回退到默认设备");
            }
        }
        if (micCnt > 0) {
            SendMessageW(g_combo_mic, CB_SETCURSEL, want, 0);
            if (mic_removed && !g_opt.null_audio)
                pjsua_set_snd_dev((int)SendMessageW(g_combo_mic, CB_GETITEMDATA, want, 0), -1);
        }
    }

#ifdef GUI_WITH_VIDEO
    if (g_combo_cam) {
        int sel = (int)SendMessageW(g_combo_cam, CB_GETCURSEL, 0, 0);
        if (sel >= 0) SendMessageW(g_combo_cam, CB_GETLBTEXT, sel, (LPARAM)prevCam);

        SendMessageW(g_combo_cam, CB_RESETCONTENT, 0, 0);
        unsigned vn = pjsua_vid_dev_count();
        for (unsigned id = 0; id < vn; ++id) {
            pjmedia_vid_dev_info vi;
            if (pjsua_vid_dev_get_info((pjmedia_vid_dev_index)id, &vi) != PJ_SUCCESS) continue;
            if (!(vi.dir & PJMEDIA_DIR_CAPTURE)) continue;
            wchar_t wname[160];
            widen(vi.name, wname, 160);
            int idx = (int)SendMessageW(g_combo_cam, CB_ADDSTRING, 0, (LPARAM)wname);
            SendMessageW(g_combo_cam, CB_SETITEMDATA, idx, (LPARAM)id);
        }
        camCnt = (int)SendMessageW(g_combo_cam, CB_GETCOUNT, 0, 0);

        int want = 0;
        if (prevCam[0]) {
            want = (int)SendMessageW(g_combo_cam, CB_FINDSTRINGEXACT, (WPARAM)-1, (LPARAM)prevCam);
            if (want == CB_ERR) {
                want = 0;
                app_log("原摄像头已移除，回退到默认设备");
                /* 正在通话就立刻切到默认，别让画面黑在那儿 */
                if (g_call != PJSUA_INVALID_ID && camCnt > 0) {
                    SendMessageW(g_combo_cam, CB_SETCURSEL, 0, 0);
                    on_cam_change();
                }
            }
        } else {
            /* 首次枚举：按 --video-cap-dev 选中 */
            for (int i = 0; i < camCnt; ++i) {
                if ((int)SendMessageW(g_combo_cam, CB_GETITEMDATA, i, 0) == g_opt.video_cap_dev)
                    want = i;
            }
        }
        if (camCnt > 0) SendMessageW(g_combo_cam, CB_SETCURSEL, want, 0);
    }
#endif

    if (micCnt != last_mic || camCnt != last_cam) {
        app_log("设备列表已刷新：麦克风 %d 项，摄像头 %d 项", micCnt, camCnt);
        last_mic = micCnt;
        last_cam = camCnt;
    }
}

static void on_mic_change(void)
{
    int sel = (int)SendMessageW(g_combo_mic, CB_GETCURSEL, 0, 0);
    if (sel < 0) return;
    int dev = (int)SendMessageW(g_combo_mic, CB_GETITEMDATA, sel, 0);
    if (dev < 0) return;
    pj_status_t st = pjsua_set_snd_dev(dev, -1);
    app_log("切换麦克风：设备 %d（%s）", dev, st == PJ_SUCCESS ? "成功" : "失败");
}

static void on_cam_change(void)
{
    int sel = (int)SendMessageW(g_combo_cam, CB_GETCURSEL, 0, 0);
    if (sel < 0) return;
    int dev = (int)SendMessageW(g_combo_cam, CB_GETITEMDATA, sel, 0);
    g_opt.video_cap_dev = dev;
    if (g_call != PJSUA_INVALID_ID) {
#ifdef GUI_WITH_VIDEO
        pjsua_call_vid_strm_op_param op;
        pjsua_call_vid_strm_op_param_default(&op);
        op.med_idx = -1;
        op.cap_dev = (pjmedia_vid_dev_index)dev;
        pj_status_t st = pjsua_call_set_vid_strm(g_call, PJSUA_CALL_VID_STRM_CHANGE_CAP_DEV, &op);
        app_log("切换摄像头：设备 %d（%s）", dev, st == PJ_SUCCESS ? "通话中已切换" : "失败");
#endif
    } else {
        app_log("摄像头设为 %d，下次拨号生效", dev);
    }
}

// Poll media state without forcing a paint of every child on every tick.
static bool update_label(HWND control, const wchar_t* value)
{
    if (!control) return false;
    wchar_t old[512] = {};
    GetWindowTextW(control, old, _countof(old));
    if (wcscmp(old, value) == 0) return false;
    return SetWindowTextW(control, value) != FALSE;
}

static void update_enabled(HWND control, bool enabled)
{
    if (control && !!IsWindowEnabled(control) != enabled)
        EnableWindow(control, enabled);
}

static void refresh_ui(void)
{
    const int old_reg = g_reg_ok;
    wchar_t buf[512];
    static pjsua_call_id cap_done = -1;

    if (g_static_account) {
        if (g_opt.domain[0])
            swprintf_s(buf, 512, L"sip:%hs@%hs", g_opt.user[0] ? g_opt.user : "gui", g_opt.domain);
        else
            swprintf_s(buf, 512, L"sip:%hs@%hs:%d", g_opt.user[0] ? g_opt.user : "gui",
                       g_opt.ip[0] ? g_opt.ip : "127.0.0.1", g_opt.local_port);
        if (update_label(g_static_account, buf)) {
            const RECT chip = {660, 16, 984, 46};
            InvalidateRect(g_main, &chip, FALSE);
        }

        wchar_t wreg[128] = L"注册：未注册";
        g_reg_ok = 0;
        if (g_acc != PJSUA_INVALID_ID) {
            pjsua_acc_info info;
            if (pjsua_acc_get_info(g_acc, &info) == PJ_SUCCESS && info.has_registration) {
                char reason[96];
                wchar_t wreason[96];
                cp_pjstr(&info.status_text, reason, sizeof(reason));
                widen(reason, wreason, 96);
                if (info.status == 0)
                    swprintf_s(wreg, 128, L"注册：未注册");
                else if (info.expires == 0xFFFFFFFFu)
                    swprintf_s(wreg, 128, L"注册：已注销");
                else {
                    swprintf_s(wreg, 128, L"注册：%d %s", (int)info.status, wreason);
                    if (info.status / 100 == 2) g_reg_ok = 1;
                }
            }
        }
        update_label(g_static_reg, wreg);

        if (g_opt.proxy[0]) swprintf_s(buf, 512, L"代理 %hs", g_opt.proxy);
        else swprintf_s(buf, 512, L"直连模式（无代理）");
        update_label(g_static_proxy, buf);
    }

    int vid_active = 0, vid_cnt = 0;
    if (g_call != PJSUA_INVALID_ID) {
        pjsua_call_info ci;
        if (pjsua_call_get_info(g_call, &ci) == PJ_SUCCESS) {
            char st_text[128];
            wchar_t wst[128];
            cp_pjstr(&ci.state_text, st_text, sizeof(st_text));
            widen(st_text, wst, 128);
            swprintf_s(buf, 512, L"%s · %s %d", state_zh(ci.state), wst, (int)ci.last_status);
            update_label(g_static_status, buf);

            for (unsigned i = 0; i < ci.media_cnt; ++i) {
                if (ci.media[i].type == PJMEDIA_TYPE_VIDEO) {
                    ++vid_cnt;
                    if (ci.media[i].status == PJSUA_CALL_MEDIA_ACTIVE) vid_active = 1;
                }
            }
            if (vid_cnt > 0)
                swprintf_s(buf, 512, L"音频 %s · 视频 %s", media_text(ci.media_status),
                           vid_active ? L"收发中" : L"未激活");
            else
                swprintf_s(buf, 512, L"音频 %s", media_text(ci.media_status));
            update_label(g_static_media, buf);

            swprintf_s(buf, 512, L"通话时长 %02d:%02d",
                       (int)ci.connect_duration.sec / 60, (int)ci.connect_duration.sec % 60);
            update_label(g_static_dur, buf);

#ifdef GUI_WITH_VIDEO
            if (vid_active && cap_done != g_call && g_opt.video_cap_dev >= 0) {
                pjsua_call_vid_strm_op_param op;
                pjsua_call_vid_strm_op_param_default(&op);
                op.med_idx = -1;
                op.cap_dev = (pjmedia_vid_dev_index)g_opt.video_cap_dev;
                pjsua_call_set_vid_strm(g_call, PJSUA_CALL_VID_STRM_CHANGE_CAP_DEV, &op);
                cap_done = g_call;
            }
#endif
        }
    } else {
        update_label(g_static_status, L"空闲");
        update_label(g_static_media, L"媒体：无");
        update_label(g_static_dur, L"通话时长 00:00");
        cap_done = -1;
    }

#ifdef GUI_WITH_VIDEO
    embed_remote_video();
#endif

#ifdef GUI_WITH_VIDEO
    update_enabled(g_chk_video, g_call == PJSUA_INVALID_ID || g_incoming);
#endif
    update_enabled(g_btn_dial, g_call == PJSUA_INVALID_ID);
    update_enabled(g_btn_answer, g_incoming && g_call != PJSUA_INVALID_ID);
    update_enabled(g_btn_hangup, g_call != PJSUA_INVALID_ID);
    update_enabled(g_btn_mute, g_call != PJSUA_INVALID_ID);

    if (old_reg != g_reg_ok) {
        const RECT dot = {651, 89, 661, 99};
        InvalidateRect(g_main, &dot, FALSE);
    }
    static int painted_mute = -1;
    if (painted_mute != g_muted) {
        painted_mute = g_muted;
        InvalidateRect(g_btn_mute, NULL, FALSE);
    }
}

static LRESULT CALLBACK WndProc(HWND hwnd, UINT msg, WPARAM wp, LPARAM lp)
{
    switch (msg) {
    case WM_CREATE: {
        g_main = hwnd;                      // make_ctrl 用它当父窗口
        g_font = CreateFontW(-13, 0, 0, 0, FW_NORMAL, 0, 0, 0, DEFAULT_CHARSET,
                             OUT_DEFAULT_PRECIS, CLIP_DEFAULT_PRECIS, CLEARTYPE_QUALITY,
                             DEFAULT_PITCH | FF_DONTCARE, L"Microsoft YaHei UI");
        g_video_on = g_opt.video ? 1 : 0;
        ui_create(hwnd);
        SetWindowTextW(g_chk_video, g_video_on ? L"视频 开" : L"视频 关");
        enum_devices();
        register_device_notify(hwnd);
        refresh_ui();

        if (g_opt.domain[0]) {
            app_log("本机账号 sip:%s@%s，RTP %d，PJSIP %s",
                    g_opt.user[0] ? g_opt.user : "gui", g_opt.domain, g_opt.rtp_port,
                    pj_get_version());
        } else {
            app_log("本机账号 sip:%s@%s:%d，RTP %d，PJSIP %s",
                    g_opt.user[0] ? g_opt.user : "gui",
                    g_opt.ip[0] ? g_opt.ip : "127.0.0.1", g_opt.local_port, g_opt.rtp_port,
                    pj_get_version());
        }

        SetTimer(hwnd, TID_REFRESH, 200, NULL);
        if (g_opt.auto_caller) SetTimer(hwnd, TID_DIAL, (UINT)g_opt.dial_delay_ms, NULL);
        if (g_opt.shot_path[0]) SetTimer(hwnd, TID_SHOT, (UINT)g_opt.shot_delay_ms, NULL);
        if (g_opt.exit_after_ms > 0) SetTimer(hwnd, TID_QUIT, (UINT)g_opt.exit_after_ms, NULL);
        if (g_opt.self_hotplug_ms > 0) SetTimer(hwnd, TID_SELFHP, (UINT)g_opt.self_hotplug_ms, NULL);
        return 0;
    }

    case WM_DEVICECHANGE:
        if (wp == DBT_DEVICEARRIVAL || wp == DBT_DEVICEREMOVECOMPLETE)
            on_device_change(wp);
        return TRUE;

    case WM_ERASEBKGND:
        return 1;

    case WM_PAINT:
        ui_paint(hwnd);
        return 0;

    case WM_CTLCOLORSTATIC:
    case WM_CTLCOLOREDIT:
    case WM_CTLCOLORLISTBOX:
    case WM_CTLCOLORBTN:
        return (LRESULT)ui_ctlcolor(msg, (HDC)wp, (HWND)lp);

    case WM_DRAWITEM: {
        DRAWITEMSTRUCT* d = (DRAWITEMSTRUCT*)lp;
        if (d) {
            int on = (d->CtlID == IDC_VIDEO) ? g_video_on
                   : ((d->CtlID == IDC_MUTE) ? g_muted : 0);
            ui_button((HDC)d->hDC, d, on);
        }
        return TRUE;
    }

    case WM_COMMAND:
        switch (LOWORD(wp)) {
        case IDC_DIAL:   do_dial();   return 0;
        case IDC_ANSWER: do_answer(); return 0;
        case IDC_HANGUP: do_hangup(); return 0;
        case IDC_MUTE:   do_mute();   return 0;
        case IDC_VIDEO:
            if (g_call != PJSUA_INVALID_ID && !g_incoming) return 0;
            g_video_on = !g_video_on;
            g_opt.video = g_video_on;
            SetWindowTextW(g_chk_video, g_video_on ? L"视频 开" : L"视频 关");
            InvalidateRect(g_chk_video, NULL, TRUE);
            app_log("视频%s", g_video_on ? "开" : "关");
            return 0;
        case IDC_MIC:
            if (HIWORD(wp) == CBN_SELCHANGE) on_mic_change();
            return 0;
        case IDC_CAM:
            if (HIWORD(wp) == CBN_SELCHANGE) on_cam_change();
            return 0;
        }
        return 0;

    case WM_TIMER:
        switch (wp) {
        case TID_REFRESH:
            refresh_ui();
            return 0;
        case TID_DIAL:
            KillTimer(hwnd, TID_DIAL);
            do_dial();
            return 0;
        case TID_HANGUP:
            KillTimer(hwnd, TID_HANGUP);
            if (g_call != PJSUA_INVALID_ID) {
                app_log("自动挂断（通话时长到）");
                do_hangup();
            }
            return 0;
        case TID_QUIT:
            KillTimer(hwnd, TID_QUIT);
            DestroyWindow(hwnd);
            return 0;
        case TID_SELFHP:
            KillTimer(hwnd, TID_SELFHP);
            /* WM_DEVICECHANGE 只允许系统投递（跨进程/自投递都会被拒），
               所以自测直接走同一条处理函数，只跳过"系统投递"这一层 */
            app_log("自测：模拟一次设备接入事件");
            on_device_change(DBT_DEVICEARRIVAL);
            return 0;
        case TID_DEVSCAN:
            KillTimer(hwnd, TID_DEVSCAN);
            pjmedia_aud_dev_refresh();
#ifdef GUI_WITH_VIDEO
            pjmedia_vid_dev_refresh();
#endif
            enum_devices();
            app_log("设备列表已刷新（按系统当前设备重建）");
            return 0;
        case TID_SHOT:
            KillTimer(hwnd, TID_SHOT);
            char u8[MAX_PATH];
            from_ansi(g_opt.shot_path, u8, MAX_PATH);
            if (save_bmp(hwnd, g_opt.shot_path))
                app_log("界面截图已保存：%s", u8);
            else
                app_log("界面截图失败：%s", u8);
            return 0;
        }
        return 0;

    case WM_APP_LOG: {
        char* line = (char*)lp;
        if (line) {
            wchar_t wline[1800];
            widen(line, wline, 1800);
            append_log_line(wline);
            free(line);
        }
        return 0;
    }

    case WM_APP_UI:
        refresh_ui();
        return 0;

    case WM_CLOSE:
        if (g_call != PJSUA_INVALID_ID) {
            app_log("关闭窗口，先挂断");
            pjsua_call_hangup(g_call, 0, NULL, NULL);
        }
        DestroyWindow(hwnd);
        return 0;

    case WM_DESTROY:
        g_shutting_down = 1;
        if (g_notify_cam) { UnregisterDeviceNotification(g_notify_cam); g_notify_cam = NULL; }
        if (g_notify_aud) { UnregisterDeviceNotification(g_notify_aud); g_notify_aud = NULL; }
        KillTimer(hwnd, TID_REFRESH);
        PostQuitMessage(0);
        return 0;
    }
    return DefWindowProcW(hwnd, msg, wp, lp);
}

// ------------------------------------------------------------------ pjsua 初始化

static pj_status_t ua_init(void)
{
    pj_status_t st = pjsua_create();
    if (st != PJ_SUCCESS) return st;

    // ICE 需要真实网卡地址做候选；只绑回环时 pjmedia 会以 PJ_EINVAL 拒绝创建 ICE 传输。
    // 这里提前关掉并告警，避免"能注册、一拨号就失败"这种更难查的现场。
    if (g_opt.use_ice && g_opt.ip[0] &&
        (strcmp(g_opt.ip, "127.0.0.1") == 0 || strncmp(g_opt.ip, "127.", 4) == 0)) {
        app_log("警告：绑定回环地址 %s 时 ICE 没有可用候选，已自动关闭 ICE/TURN；"
                "跨机联调请去掉 --ip 或填本机网卡地址", g_opt.ip);
        g_opt.use_ice  = 0;
        g_opt.use_turn = 0;
    }

    pjsua_config cfg;
    pjsua_config_default(&cfg);
    for (int i = 0; i < g_opt.stun_cnt && i < 8; ++i)
        cfg.stun_srv[i] = pj_str(g_opt.stun[i]);
    cfg.stun_srv_cnt = (unsigned)g_opt.stun_cnt;
    if (g_opt.proxy[0]) {
        cfg.outbound_proxy_cnt = 1;                 // 全局出站代理：所有请求先发给它
        cfg.outbound_proxy[0]  = pj_str(g_opt.proxy);
    }
    cfg.cb.on_incoming_call     = &on_incoming_call;
    cfg.cb.on_call_state        = &on_call_state;
    cfg.cb.on_call_media_state  = &on_call_media_state;
    cfg.cb.on_reg_state         = &on_reg_state;
    cfg.max_calls               = 1;

    pjsua_logging_config lc;
    pjsua_logging_config_default(&lc);
    lc.level         = 4;
    lc.console_level = 4;
    lc.msg_logging   = PJ_TRUE;
    lc.cb            = &pj_log_writer;

    pjsua_media_config mc;
    pjsua_media_config_default(&mc);
    mc.clock_rate     = 8000;
    mc.snd_clock_rate = 8000;
    mc.channel_count  = 1;
    mc.ec_tail_len    = 0;
    mc.no_vad         = PJ_TRUE;

    // NAT 穿透：ICE 负责打洞，STUN 负责发现公网映射，TURN 在打洞失败时中继
    mc.enable_ice = g_opt.use_ice ? PJ_TRUE : PJ_FALSE;
    if (g_opt.use_turn) {
        mc.enable_turn    = PJ_TRUE;
        mc.turn_conn_type = PJ_TURN_TP_UDP;
        if (g_opt.turn_srv[0]) mc.turn_server = pj_str(g_opt.turn_srv);
        if (g_opt.turn_user[0]) {
            mc.turn_auth_cred.type = PJ_STUN_AUTH_CRED_STATIC;
            mc.turn_auth_cred.data.static_cred.username = pj_str(g_opt.turn_user);
            mc.turn_auth_cred.data.static_cred.realm    = pj_str((char*)"*");
            mc.turn_auth_cred.data.static_cred.nonce    = pj_str((char*)"");
            mc.turn_auth_cred.data.static_cred.data_type = PJ_STUN_PASSWD_PLAIN;
            mc.turn_auth_cred.data.static_cred.data     = pj_str(g_opt.turn_pass);
        }
    }

    st = pjsua_init(&cfg, &lc, &mc);
    if (st != PJ_SUCCESS) return st;

    if (g_opt.null_audio) {
        st = pjsua_set_null_snd_dev();
        app_log("声音设备：null（%s）", st == PJ_SUCCESS ? "成功" : "失败");
    }

    pjsua_transport_config tc;
    pjsua_transport_config_default(&tc);
    tc.port = (pj_uint16_t)g_opt.local_port;
    if (g_opt.ip[0]) tc.bound_addr = pj_str(g_opt.ip);
    pjsua_transport_id tid;
    st = pjsua_transport_create(PJSIP_TRANSPORT_UDP, &tc, &tid);
    if (st != PJ_SUCCESS) return st;

    st = pjsua_start();
    if (st != PJ_SUCCESS) return st;

    // 只保留 PCMU/8000，与课程基线 pjsua 的通话口径一致（SDP 里只有 PT=0）
    {
        unsigned cnt = 64;
        pjsua_codec_info ci[64];
        if (pjsua_enum_codecs(ci, &cnt) == PJ_SUCCESS) {
            for (unsigned i = 0; i < cnt; ++i) {
                char id[64];
                cp_pjstr(&ci[i].codec_id, id, sizeof(id));
                pj_bool_t keep = (strncmp(id, "PCMU", 4) == 0);   // 形如 PCMU/8000/1
                pjsua_codec_set_priority(&ci[i].codec_id, keep ? 255 : 0);
            }
            app_log("编解码器：仅启用 PCMU/8000");
        }
    }

    char idbuf[160];
    if (g_opt.domain[0]) {
        _snprintf_s(idbuf, sizeof(idbuf), _TRUNCATE, "sip:%s@%s",
                    g_opt.user[0] ? g_opt.user : "gui", g_opt.domain);
    } else {
        _snprintf_s(idbuf, sizeof(idbuf), _TRUNCATE, "sip:%s@%s:%d",
                    g_opt.user[0] ? g_opt.user : "gui",
                    g_opt.ip[0] ? g_opt.ip : "127.0.0.1", g_opt.local_port);
    }

    pjsua_acc_config ac;
    pjsua_acc_config_default(&ac);
    ac.id      = pj_str(idbuf);
    ac.reg_uri = g_opt.registrar[0] ? pj_str(g_opt.registrar) : pj_str((char*)"");

    pjsua_transport_config rtp;
    pjsua_transport_config_default(&rtp);
    rtp.port = (pj_uint16_t)g_opt.rtp_port;
    if (g_opt.ip[0]) rtp.bound_addr = pj_str(g_opt.ip);
    ac.rtp_cfg = rtp;

#ifdef GUI_WITH_VIDEO
    // 视频能力：账号级打开"自动显示/自动发送"，是否真的用视频由每次呼叫的 vid_cnt 决定
    ac.vid_in_auto_show      = PJ_TRUE;
    ac.vid_out_auto_transmit = PJ_TRUE;
    ac.vid_cap_dev           = (pjmedia_vid_dev_index)g_opt.video_cap_dev;
    ac.vid_rend_dev          = (pjmedia_vid_dev_index)g_opt.video_rend_dev;
    app_log("视频：采集设备 %d，渲染设备 %d", g_opt.video_cap_dev, g_opt.video_rend_dev);
#endif

    pjsua_acc_id aid;
    st = pjsua_acc_add(&ac, PJ_TRUE, &aid);
    if (st != PJ_SUCCESS) return st;
    g_acc = aid;
    app_log("账号 %s；注册服务器 %s；出站代理 %s", idbuf,
            g_opt.registrar[0] ? g_opt.registrar : "(无)",
            g_opt.proxy[0] ? g_opt.proxy : "(无)");
    app_log("NAT 穿透：ICE=%s  STUN=%d 个  TURN=%s", g_opt.use_ice ? "开" : "关",
            g_opt.stun_cnt, g_opt.use_turn ? (g_opt.turn_srv[0] ? g_opt.turn_srv : "开(未给服务器)") : "关");

    if (g_opt.play_wav[0]) {
        pj_str_t f = pj_str(g_opt.play_wav);
        st = pjsua_player_create(&f, 0, &g_player);
        if (st == PJ_SUCCESS) {
            g_player_slot = pjsua_player_get_conf_port(g_player);
            app_log("音频源已加载：%s（conf slot %d）", g_opt.play_wav, g_player_slot);
        } else {
            app_log("音频源加载失败：%s（错误码 %d）", g_opt.play_wav, (int)st);
        }
    }

    if (g_opt.record_wav[0]) {
        pj_str_t f = pj_str(g_opt.record_wav);
        st = pjsua_recorder_create(&f, 0, NULL, 0, 0, &g_rec);
        if (st == PJ_SUCCESS) {
            g_rec_slot = pjsua_recorder_get_conf_port(g_rec);
            app_log("录音已就绪：%s（conf slot %d）", g_opt.record_wav, g_rec_slot);
        } else {
            app_log("录音创建失败：%s（错误码 %d）", g_opt.record_wav, (int)st);
        }
    }
    return PJ_SUCCESS;
}

// ------------------------------------------------------------------ 命令行

static void parse_args_from(int argc, char** argv)
{
    ZeroMemory(&g_opt, sizeof(g_opt));
    PJ_UNUSED_ARG(argc);
    g_opt.local_port    = 15070;
    g_opt.rtp_port      = 14000;
    g_opt.talk_ms       = 0;
#ifdef GUI_WITH_VIDEO
    // Both video-capable editions open ready for a video call.
    g_opt.video         = 1;
#endif
    g_opt.video_cap_dev = -1;
    g_opt.video_rend_dev= -2;
    g_opt.self_hotplug_ms = 0;
    g_opt.dial_delay_ms = 800;
    g_opt.shot_delay_ms = 3000;
    strcpy_s(g_opt.uri, sizeof(g_opt.uri), "sip:b@127.0.0.1:15071");

    for (int i = 1; i < argc; ++i) {
        const char* a = argv[i];
        const char* v = (i + 1 < argc) ? argv[i + 1] : NULL;
        if (!strcmp(a, "--local-port") && v) { g_opt.local_port = atoi(v); ++i; }
        else if (!strcmp(a, "--ip") && v) { strcpy_s(g_opt.ip, sizeof(g_opt.ip), v); ++i; }
        else if (!strcmp(a, "--user") && v) { strcpy_s(g_opt.user, sizeof(g_opt.user), v); ++i; }
        else if (!strcmp(a, "--domain") && v) { strcpy_s(g_opt.domain, sizeof(g_opt.domain), v); ++i; }
        else if (!strcmp(a, "--registrar") && v) { strcpy_s(g_opt.registrar, sizeof(g_opt.registrar), v); ++i; }
        else if (!strcmp(a, "--proxy") && v) { strcpy_s(g_opt.proxy, sizeof(g_opt.proxy), v); ++i; }
        else if (!strcmp(a, "--stun-srv") && v) {
            if (g_opt.stun_cnt < 8) strcpy_s(g_opt.stun[g_opt.stun_cnt++], 128, v);
            ++i;
        }
        else if (!strcmp(a, "--use-ice")) { g_opt.use_ice = 1; }
        else if (!strcmp(a, "--use-turn")) { g_opt.use_turn = 1; g_opt.use_ice = 1; }
        else if (!strcmp(a, "--turn-srv") && v) { strcpy_s(g_opt.turn_srv, sizeof(g_opt.turn_srv), v); ++i; }
        else if (!strcmp(a, "--turn-user") && v) { strcpy_s(g_opt.turn_user, sizeof(g_opt.turn_user), v); ++i; }
        else if (!strcmp(a, "--turn-passwd") && v) { strcpy_s(g_opt.turn_pass, sizeof(g_opt.turn_pass), v); ++i; }
        else if (!strcmp(a, "--video")) { g_opt.video = 1; }
        else if (!strcmp(a, "--audio")) { g_opt.video = 0; }
        else if (!strcmp(a, "--video-cap-dev") && v) { g_opt.video_cap_dev = atoi(v); ++i; }
        else if (!strcmp(a, "--video-rend-dev") && v) { g_opt.video_rend_dev = atoi(v); ++i; }
        else if (!strcmp(a, "--self-hotplug-ms") && v) { g_opt.self_hotplug_ms = atoi(v); ++i; }
        else if (!strcmp(a, "--rtp-port") && v) { g_opt.rtp_port = atoi(v); ++i; }
        else if (!strcmp(a, "--uri") && v) { strcpy_s(g_opt.uri, sizeof(g_opt.uri), v); ++i; }
        else if (!strcmp(a, "--auto-caller")) { g_opt.auto_caller = 1; }
        else if (!strcmp(a, "--auto-answer")) { g_opt.auto_answer = 1; }
        else if (!strcmp(a, "--null-audio")) { g_opt.null_audio = 1; }
        else if (!strcmp(a, "--hidden")) { g_opt.hidden = 1; }
        else if (!strcmp(a, "--talk-ms") && v) { g_opt.talk_ms = atoi(v); ++i; }
        else if (!strcmp(a, "--dial-delay-ms") && v) { g_opt.dial_delay_ms = atoi(v); ++i; }
        else if (!strcmp(a, "--play-wav") && v) { to_ansi(v, g_opt.play_wav, MAX_PATH); ++i; }
        else if (!strcmp(a, "--record") && v) { to_ansi(v, g_opt.record_wav, MAX_PATH); ++i; }
        else if (!strcmp(a, "--log") && v) { to_ansi(v, g_opt.log_path, MAX_PATH); ++i; }
        else if (!strcmp(a, "--shot") && v) { to_ansi(v, g_opt.shot_path, MAX_PATH); ++i; }
        else if (!strcmp(a, "--shot-delay-ms") && v) { g_opt.shot_delay_ms = atoi(v); ++i; }
        else if (!strcmp(a, "--exit-after-ms") && v) { g_opt.exit_after_ms = atoi(v); ++i; }
        else if (!strcmp(a, "--pos") && v) { sscanf_s(v, "%d,%d", &g_opt.pos_x, &g_opt.pos_y); g_opt.pos_set = 1; ++i; }
        else if (!strcmp(a, "--help") || !strcmp(a, "-h")) {
            MessageBoxW(NULL,
                        L"guiua.exe 参数：\n"
                        L"  --local-port N        本地 SIP 端口（默认 15070）\n"
                        L"  --ip A.B.C.D          绑定地址（默认全部网卡，回环测试用 127.0.0.1）\n"
                        L"  --user NAME           账号用户名（默认 gui）\n"
                        L"  --domain DOMAIN       账号域，如 example.com；设置后账号为 sip:user@DOMAIN\n"
                        L"  --registrar URI       注册服务器，如 sip:127.0.0.1:15060\n"
                        L"  --proxy URI           出站代理，所有请求先发给它\n"
                        L"  --stun-srv HOST[:PORT] STUN 服务器，可重复最多 8 个\n"
                        L"  --use-ice             启用 ICE（NAT 穿透）\n"
                        L"  --use-turn            启用 TURN 中继（隐含 --use-ice）\n"
                        L"  --turn-srv HOST:PORT  TURN 服务器\n"
                        L"  --turn-user NAME      TURN 用户名\n"
                        L"  --turn-passwd PASS    TURN 密码\n"
                        L"  --video / --audio     视频版默认开视频，--audio 切为语音\n"
                        L"  --video-cap-dev N     视频采集设备（-1 自动；设备编号以本机为准）\n"
                        L"  --video-rend-dev N    视频渲染设备（-2 自动）\n"
                        L"  --self-hotplug-ms N   自测：N 毫秒后向自己投递一次设备变更消息\n"
                        L"  --rtp-port N          RTP 起始端口（默认 14000）\n"
                        L"  --uri sip:...         目标 URI\n"
                        L"  --auto-caller         启动后自动拨号\n"
                        L"  --auto-answer         来电自动接听\n"
                        L"  --null-audio          使用空声音设备（无声卡测试）\n"
                        L"  --hidden              不显示窗口\n"
                        L"  --talk-ms N           通话多久后自动挂断（默认 0，手动挂断）\n"
                        L"  --play-wav FILE       把 WAV 注入通话\n"
                        L"  --record FILE         把收到的音频录成 WAV\n"
                        L"  --log FILE            事件日志\n"
                        L"  --shot FILE           界面截图（BMP）\n"
                        L"  --exit-after-ms N     到点自动退出（测试用）\n"
                        L"  --pos x,y             窗口位置（可给负坐标，用于离屏截图）",
                        L"用法", MB_OK);
            exit(0);
        }
    }

    if (!g_opt.log_path[0]) {
        _snprintf_s(g_opt.log_path, MAX_PATH, _TRUNCATE, "guiua-%d.log", g_opt.local_port);
    }


}

// 从 GetCommandLineW 取参数，避免窗口子系统下 __argc/__argv 不可靠
static void parse_args(void)
{
    int argc = 0;
    LPWSTR* wargv = CommandLineToArgvW(GetCommandLineW(), &argc);
    static char store[64][1024];
    static char* argv[64];
    int n = 0;
    if (wargv) {
        for (int i = 0; i < argc && i < 64; ++i) {
            WideCharToMultiByte(CP_UTF8, 0, wargv[i], -1, store[i], sizeof(store[i]) - 1, NULL, NULL);
            argv[i] = store[i];
            n = i + 1;
        }
        LocalFree(wargv);
    }
    parse_args_from(n, argv);
}

// ------------------------------------------------------------------ 入口

int WINAPI wWinMain(HINSTANCE hInst, HINSTANCE hPrev, LPWSTR cmdline, int show)
{
    PJ_UNUSED_ARG(hPrev);
    PJ_UNUSED_ARG(cmdline);

    InitializeCriticalSection(&g_log_cs);
    parse_args();
    g_video_on = g_opt.video;

    // _SH_DENYWR：允许别的进程/编辑器同时读日志（fopen 默认独占，跑起来就 tail 不了）
    g_logfp = _fsopen(g_opt.log_path, "wb", _SH_DENYWR);
    if (g_logfp) {
        fprintf(g_logfp, "guiua.exe 基于 PJSUA-LIB 的图形客户端\n");
        fflush(g_logfp);
    }
    app_log("启动参数：local=%d rtp=%d ip=%s autoCaller=%d autoAnswer=%d hidden=%d null=%d uri=%s",
            g_opt.local_port, g_opt.rtp_port, g_opt.ip[0] ? g_opt.ip : "(all)",
            g_opt.auto_caller, g_opt.auto_answer, g_opt.hidden, g_opt.null_audio, g_opt.uri);

    pj_status_t st = ua_init();
    if (st != PJ_SUCCESS) {
        char err[256];
        _snprintf_s(err, sizeof(err), _TRUNCATE,
                    "PJSUA 初始化失败，错误码 %d（见日志 %s）", (int)st, g_opt.log_path);
        app_log("PJSUA 初始化失败：%d", (int)st);
        if (!g_opt.hidden) {
            wchar_t werr[512];
            widen(err, werr, 512);
            MessageBoxW(NULL, werr, L"启动失败", MB_OK | MB_ICONERROR);
        }
        if (g_logfp) fclose(g_logfp);
        return 1;
    }

    WNDCLASSEXW wc;
    ZeroMemory(&wc, sizeof(wc));
    wc.cbSize        = sizeof(wc);
    wc.lpfnWndProc   = WndProc;
    wc.hInstance     = hInst;
    wc.hCursor       = LoadCursorW(NULL, IDC_ARROW);
    wc.hbrBackground = CreateSolidBrush(C_BG);   // 深色底，避免启动白闪
    wc.lpszClassName = L"GuiUAWindow";
    wc.hIcon         = LoadIconW(NULL, IDI_APPLICATION);
    if (!RegisterClassExW(&wc)) {
        if (g_logfp) fclose(g_logfp);
        return 1;
    }

    int x = CW_USEDEFAULT, y = CW_USEDEFAULT;
    if (g_opt.pos_set) { x = g_opt.pos_x; y = g_opt.pos_y; }

    DWORD wstyle = WS_OVERLAPPED | WS_CAPTION | WS_SYSMENU | WS_MINIMIZEBOX;
    RECT wrc = { 0, 0, UI_W, UI_H };
    AdjustWindowRectEx(&wrc, wstyle, FALSE, 0);   // 让客户区正好是 UI_W x UI_H
    HWND hwnd = CreateWindowExW(0, L"GuiUAWindow", APP_TITLE, wstyle,
                                x, y, wrc.right - wrc.left, wrc.bottom - wrc.top,
                                NULL, NULL, hInst, NULL);
    if (!hwnd) {
        if (g_logfp) fclose(g_logfp);
        return 1;
    }

    if (!g_opt.hidden) {
        // 不直接用启动参数：用 CreateProcess 无窗口启动时它常是"最小化"，
        // 会导致窗口缩到屏幕外、子窗口坐标全成 -32000。
        ShowWindow(hwnd, SW_SHOWNORMAL);
        UpdateWindow(hwnd);
    }
    app_log("界面已就绪（%s）", g_opt.hidden ? "隐藏模式" : "窗口模式");

    MSG msg;
    while (GetMessageW(&msg, NULL, 0, 0) > 0) {
        TranslateMessage(&msg);
        DispatchMessageW(&msg);
    }

    g_shutting_down = 1;
    if (g_opt.auto_caller || g_opt.auto_answer)
        g_exit_code = g_established ? 0 : 2;
    else
        g_exit_code = 0;
    app_log("退出，exit_code=%d（通话建立=%d）", g_exit_code, g_established);
    pjsua_call_hangup_all();
    pjsua_destroy();

    EnterCriticalSection(&g_log_cs);
    if (g_logfp) { fclose(g_logfp); g_logfp = NULL; }
    LeaveCriticalSection(&g_log_cs);
    DeleteCriticalSection(&g_log_cs);
    return g_exit_code;
}
