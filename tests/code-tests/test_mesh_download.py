"""Offline checks for the optional HTTPS route and shared CDN range queue."""

import http.client
import io
import json
import re
import socket
import ssl
import threading
from types import SimpleNamespace

import pytest

from chatbili import download, mesh, native

URL = "https://test.bilivideo.com/media?signature=private"
PEER = "helper"


@pytest.mark.parametrize("url", [
    URL.replace("https:", "http:"), "https://127.0.0.1/file", "https://notbilivideo.com/file",
    "https://cdn.bilivideo.com.evil.org/file", "https://cdn.bilivideo.com:8080/file",
    "https://user@x.bilivideo.com/file", "https://www.bilibili.com/", "https://x.bilivideo.com:abc/",
])
def test_untrusted_destinations_never_use_mesh(url):
    assert mesh.eligible_peers((PEER,), url) == ()


def test_control_protocol_only_receives_host(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    name = "ctl"
    monkeypatch.setattr(mesh, "_control_socket", lambda: name)
    observed = []
    with socket.socket(socket.AF_UNIX) as server:
        server.bind(str(name))
        server.listen()

        def serve():
            for reply in ({"type": "connected"}, {"type": "error"}, []):
                conn, _ = server.accept()
                with conn:
                    observed.append(json.loads(conn.makefile("rb").readline()))
                    conn.sendall(json.dumps(reply).encode() + b"\n")
                    observed.append(conn.recv(1024))

        thread = threading.Thread(target=serve, daemon=True)
        thread.start()
        with mesh._connect(PEER, "test.bilivideo.com") as client:
            client.sendall(b"opaque transport")
        for _ in range(2):
            with pytest.raises(OSError):
                mesh._connect(PEER, "test.bilivideo.com")
        thread.join(2)
        assert not thread.is_alive()
    req = {"cmd": "https-connect", "peer": PEER, "host": "test.bilivideo.com"}
    assert observed == [req, b"opaque transport", req, b"", req, b""]


def test_tls_origin_and_headers(monkeypatch):
    tls = ssl.create_default_context()
    conn = mesh.PeerConnection(PEER, URL, tls)
    raw = SimpleNamespace(settimeout=lambda t: None)
    monkeypatch.setattr(mesh, "_connect", lambda peer, host: raw)
    sent = []
    monkeypatch.setattr(tls, "wrap_socket", lambda sock, server_hostname: sent.append((sock, server_hostname)))
    conn.connect()
    assert sent == [(raw, "test.bilivideo.com")]
    assert tls.verify_mode == ssl.CERT_REQUIRED and tls.check_hostname
    monkeypatch.setattr(conn, "request", lambda method, target, headers: sent.append((method, target, headers)))
    monkeypatch.setattr(conn, "getresponse", lambda: None)
    conn.get_range(5, 10, "https://www.bilibili.com/", "demo")
    assert sent[1] == ("GET", "/media?signature=private", {
        "User-Agent": "demo", "Referer": "https://www.bilibili.com/", "Range": "bytes=5-10",
        "Accept-Encoding": "identity"})


@pytest.mark.parametrize("problem", ["", "timeout", "wrong-range", "short", "refused", "broken", "redirect"])
def test_cooperation_fallback_and_integrity(monkeypatch, tmp_path, problem):
    monkeypatch.setattr(native, "CHUNK_SIZE", 1024)
    payload = bytes(i % 251 for i in range(40001))
    session = native.BiliSession()
    session.mesh_peers = (PEER,)
    alternate = "https://mirror.bilivideo.com/backup"
    backups = ("https://unapproved.example/media", alternate) if problem == "redirect" else ()
    session.probe_stream_url = lambda *a, **kw: native.ProbedStream(URL, len(payload), True, backups)
    local, peer = threading.Event(), threading.Event()
    progress = []

    def response(start, end, fault=""):
        r = io.BytesIO(payload[start:end + (0 if fault == "short" else 1)])
        r.status = 200 if fault == "refused" else 206
        offset = 1 if fault == "wrong-range" else 0
        r.headers = {"Content-Range": f"bytes {start + offset}-{end}/{len(payload)}"}
        return r

    class Helper:
        def __init__(self, name, url, ctx):
            assert name == PEER and url in (URL, alternate)
            self.url = url

        def get_range(self, start, end, referer, user_agent):
            peer.set()
            assert local.wait(2)
            if problem == "redirect" and self.url == URL:
                redirect = io.BytesIO()
                redirect.status = 302
                redirect.headers = {"Location": "https://bad.example/"}
                return redirect
            if problem == "timeout":
                raise TimeoutError()
            if problem == "broken":
                raise http.client.RemoteDisconnected()
            return response(start, end, problem)

        def close(self):
            pass

    def direct(req, timeout):
        local.set()
        assert peer.wait(2)
        start, end = map(int, re.fullmatch(r"bytes=(\d+)-(\d+)", req.get_header("Range")).groups())
        return response(start, end)

    monkeypatch.setattr(native, "PeerConnection", Helper)
    monkeypatch.setattr(session._opener, "open", direct)
    dest = tmp_path / "media"
    assert native.download_stream(session, [URL], dest, referer="https://www.bilibili.com/",
                                  threads=3, on_bytes=progress.append) == len(payload)
    assert dest.read_bytes() == payload
    assert sum(progress) == sum(session.range_bytes.values()) == len(payload)
    assert session.range_bytes["local"] > 0
    assert (session.range_bytes.get(PEER, 0) > 0) == (problem in ("", "redirect"))


def test_web_anonymous_never_loads_cli_cookies(monkeypatch, tmp_path):
    monkeypatch.setattr(download, "resolve_default_cookie_file", lambda: pytest.fail("read shared login"))
    def fake(parsed, directory, **options):
        assert options["cookies"] is None and options["mesh_peers"] == (PEER,)
        return []
    monkeypatch.setattr(download, "_download_with_native", fake)
    download.download_video("ep32374", tmp_path, mesh_peers=(PEER,), use_default_cookies=False)


def test_transient_probe_dns_can_be_retried_without_logging_urls(monkeypatch):
    from urllib.error import URLError
    from chatbili.web.worker import _temporary_dns

    session = native.BiliSession()

    def failed(*args, **kwargs):
        raise URLError(socket.gaierror(socket.EAI_AGAIN, "try again"))

    monkeypatch.setattr(session._opener, "open", failed)
    with pytest.raises(native.NativeDownloadError) as exc:
        session.probe_stream_url([URL], referer="https://www.bilibili.com/")
    assert "signature" not in str(exc.value) and _temporary_dns(exc.value)
