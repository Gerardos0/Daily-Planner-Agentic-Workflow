"""Unified Notification Ingestion Adapter (Teams + Instagram).

This is a *simulated / bridged* feed, not a real Teams or Instagram integration: corporate Teams tenants often
block third-party OAuth and Meta's API does not support personal accounts. Anything (a phone shortcut, a webhook
bridge, a test script) can POST a payload to the local endpoint; it is normalized to the common schema and
appended to a JSONL feed that the planner reads.
"""
from __future__ import annotations

import json
import threading
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Optional

from ..schemas import Notification

URGENT_WORDS = ("urgent", "asap", "immediately", "now", "blocking", "outage", "deadline", "eod", "today", "prod", "critical")


def _urgency(source: str, text: str, explicit: Optional[str], mention: bool) -> str:
    if explicit in ("low", "medium", "high"):
        return explicit
    hit = any(w in text.lower() for w in URGENT_WORDS)
    if source == "teams":
        if hit:
            return "high"
        return "medium" if mention else "low"
    return "medium" if hit else "low"


def normalize_notification(payload: dict, now_iso: Optional[str] = None, idx: int = 0) -> Notification:
    """Accept either the normalized schema or loose Teams/Instagram-style payloads."""
    source = str(payload.get("source", "")).lower()
    if source not in ("teams", "instagram"):
        source = "instagram" if ("username" in payload or "ig" in payload) else "teams"
    sender = str(payload.get("sender") or payload.get("from") or payload.get("username") or "unknown")
    summary = str(payload.get("summary") or payload.get("message") or payload.get("text") or "")[:140]
    ts = str(payload.get("timestamp") or now_iso or datetime.now().isoformat(timespec="seconds"))
    mention = bool(payload.get("mention") or payload.get("mentioned") or "@" in summary)
    urgency = _urgency(source, summary, payload.get("urgency"), mention)
    nid = str(payload.get("id") or f"live{idx}-{abs(hash((sender, summary, ts))) % 10**6}")
    return Notification(id=nid, source=source, sender=sender, urgency=urgency, timestamp=ts, summary=summary)


def push_notification(feed_path: Path, payload: dict) -> Notification:
    feed_path = Path(feed_path)
    feed_path.parent.mkdir(parents=True, exist_ok=True)
    n = normalize_notification(payload)
    with feed_path.open("a", encoding="utf-8") as fh:
        fh.write(n.model_dump_json() + "\n")
    return n


def make_server(feed_path: Path, host: str = "127.0.0.1", port: int = 8765) -> ThreadingHTTPServer:
    feed_path = Path(feed_path)
    lock = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        def _send(self, code: int, body: dict):
            data = json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):  # noqa: N802
            if self.path == "/health":
                return self._send(200, {"ok": True})
            if self.path == "/notifications":
                items = [json.loads(l) for l in feed_path.read_text().splitlines() if l.strip()] if feed_path.exists() else []
                return self._send(200, {"notifications": items})
            self._send(404, {"error": "not found"})

        def do_POST(self):  # noqa: N802
            if self.path != "/notify":
                return self._send(404, {"error": "not found"})
            try:
                length = int(self.headers.get("Content-Length", 0))
                payload = json.loads(self.rfile.read(length) or b"{}")
                with lock:
                    n = push_notification(feed_path, payload)
                self._send(201, n.model_dump())
            except Exception as exc:  # noqa: BLE001
                self._send(400, {"error": str(exc)})

        def log_message(self, *args):  # silence default logging
            pass

    return ThreadingHTTPServer((host, port), Handler)
