#!/usr/bin/env python3
"""Open5GS subscriber inventory exporter.

Reads non-secret subscriber metadata from MongoDB through mongosh and exposes
Prometheus metrics on /metrics. Authentication keys and OPC values are never
exported.
"""
import json
import os
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HOST = os.getenv("EXPORTER_HOST", "127.0.0.1")
PORT = int(os.getenv("EXPORTER_PORT", "9100"))
MONGO_HOST = os.getenv("MONGO_HOST", "127.0.0.1")
CACHE_SECONDS = float(os.getenv("CACHE_SECONDS", "5"))

_cache = {"expires": 0.0, "body": ""}
_lock = threading.Lock()


def _label(value):
    return str(value).replace("\\", "\\\\").replace("\"", '\\"').replace("\n", "\\n")


def _read_subscribers():
    js = (
        "db=db.getSiblingDB('open5gs'); "
        "print(JSON.stringify(db.subscribers.find({}, "
        "{_id:0,imsi:1,imeisv:1,subscriber_status:1,slice:1}).toArray()));"
    )
    result = subprocess.run(
        ["mongosh", "--host", MONGO_HOST, "--quiet", "--eval", js],
        check=True,
        capture_output=True,
        text=True,
        timeout=10,
    )
    lines = [line.strip() for line in result.stdout.splitlines() if line.strip()]
    if not lines:
        raise RuntimeError("mongosh returned no subscriber data")
    return json.loads(lines[-1])


def _render():
    docs = _read_subscribers()
    rows = [
        "# HELP open5gs_subscriber_total Number of provisioned Open5GS subscribers.",
        "# TYPE open5gs_subscriber_total gauge",
        f"open5gs_subscriber_total {len(docs)}",
        "# HELP open5gs_subscriber_info Provisioned Open5GS subscriber metadata (no security keys).",
        "# TYPE open5gs_subscriber_info gauge",
    ]
    for doc in sorted(docs, key=lambda x: x.get("imsi", "")):
        slices = doc.get("slice") or [{}]
        sl = slices[0] or {}
        sessions = sl.get("session") or [{}]
        session = sessions[0] or {}
        labels = {
            "imsi": doc.get("imsi", ""),
            "imei_sv": doc.get("imeisv", ""),
            "sst": sl.get("sst", ""),
            "dnn": session.get("name", ""),
            "subscriber_status": doc.get("subscriber_status", ""),
        }
        rendered = ",".join(f'{k}="{_label(v)}"' for k, v in labels.items())
        rows.append(f"open5gs_subscriber_info{{{rendered}}} 1")
    return "\n".join(rows) + "\n"


def metrics_body():
    now = time.time()
    with _lock:
        if now < _cache["expires"] and _cache["body"]:
            return _cache["body"]
        body = _render()
        _cache["body"] = body
        _cache["expires"] = now + CACHE_SECONDS
        return body


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/metrics":
            try:
                body = metrics_body().encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/plain; version=0.0.4; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            except Exception as exc:
                message = f"exporter error: {exc}\n".encode()
                self.send_response(503)
                self.send_header("Content-Type", "text/plain; charset=utf-8")
                self.send_header("Content-Length", str(len(message)))
                self.end_headers()
                self.wfile.write(message)
        elif self.path == "/health":
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"ok\n")
        else:
            self.send_response(404)
            self.end_headers()

    def log_message(self, fmt, *args):
        print(fmt % args, flush=True)


if __name__ == "__main__":
    print(f"Open5GS UE exporter listening on {HOST}:{PORT}", flush=True)
    ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()

