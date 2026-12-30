"""Private Windows helper for the client's local SIP service."""
import _winapi
import sys
import time
from sipproxy import SipProxy, hdr_first, parse_contact, parse_uri


class LocalProxy(SipProxy):
    """Only relay between endpoints registered in this trusted LAN lab."""

    def on_register(self, start, headers, ruri, addr):
        contact = hdr_first(headers, "Contact")
        if contact and contact != "*":
            uri, _ = parse_contact(contact)
            target = parse_uri(uri)
            if not target or (target["host"], target["port"]) != addr:
                self.send_simple_response(403, "Use local contact", headers, addr)
                return
        super().on_register(start, headers, ruri, addr)

    def on_request(self, start, headers, body, addr):
        self.gc()
        method = start.partition(" ")[0].upper()
        if method != "REGISTER" and not self.registered(addr):
            if method != "ACK":
                self.send_simple_response(403, "Register first", headers, addr)
            return
        super().on_request(start, headers, body, addr)

    def registered(self, addr):
        return any((e["host"], e["port"]) == addr and e["expires"] > time.time()
                   for e in self.loc.values())

    def resolve(self, ruri, headers, method):
        target, reason = super().resolve(ruri, headers, method)
        if target and not self.registered(target):
            return None, "unregistered-target"
        return target, reason


def main(ip, port, event):
    # Only the owning VoIP.exe creates this event. Signal after exclusive bind.
    ready = _winapi.OpenEventW(0x0002, False, event)  # EVENT_MODIFY_STATE
    try:
        try:
            service = LocalProxy(ip, int(port), "example.com", None, False, exclusive=True)
        except OSError as exc:
            if exc.winerror in (10048, 10013):
                return 98  # in use or exclusive bind denied; try registration only
            raise
        _winapi.SetEvent(ready)
    finally:
        _winapi.CloseHandle(ready)
    service.run()
    return 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))
