"""Composition root and HTTP adapter. Run with python server.py."""
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from member_a_delivery import EventDelivery
from member_b_rules import RuleEngine
from member_c_banking import Bank
from shared import Delivery, Reply


class NightWatchServer(ThreadingHTTPServer):
    request_queue_size = 64


def reject_nonfinite_constant(token: str):
    raise ValueError(f"Invalid JSON constant: {token}")


def make_server(address: tuple[str, int], delivery: Delivery) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        def send_reply(self, reply: Reply) -> None:
            data = json.dumps(reply.body, ensure_ascii=False).encode("utf-8")
            self.send_response(reply.status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:
            if self.path == "/health":
                self.send_reply(Reply(200, {"status": "ok"}))
            else:
                self.send_error(404)

        def do_POST(self) -> None:
            if self.path != "/decide":
                self.send_error(404)
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if length <= 0:
                    raise ValueError
                payload = json.loads(self.rfile.read(length), parse_constant=reject_nonfinite_constant)
                if not isinstance(payload, dict):
                    raise ValueError
            except (ValueError, UnicodeError):
                self.send_reply(Reply(400, {"error": "MALFORMED_JSON"}))
                return
            try:
                reply = delivery.submit(payload)
            except NotImplementedError:
                reply = Reply(501, {"error": "NOT_IMPLEMENTED"})
            self.send_reply(reply)

    return NightWatchServer(address, Handler)


if __name__ == "__main__":
    delivery = EventDelivery(Bank(RuleEngine()))
    with make_server(("0.0.0.0", int(os.environ.get("PORT", "8000"))), delivery) as server:
        server.serve_forever()
