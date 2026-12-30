"""Optional ChatMesh transport. HTTP, TLS and byte ranges belong to ChatBili."""

from __future__ import annotations

import http.client
import json
import os
import re
import socket
import ssl
from pathlib import Path
from urllib.parse import urlsplit

PEER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,62}")
CDN = re.compile(r"(?:[a-z0-9][a-z0-9-]{0,62}\.)+bilivideo\.(?:com|cn)")


def eligible_peers(peers: tuple[str, ...], url: str) -> tuple[str, ...]:
    """Only send a CDN hostname to a configured peer, never a user-provided URL."""
    if not peers:
        return ()
    try:
        parsed = urlsplit(url)
        if (parsed.scheme != "https" or parsed.port not in (None, 443) or parsed.username is not None
                or not CDN.fullmatch(parsed.hostname or "")):
            return ()
    except ValueError:
        return ()
    return tuple(dict.fromkeys(p for p in peers if PEER.fullmatch(p)))[:2]


def _control_socket() -> Path:
    return Path(os.environ.get("CHATMESH_HOME") or "~/.chatmesh").expanduser() / "ctl.sock"


def _connect(peer: str, host: str) -> socket.socket:
    """Upgrade the private node control connection. No data is sent before the ack."""
    conn = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        conn.settimeout(4)
        conn.connect(str(_control_socket()))
        conn.sendall(json.dumps({"cmd": "https-connect", "peer": peer, "host": host}).encode() + b"\n")
        with conn.makefile("rb", buffering=0) as reader:
            line = reader.readline(1024)
        reply = json.loads(line) if line.endswith(b"\n") else None
        if not isinstance(reply, dict) or reply.get("type") != "connected":
            raise OSError("ChatMesh connection declined")
        return conn
    except BaseException:
        conn.close()
        raise


class PeerConnection(http.client.HTTPSConnection):
    """A reusable HTTPS connection over one authenticated, direct ChatMesh peer."""

    def __init__(self, peer: str, url: str, context: ssl.SSLContext):
        if not eligible_peers((peer,), url):
            raise ValueError("Not an eligible ChatMesh CDN")
        parts = urlsplit(url)
        super().__init__(parts.hostname, port=443, timeout=8, context=context)
        self.peer = peer
        self.target = parts.path or "/"
        if parts.query:
            self.target += "?" + parts.query

    def connect(self) -> None:
        raw = _connect(self.peer, self.host)
        try:
            raw.settimeout(self.timeout)
            self.sock = self._context.wrap_socket(raw, server_hostname=self.host)
        except BaseException:
            raw.close()
            raise

    def get_range(self, start: int, end: int, referer: str, user_agent: str) -> http.client.HTTPResponse:
        # The signed CDN URL suffices. Never use the login opener or follow redirects here.
        self.request("GET", self.target, headers={
            "User-Agent": user_agent,
            "Referer": referer,
            "Range": f"bytes={start}-{end}",
            "Accept-Encoding": "identity",
        })
        return self.getresponse()
