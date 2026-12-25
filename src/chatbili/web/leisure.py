"""Batch candidate-list parsing, import/export, and user resolution for ChatBili."""

from __future__ import annotations

import json
import os
import re
import sqlite3
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable, Iterable

from chatbili.download import VideoTarget, parse_target
from chatbili.info import BiliInfoError, VideoInfo, fetch_video
from chatbili.web.store import Store

_BVID_RE = re.compile(r"BV[0-9A-Za-z]{10}")
_TARGET_RE = re.compile(
    r"(?:https?://(?:www\.|m\.)?bilibili\.com/(?:video/(?:BV[0-9A-Za-z]{10}|av[0-9]+)|bangumi/(?:play|media)/(?:ep|ss|md)[0-9]+)\S*"
    r"|https?://(?:b23\.tv|bili2233\.cn)/[0-9A-Za-z]+"
    r"|\bBV[0-9A-Za-z]{10}\b"
    r"|\b(?:av|ep|ss|md)[0-9]+\b)",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class BatchEntry:
    target: str
    tag: str = ""
    note: str = ""


@dataclass(frozen=True)
class BatchResult:
    added: list[dict]
    skipped: list[dict]
    errors: list[dict]

    def to_dict(self) -> dict:
        return {"added": self.added, "skipped": self.skipped, "errors": self.errors}


def _normalize_key(target: str) -> str:
    try:
        return parse_target(target).video_id
    except ValueError:
        return target.strip()


def _append_unique(
    out: list[BatchEntry],
    seen: set[str],
    target: str,
    tag: str = "",
    note: str = "",
) -> None:
    cleaned = target.strip().rstrip(".,;)>]\"'")
    if not cleaned:
        return
    key = _normalize_key(cleaned)
    if key in seen:
        return
    seen.add(key)
    out.append(BatchEntry(target=cleaned, tag=tag.strip()[:40], note=note.strip()[:240]))


def parse_catalog_payload(raw: str, *, default_tag: str = "") -> tuple[dict, list[BatchEntry]]:
    """Parse catalog JSON or free-form batch text into (list_meta, entries)."""
    text = (raw or "").strip()
    if not text:
        return {}, []
    if text[0] in "[{":
        try:
            payload = json.loads(text)
        except json.JSONDecodeError:
            payload = None
        if isinstance(payload, dict) and isinstance(payload.get("items"), list):
            meta = {
                k: payload[k]
                for k in ("id", "title", "subtitle", "kind", "temporary")
                if k in payload and payload[k] is not None
            }
            return meta, _entries_from_json_list(payload["items"], default_tag=default_tag)
        if isinstance(payload, list):
            return {}, _entries_from_json_list(payload, default_tag=default_tag)
    return {}, parse_batch_entries(text, default_tag=default_tag)


def _entries_from_json_list(items: list, *, default_tag: str = "") -> list[BatchEntry]:
    entries: list[BatchEntry] = []
    seen: set[str] = set()
    for item in items:
        if isinstance(item, str):
            _append_unique(entries, seen, item, tag=default_tag)
        elif isinstance(item, dict):
            target = str(item.get("bvid") or item.get("target") or item.get("url") or "").strip()
            tag = str(item.get("tag") or default_tag or "")
            note = str(item.get("note") or item.get("reason") or "")
            if target:
                _append_unique(entries, seen, target, tag=tag, note=note)
    return entries


def parse_batch_entries(raw: str, *, default_tag: str = "") -> list[BatchEntry]:
    """Parse BV/URL batches from JSON, pipe/tab lines, Markdown tables, or plain text."""
    text = (raw or "").strip()
    if not text:
        return []
    if text[0] in "[{":
        try:
            payload = json.loads(text)
        except json.JSONDecodeError:
            payload = None
        if isinstance(payload, dict) and isinstance(payload.get("items"), list):
            return _entries_from_json_list(payload["items"], default_tag=default_tag)
        if isinstance(payload, list):
            return _entries_from_json_list(payload, default_tag=default_tag)

    entries: list[BatchEntry] = []
    seen: set[str] = set()
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        # Skip Markdown table separator rows like |---|---|
        if set(line.replace(" ", "")) <= {"|", "-", ":"}:
            continue
        # Pipe or tab structured row: BV | tag | note  OR Markdown table row containing a BV link
        if "|" in line or "\t" in line:
            sep = "\t" if "\t" in line else "|"
            cells = [c.strip() for c in line.strip("|").split(sep)]
            target_idx = None
            target_val = None
            for idx, cell in enumerate(cells):
                match = _TARGET_RE.search(cell)
                if match:
                    target_idx = idx
                    target_val = match.group(0)
                    break
            if target_val is not None and target_idx is not None:
                after = [c for c in cells[target_idx + 1 :] if c]
                if len(after) >= 2:
                    tag, note = after[0], " · ".join(after[1:])
                elif len(after) == 1:
                    # In simple "BV | tag | note" vs "BV | note" or Markdown "| # | dur | up | [title](url) | note |"
                    tag = default_tag
                    note = after[0]
                    if target_idx == 0 and len(after[0]) <= 20 and " " not in after[0] and "·" not in after[0]:
                        tag, note = after[0], ""
                else:
                    tag, note = default_tag, ""
                _append_unique(entries, seen, target_val, tag=tag or default_tag, note=note)
                continue
        # Fallback: extract all BV/av/URL tokens on the line
        matches = list(_TARGET_RE.finditer(line))
        if len(matches) == 1:
            m = matches[0]
            rest = (line[: m.start()] + " " + line[m.end() :]).strip(" -•*[]()")
            note = rest if rest and not rest.startswith("http") and len(rest) > 1 else ""
            _append_unique(entries, seen, m.group(0), tag=default_tag, note=note)
        else:
            for m in matches:
                _append_unique(entries, seen, m.group(0), tag=default_tag)
    return entries


def import_batch(
    store: Store,
    user: str,
    list_id: str,
    entries: Iterable[BatchEntry],
    *,
    fetcher: Callable[[VideoTarget], VideoInfo] | None = None,
    min_duration: int | None = None,
    max_duration: int | None = None,
    pause: float = 0.25,
) -> BatchResult:
    """Hydrate (when needed), filter, and add candidate videos into a pick list."""
    resolve = fetcher or fetch_video
    added: list[dict] = []
    skipped: list[dict] = []
    errors: list[dict] = []
    fetched_any = False

    for entry in entries:
        try:
            target = parse_target(entry.target)
        except ValueError:
            errors.append({"target": entry.target, "error": "无法识别 BV 号、av 号或 B 站视频链接"})
            continue

        video = store.video(target.video_id) if target.video_id.startswith("BV") else None
        if video is None or not video.get("hydrated", True):
            if fetched_any and pause > 0:
                time.sleep(pause)
            try:
                info = resolve(target)
                fetched_any = True
            except BiliInfoError as exc:
                errors.append({"target": entry.target, "error": str(exc)})
                continue
            store.put_video(info, hydrated=True)
            video = store.video(info.bvid)
            assert video is not None

        duration = int(video.get("duration") or 0)
        if min_duration is not None and duration < min_duration:
            skipped.append({"bvid": video["bvid"], "title": video["title"], "duration": duration, "reason": "时长短于下限"})
            continue
        if max_duration is not None and duration > max_duration:
            skipped.append({"bvid": video["bvid"], "title": video["title"], "duration": duration, "reason": "时长超过上限"})
            continue

        store.add_pick_item(user, list_id, video["bvid"], tag=entry.tag, note=entry.note)
        added.append({
            "bvid": video["bvid"],
            "title": video["title"],
            "owner_name": video["owner_name"],
            "duration": duration,
            "tag": entry.tag,
            "note": entry.note,
        })

    return BatchResult(added=added, skipped=skipped, errors=errors)


def export_list(store: Store, user: str, list_id: str, *, status: str = "all") -> dict:
    """Return a JSON-serializable snapshot of a candidate list with BV ids and statuses."""
    meta = store.pick_list(user, list_id)
    if meta is None:
        raise KeyError(f"Pick list not found: {list_id}")
    saved_ids = {v["bvid"] for v in store.saved(user)}
    rows = store.pick_items(user, list_id)
    counts = {"pending": 0, "picked": 0, "dismissed": 0, "total": len(rows)}
    items = []
    for row in rows:
        st = row["status"]
        if st in counts:
            counts[st] += 1
        if status != "all" and st != status:
            continue
        v = row["video"]
        items.append({
            "bvid": v["bvid"],
            "url": f"https://www.bilibili.com/video/{v['bvid']}",
            "title": v["title"],
            "owner_id": v["owner_id"],
            "owner_name": v["owner_name"],
            "duration": int(v["duration"] or 0),
            "published": int(v["published"] or 0),
            "tag": row["tag"],
            "note": row["note"],
            "status": st,
            "saved": v["bvid"] in saved_ids,
        })
    return {
        "id": meta["id"],
        "title": meta["title"],
        "subtitle": meta["subtitle"] or "",
        "kind": meta["kind"] or "leisure",
        "temporary": bool(meta["temporary"]),
        "counts": counts,
        "items": items,
    }


def format_list_text(exported: dict) -> str:
    """Format an exported pick list as portable pipe-delimited BV lines."""
    lines = []
    for item in exported.get("items", []):
        parts = [item["bvid"]]
        if item.get("tag"):
            parts.append(item["tag"])
        if item.get("note"):
            parts.append(item["note"])
        elif item.get("title"):
            parts.append(item["title"])
        lines.append(" | ".join(parts))
    return "\n".join(lines)


def _chatlogin_users(home: Path, login_instance: str) -> list[dict]:
    """Read active managed users (id/username/display_name only) from ChatLogin SQLite if present."""
    slug = re.sub(r"[^a-z0-9_-]+", "-", login_instance.strip().lower()).strip("-") or "chatbili"
    db_path = home / "accounts" / "chatlogin" / "instances" / slug / "users.sqlite3"
    if not db_path.is_file():
        return []
    try:
        con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        con.row_factory = sqlite3.Row
        try:
            rows = con.execute(
                "SELECT user_id, username, display_name FROM chatlogin_managed_users "
                "WHERE enabled=1 AND deleted=0 ORDER BY created_at ASC"
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            con.close()
    except sqlite3.Error:
        return []


def resolve_user_id(
    home: Path,
    user: str | None = None,
    *,
    store: Store | None = None,
    login_instance: str | None = None,
) -> str:
    """Resolve a ChatBili user_id from explicit id/username or sole existing account."""
    instance = login_instance or os.environ.get("CHATBILI_LOGIN_INSTANCE") or "ChatBili"
    managed = _chatlogin_users(home, instance)
    known = list(dict.fromkeys([*(u["user_id"] for u in managed), *(store.known_users() if store else [])]))

    if user:
        needle = user.strip()
        lowered = needle.casefold()
        for entry in managed:
            if needle == entry["user_id"] or lowered in (
                (entry.get("username") or "").casefold(),
                (entry.get("display_name") or "").casefold(),
            ):
                return entry["user_id"]
        if needle in known:
            return needle
        # Allow passing a brand-new user_id directly when no managed registry contradicts it.
        if not managed:
            return needle
        names = ", ".join(f"{u['username']} ({u['user_id']})" for u in managed)
        raise ValueError(f"找不到用户 {needle!r}；可用用户：{names}")

    if len(known) == 1:
        return known[0]
    if not known:
        raise ValueError("未找到任何 ChatBili 用户，请通过 --user 指定用户名或 user_id。")
    labels = [
        next((f"{u['username']} ({u['user_id']})" for u in managed if u["user_id"] == uid), uid)
        for uid in known
    ]
    raise ValueError(f"存在多个 ChatBili 用户，请用 --user 指定其一：{', '.join(labels)}")


def default_home(home: str | Path | None = None) -> Path:
    if home:
        return Path(home).expanduser()
    return Path(os.environ.get("CHATBILI_HOME") or "~/.chatarch/chatbili").expanduser()


__all__ = [
    "BatchEntry",
    "BatchResult",
    "default_home",
    "export_list",
    "format_list_text",
    "import_batch",
    "parse_batch_entries",
    "parse_catalog_payload",
    "resolve_user_id",
]
