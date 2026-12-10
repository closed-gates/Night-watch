import json
import threading
import unittest
from http.client import HTTPConnection

from server import make_server
from shared import Reply


class RecordingDelivery:
    def __init__(self):
        self.received = []

    def submit(self, payload):
        self.received.append(payload)
        return Reply(409, {"error": "STALE_SEQ"})


class HttpWiringTest(unittest.TestCase):
    def test_health_validation_and_dispatch(self):
        delivery = RecordingDelivery()
        with make_server(("127.0.0.1", 0), delivery) as server:
            thread = threading.Thread(target=server.serve_forever)
            thread.start()
            try:
                client = HTTPConnection(*server.server_address, timeout=3)
                for method, path, body, status, expected in [
                    ("GET", "/health", None, 200, {"status": "ok"}),
                    ("POST", "/decide", "{", 400, {"error": "MALFORMED_JSON"}),
                    ("POST", "/decide", "[]", 400, {"error": "MALFORMED_JSON"}),
                    ("POST", "/decide", '{"amount":NaN}', 400, {"error": "MALFORMED_JSON"}),
                    ("POST", "/decide", '{"amount":Infinity}', 400, {"error": "MALFORMED_JSON"}),
                    ("POST", "/decide", '{"extra":[-Infinity]}', 400, {"error": "MALFORMED_JSON"}),
                    ("POST", "/decide", '{"memo":"NaN"}', 409, {"error": "STALE_SEQ"}),
                    ("POST", "/decide", '{"seq":4}', 409, {"error": "STALE_SEQ"}),
                ]:
                    client.request(method, path, body)
                    reply = client.getresponse()
                    self.assertEqual((reply.status, json.loads(reply.read())), (status, expected))
                self.assertEqual(delivery.received, [{"memo": "NaN"}, {"seq": 4}])
            finally:
                server.shutdown()
                thread.join()


if __name__ == "__main__":
    unittest.main()
