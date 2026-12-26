"""Prove the DSN code path emits gen_ai spans, against a throwaway server on 127.0.0.1 (nothing leaves the machine)."""
import gzip
import http.server
import json
import os
import threading

got = []


class H(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        if self.headers.get("Content-Encoding") == "gzip":
            body = gzip.decompress(body)
        elif self.headers.get("Content-Encoding") == "br":
            import brotli
            body = brotli.decompress(body)
        got.append(body.decode("utf-8"))
        self.send_response(200)
        self.end_headers()

    def log_message(self, *a):
        pass


server = http.server.HTTPServer(("127.0.0.1", 0), H)
threading.Thread(target=server.serve_forever, daemon=True).start()
os.environ["SENTRY_DSN"] = "http://public@127.0.0.1:%d/1" % server.server_port
for k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"):
    os.environ.pop(k, None)

from factchecker import telemetry  # noqa: E402

print("mode:", telemetry.init())
with telemetry.span("invoke_agent check", "gen_ai.invoke_agent"):
    with telemetry.span("chat check", "gen_ai.chat", gen_ai__usage__input_tokens=1):
        pass
    with telemetry.span("execute_tool check", "gen_ai.execute_tool"):
        pass
telemetry.drain(os.devnull)
server.shutdown()
items = [json.loads(line) for body in got for line in body.splitlines() if line.startswith('{"version"')]
print("requests:", len(got), "span names:", [s["name"] for i in items for s in i["items"]])
