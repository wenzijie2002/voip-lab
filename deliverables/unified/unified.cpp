// New entry point and login form for the unified edition only.
// Compile the existing SIP engine and call controls in this translation unit.
// Keep the legacy entry point separate from the unified login flow.
#include <future>
#include <chrono>
#include "endpoint.h"
#define wWinMain LegacyGuiEntry
#include "../gui/src/guiua.cpp"
#undef wWinMain

namespace {
using std::wstring;
constexpr UINT_PTR POLL = 71;
constexpr DWORD WAIT_MS = 12000;
constexpr wchar_t VOIP_CLASS[] = L"UnifiedVoipCall";
constexpr wchar_t DEFAULT_NOTE[] = L"请使用不同的用户名，双方填写相同的服务器地址和端口。";
constexpr wchar_t DIAL_HINT[] = L"输入对方用户名，按 Enter 或点击拨号。";
enum class Stage { Editing, Resolving, Registering, Calling };
Stage stage = Stage::Editing;
endpoint::Account account;
std::future<endpoint::Route> routeResult;
DWORD started = 0;
HWND login = nullptr;
HFONT heading = nullptr;
HBRUSH background = nullptr, input = nullptr;
bool hasError = false;
bool uaStarted = false;
bool hidden = false;
bool audioOnly = false;

wstring readField(HWND box) {
    wchar_t buf[512]{};
    GetWindowTextW(box, buf, _countof(buf));
    return buf;
}

void message(const wchar_t* text, bool error = false) {
    hasError = error;
    SetDlgItemTextW(login, ID_NOTE, text);
    InvalidateRect(GetDlgItem(login, ID_NOTE), nullptr, TRUE);
}

void stopSession(bool registered) {
    if (!uaStarted) return;
    g_shutting_down = 1;
    if (registered) pjsua_call_hangup_all();
    pjsua_destroy2(registered ? 0 : PJSUA_DESTROY_NO_NETWORK);
    uaStarted = false;
    g_acc = PJSUA_INVALID_ID;
    g_call = PJSUA_INVALID_ID;
    g_incoming = 0;
    g_main = nullptr;
}

void editing(endpoint::Error err) {
    KillTimer(login, POLL);
    stopSession(false);
    stage = Stage::Editing;
    for (int id : {ID_USER, ID_HOST, ID_PORT, IDOK}) EnableWindow(GetDlgItem(login, id), TRUE);
    SetDlgItemTextW(login, IDOK, L"注册并进入");
    InvalidateRect(login, nullptr, TRUE);
    message(err.text, err.field != 0);
    if (!hidden) {
        HWND ctl = GetDlgItem(login, err.field ? err.field : ID_USER);
        SendMessageW(login, WM_NEXTDLGCTL, (WPARAM)ctl, TRUE);
        SendMessageW(ctl, EM_SETSEL, 0, -1);
    }
}

void submit() {
    if (stage != Stage::Editing) return;
    auto err = endpoint::validate(readField(GetDlgItem(login, ID_USER)),
                                  readField(GetDlgItem(login, ID_HOST)),
                                  readField(GetDlgItem(login, ID_PORT)), account);
    if (err) { editing(err); return; }
    stage = Stage::Resolving;
    for (int id : {ID_USER, ID_HOST, ID_PORT, IDOK}) EnableWindow(GetDlgItem(login, id), FALSE);
    message(L"正在选择连接服务器的本地网卡…");
    try {
        routeResult = std::async(std::launch::async, endpoint::resolve, account);
    } catch (...) {
        editing({ID_HOST, L"无法开始连接，请稍后重试。"});
        return;
    }
    SetTimer(login, POLL, 100, nullptr);
}

void startSession(const endpoint::Route& route) {
    // Share the video defaults, device selection and manual hangup behavior.
    parse_args_from(0, nullptr);
    g_opt.uri[0] = 0;
    g_opt.local_port = 0;   // PJSIP binds an available local UDP port
    g_opt.rtp_port = 0;     // PJMEDIA chooses its own RTP / RTCP socket pairs
    g_opt.hidden = hidden;
    g_opt.null_audio = hidden;
    g_shutting_down = 0;
    if (!WideCharToMultiByte(CP_UTF8, 0, account.user.c_str(), -1, g_opt.user,
                             sizeof(g_opt.user), nullptr, nullptr)) {
        editing({ID_USER, L"无法读取用户名，请重新输入。"});
        return;
    }
    strcpy_s(g_opt.ip, route.local);
    strcpy_s(g_opt.domain, "example.com");
    strcpy_s(g_opt.registrar, route.uri);
    strcpy_s(g_opt.proxy, route.uri);
    if (audioOnly) g_opt.video = 0;
    g_video_on = g_opt.video;

    stage = Stage::Registering;
    SetDlgItemTextW(login, IDOK, L"取消注册");
    EnableWindow(GetDlgItem(login, IDOK), TRUE);
    message(L"正在注册… 请确认服务器已启动。");
    app_log("统一客户端：本机 %s，服务器 %s", route.local, route.uri);
    pj_status_t status = ua_init();
    uaStarted = pjsua_get_state() != PJSUA_STATE_NULL;
    if (status != PJ_SUCCESS) {
        wchar_t why[128];
        swprintf_s(why, L"客户端初始化失败（%d）。请检查网卡和运行库。", (int)status);
        editing({ID_HOST, why});
        return;
    }
    started = GetTickCount();
}

void dial() {
    if (g_call != PJSUA_INVALID_ID) return;
    wstring target = endpoint::target(readField(g_edit_uri));
    const auto self = endpoint::target(account.user);
    const bool invalid = target.empty() || !_wcsicmp(target.c_str(), self.c_str());
    if (invalid || !g_reg_ok) {
        auto hint = !g_reg_ok ? L"注册已失效，请检查代理服务器。"
                  : target.empty() ? L"请输入对方用户名，或 sip:用户名@example.com。"
                                   : L"不能呼叫自己的账号，请输入对方用户名。";
        SetDlgItemTextW(g_main, ID_TARGET, hint);
        if (!hidden) SetFocus(g_edit_uri);
        return;
    }
    SetDlgItemTextW(g_main, ID_TARGET, DIAL_HINT);
    wstring typed = readField(g_edit_uri);
    SetWindowTextW(g_edit_uri, target.c_str());
    do_dial();
    SetWindowTextW(g_edit_uri, typed.c_str());
}

LRESULT CALLBACK callWindow(HWND w, UINT msg, WPARAM wp, LPARAM lp) {
    if (msg == WM_COMMAND && LOWORD(wp) == IDC_DIAL) { dial(); return 0; }
    if (msg == WM_CREATE) {
        auto result = WndProc(w, msg, wp, lp);
        if (result == -1) return result;
        SendMessageW(g_edit_uri, EM_SETLIMITTEXT, 120, 0);
        SendMessageW(g_edit_uri, EM_SETCUEBANNER, TRUE, (LPARAM)L"对方用户名");
        make_ctrl(L"STATIC", DIAL_HINT, SS_LEFT, 270, 510, 660, 20, ID_TARGET);
        return result;
    }
    return WndProc(w, msg, wp, lp);
}

void openCallWindow() {
    KillTimer(login, POLL);
    DWORD style = WS_OVERLAPPED | WS_CAPTION | WS_SYSMENU | WS_MINIMIZEBOX;
    RECT rc{0,0,UI_W,UI_H};
    AdjustWindowRectEx(&rc, style, FALSE, 0);
    HWND w = CreateWindowExW(0, VOIP_CLASS, L"VoIP 统一客户端", style,
        CW_USEDEFAULT, CW_USEDEFAULT, rc.right - rc.left, rc.bottom - rc.top,
        nullptr, nullptr, GetModuleHandleW(nullptr), nullptr);
    if (!w) {
        stopSession(true);
        editing({ID_USER, L"无法创建通话界面，请重新注册。"});
        return;
    }
    stage = Stage::Calling;
    DestroyWindow(login);
    login = nullptr;
    if (!hidden) {
        ShowWindow(w, SW_SHOWNORMAL);
        UpdateWindow(w);
        SetFocus(g_edit_uri);
    }
    app_log("已注册。本机 %s，SIP 和 RTP 端口自动分配。", g_opt.ip);
    app_log("输入对方用户名即可拨号。拨号或接听前可切换视频。");
}

void poll() {
    if (stage == Stage::Resolving) {
        if (routeResult.wait_for(std::chrono::milliseconds(0)) != std::future_status::ready) return;
        auto r = routeResult.get();
        if (r.error) { editing(r.error); return; }
        startSession(r);
        return;
    }
    if (stage != Stage::Registering) return;
    pjsua_acc_info info{};
    if (pjsua_acc_get_info(g_acc, &info) == PJ_SUCCESS) {
        if (info.status / 100 == 2 && info.expires != 0 && info.expires != 0xffffffffu) {
            openCallWindow();
            return;
        }
        if (info.status >= 300) {
            wchar_t why[128];
            swprintf_s(why, L"服务器拒绝或注册失败（SIP %d）。请核对地址与端口。", (int)info.status);
            editing({ID_HOST, why});
            return;
        }
    }
    if (GetTickCount() - started >= WAIT_MS)
        editing({ID_HOST, L"12 秒内未收到注册确认。请核对代理地址、UDP 端口和网络。"});
}

// Keep single-line editing and keyboard navigation while centering text in a
// taller field. Paint only the padding, never the native caret or selection.
LRESULT CALLBACK paddedEdit(HWND w, UINT msg, WPARAM wp, LPARAM lp,
                            UINT_PTR id, DWORD_PTR textHeight) {
    if (msg == WM_NCCALCSIZE) {
        auto r = reinterpret_cast<RECT*>(lp);
        int pad = (r->bottom - r->top - int(textHeight)) / 2;
        if (pad > 0) InflateRect(r, -2, -pad);
        return 0;
    }
    if (msg == WM_NCPAINT || (msg == WM_PRINT && (lp & PRF_NONCLIENT))) {
        auto dc = msg == WM_PRINT ? (HDC)wp : GetWindowDC(w);
        int saved = SaveDC(dc);
        RECT r{}, inside{};
        GetWindowRect(w, &r);
        GetClientRect(w, &inside);
        MapWindowPoints(w, nullptr, reinterpret_cast<POINT*>(&inside), 2);
        OffsetRect(&inside, -r.left, -r.top);
        OffsetRect(&r, -r.left, -r.top);
        ExcludeClipRect(dc, inside.left, inside.top, inside.right, inside.bottom);
        FillRect(dc, &r, input);
        if (GetFocus() == w) ui_fill(dc, {0, r.bottom-2, r.right, r.bottom}, C_ACCENT);
        RestoreDC(dc, saved);
        if (msg == WM_NCPAINT) { ReleaseDC(w, dc); return 0; }
        if (lp & PRF_CLIENT) {
            saved = SaveDC(dc);
            OffsetViewportOrgEx(dc, inside.left, inside.top, nullptr);
            auto result = DefSubclassProc(w, msg, wp, lp & ~PRF_NONCLIENT);
            RestoreDC(dc, saved);
            return result;
        }
        return 0;
    }
    if (msg == WM_SETFOCUS || msg == WM_KILLFOCUS)
        RedrawWindow(w, nullptr, nullptr, RDW_INVALIDATE|RDW_FRAME);
    if (msg == WM_NCDESTROY) RemoveWindowSubclass(w, paddedEdit, id);
    return DefSubclassProc(w, msg, wp, lp);
}

INT_PTR CALLBACK form(HWND w, UINT msg, WPARAM wp, LPARAM lp) {
    switch (msg) {
    case WM_INITDIALOG: {
        login = w;
        background = CreateSolidBrush(C_BG);
        input = CreateSolidBrush(C_CARD2);
        LOGFONTW f{};
        HFONT font = (HFONT)SendMessageW(w, WM_GETFONT, 0, 0);
        GetObjectW(font, sizeof f, &f);
        HDC dc = GetDC(w);
        auto old = SelectObject(dc, font);
        TEXTMETRICW tm{};
        GetTextMetricsW(dc, &tm);
        SelectObject(dc, old);
        ReleaseDC(w, dc);
        f.lfHeight = f.lfHeight * 3 / 2;
        f.lfWeight = FW_SEMIBOLD;
        heading = CreateFontIndirectW(&f);
        SendDlgItemMessageW(w, ID_HEADING, WM_SETFONT, (WPARAM)heading, TRUE);
        for (int id : {ID_USER, ID_HOST, ID_PORT}) {
            HWND box = GetDlgItem(w, id);
            SetWindowSubclass(box, paddedEdit, id, tm.tmHeight + 2);
            SetWindowPos(box, nullptr, 0,0,0,0, SWP_NOSIZE | SWP_NOMOVE | SWP_NOZORDER |
                         SWP_FRAMECHANGED | SWP_NOACTIVATE);
            SendDlgItemMessageW(w, id, EM_SETLIMITTEXT, 300, 0);
            SendDlgItemMessageW(w, id, EM_SETMARGINS, EC_LEFTMARGIN | EC_RIGHTMARGIN, MAKELPARAM(7,7));
        }
        SendDlgItemMessageW(w, ID_USER, EM_SETCUEBANNER, TRUE, (LPARAM)L"例如 lin 或 1001");
        SendDlgItemMessageW(w, ID_HOST, EM_SETCUEBANNER, TRUE, (LPARAM)L"IPv4 地址或主机名");
        SetDlgItemTextW(w, ID_PORT, L"15060");
        message(DEFAULT_NOTE);
        return TRUE;
    }
    case WM_CTLCOLORDLG: return (INT_PTR)background;
    case WM_CTLCOLORSTATIC:
    case WM_CTLCOLOREDIT: {
        HDC dc = (HDC)wp;
        int id = GetDlgCtrlID((HWND)lp);
        bool field = id == ID_USER || id == ID_HOST || id == ID_PORT;
        SetTextColor(dc, id == ID_NOTE && hasError ? RGB(255,146,139) :
                        id == ID_NOTE || id == ID_SUB ? RGB(183,189,201) : C_TEXT);
        SetBkColor(dc, field ? C_CARD2 : C_BG);
        return (INT_PTR)(field ? input : background);
    }
    case WM_DRAWITEM: {
        auto b = reinterpret_cast<DRAWITEMSTRUCT*>(lp);
        if (b->CtlID != IDOK) return FALSE;
        RECT r = b->rcItem;
        ui_fill(b->hDC, r, C_BG);
        auto color = (b->itemState & ODS_DISABLED) ? C_CARD2 :
                     (b->itemState & ODS_SELECTED) ? RGB(22,76,160) : RGB(34,102,208);
        ui_round(b->hDC, r, 10, color, color);
        ui_text(b->hDC, readField(b->hwndItem).c_str(), r, RGB(255,255,255),
                (HFONT)SendMessageW(w, WM_GETFONT, 0, 0), DT_CENTER|DT_VCENTER|DT_SINGLELINE);
        if (b->itemState & ODS_FOCUS) { InflateRect(&r,-4,-4); DrawFocusRect(b->hDC, &r); }
        return TRUE;
    }
    case WM_COMMAND:
        if (LOWORD(wp) == IDOK && HIWORD(wp) == BN_CLICKED) {
            if (stage == Stage::Registering) editing({0,L"已取消。可以修改设置后再次注册。"});
            else submit();
            return TRUE;
        }
        if (LOWORD(wp) == IDCANCEL) { DestroyWindow(w); return TRUE; }
        return FALSE;
    case WM_TIMER:
        if (wp == POLL) { poll(); return TRUE; }
        return FALSE;
    case WM_CLOSE: DestroyWindow(w); return TRUE;
    case WM_DESTROY:
        KillTimer(w, POLL);
        if (stage != Stage::Calling) PostQuitMessage(0);
        return TRUE;
    case WM_NCDESTROY:
        DeleteObject(background); DeleteObject(input); DeleteObject(heading);
        return FALSE;
    }
    return FALSE;
}
} // namespace

#ifdef UNIFIED_TEST
#include "tests/driver.h"
#endif

int WINAPI wWinMain(HINSTANCE instance, HINSTANCE, LPWSTR args, int) {
    audioOnly = !_wcsicmp(endpoint::trim(args ? args : L"").c_str(), L"--audio");
    WSADATA data{};
    if (WSAStartup(MAKEWORD(2,2), &data)) return 1;
    InitializeCriticalSection(&g_log_cs);
    WNDCLASSEXW wc{ sizeof(wc) };
    wc.lpfnWndProc = callWindow;
    wc.hInstance = instance;
    wc.hCursor = LoadCursorW(nullptr, IDC_ARROW);
    wc.hbrBackground = CreateSolidBrush(C_BG);
    wc.lpszClassName = VOIP_CLASS;
    wc.hIcon = LoadIconW(nullptr, IDI_APPLICATION);
    if (!RegisterClassExW(&wc)) return 1;
    INITCOMMONCONTROLSEX controls{sizeof(controls), ICC_STANDARD_CLASSES};
    InitCommonControlsEx(&controls);
#ifdef UNIFIED_TEST
    hidden = true;
#endif
    if (!CreateDialogParamW(instance, MAKEINTRESOURCEW(ID_LOGIN), nullptr, form, 0)) return 1;
#ifdef UNIFIED_TEST
    testStart();
#else
    ShowWindow(login, SW_SHOWNORMAL);
    UpdateWindow(login);
#endif
    MSG m{};
    while (GetMessageW(&m, nullptr, 0, 0) > 0) {
        if (login && IsDialogMessageW(login, &m)) continue;
        if (g_main && m.hwnd == g_edit_uri && m.message == WM_KEYDOWN && m.wParam == VK_RETURN) {
            dial(); continue;
        }
        TranslateMessage(&m);
        DispatchMessageW(&m);
    }
    if (routeResult.valid()) routeResult.wait();
    stopSession(stage == Stage::Calling);
    if (g_logfp) fclose(g_logfp);
    DeleteCriticalSection(&g_log_cs);
    WSACleanup();
    return (int)m.wParam;
}
