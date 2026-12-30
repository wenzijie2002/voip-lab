// Compiled only into obj/test/test-client.exe. No mouse, visible forms, capture
// devices or external hosts. Exercise the native edit controls and button handlers.
namespace {
bool first, integrated;
wstring me, peer, serverPort, dropPort;
int phase = 0;
ULONGLONG since = 0;
void check(bool ok, const char* detail) {
    if (!ok) {
        app_log("FAIL %s", detail);
        ExitProcess(31);
    }
}
void click(int id) {
    SendMessageW(login ? login : g_main, WM_COMMAND, MAKEWPARAM(id, BN_CLICKED), 0);
}
void fields(const wchar_t* port) {
    SetDlgItemTextW(login, ID_USER, me.c_str());
    SetDlgItemTextW(login, ID_HOST, L"127.0.0.1");
    SetDlgItemTextW(login, ID_PORT, port);
}
void advance() { ++phase; since = GetTickCount64(); }
// Render the controls into memory without showing the form or reading the desktop.
void renderForm() {
    RECT rc{};
    GetClientRect(login, &rc);
    HDC dc = CreateCompatibleDC(nullptr);
    BITMAPINFO bi{};
    bi.bmiHeader.biSize = sizeof(BITMAPINFOHEADER);
    bi.bmiHeader.biWidth = rc.right;
    bi.bmiHeader.biHeight = rc.bottom;
    bi.bmiHeader.biPlanes = 1;
    bi.bmiHeader.biBitCount = 32;
    void* bits = nullptr;
    HBITMAP bmp = CreateDIBSection(dc, &bi, DIB_RGB_COLORS, &bits, nullptr, 0);
    auto old = SelectObject(dc, bmp);
    FillRect(dc, &rc, background);
    for (HWND c = GetWindow(login, GW_CHILD); c; c = GetWindow(c, GW_HWNDNEXT)) {
        RECT r{};
        GetWindowRect(c, &r);
        MapWindowPoints(nullptr, login, reinterpret_cast<LPPOINT>(&r), 2);
        int saved = SaveDC(dc);
        SetViewportOrgEx(dc, r.left, r.top, nullptr);
        IntersectClipRect(dc, 0, 0, r.right-r.left, r.bottom-r.top);
        SendMessageW(c, WM_PRINT, (WPARAM)dc, PRF_CLIENT | PRF_ERASEBKGND | PRF_NONCLIENT);
        RestoreDC(dc, saved);
    }
    GdiFlush();
    BITMAPFILEHEADER file{};
    file.bfType = 0x4D42; file.bfOffBits = sizeof(file)+sizeof(BITMAPINFOHEADER);
    file.bfSize = file.bfOffBits + rc.right * rc.bottom * 4;
    FILE* f = fopen("entry.bmp","wb");
    if (f) {
        fwrite(&file,sizeof(file),1,f);
        fwrite(&bi.bmiHeader,sizeof(bi.bmiHeader),1,f);
        fwrite(bits,4,rc.right*rc.bottom,f);
        fclose(f);
    }
    SelectObject(dc,old); DeleteObject(bmp); DeleteDC(dc);
}
void audioFiles(bool second) {
    if (!second) {
        pj_str_t tone = pj_str((char*)"tone.wav");
        check(pjsua_player_create(&tone, 0, &g_player) == PJ_SUCCESS, "player");
        g_player_slot = pjsua_player_get_conf_port(g_player);
    }
    pj_str_t received = pj_str((char*)(second ? "recv2.wav" : "recv1.wav"));
    check(pjsua_recorder_create(&received,0,nullptr,0,0,&g_rec) == PJ_SUCCESS, "recorder");
    g_rec_slot = pjsua_recorder_get_conf_port(g_rec);
}
void CALLBACK drive(HWND, UINT, UINT_PTR id, DWORD) {
    check(!IsWindowVisible(login) && !IsWindowVisible(g_main), "hidden");
    auto elapsed = GetTickCount64() - since;
    check(elapsed < 22000, "timeout");
    if (phase == 0) {
        if (first && integrated && stage == Stage::StartingServer) click(IDOK);
        if (first && stage == Stage::Registering && elapsed > 350) click(IDOK);
        if (stage != Stage::Editing) return;
        check(first ? !hasError : hasError, "cancel / timeout");
        check(!service.owns(), "cancel released owned service");
        CheckDlgButton(login, ID_AUTO, BST_CHECKED);
        app_log("PASS retry");
        fields(serverPort.c_str());
        click(IDOK);
        advance();
        return;
    }
    if (phase == 1) {
        check(stage != Stage::Editing, "registration");
        if (stage != Stage::Calling) return;
        check(service.owns() == (first && integrated), "correct service owner");
        if (service.owns()) {
            check(service.status() == local_sip::Status::Ready, "service ready");
            check(readField(g_main).find(serverPort) != wstring::npos, "server address in title");
            app_log("PASS hosted");
        } else {
            check(busyPort, "existing proxy reused");
            app_log("PASS reused");
        }
        check(g_reg_ok && !IsWindowVisible(g_main) && readField(g_edit_uri).empty(), "registered form");
        check(g_opt.local_port == 0 && g_opt.rtp_port == 0 && g_opt.null_audio, "automatic ports");
        check(readField(g_static_account) == endpoint::target(me), "account");
        SetWindowTextW(g_edit_uri, me.c_str()); click(IDC_DIAL);
        check(g_call == PJSUA_INVALID_ID, "reject self");
        SetWindowTextW(g_edit_uri, L"unknown name"); click(IDC_DIAL);
        check(g_call == PJSUA_INVALID_ID, "reject invalid");
        check(g_video_on == 1 && readField(g_chk_video) == L"视频 开", "video on by default");
        app_log("PASS video default");
        // The test proxy rejects this offer before any capture devices start.
        SetWindowTextW(g_edit_uri, L"offer-check");
        click(IDC_DIAL);
        phase = 9;
        since = GetTickCount64();
        return;
    }
    if (phase == 9) {
        if (g_call != PJSUA_INVALID_ID || elapsed < 500) return;
        check(!g_established && g_video_on, "default offer rejected without media");
        click(IDC_VIDEO); check(g_video_on == 0, "audio switch");
        click(IDC_VIDEO); check(g_video_on == 1, "video switch");
        click(IDC_VIDEO); check(g_video_on == 0, "audio for loopback");
        audioFiles(false);
        app_log("PASS registered");
        phase = 1;
        advance();
        return;
    }
    if (phase == 2 || phase == 5) {
        bool caller = (phase == 2) == first;
        if (caller) {
            if (elapsed < 650 || GetFileAttributesW(L"start") == INVALID_FILE_ATTRIBUTES) return;
            SetWindowTextW(g_edit_uri, peer.c_str());
            click(IDC_DIAL);
            check(g_call != PJSUA_INVALID_ID, "outgoing");
        } else {
            if (!g_incoming) return;
            click(IDC_ANSWER);
        }
        advance();
    } else if (phase == 3 || phase == 6) {
        if (!g_established || g_call == PJSUA_INVALID_ID) return;
        app_log("PASS established");
        advance();
    } else if (phase == 4 || phase == 7) {
        if (g_call != PJSUA_INVALID_ID) {
            if (((phase == 4) == first) && elapsed > 2100) click(IDC_HANGUP);
            return;
        }
        check(pjsua_recorder_destroy(g_rec) == PJ_SUCCESS, "recording saved");
        g_rec = PJSUA_INVALID_ID;
        g_rec_slot = PJSUA_INVALID_ID;
        if (phase == 4) audioFiles(true);
        g_established = 0;
        advance();
    } else if (phase == 8 && elapsed > 450) {
        KillTimer(nullptr, id);
        app_log("PASS finished");
        SendMessageW(g_main, WM_CLOSE, 0, 0);
    }
}
void testStart() {
    SetErrorMode(SEM_NOGPFAULTERRORBOX | SEM_FAILCRITICALERRORS);
    int argc;
    auto argv = CommandLineToArgvW(GetCommandLineW(), &argc);
    if (argc != 4 && argc != 5) ExitProcess(30);
    integrated = argc == 5 && !wcscmp(argv[4], L"host");
    first = !wcscmp(argv[1], L"lin");
    me = first ? L"lin" : L"1001";
    peer = first ? L"1001" : L"lin";
    serverPort = argv[2]; dropPort = argv[3]; LocalFree(argv);
    g_logfp = _fsopen("run.log", "wb", _SH_DENYWR);
    check(readField(GetDlgItem(login, ID_PORT)) == L"15060", "default port");
    check(IsDlgButtonChecked(login, ID_AUTO) == BST_CHECKED, "automatic by default");
    if (first) {
        // Illustrative inputs for offline rendering only. Never submit this address.
        SetDlgItemTextW(login, ID_USER, L"1001");
        SetDlgItemTextW(login, ID_HOST, L"192.168.1.10");
        renderForm();
        SetDlgItemTextW(login, ID_HOST, L"");
    }
    click(ID_AUTO_LABEL);
    check(!IsDlgButtonChecked(login, ID_AUTO), "opt out");
    click(ID_LOCAL);
    auto suggestion = readField(GetDlgItem(login, ID_HOST));
    if (!suggestion.empty()) {
        check(IsDlgButtonChecked(login, ID_AUTO), "local shortcut");
        auto own = endpoint::resolve({L"lin", suggestion, 15060});
        check(!own.error && local_sip::shouldHost(own, true), "selected IP belongs to this host");
        app_log("PASS local address shortcut");
    }
    endpoint::Route local{};
    strcpy_s(local.local, "192.168.1.10");
    strcpy_s(local.server, "192.168.1.11");
    check(!local_sip::shouldHost(local, true), "no remote launch");
    strcpy_s(local.server, local.local);
    check(local_sip::shouldHost(local, true) && !local_sip::shouldHost(local, false), "local or manual");
    endpoint::Account a;
    check(!endpoint::validate(L" lin ", L"localhost", L" 15060 ", a) && a.port == 15060 &&
          a.user == L"lin" && !endpoint::resolve(a).error, "host and trim");
    check(endpoint::target(L"sip:1001@example.com") == L"sip:1001@example.com" &&
          endpoint::target(L" Lin ") == L"sip:Lin@example.com" &&
          endpoint::target(L"sip:lin@outside.invalid").empty(), "destination");
    fields(L"0"); click(IDOK);
    check(hasError && stage == Stage::Editing, "zero port");
    fields(L"65536"); click(IDOK);
    check(hasError && stage == Stage::Editing, "large port");
    fields(L"15060"); SetDlgItemTextW(login, ID_USER, L""); click(IDOK);
    check(hasError && stage == Stage::Editing, "user required");
    fields(L"15060"); SetDlgItemTextW(login, ID_HOST, L"172.20.3.400"); click(IDOK);
    check(hasError && stage == Stage::Editing, "malformed IPv4");
    check(!endpoint::server(L"0.0.0.0") && !endpoint::server(L"172.16.3.1:15060") &&
          !endpoint::server(L"sip:example.com") && !endpoint::username(L"name@host"),
          "malformed input");
    app_log("PASS input");
    fields(first && integrated ? serverPort.c_str() : dropPort.c_str());
    CheckDlgButton(login, ID_AUTO, first && integrated ? BST_CHECKED : BST_UNCHECKED);
    click(IDOK);
    since = GetTickCount64();
    SetTimer(nullptr, 0, 100, drive);
}
}
