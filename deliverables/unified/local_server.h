#pragma once
#include <iphlpapi.h>
#include <vector>
#include <string>
#include <cstring>
#include "endpoint.h"

namespace local_sip {
// Prefer an active private LAN with a gateway over loopback, tunnels and virtual NICs.
// The proposed address is editable and is never applied without a user action.
inline std::wstring suggestedAddress() {
    ULONG size = 16384;
    std::vector<unsigned char> data(size);
    auto adapters = reinterpret_cast<IP_ADAPTER_ADDRESSES*>(data.data());
    constexpr ULONG flags = GAA_FLAG_INCLUDE_GATEWAYS | GAA_FLAG_SKIP_ANYCAST |
                            GAA_FLAG_SKIP_MULTICAST | GAA_FLAG_SKIP_DNS_SERVER;
    auto result = GetAdaptersAddresses(AF_INET, flags, nullptr, adapters, &size);
    if (result == ERROR_BUFFER_OVERFLOW) {
        data.resize(size);
        adapters = reinterpret_cast<IP_ADAPTER_ADDRESSES*>(data.data());
        result = GetAdaptersAddresses(AF_INET, flags, nullptr, adapters, &size);
    }
    if (result != NO_ERROR) return {};
    int best = -1;
    ULONG metric = MAXDWORD;
    wchar_t text[INET_ADDRSTRLEN]{};
    for (auto a = adapters; a; a = a->Next) {
        if (a->OperStatus != IfOperStatusUp || a->IfType == IF_TYPE_SOFTWARE_LOOPBACK ||
            a->IfType == IF_TYPE_TUNNEL) continue;
        for (auto u = a->FirstUnicastAddress; u; u = u->Next) {
            if (u->DadState != IpDadStatePreferred || !u->Address.lpSockaddr ||
                u->Address.lpSockaddr->sa_family != AF_INET) continue;
            auto ip = reinterpret_cast<sockaddr_in*>(u->Address.lpSockaddr)->sin_addr;
            ULONG x = ntohl(ip.s_addr);
            bool lan = (x >> 24) == 10 || (x >> 20) == 0xac1 || (x >> 16) == 0xc0a8;
            if (!lan) continue;
            int rank = (a->FirstGatewayAddress ? 4 : 0) +
                       (a->IfType == IF_TYPE_IEEE80211 ? 2 : a->IfType == IF_TYPE_ETHERNET_CSMACD ? 1 : 0);
            if (rank < best || (rank == best && a->Ipv4Metric >= metric)) continue;
            best = rank;
            metric = a->Ipv4Metric;
            InetNtopW(AF_INET, &ip, text, _countof(text));
        }
    }
    return text;
}

inline bool shouldHost(const endpoint::Route& r, bool automatic) {
    return automatic && r.server[0] && strcmp(r.local, r.server) == 0;
}

enum class Status { Starting, Ready, Busy, Failed };

// The service runs only while this client holds its job. Never manage or kill
// another instance's proxy, even when two clients attempt to host simultaneously.
class Service {
    HANDLE job = nullptr, child = nullptr, ready = nullptr;
public:
    Service() = default;
    Service(const Service&) = delete;
    Service& operator=(const Service&) = delete;
    ~Service() { stop(); }

    void stop() {
        if (job) CloseHandle(job);  // KILL_ON_JOB_CLOSE also covers a parent crash
        if (child) {
            WaitForSingleObject(child, 1200);
            CloseHandle(child);
        }
        if (ready) CloseHandle(ready);
        child = job = ready = nullptr;
    }
    bool owns() const { return child != nullptr; }
    Status status() const {
        if (!child) return Status::Failed;
        if (WaitForSingleObject(child, 0) != WAIT_TIMEOUT) {
            DWORD code{};
            return GetExitCodeProcess(child, &code) && code == 98 ? Status::Busy : Status::Failed;
        }
        return WaitForSingleObject(ready, 0) == WAIT_OBJECT_0 ? Status::Ready : Status::Starting;
    }
    bool launch(const endpoint::Route& route, int port) {
        if (owns() || !shouldHost(route, true)) return false;
        wchar_t path[32768]{};
        DWORD n = GetModuleFileNameW(nullptr, path, _countof(path));
        if (!n || n >= _countof(path)) return false;
        std::wstring dir(path, n);
        dir.resize(dir.find_last_of(L'\\')+1);
        dir += L"server";
        std::wstring exe = dir + L"\\python.exe";
        if (GetFileAttributesW(exe.c_str()) == INVALID_FILE_ATTRIBUTES) return false;

        std::wstring name = L"Local\\VoipSipReady-" + std::to_wstring(GetCurrentProcessId()) +
                            L"-" + std::to_wstring(GetTickCount64());
        ready = CreateEventW(nullptr, TRUE, FALSE, name.c_str());
        if (!ready || GetLastError() == ERROR_ALREADY_EXISTS) { stop(); return false; }
        job = CreateJobObjectW(nullptr, nullptr);
        JOBOBJECT_EXTENDED_LIMIT_INFORMATION info{};
        info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
        if (!job || !SetInformationJobObject(job, JobObjectExtendedLimitInformation, &info, sizeof info)) {
            stop(); return false;
        }
        // Only a numeric IPv4 from InetNtop and a validated port reach the helper.
        wchar_t args[160]{};
        swprintf_s(args, L" -I -S -B -X utf8 -m host %hs %d ", route.server, port);
        std::wstring cmd = L"\"" + exe + L"\"" + args + name;
        STARTUPINFOW si{};
        si.cb = sizeof si;
        PROCESS_INFORMATION pi{};
        if (!CreateProcessW(exe.c_str(), cmd.data(), nullptr, nullptr, FALSE,
                            CREATE_NO_WINDOW | CREATE_SUSPENDED, nullptr, dir.c_str(), &si, &pi)) {
            stop(); return false;
        }
        child = pi.hProcess;
        bool ok = AssignProcessToJobObject(job, child) && ResumeThread(pi.hThread) != DWORD(-1);
        CloseHandle(pi.hThread);
        if (!ok) { TerminateProcess(child, 1); stop(); }
        return ok;
    }
};
} // namespace local_sip
