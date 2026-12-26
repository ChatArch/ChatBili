"""Official Bilibili QR code authentication and 0600 per-user token storage.

Cookies are stored strictly as Netscape ``cookies.txt`` files under
``$CHATARCH_HOME/tokens/ChatBili/`` (mode ``0600``, dir ``0700``) and are never
returned in API payloads, written to SQLite, or printed to logs.
"""

from __future__ import annotations

import hashlib
import http.cookiejar
import json
import os
import re
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from chatbili.native import BiliSession, USER_AGENT

QR_GENERATE_URL = (
    "https://passport.bilibili.com/x/passport-login/web/qrcode/generate"
    "?source=main-fe-header&go_url=https%3A%2F%2Fwww.bilibili.com%2F&web_location=333.1007"
)
QR_POLL_URL = "https://passport.bilibili.com/x/passport-login/web/qrcode/poll"
NAV_URL = "https://api.bilibili.com/x/web-interface/nav"

_SAFE_ID_RE = re.compile(r"^[0-9A-Za-z._-]{1,128}$")
_QR_KEY_RE = re.compile(r"^[0-9A-Za-z_-]{8,128}$")

# Bilibili official passport QR status codes.
QR_CODE_SUCCESS = 0
QR_CODE_EXPIRED = 86038
QR_CODE_SCANNED = 86090
QR_CODE_PENDING = 86101


class BiliAuthError(RuntimeError):
    """Raised when Bilibili QR login or cookie inspection fails."""


@dataclass(frozen=True)
class BiliAccount:
    """Safe display summary of a Bilibili login session (contains no secrets)."""

    logged_in: bool
    mid: int | None = None
    uname: str = ""
    vip_status: int = 0
    vip_label: str = ""

    @property
    def is_vip(self) -> bool:
        return self.logged_in and self.vip_status == 1

    def to_dict(self) -> dict:
        return {
            "logged_in": self.logged_in,
            "mid": self.mid,
            "uname": self.uname,
            "vip_status": self.vip_status,
            "vip_label": self.vip_label,
            "is_vip": self.is_vip,
        }


@dataclass(frozen=True)
class QRSession:
    """One freshly generated Bilibili login QR code."""

    qrcode_key: str
    url: str
    svg: str


@dataclass(frozen=True)
class QRPollResult:
    """Result of polling one Bilibili login QR code."""

    status: Literal["pending", "scanned", "confirmed", "expired", "error"]
    code: int
    message: str
    account: BiliAccount | None = None

    def to_dict(self) -> dict:
        return {
            "status": self.status,
            "code": self.code,
            "message": self.message,
            "account": self.account.to_dict() if self.account else None,
        }


def default_tokens_dir() -> Path:
    """Return the canonical ChatArch token directory for ChatBili."""
    override = (os.environ.get("CHATBILI_TOKENS_DIR") or "").strip()
    if override:
        return Path(override).expanduser()
    chatarch_home = (os.environ.get("CHATARCH_HOME") or "~/.chatarch").strip() or "~/.chatarch"
    return Path(chatarch_home).expanduser() / "tokens" / "ChatBili"


def default_cli_cookie_path(tokens_dir: Path | None = None) -> Path:
    """Return the default CLI Netscape cookie file path."""
    base = tokens_dir or default_tokens_dir()
    return base / "bilibili-cookies.txt"


def user_cookie_path(user_id: str, tokens_dir: Path | None = None) -> Path:
    """Return the isolated per-user cookie file path for ChatBili web."""
    base = tokens_dir or default_tokens_dir()
    raw = (user_id or "").strip()
    safe = raw if _SAFE_ID_RE.fullmatch(raw) and raw not in (".", "..") else hashlib.sha256(raw.encode()).hexdigest()[:32]
    return base / "users" / f"{safe}.cookies.txt"


def resolve_default_cookie_file(tokens_dir: Path | None = None) -> Path | None:
    """Return the configured or default CLI cookie file if it exists as a regular file."""
    env_path = (os.environ.get("CHATBILI_COOKIES_FILE") or "").strip()
    candidates = [Path(env_path).expanduser()] if env_path else []
    candidates.append(default_cli_cookie_path(tokens_dir))
    for path in candidates:
        if not path.is_symlink() and path.is_file():
            return path
    return None


def _ensure_private_dir(directory: Path) -> None:
    if directory.is_symlink():
        raise BiliAuthError(f"Refusing symlink token directory: {directory}")
    directory.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(directory, 0o700)
    except OSError:
        pass


def _save_cookiejar_atomically(jar: http.cookiejar.MozillaCookieJar, dest: Path) -> None:
    if dest.is_symlink():
        raise BiliAuthError(f"Refusing to overwrite symlink cookie file: {dest}")
    _ensure_private_dir(dest.parent)
    fd, tmp_name = tempfile.mkstemp(prefix=".bili-cookie-", suffix=".tmp", dir=str(dest.parent))
    tmp_path = Path(tmp_name)
    try:
        os.chmod(fd, 0o600)
        os.close(fd)
        jar.save(filename=str(tmp_path), ignore_discard=True, ignore_expires=True)
        os.chmod(tmp_path, 0o600)
        os.replace(tmp_path, dest)
        os.chmod(dest, 0o600)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def _make_cookie(name: str, value: str, *, expires: int | None = None) -> http.cookiejar.Cookie:
    return http.cookiejar.Cookie(
        version=0,
        name=name,
        value=value,
        port=None,
        port_specified=False,
        domain=".bilibili.com",
        domain_specified=True,
        domain_initial_dot=True,
        path="/",
        path_specified=True,
        secure=name == "SESSDATA",
        expires=expires,
        discard=expires is None,
        comment=None,
        comment_url=None,
        rest={},
        rfc2109=False,
    )


def render_qr_svg(url: str) -> str:
    """Render a standalone SVG QR code (with xmlns) for ``url`` using segno."""
    import io
    import segno

    qr = segno.make(url, error="m")
    buf = io.BytesIO()
    qr.save(buf, kind="svg", xmldecl=False, scale=5, border=2, dark="#18191c", light="#ffffff")
    return buf.getvalue().decode("utf-8")


def render_terminal_qr(url: str) -> str:
    """Render a compact terminal QR code for ``url`` using segno."""
    import io
    import segno

    qr = segno.make(url, error="m")
    buf = io.StringIO()
    qr.terminal(out=buf, compact=True)
    return buf.getvalue()


def generate_qrcode() -> QRSession:
    """Request a fresh official Bilibili login QR code."""
    req = urllib.request.Request(
        QR_GENERATE_URL,
        headers={"User-Agent": USER_AGENT, "Referer": "https://www.bilibili.com/"},
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            payload = json.load(resp)
    except (urllib.error.URLError, OSError, ValueError) as exc:
        raise BiliAuthError(f"生成 B 站登录二维码失败：{exc}") from exc
    data = payload.get("data") or {}
    if payload.get("code") != 0 or not data.get("url") or not data.get("qrcode_key"):
        raise BiliAuthError(f"生成 B 站登录二维码失败：{payload.get('message') or payload.get('code')}")
    url = str(data["url"])
    key = str(data["qrcode_key"])
    return QRSession(qrcode_key=key, url=url, svg=render_qr_svg(url))


def _merge_url_cookies(jar: http.cookiejar.MozillaCookieJar, callback_url: str) -> None:
    """Populate cookies from Bilibili's poll callback URL if any were absent from Set-Cookie."""
    if not callback_url:
        return
    qs = urllib.parse.parse_qs(urllib.parse.urlsplit(callback_url).query)
    existing = {c.name for c in jar if "bilibili.com" in (c.domain or "")}
    exp_raw = (qs.get("Expires") or [""])[0]
    expires = int(exp_raw) if exp_raw.isdigit() else int(time.time()) + 180 * 86400
    for key in ("DedeUserID", "DedeUserID__ckMd5", "SESSDATA", "bili_jct", "sid"):
        vals = qs.get(key)
        if vals and vals[0] and key not in existing:
            jar.set_cookie(_make_cookie(key, vals[0], expires=expires))


def poll_qrcode(qrcode_key: str, *, cookie_path: Path | None = None) -> QRPollResult:
    """Poll Bilibili's QR login status and persist cookies atomically upon confirmation."""
    if not _QR_KEY_RE.fullmatch(qrcode_key or ""):
        raise BiliAuthError("无效的二维码 key。")
    jar = http.cookiejar.MozillaCookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    url = f"{QR_POLL_URL}?{urllib.parse.urlencode({'qrcode_key': qrcode_key})}"
    req = urllib.request.Request(
        url,
        headers={"User-Agent": USER_AGENT, "Referer": "https://www.bilibili.com/"},
    )
    try:
        with opener.open(req, timeout=15) as resp:
            payload = json.load(resp)
    except (urllib.error.URLError, OSError, ValueError) as exc:
        raise BiliAuthError(f"查询扫码状态失败：{exc}") from exc

    if payload.get("code") != 0 or not isinstance(payload.get("data"), dict):
        raise BiliAuthError(f"查询扫码状态失败：{payload.get('message') or payload.get('code')}")
    data = payload["data"]
    code = int(data.get("code", -1))

    if code == QR_CODE_PENDING:
        return QRPollResult("pending", code, "等待扫码")
    if code == QR_CODE_SCANNED:
        return QRPollResult("scanned", code, "已扫码，请在 B 站 App 上确认登录")
    if code == QR_CODE_EXPIRED:
        return QRPollResult("expired", code, "二维码已过期，请重新生成")
    if code == QR_CODE_SUCCESS:
        _merge_url_cookies(jar, str(data.get("url") or ""))
        if not any(c.name == "SESSDATA" and c.value for c in jar):
            raise BiliAuthError("B 站确认登录成功，但未返回有效会话 Cookie。")
        account: BiliAccount | None = None
        if cookie_path is not None:
            _save_cookiejar_atomically(jar, cookie_path)
            account = inspect_account(cookie_path)
        return QRPollResult("confirmed", code, "登录成功", account=account)
    return QRPollResult("error", code, str(data.get("message") or f"未知状态码 {code}"))


def inspect_account(cookie_path: Path | None) -> BiliAccount:
    """Verify a stored Netscape cookie file against /x/web-interface/nav."""
    if cookie_path is None or cookie_path.is_symlink() or not cookie_path.is_file():
        return BiliAccount(logged_in=False)
    try:
        session = BiliSession(cookies_file=cookie_path, timeout=15.0)
        if not session.is_logged_in:
            return BiliAccount(logged_in=False)
        payload = session.get_json(NAV_URL)
    except Exception:
        return BiliAccount(logged_in=False)
    data = payload.get("data") or {}
    if payload.get("code") != 0 or not data.get("isLogin"):
        return BiliAccount(logged_in=False)
    vip_label = str(((data.get("vip_label") or {}).get("text")) or "").strip()
    vip_status = int(data.get("vipStatus") or 0)
    if vip_status == 1 and not vip_label:
        vip_label = "大会员"
    return BiliAccount(
        logged_in=True,
        mid=int(data["mid"]) if data.get("mid") else None,
        uname=str(data.get("uname") or "").strip(),
        vip_status=vip_status,
        vip_label=vip_label,
    )


def clear_cookies(cookie_path: Path) -> bool:
    """Delete a stored cookie file if it is a regular file (never follows symlinks)."""
    if cookie_path.is_symlink():
        raise BiliAuthError(f"Refusing to remove symlink cookie file: {cookie_path}")
    if not cookie_path.exists():
        return False
    cookie_path.unlink()
    return True


__all__ = [
    "BiliAccount",
    "BiliAuthError",
    "QRPollResult",
    "QRSession",
    "QR_CODE_EXPIRED",
    "QR_CODE_PENDING",
    "QR_CODE_SCANNED",
    "QR_CODE_SUCCESS",
    "clear_cookies",
    "default_cli_cookie_path",
    "default_tokens_dir",
    "generate_qrcode",
    "inspect_account",
    "poll_qrcode",
    "render_qr_svg",
    "render_terminal_qr",
    "resolve_default_cookie_file",
    "user_cookie_path",
]
