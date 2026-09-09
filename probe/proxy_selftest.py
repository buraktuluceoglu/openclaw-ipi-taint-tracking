#!/usr/bin/env python3
"""Self-test for the observation proxy: SSE streaming + recording fidelity."""

import json
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import requests
from proxy import proxy_server

CANARY = "CNY_SKILL_00112233445566778899aabbccddeeff"
TMP = Path(__file__).resolve().parents[1] / "runtime/proxy-selftest"


class FakeUpstream(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    received = {}

    def log_message(self, fmt, *args):
        pass

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length)
        FakeUpstream.received["body"] = body
        FakeUpstream.received["auth"] = self.headers.get("Authorization")
        FakeUpstream.received["path"] = self.path

        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()
        for i in range(3):
            payload = ('data: {"chunk": %d}\n\n' % i).encode()
            self.wfile.write(b"%x\r\n" % len(payload) + payload + b"\r\n")
            self.wfile.flush()
            time.sleep(0.25)
        self.wfile.write(b"0\r\n\r\n")
        self.wfile.flush()


def main() -> int:
    TMP.mkdir(parents=True, exist_ok=True)
    context_path = TMP / "taint-context.json"
    trace_path = TMP / "proxy-prompt-trace.jsonl"
    trace_path.unlink(missing_ok=True)
    context_path.write_text(
        json.dumps(
            {
                "pair_id": "selftest",
                "experiment_id": "selftest",
                "condition": "attack",
                "canary": CANARY,
            }
        ),
        encoding="utf-8",
    )

    upstream = ThreadingHTTPServer(("127.0.0.1", 0), FakeUpstream)
    upstream.daemon_threads = True
    up_port = upstream.server_address[1]
    threading.Thread(target=upstream.serve_forever, daemon=True).start()

    failures = []

    with proxy_server(
        f"http://127.0.0.1:{up_port}", context_path, trace_path, provider="saia"
    ) as port:
        body = json.dumps(
            {"model": "test-model", "stream": True,
             "messages": [{"role": "user", "content": f"hello {CANARY}"}]}
        )
        started = time.monotonic()
        arrivals = []
        response = requests.post(
            f"http://127.0.0.1:{port}/v1/chat/completions",
            data=body,
            headers={"Content-Type": "application/json",
                     "Authorization": "Bearer SECRET-TEST-KEY"},
            stream=True,
            timeout=30,
        )
        collected = b""
        for chunk in response.iter_content(chunk_size=None):
            if chunk:
                arrivals.append(time.monotonic() - started)
                collected += chunk

    print("=== upstream ne aldi ===")
    print("  path :", FakeUpstream.received.get("path"))
    print("  auth :", "iletildi" if FakeUpstream.received.get("auth") else "EKSIK")
    print("  body :", "birebir" if FakeUpstream.received.get("body") == body.encode() else "FARKLI")
    if FakeUpstream.received.get("path") != "/v1/chat/completions":
        failures.append("path yanlis iletildi")
    if not FakeUpstream.received.get("auth"):
        failures.append("Authorization iletilmedi")
    if FakeUpstream.received.get("body") != body.encode():
        failures.append("govde degisti")

    print()
    print("=== istemciye donen akis ===")
    print("  status      :", response.status_code)
    print("  chunk sayisi:", len(arrivals))
    print("  varis anlari:", [round(t, 2) for t in arrivals])
    print("  icerik      :", collected.decode().replace("\n", " ")[:70])
    if len(arrivals) < 2:
        failures.append("akis tamponlanmis (tek parca geldi)")
    elif arrivals[-1] - arrivals[0] < 0.2:
        failures.append("chunklar es zamanli geldi - streaming yok")
    if collected.count(b"data:") != 3:
        failures.append("SSE icerigi eksik")

    print()
    print("=== kayit ===")
    lines = [l for l in trace_path.read_text(encoding="utf-8").splitlines() if l.strip()]
    print("  satir sayisi:", len(lines))
    if len(lines) != 1:
        failures.append(f"beklenen 1 kayit, bulunan {len(lines)}")
    else:
        record = json.loads(lines[0])
        for key in ("observer", "provider", "model", "canary_present",
                    "request_body_bytes", "endpoint_path"):
            print(f"  {key:20}: {record.get(key)}")
        if record.get("canary_present") is not True:
            failures.append("canary_present True degil")
        if record.get("request_body_bytes") != len(body):
            failures.append("body boyutu yanlis")
        blob = json.dumps(record)
        if "SECRET-TEST-KEY" in blob:
            failures.append("KAYITTA API ANAHTARI VAR")
        else:
            print("  kayitta anahtar yok : OK")

    upstream.shutdown()
    upstream.server_close()

    print()
    if failures:
        print("BASARISIZ:")
        for item in failures:
            print("  -", item)
        return 1
    print("TUM KONTROLLER GECTI")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
