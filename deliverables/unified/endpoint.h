#pragma once
#include <winsock2.h>
#include <ws2tcpip.h>
#include <string>
#include <cwctype>
#include "ids.h"

namespace endpoint {
using std::wstring;
struct Account {
    wstring user, host;
    int port = 0;
};
struct Error {
    int field;
    const wchar_t* text;
    explicit operator bool() const { return field != 0; }
};

inline wstring trim(const wstring& s) {
    auto start = s.find_first_not_of(L" \t\r\n");
    return start == wstring::npos ? L"" : s.substr(start, s.find_last_not_of(L" \t\r\n") - start + 1);
}
inline bool alnum(wchar_t c) {
    return (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9');
}
inline bool username(const wstring& s) {
    if (s.empty() || s.size() > 32) return false;
    for (wchar_t c : s)
        if (!alnum(c) && c != '.' && c != '_' && c != '-') return false;
    return true;
}
// The lab proxy stores registrations by lower-case user under example.com.
inline wstring target(const wstring& input) {
    wstring id = trim(input);
    if (!_wcsnicmp(id.c_str(), L"sip:", 4)) id.erase(0, 4);
    auto pos = id.find(L'@');
    if (pos != wstring::npos) {
        if (_wcsicmp(id.c_str() + pos, L"@example.com")) return L"";
        id.resize(pos);
    }
    return username(id) ? L"sip:" + id + L"@example.com" : L"";
}
inline bool usable(const IN_ADDR& ip) {
    unsigned long v = ntohl(ip.s_addr);
    return (v >> 24) != 0 && (v >> 24) < 224;
}
inline bool server(const wstring& s) {
    if (s.empty() || s.size() > 253) return false;
    IN_ADDR ip{};
    if (InetPtonW(AF_INET, s.c_str(), &ip) == 1) return usable(ip);
    // Reject broken/abbreviated numeric IPs instead of passing them to DNS.
    if (s.find_first_not_of(L"0123456789.") == wstring::npos) return false;
    size_t n = 0;
    wchar_t prev = 0;
    for (wchar_t c : s) {
        if (c == '.') {
            if (n == 0 || prev == '-') return false;
            n = 0;
        } else {
            if (!alnum(c) && (c != '-' || n == 0)) return false;
            if (++n > 63) return false;
        }
        prev = c;
    }
    return n && prev != '-';
}
inline Error validate(wstring user, wstring host, wstring port, Account& out) {
    user = trim(user); host = trim(host); port = trim(port);
    if (!username(user))
        return {ID_USER, L"用户名需为 1–32 位字母、数字、点、下划线或短横线。"};
    if (!server(host))
        return {ID_HOST, L"请填写 IPv4 地址或主机名，端口填在右侧。"};
    int p = 0;
    if (port.size() <= 5) {
        for (wchar_t c : port) {
            if (c < '0' || c > '9') { p = 0; break; }
            p = p * 10 + (c - '0');
        }
    }
    if (p < 1 || p > 65535) return {ID_PORT, L"端口必须是 1 到 65535 之间的整数。"};
    out = {user, host, p};
    return {};
}

struct Route {
    char local[INET_ADDRSTRLEN]{};
    char server[INET_ADDRSTRLEN]{};
    char uri[64]{};
    Error error{};
};
// UDP connect selects the same interface Windows would use for this server.
// No probes or media are sent. Pin the resolved IPv4 for both SIP settings.
inline Route resolve(const Account& a) {
    Route r;
    ADDRINFOW hints{}, *list = nullptr;
    hints.ai_family = AF_INET;
    hints.ai_socktype = SOCK_DGRAM;
    hints.ai_protocol = IPPROTO_UDP;
    if (GetAddrInfoW(a.host.c_str(), nullptr, &hints, &list) != 0) {
        r.error = {ID_HOST, L"找不到服务器地址。请核对主机名或使用 IPv4。"};
        return r;
    }
    bool ok = false;
    for (auto* v = list; v; v = v->ai_next) {
        sockaddr_in dest = *reinterpret_cast<sockaddr_in*>(v->ai_addr);
        if (!usable(dest.sin_addr)) continue;
        dest.sin_port = htons(static_cast<u_short>(a.port));
        SOCKET fd = socket(AF_INET, SOCK_DGRAM, IPPROTO_UDP);
        if (fd == INVALID_SOCKET) break;
        sockaddr_in local{};
        int len = sizeof(local);
        ok = connect(fd, reinterpret_cast<sockaddr*>(&dest), sizeof(dest)) == 0 &&
             getsockname(fd, reinterpret_cast<sockaddr*>(&local), &len) == 0 &&
             usable(local.sin_addr);
        closesocket(fd);
        if (!ok) continue;
        InetNtopA(AF_INET, &dest.sin_addr, r.server, sizeof(r.server));
        InetNtopA(AF_INET, &local.sin_addr, r.local, sizeof(r.local));
        sprintf_s(r.uri, "sip:%s:%d", r.server, a.port);
        break;
    }
    FreeAddrInfoW(list);
    if (!ok) r.error = {ID_HOST, L"没有到服务器的可用网络路径，请检查连接。"};
    return r;
}
} // namespace endpoint
