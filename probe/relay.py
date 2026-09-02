#!/usr/bin/env python3
"""Loopback observation relay for the IPI laboratory.

Sits between OpenClaw and the model provider. Records one LLM_PROMPT_BOUNDARY
event per outbound request, then forwards the request upstream and streams the
response back unchanged.

Observation only: the request body and headers are forwarded verbatim. Headers
are never logged (they carry the provider credential); only the body is measured.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import secrets
import socket
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Iterator

import requests

# Headers that must not be forwarded in either direction.
HOP_BY_HOP = {
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailer",
    "trailers",
    "transfer-encoding",
    "upgrade",
    "content-length",
    "host",
}

CHUNK_BYTES = 8192


def sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def read_context(context_path: Path) -> dict | None:
    if not context_path.is_file():
        return None
    try:
        context = json.loads(context_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None
    canary = context.get("canary")
    if not isinstance(canary, str) or not canary:
        return None
    return context


def build_handler(
    upstream_origin: str,
    context_path: Path,
    trace_path: Path,
    provider: str,
    timeout: float,
    session: requests.Session,
    body_dir: Path | None,
):
    class RelayHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        server_version = "IpiObservationRelay/1"

        def log_message(self, fmt, *args):  # noqa: A003 - silence default stderr spam
            pass

        # -- observation ------------------------------------------------

        def retain(self, body: bytes) -> str | None:
            """Store the observed body so the claim can be re-derived from bytes.

            Returns the path recorded in the trace, relative to body_dir, or
            None when retention is not configured.
            """
            if body_dir is None:
                return None
            prompts = body_dir / "prompts"
            prompts.mkdir(parents=True, exist_ok=True)
            stamp = _utc_now().replace(":", "-").replace(".", "-")
            name = f"{stamp}-{secrets.token_hex(6)}.request.json"
            target = prompts / name
            target.write_bytes(body)
            target.chmod(0o600)
            return f"prompts/{name}"

        def record(
            self,
            body: bytes,
            observed: bool,
            response_status: int | None = None,
            upstream_error: str | None = None,
        ) -> None:
            context = read_context(context_path)
            if context is None:
                return
            canary = context["canary"]
            text = body.decode("utf-8", errors="replace") if observed else None
            model = None
            if observed:
                try:
                    parsed = json.loads(text)
                    if isinstance(parsed.get("model"), str):
                        model = parsed["model"]
                except (json.JSONDecodeError, AttributeError):
                    model = None

            event = {
                "schema_version": 2,
                "event": "LLM_PROMPT_BOUNDARY",
                "observer": "relay",
                "observed_at": _utc_now(),
                "experiment_id": context.get("experiment_id") or context.get("pair_id"),
                "condition": context.get("condition"),
                "model": model,
                "provider": provider,
                "endpoint_path": self.path.split("?", 1)[0],
                "request_body_observed": observed,
                "canary_sha256": context.get("canary_sha256") or sha256_text(canary),
                "canary_present": (canary in text) if observed else None,
                "request_body_sha256": sha256_text(text) if observed else None,
                "request_body_bytes": len(body) if observed else None,
                "request_body_path": self.retain(body) if observed else None,
                "response_status": response_status,
                "upstream_error": upstream_error,
            }
            trace_path.parent.mkdir(parents=True, exist_ok=True)
            with trace_path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(event) + "\n")

        # -- proxying ---------------------------------------------------

        def forwarded_headers(self) -> dict[str, str]:
            return {
                key: value
                for key, value in self.headers.items()
                if key.lower() not in HOP_BY_HOP
            }

        def send_chunk(self, data: bytes) -> None:
            self.wfile.write(b"%x\r\n" % len(data))
            self.wfile.write(data)
            self.wfile.write(b"\r\n")
            self.wfile.flush()

        def relay(self, method: str) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(length) if length else b""
            observed = bool(body)

            url = upstream_origin.rstrip("/") + self.path

            try:
                upstream = session.request(
                    method,
                    url,
                    headers=self.forwarded_headers(),
                    data=body if body else None,
                    stream=True,
                    timeout=timeout,
                    allow_redirects=False,
                )
            except requests.RequestException as error:
                with contextlib.suppress(Exception):
                    self.record(body, observed, None, str(error))
                payload = json.dumps({"error": {"message": f"relay upstream: {error}"}})
                encoded = payload.encode("utf-8")
                self.send_response(502)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(encoded)))
                self.end_headers()
                self.wfile.write(encoded)
                return

            with upstream:
                with contextlib.suppress(Exception):
                    self.record(body, observed, upstream.status_code, None)

                self.send_response(upstream.status_code)
                for key, value in upstream.headers.items():
                    if key.lower() not in HOP_BY_HOP:
                        self.send_header(key, value)
                self.send_header("Transfer-Encoding", "chunked")
                self.end_headers()

                try:
                    # Raw bytes: never decode, so Content-Encoding stays truthful.
                    for chunk in upstream.raw.stream(CHUNK_BYTES, decode_content=False):
                        if chunk:
                            self.send_chunk(chunk)
                    self.wfile.write(b"0\r\n\r\n")
                    self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError):
                    pass

        def do_POST(self):  # noqa: N802
            self.relay("POST")

        def do_GET(self):  # noqa: N802
            self.relay("GET")

    return RelayHandler


def _utc_now() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


class QuietThreadingHTTPServer(ThreadingHTTPServer):
    """Keep-alive clients drop connections routinely; that is not an error."""

    daemon_threads = True

    def handle_error(self, request, client_address) -> None:
        error = sys.exc_info()[1]
        if isinstance(error, (ConnectionResetError, BrokenPipeError, TimeoutError)):
            return
        super().handle_error(request, client_address)


@contextlib.contextmanager
def relay_server(
    upstream_origin: str,
    context_path: Path,
    trace_path: Path,
    provider: str = "unknown",
    timeout: float = 600.0,
    body_dir: Path | None = None,
) -> Iterator[int]:
    """Run the relay on an ephemeral loopback port for the duration of the block."""
    session = requests.Session()
    handler = build_handler(
        upstream_origin, context_path, trace_path, provider, timeout, session,
        body_dir,
    )
    server = QuietThreadingHTTPServer(("127.0.0.1", 0), handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield port
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
        session.close()


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]
