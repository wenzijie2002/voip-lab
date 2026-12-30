#pragma once
/* 现代深色界面：布局、配色、自绘控件。
 * 只负责"长什么样"，不碰 pjsua 业务；由 guiua.cpp 在 make_ctrl 之后包含。 */

#define UI_W 1000
#define UI_H 664

#define C_BG       RGB(24, 25, 28)
#define C_CARD     RGB(38, 40, 45)
#define C_CARD2    RGB(48, 51, 57)
#define C_TEXT     RGB(232, 234, 237)
#define C_SUB      RGB(154, 160, 166)
#define C_LINE     RGB(60, 64, 70)
#define C_ACCENT   RGB(47, 124, 246)
#define C_GREEN    RGB(34, 197, 94)
#define C_RED      RGB(239, 68, 68)
#define C_BLACK    RGB(12, 13, 15)

#define IDC_MIC      1014
#define IDC_CAM      1015
#define IDC_PREVIEW  1016
#define IDC_DUR      1017
#define IDC_REG      1018
#define IDC_PROXY    1019

static HFONT  g_font_title = NULL, g_font_ui = NULL, g_font_small = NULL;
static HBRUSH g_br_edit = NULL, g_br_black = NULL;
static HWND   g_combo_mic = NULL, g_combo_cam = NULL;
static HWND   g_preview_panel = NULL;
static HWND   g_static_dur = NULL, g_static_reg = NULL, g_static_proxy = NULL;
static int    g_hover_id = 0;
static int    g_reg_ok = 0;

static void ui_fill(HDC dc, RECT r, COLORREF c)
{
    HBRUSH b = CreateSolidBrush(c);
    FillRect(dc, &r, b);
    DeleteObject(b);
}

static void ui_round(HDC dc, RECT r, int rad, COLORREF fill, COLORREF border)
{
    HBRUSH b = CreateSolidBrush(fill);
    HPEN p = CreatePen(PS_SOLID, 1, border);
    HGDIOBJ ob = SelectObject(dc, b), op = SelectObject(dc, p);
    RoundRect(dc, r.left, r.top, r.right, r.bottom, rad, rad);
    SelectObject(dc, ob); SelectObject(dc, op);
    DeleteObject(b); DeleteObject(p);
}

static void ui_text(HDC dc, const wchar_t* s, RECT r, COLORREF c, HFONT f, UINT fmt)
{
    SetBkMode(dc, TRANSPARENT);
    SetTextColor(dc, c);
    HGDIOBJ old = SelectObject(dc, f ? f : g_font_ui);
    DrawTextW(dc, s, -1, &r, fmt);
    SelectObject(dc, old);
}

static COLORREF ui_btn_bg(int id, BOOL disabled)
{
    if (disabled) return RGB(58, 61, 67);
    switch (id) {
    case IDC_DIAL:   return C_ACCENT;
    case IDC_ANSWER: return C_GREEN;
    case IDC_HANGUP: return C_RED;
    default:         return C_CARD2;
    }
}

static void ui_button(HDC dc, const DRAWITEMSTRUCT* d, BOOL on)
{
    RECT r = d->rcItem;
    BOOL dis = (d->itemState & ODS_DISABLED) != 0;
    COLORREF bg = ui_btn_bg(d->CtlID, dis);
    if (d->CtlID == IDC_MUTE && on) bg = C_ACCENT;
    if (d->CtlID == IDC_VIDEO && on) bg = C_ACCENT;
    if ((d->itemState & ODS_SELECTED) && !dis) {
        bg = RGB(GetRValue(bg) * 3 / 4, GetGValue(bg) * 3 / 4, GetBValue(bg) * 3 / 4);
    }
    ui_round(dc, r, 10, bg, bg);
    wchar_t text[128];
    GetWindowTextW(d->hwndItem, text, 128);
    SetBkMode(dc, TRANSPARENT);
    SetTextColor(dc, dis ? RGB(130, 133, 139) : RGB(255, 255, 255));
    HGDIOBJ old = SelectObject(dc, g_font_ui);
    DrawTextW(dc, text, -1, &r, DT_CENTER | DT_VCENTER | DT_SINGLELINE);
    SelectObject(dc, old);
}

static void ui_create(HWND hwnd)
{
    g_font_title = CreateFontW(-21, 0, 0, 0, FW_SEMIBOLD, 0, 0, 0, DEFAULT_CHARSET,
                               OUT_DEFAULT_PRECIS, CLIP_DEFAULT_PRECIS, CLEARTYPE_QUALITY,
                               DEFAULT_PITCH | FF_DONTCARE, L"Microsoft YaHei UI");
    g_font_ui = CreateFontW(-14, 0, 0, 0, FW_NORMAL, 0, 0, 0, DEFAULT_CHARSET,
                            OUT_DEFAULT_PRECIS, CLIP_DEFAULT_PRECIS, CLEARTYPE_QUALITY,
                            DEFAULT_PITCH | FF_DONTCARE, L"Microsoft YaHei UI");
    g_font_small = CreateFontW(-12, 0, 0, 0, FW_NORMAL, 0, 0, 0, DEFAULT_CHARSET,
                               OUT_DEFAULT_PRECIS, CLIP_DEFAULT_PRECIS, CLEARTYPE_QUALITY,
                               DEFAULT_PITCH | FF_DONTCARE, L"Microsoft YaHei UI");
    g_br_edit = CreateSolidBrush(RGB(32, 34, 38));
    g_br_black = CreateSolidBrush(C_BLACK);

    /* 账号文字只给顶部胶囊取用，控件本身隐藏，避免右栏重复一行 */
    g_static_account = make_ctrl(L"STATIC", L"账号：初始化中…", SS_LEFT,
                                 652, 84, 300, 20, IDC_ACCOUNT);
    ShowWindow(g_static_account, SW_HIDE);
    g_static_reg = make_ctrl(L"STATIC", L"注册：未注册", SS_LEFT,
                             672, 88, 280, 18, IDC_REG);
    g_static_proxy = make_ctrl(L"STATIC", L"", SS_LEFT, 652, 110, 300, 18, IDC_PROXY);

    /* 视频区：远端大画面 + 右下角本地小窗 */
    /* 注意：不要用 SS_BLACKRECT——它取系统"窗口边框色"，深色主题下是灰的 */
    g_video_panel = make_ctrl(L"STATIC", L"", SS_LEFT | WS_CLIPCHILDREN | WS_CLIPSIBLINGS,
                              24, 80, 604, 344, IDC_VIDEO_PANEL);
    g_preview_panel = make_ctrl(L"STATIC", L"", SS_LEFT | WS_CLIPCHILDREN | WS_CLIPSIBLINGS,
                                448, 300, 160, 112, IDC_PREVIEW);
    ShowWindow(g_preview_panel, SW_HIDE);

    /* 设备栏 */
    make_ctrl(L"STATIC", L"麦克风", SS_LEFT, 652, 182, 80, 18, 0);
    g_combo_mic = make_ctrl(L"COMBOBOX", L"", CBS_DROPDOWNLIST | WS_VSCROLL | WS_TABSTOP,
                            652, 204, 300, 220, IDC_MIC);
#ifdef GUI_WITH_VIDEO
    make_ctrl(L"STATIC", L"摄像头", SS_LEFT, 652, 244, 80, 18, 0);
    g_combo_cam = make_ctrl(L"COMBOBOX", L"", CBS_DROPDOWNLIST | WS_VSCROLL | WS_TABSTOP,
                            652, 266, 300, 220, IDC_CAM);
#endif

    /* 通话信息 */
    g_static_status = make_ctrl(L"STATIC", L"空闲", SS_LEFT, 652, 324, 300, 20, IDC_STATUS);
    g_static_media  = make_ctrl(L"STATIC", L"媒体：无", SS_LEFT, 652, 348, 300, 20, IDC_MEDIA);
    g_static_dur    = make_ctrl(L"STATIC", L"通话时长 00:00", SS_LEFT, 652, 372, 300, 20, IDC_DUR);

    /* 拨号条 */
    {
        wchar_t wuri[256];
        widen(g_opt.uri, wuri, 256);
        g_edit_uri = make_ctrl(L"EDIT", wuri, ES_AUTOHSCROLL | WS_TABSTOP,
                               32, 462, 556, 30, IDC_URI);
    }
    g_btn_dial   = make_ctrl(L"BUTTON", L"拨号", BS_OWNERDRAW | WS_TABSTOP,
                             600, 460, 100, 34, IDC_DIAL);
    g_btn_answer = make_ctrl(L"BUTTON", L"接听", BS_OWNERDRAW | WS_TABSTOP,
                             710, 460, 100, 34, IDC_ANSWER);
    g_btn_hangup = make_ctrl(L"BUTTON", L"挂断", BS_OWNERDRAW | WS_TABSTOP,
                             820, 460, 100, 34, IDC_HANGUP);
    g_btn_mute   = make_ctrl(L"BUTTON", L"静音", BS_OWNERDRAW | WS_TABSTOP,
                             32, 504, 100, 30, IDC_MUTE);
#ifdef GUI_WITH_VIDEO
    g_chk_video  = make_ctrl(L"BUTTON", L"视频 关", BS_OWNERDRAW | WS_TABSTOP,
                             142, 504, 110, 30, IDC_VIDEO);
#else
    g_chk_video  = make_ctrl(L"BUTTON", L"音频版", BS_OWNERDRAW,
                             142, 504, 110, 30, IDC_VIDEO);
    EnableWindow(g_chk_video, FALSE);
#endif

    make_ctrl(L"STATIC", L"事件日志", SS_LEFT, 32, 548, 120, 18, 0);
    g_edit_log = make_ctrl(L"EDIT", L"",
                           WS_VSCROLL | ES_MULTILINE | ES_READONLY | ES_AUTOVSCROLL,
                           32, 570, 936, 70, IDC_LOG);

    SendMessageW(g_combo_mic, WM_SETFONT, (WPARAM)g_font_ui, TRUE);
    SendMessageW(g_combo_cam, WM_SETFONT, (WPARAM)g_font_ui, TRUE);
}

static void ui_paint(HWND hwnd)
{
    PAINTSTRUCT ps;
    HDC dc0 = BeginPaint(hwnd, &ps);
    RECT rc;
    GetClientRect(hwnd, &rc);
    HDC dc = CreateCompatibleDC(dc0);
    HBITMAP bmp = CreateCompatibleBitmap(dc0, rc.right, rc.bottom);
    HGDIOBJ ob = SelectObject(dc, bmp);

    ui_fill(dc, rc, C_BG);

    RECT hdr = {16, 14, 300, 44};
    ui_text(dc, L"VoIP 客户端", hdr, C_TEXT, g_font_title, DT_LEFT | DT_VCENTER);
    RECT sub = {16, 44, 400, 62};
    ui_text(dc, L"PJSIP 2.18 · 音视频软电话", sub, C_SUB, g_font_small, DT_LEFT | DT_VCENTER);

    /* 右上角账号胶囊 */
    RECT chip = {660, 16, 984, 46};
    ui_round(dc, chip, 15, C_CARD, C_CARD);
    RECT chipTx = {676, 16, 968, 46};
    wchar_t acc[160] = L"sip:?";
    GetWindowTextW(g_static_account, acc, 160);
    ui_text(dc, acc, chipTx, C_TEXT, g_font_ui, DT_LEFT | DT_VCENTER | DT_SINGLELINE);

    /* 卡片 */
    RECT vcard = {16, 72, 636, 432};
    ui_round(dc, vcard, 14, C_CARD, C_CARD);
    RECT lcard = {16, 440, 984, 536};
    ui_round(dc, lcard, 14, C_CARD, C_CARD);
    RECT gcard = {16, 544, 984, 648};
    ui_round(dc, gcard, 14, C_CARD, C_CARD);
    RECT rcard = {636, 72, 984, 432};
    ui_round(dc, rcard, 14, C_CARD, C_CARD);

    /* 视频黑底 + 预览边框 */
    RECT vblack = {24, 80, 628, 424};
    ui_round(dc, vblack, 10, C_BLACK, C_BLACK);
    RECT pborder = {444, 296, 612, 416};
    ui_round(dc, pborder, 9, RGB(76, 80, 86), RGB(76, 80, 86));
    RECT plabel = {452, 272, 560, 292};
    ui_text(dc, L"本地预览", plabel, C_SUB, g_font_small, DT_LEFT | DT_VCENTER);

    if (!g_embedded_video) {
        RECT ph = {24, 80, 628, 424};
#ifdef GUI_WITH_VIDEO
        ui_text(dc, L"无视频画面（拨号前可勾选「视频」）", ph, RGB(120, 124, 130),
                g_font_small, DT_CENTER | DT_VCENTER | DT_SINGLELINE);
#else
        ui_text(dc, L"音频版不包含视频（guiua-video.exe 支持视频）", ph, RGB(120, 124, 130),
                g_font_small, DT_CENTER | DT_VCENTER | DT_SINGLELINE);
#endif
    }

    /* 右栏小标题 */
    RECT sec1 = {652, 158, 900, 176};
    ui_text(dc, L"设备", sec1, C_SUB, g_font_small, DT_LEFT | DT_VCENTER);
    RECT sec2 = {652, 302, 900, 320};
    ui_text(dc, L"通话信息", sec2, C_SUB, g_font_small, DT_LEFT | DT_VCENTER);

    /* 注册状态圆点 */
    wchar_t regt[64] = L"";
    GetWindowTextW(g_static_reg, regt, 64);
    HBRUSH dot = CreateSolidBrush(g_reg_ok ? C_GREEN : RGB(150, 120, 60));
    RECT d = {652, 90, 660, 98};
    HBRUSH oldb = (HBRUSH)SelectObject(dc, dot);
    Ellipse(dc, d.left, d.top, d.right, d.bottom);
    SelectObject(dc, oldb);
    DeleteObject(dot);


    BitBlt(dc0, 0, 0, rc.right, rc.bottom, dc, 0, 0, SRCCOPY);
    SelectObject(dc, ob);
    DeleteObject(bmp);
    DeleteDC(dc);
    EndPaint(hwnd, &ps);
}

static HBRUSH ui_ctlcolor(UINT msg, HDC dc, HWND ctl)
{
    SetBkMode(dc, TRANSPARENT);
    if (msg == WM_CTLCOLORSTATIC) {
        if (ctl == g_video_panel || ctl == g_preview_panel) {
            SetBkColor(dc, C_BLACK);
            return g_br_black;
        }
        SetTextColor(dc, C_TEXT);
        // Labels must erase the previous text without relying on a parent repaint.
        const COLORREF bg = ctl == g_edit_log ? RGB(32, 34, 38) : C_CARD;
        SetBkColor(dc, bg);
        SetDCBrushColor(dc, bg);
        return (HBRUSH)GetStockObject(DC_BRUSH);
    }
    SetTextColor(dc, C_TEXT);
    SetBkColor(dc, RGB(32, 34, 38));
    return g_br_edit;
}
