"""Offline proxy regression. No UDP, GUI or files."""
import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sipproxy import SipProxy, branch_of, hdr_first, parse_message


def main():
    with patch("sipproxy.socket.socket") as factory:
        proxy = SipProxy("127.0.0.1", 15060, "example.com", None, False)
        send = factory.return_value.sendto
        a, b = ("127.0.0.1", 15070), ("127.0.0.1", 15071)

        def request(method, branch="original", hops=70):
            headers = [("Via", "SIP/2.0/UDP 127.0.0.1:15070;branch=z9hG4bK"+branch),
                       ("From", "<sip:a@example.com>;tag=a"),
                       ("To", "<sip:b@example.com>"), ("Call-ID", "lab"),
                       ("CSeq", "1 "+method), ("Max-Forwards", str(hops))]
            proxy.on_request(method+" sip:b@example.com SIP/2.0", headers, "", a)
            data, dest = send.call_args.args
            line, h, _ = parse_message(data)
            return line, h, dest

        assert "404" in request("INVITE")[0]
        n = send.call_count
        request("ACK")
        assert send.call_count == n
        proxy.on_register("", [("To", "<sip:b@example.com>"),
                               ("Contact", "<sip:b@127.0.0.1:15071>")], "", b)
        first = request("INVITE")
        assert first[2] == b and hdr_first(first[1], "Max-Forwards") == "69"
        via = hdr_first(first[1], "Via")
        assert branch_of(via) and via == hdr_first(request("INVITE")[1], "Via")
        cancel = request("CANCEL")
        assert via == hdr_first(cancel[1], "Via")
        assert via != hdr_first(request("ACK", "new")[1], "Via")
        for msg in (cancel, first):
            proxy.on_response("SIP/2.0 200 OK", msg[1], "", b)
            assert send.call_args.args[1] == a
        assert proxy.stats["responses"] == 2
        assert "483" in request("INVITE", hops=0)[0]
        print("PASS registration, 404, ACK, retry, CANCEL, responses, hops")


if __name__ == "__main__":
    main()
