"""Vercel entry point for the Night Watch JSON API."""
import json
from http.server import BaseHTTPRequestHandler
from urllib.parse import parse_qs, urlsplit

from member_a_delivery import EventDelivery
from member_b_rules import RuleEngine
from member_c_banking import Bank
from shared import Reply


delivery = EventDelivery(Bank(RuleEngine()))


def reject_nonfinite_constant(token: str):
    raise ValueError(f"Invalid JSON constant: {token}")


class handler(BaseHTTPRequestHandler):
    def send_json(self, reply: Reply) -> None:
        data = json.dumps(reply.body, ensure_ascii=False).encode("utf-8")
        self.send_response(reply.status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def route(self) -> str:
        query = parse_qs(urlsplit(self.path).query)
        return query.get("route", [urlsplit(self.path).path])[0]

    def do_GET(self) -> None:
        path = self.route()
        if path == "/health":
            self.send_json(Reply(200, {"status": "ok"}))
        elif path == "/":
            self.send_json(Reply(200, {
                "name": "Night Watch API",
                "status": "ok",
                "endpoints": {"health": "GET /health", "decide": "POST /decide"},
            }))
        else:
            self.send_json(Reply(404, {"error": "NOT_FOUND"}))

    def do_POST(self) -> None:
        if self.route() != "/decide":
            self.send_json(Reply(404, {"error": "NOT_FOUND"}))
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0:
                raise ValueError
            payload = json.loads(
                self.rfile.read(length), parse_constant=reject_nonfinite_constant,
            )
            if not isinstance(payload, dict):
                raise ValueError
        except (ValueError, UnicodeError):
            self.send_json(Reply(400, {"error": "MALFORMED_JSON"}))
            return
        try:
            reply = delivery.submit(payload)
        except NotImplementedError:
            reply = Reply(501, {"error": "NOT_IMPLEMENTED"})
        self.send_json(reply)
