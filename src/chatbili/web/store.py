"""SQLite storage. Every personal record belongs to one website user."""

from __future__ import annotations

import json
import secrets
import sqlite3
import threading
import time
from contextlib import contextmanager
from dataclasses import asdict
from pathlib import Path

from chatbili.info import VideoInfo

MAX_CACHE_WORKERS = 5

SCHEMA = """
CREATE TABLE IF NOT EXISTS videos (
  bvid TEXT PRIMARY KEY, title TEXT NOT NULL, cover TEXT, description TEXT, duration INTEGER,
  published INTEGER, owner_id INTEGER, owner_name TEXT, parts TEXT NOT NULL,
  hydrated INTEGER DEFAULT 1);
CREATE INDEX IF NOT EXISTS videos_owner ON videos(owner_id, published);
CREATE TABLE IF NOT EXISTS saved (
  user TEXT, bvid TEXT, added REAL, PRIMARY KEY (user, bvid));
CREATE TABLE IF NOT EXISTS uploaders (
  id INTEGER PRIMARY KEY, name TEXT, checked REAL DEFAULT 0, error TEXT,
  total INTEGER, next_page INTEGER DEFAULT 2, complete INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS follows (
  user TEXT, uploader INTEGER, mine INTEGER DEFAULT 0, added REAL, PRIMARY KEY (user, uploader));
CREATE TABLE IF NOT EXISTS coupon_plans (
  user TEXT PRIMARY KEY, mid INTEGER NOT NULL, next_check INTEGER NOT NULL DEFAULT 0,
  checked INTEGER NOT NULL DEFAULT 0, result TEXT NOT NULL DEFAULT '', busy_until REAL NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS battery_quotes (
  mid INTEGER PRIMARY KEY, user TEXT NOT NULL, quote_id TEXT NOT NULL, amount INTEGER NOT NULL,
  balance TEXT NOT NULL, battery_balance INTEGER NOT NULL, expires REAL NOT NULL, busy_until REAL NOT NULL);
CREATE TABLE IF NOT EXISTS progress (
  user TEXT, bvid TEXT, page INTEGER, position REAL, done INTEGER, updated REAL,
  PRIMARY KEY (user, bvid, page));
CREATE TABLE IF NOT EXISTS visits (
  user TEXT, bvid TEXT, page INTEGER, at REAL, PRIMARY KEY (user, bvid));
CREATE TABLE IF NOT EXISTS caches (
  bvid TEXT, page INTEGER, status TEXT, path TEXT, danmaku TEXT, size INTEGER DEFAULT 0,
  height INTEGER, error TEXT, created REAL, PRIMARY KEY (bvid, page));
CREATE TABLE IF NOT EXISTS cache_users (
  user TEXT, bvid TEXT, page INTEGER, added REAL, PRIMARY KEY (user, bvid, page));
CREATE INDEX IF NOT EXISTS cache_claims ON cache_users(bvid, page, added DESC);
CREATE TABLE IF NOT EXISTS cache_settings (
  user TEXT PRIMARY KEY, concurrency INTEGER NOT NULL CHECK(concurrency BETWEEN 1 AND 5));
CREATE TABLE IF NOT EXISTS feedback (
  id TEXT PRIMARY KEY, user TEXT NOT NULL, body TEXT NOT NULL, request_id TEXT NOT NULL DEFAULT '',
  source TEXT NOT NULL DEFAULT 'chatbili', created REAL NOT NULL, todo_status TEXT NOT NULL DEFAULT 'bridge_unavailable',
  todo_id TEXT NOT NULL DEFAULT '', todo_error TEXT NOT NULL DEFAULT '');
CREATE INDEX IF NOT EXISTS feedback_user_created ON feedback(user, created DESC);
CREATE TABLE IF NOT EXISTS topics (
  id INTEGER PRIMARY KEY, user TEXT NOT NULL, name TEXT NOT NULL, words TEXT NOT NULL,
  hide INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS dismissed (
  user TEXT, bvid TEXT, added REAL, PRIMARY KEY (user, bvid));
CREATE TABLE IF NOT EXISTS baselines (uploader INTEGER PRIMARY KEY, at REAL);
CREATE TABLE IF NOT EXISTS news (
  bvid TEXT PRIMARY KEY, uploader INTEGER, found REAL, sent INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS news_seen (user TEXT PRIMARY KEY, at REAL);
CREATE TABLE IF NOT EXISTS drafts (
  id TEXT PRIMARY KEY, user TEXT NOT NULL, title TEXT NOT NULL, description TEXT DEFAULT '',
  tags TEXT DEFAULT '', video TEXT, video_name TEXT, size INTEGER DEFAULT 0, cover TEXT,
  created REAL, updated REAL);
CREATE INDEX IF NOT EXISTS drafts_user ON drafts(user, updated);
CREATE TABLE IF NOT EXISTS pick_lists (
  id TEXT PRIMARY KEY, user TEXT NOT NULL, title TEXT NOT NULL, subtitle TEXT DEFAULT '',
  kind TEXT DEFAULT 'leisure', temporary INTEGER DEFAULT 1, created REAL, updated REAL);
CREATE INDEX IF NOT EXISTS pick_lists_user ON pick_lists(user, updated);
CREATE TABLE IF NOT EXISTS pick_items (
  list_id TEXT NOT NULL, user TEXT NOT NULL, bvid TEXT NOT NULL,
  tag TEXT DEFAULT '', note TEXT DEFAULT '', status TEXT DEFAULT 'pending',
  position INTEGER DEFAULT 0, added REAL, updated REAL,
  PRIMARY KEY (list_id, bvid));
CREATE INDEX IF NOT EXISTS pick_items_user ON pick_items(user, list_id, status, position);
"""


class Store:
    def __init__(self, path: Path) -> None:
        self._lock = threading.RLock()
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.executescript(SCHEMA)
        self._migrate()

    def _migrate(self) -> None:
        migrations = (
            ("caches", "mesh_bytes", "INTEGER NOT NULL DEFAULT 0"),
            ("feedback", "request_id", "TEXT NOT NULL DEFAULT ''"),
            ("feedback", "source", "TEXT NOT NULL DEFAULT 'chatbili'"),
            ("feedback", "todo_id", "TEXT NOT NULL DEFAULT ''"),
            ("feedback", "todo_error", "TEXT NOT NULL DEFAULT ''"),
            ("videos", "hydrated", "INTEGER DEFAULT 1"),
            ("uploaders", "total", "INTEGER"),
            ("uploaders", "next_page", "INTEGER DEFAULT 2"),
            ("uploaders", "complete", "INTEGER DEFAULT 0"),
        )
        with self._write() as db:
            for table, column, spec in migrations:
                cols = {row["name"] for row in db.execute(f"PRAGMA table_info({table})")}
                if column not in cols:
                    db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {spec}")
            db.execute("CREATE UNIQUE INDEX IF NOT EXISTS feedback_request ON feedback(user, request_id) WHERE request_id!=''")

    def close(self) -> None:
        with self._lock:
            self._db.close()

    @contextmanager
    def _write(self):
        with self._lock, self._db:
            yield self._db

    def _all(self, sql: str, *args) -> list[dict]:
        with self._lock:
            return [dict(row) for row in self._db.execute(sql, args)]

    def _one(self, sql: str, *args) -> dict | None:
        return next(iter(self._all(sql, *args)), None)

    # Opt-in B coin coupon checks ---------------------------------------
    def coupon_plan(self, user: str) -> dict | None:
        return self._one("SELECT mid, next_check, checked, result FROM coupon_plans WHERE user=?", user)

    def set_coupon_plan(self, user: str, mid: int | None) -> None:
        with self._write() as db:
            if mid is None:
                db.execute("DELETE FROM coupon_plans WHERE user=?", (user,))
            else:
                db.execute("INSERT OR REPLACE INTO coupon_plans(user, mid) VALUES (?, ?)", (user, mid))

    def due_coupon_plans(self) -> list[dict]:
        now = time.time()
        return self._all("SELECT user, mid FROM coupon_plans WHERE next_check<=? AND busy_until<=?", now, now)

    def reserve_coupon_check(self, user: str, mid: int, *, scheduled: bool) -> float | None:
        """Recheck consent and claim the row atomically. A crashed check expires in five minutes."""
        now = time.time()
        until = now + 300
        with self._write() as db:
            updated = db.execute(
                "UPDATE coupon_plans SET busy_until=? WHERE user=? AND mid=? AND busy_until<=? "
                "AND (? OR next_check<=?)", (until, user, mid, now, not scheduled, now))
            return until if updated.rowcount else None

    def coupon_check_active(self, user: str, mid: int, reservation: float) -> bool:
        return self._one("SELECT 1 FROM coupon_plans WHERE user=? AND mid=? AND busy_until=? AND busy_until>?",
                         user, mid, reservation, time.time()) is not None

    def finish_coupon_check(self, user: str, mid: int, reservation: float, result: str, next_check: int) -> None:
        # A disabled or replaced plan must not be restored by an in-flight check.
        with self._write() as db:
            db.execute(
                "UPDATE coupon_plans SET checked=?, result=?, next_check=?, busy_until=0 "
                "WHERE user=? AND mid=? AND busy_until=?",
                (int(time.time()), result, next_check, user, mid, reservation))

    # A price is valid once, for one website user and one Bilibili account.
    def offer_battery(self, user: str, key: str, quote: dict) -> bool:
        now = time.time()
        with self._write() as db:
            db.execute("DELETE FROM battery_quotes WHERE expires<=? AND busy_until<=?", (now, now))
            row = db.execute(
                "INSERT INTO battery_quotes VALUES(?,?,?,?,?,?,?,0) ON CONFLICT(mid) DO UPDATE SET "
                "user=excluded.user, quote_id=excluded.quote_id, amount=excluded.amount, "
                "balance=excluded.balance, battery_balance=excluded.battery_balance, "
                "expires=excluded.expires, busy_until=0 WHERE busy_until<=?",
                (quote["mid"], user, key, quote["amount"], quote["balance"], quote["battery_balance"],
                 now + 120, now))
            return bool(row.rowcount)

    def reserve_battery(self, user: str, mid: int, amount: int, key: str) -> dict | None:
        now = time.time()
        with self._write() as db:
            row = db.execute(
                "UPDATE battery_quotes SET busy_until=? WHERE mid=? AND user=? AND amount=? AND quote_id=? "
                "AND expires>? AND busy_until=0", (now + 300, mid, user, amount, key, now))
            if not row.rowcount:
                return None
            return dict(db.execute(
                "SELECT mid, amount, amount*10 AS batteries, balance, battery_balance "
                "FROM battery_quotes WHERE mid=?", (mid,)).fetchone())

    def battery_active(self, user: str, key: str) -> bool:
        now = time.time()
        return bool(self._one("SELECT 1 FROM battery_quotes WHERE user=? AND quote_id=? "
                              "AND expires>? AND busy_until>?", user, key, now, now))

    def discard_battery(self, user: str, key: str | None = None) -> None:
        with self._write() as db:
            if key is None:
                # Invalidate confirmations after logout or re-login. Preserve a pending order's hold.
                db.execute("UPDATE battery_quotes SET expires=0 WHERE user=?", (user,))
            else:
                db.execute("DELETE FROM battery_quotes WHERE user=? AND quote_id=?", (user, key))

    # videos -------------------------------------------------------------
    def put_video(self, info: VideoInfo, *, hydrated: bool = True) -> None:
        row = asdict(info)
        row["parts"] = json.dumps(row["parts"], ensure_ascii=False)
        row["hydrated"] = int(hydrated)
        with self._write() as db:
            if hydrated:
                db.execute(
                    "INSERT OR REPLACE INTO videos (bvid,title,cover,description,duration,published,"
                    "owner_id,owner_name,parts,hydrated) VALUES (:bvid,:title,:cover,:description,"
                    ":duration,:published,:owner_id,:owner_name,:parts,:hydrated)", row)
            else:
                db.execute(
                    "INSERT INTO videos (bvid,title,cover,description,duration,published,owner_id,"
                    "owner_name,parts,hydrated) VALUES (:bvid,:title,:cover,:description,:duration,"
                    ":published,:owner_id,:owner_name,:parts,0) ON CONFLICT(bvid) DO UPDATE SET "
                    "title=excluded.title, cover=CASE WHEN excluded.cover!='' THEN excluded.cover ELSE videos.cover END, "
                    "duration=CASE WHEN videos.hydrated=1 THEN videos.duration ELSE excluded.duration END, "
                    "published=CASE WHEN excluded.published>0 THEN excluded.published ELSE videos.published END, "
                    "owner_id=excluded.owner_id, "
                    "owner_name=CASE WHEN excluded.owner_name!='' THEN excluded.owner_name ELSE videos.owner_name END",
                    row)

    @staticmethod
    def _video(row: dict | None) -> dict | None:
        if row:
            row["parts"] = json.loads(row["parts"])
            row["hydrated"] = bool(row.get("hydrated", 1))
        return row

    def video(self, bvid: str) -> dict | None:
        return self._video(self._one("SELECT * FROM videos WHERE bvid=?", bvid))

    def part_target(self, bvid: str, page: int) -> tuple[str, int]:
        """Resolve a stored bangumi season part to its stable ``ep<id>`` target when available."""
        if bvid.startswith(("ss", "md")):
            row = self.video(bvid)
            for part in (row or {}).get("parts") or ():
                if part.get("page") == page and part.get("ep_id"):
                    return f"ep{int(part['ep_id'])}", 1
        return bvid, page

    # personal lists -------------------------------------------------------
    def save(self, user: str, bvid: str) -> None:
        with self._write() as db:
            db.execute("INSERT OR IGNORE INTO saved VALUES (?,?,?)", (user, bvid, time.time()))

    def unsave(self, user: str, bvid: str) -> None:
        with self._write() as db:
            db.execute("DELETE FROM saved WHERE user=? AND bvid=?", (user, bvid))

    def is_saved(self, user: str, bvid: str) -> bool:
        return self._one("SELECT 1 FROM saved WHERE user=? AND bvid=?", user, bvid) is not None

    def saved(self, user: str) -> list[dict]:
        return [self._video(r) for r in self._all(
            "SELECT v.* FROM saved s JOIN videos v USING (bvid) WHERE s.user=? ORDER BY s.added DESC", user)]

    def follow(self, user: str, uploader: int, mine: bool) -> None:
        with self._write() as db:
            db.execute("INSERT OR IGNORE INTO uploaders (id) VALUES (?)", (uploader,))
            db.execute(
                "INSERT INTO follows VALUES (?,?,?,?) ON CONFLICT DO UPDATE SET mine=excluded.mine",
                (user, uploader, int(mine), time.time()))

    def unfollow(self, user: str, uploader: int) -> None:
        with self._write() as db:
            db.execute("DELETE FROM follows WHERE user=? AND uploader=?", (user, uploader))

    def follows(self, user: str) -> list[dict]:
        return self._all(
            "SELECT u.*, f.mine, "
            "(SELECT COUNT(*) FROM videos v WHERE v.owner_id=u.id) AS stored_count "
            "FROM follows f JOIN uploaders u ON u.id=f.uploader "
            "WHERE f.user=? ORDER BY f.mine DESC, f.added", user)

    def uploader(self, uploader_id: int) -> dict | None:
        return self._one("SELECT * FROM uploaders WHERE id=?", uploader_id)

    def due_uploaders(self, every: float, retry: float) -> list[int]:
        """Followed uploaders whose list is old, unfinished backfill, or whose last attempt failed."""
        now = time.time()
        return [r["id"] for r in self._all(
            "SELECT id FROM uploaders WHERE id IN (SELECT uploader FROM follows) AND "
            "checked < CASE WHEN error IS NOT NULL THEN ? WHEN complete=0 THEN ? ELSE ? END "
            "ORDER BY checked", now - retry, now - retry, now - every)]

    def set_uploader(
        self,
        uploader: int,
        *,
        name: str | None,
        error: str | None,
        total: int | None = None,
        next_page: int | None = None,
        complete: bool | None = None,
    ) -> None:
        with self._write() as db:
            db.execute(
                "UPDATE uploaders SET name=COALESCE(?,name), checked=?, error=?, "
                "total=COALESCE(?,total), next_page=COALESCE(?,next_page), "
                "complete=COALESCE(?,complete) WHERE id=?",
                (name, time.time(), error, total, next_page,
                 None if complete is None else int(complete), uploader),
            )

    def set_uploader_progress(
        self,
        uploader: int,
        *,
        name: str | None = None,
        total: int | None = None,
        next_page: int | None = None,
        complete: bool | None = None,
    ) -> None:
        with self._write() as db:
            db.execute(
                "UPDATE uploaders SET name=COALESCE(?,name), total=COALESCE(?,total), "
                "next_page=COALESCE(?,next_page), complete=COALESCE(?,complete) WHERE id=?",
                (name, total, next_page, None if complete is None else int(complete), uploader),
            )

    def feed(self, user: str, *, mine: bool, limit: int = 2000) -> list[dict]:
        return [self._video(r) for r in self._all(
            "SELECT v.* FROM follows f JOIN videos v ON v.owner_id=f.uploader "
            "WHERE f.user=? AND f.mine=? AND NOT EXISTS (SELECT 1 FROM dismissed d "
            "WHERE d.user=f.user AND d.bvid=v.bvid) ORDER BY v.published DESC LIMIT ?", user, int(mine), limit)]

    # news: videos published after the first complete look at an uploader ---------
    def baseline(self, uploader: int) -> float | None:
        row = self._one("SELECT at FROM baselines WHERE uploader=?", uploader)
        return row["at"] if row else None

    def set_baseline(self, uploader: int, at: float) -> None:
        with self._write() as db:
            db.execute("INSERT OR IGNORE INTO baselines VALUES (?,?)", (uploader, at))

    def add_news(self, uploader: int, bvid: str) -> None:
        with self._write() as db:
            db.execute("INSERT OR IGNORE INTO news (bvid,uploader,found) VALUES (?,?,?)", (bvid, uploader, time.time()))

    def news(self, user: str, limit: int = 100) -> list[dict]:
        seen = (self._one("SELECT at FROM news_seen WHERE user=?", user) or {"at": 0})["at"]
        rows = self._all(
            "SELECT n.bvid, n.found FROM news n JOIN follows f ON f.uploader=n.uploader "
            "WHERE f.user=? AND f.mine=0 AND n.found>=f.added AND NOT EXISTS (SELECT 1 FROM dismissed d "
            "WHERE d.user=f.user AND d.bvid=n.bvid) ORDER BY n.found DESC LIMIT ?", user, limit)
        return [{"video": self.video(r["bvid"]), "found": r["found"], "unread": r["found"] > seen} for r in rows]

    def see_news(self, user: str) -> None:
        with self._write() as db:
            db.execute("INSERT OR REPLACE INTO news_seen VALUES (?,?)", (user, time.time()))

    def unsent_news(self, max_age: float) -> list[dict]:
        return [self.video(r["bvid"]) for r in self._all(
            "SELECT bvid FROM news WHERE sent=0 AND found>? ORDER BY found", time.time() - max_age)]

    def mark_sent(self, bvid: str) -> None:
        with self._write() as db:
            db.execute("UPDATE news SET sent=1 WHERE bvid=?", (bvid,))

    def dismiss(self, user: str, bvid: str, dismissed: bool) -> None:
        with self._write() as db:
            if dismissed:
                db.execute("INSERT OR IGNORE INTO dismissed VALUES (?,?,?)", (user, bvid, time.time()))
            else:
                db.execute("DELETE FROM dismissed WHERE user=? AND bvid=?", (user, bvid))

    def dismissed(self, user: str) -> list[dict]:
        return [self._video(r) for r in self._all(
            "SELECT v.* FROM dismissed d JOIN videos v USING (bvid) WHERE d.user=? ORDER BY d.added DESC", user)]

    def is_mine(self, uploader: int) -> bool:
        return self._one("SELECT 1 FROM follows WHERE uploader=? AND mine=1", uploader) is not None

    def topics(self, user: str) -> list[dict]:
        rows = self._all("SELECT id, name, words, hide FROM topics WHERE user=? ORDER BY hide, id", user)
        return [{**row, "words": json.loads(row["words"]), "hide": bool(row["hide"])} for row in rows]

    def add_topic(self, user: str, name: str, words: list[str], hide: bool) -> int:
        with self._write() as db:
            return db.execute("INSERT INTO topics (user,name,words,hide) VALUES (?,?,?,?)",
                              (user, name, json.dumps(words, ensure_ascii=False), int(hide))).lastrowid

    def delete_topic(self, user: str, topic_id: int) -> None:
        with self._write() as db:
            db.execute("DELETE FROM topics WHERE user=? AND id=?", (user, topic_id))

    # progress ---------------------------------------------------------------
    def set_progress(self, user: str, bvid: str, page: int, position: float, done: bool) -> None:
        with self._write() as db:
            db.execute("INSERT OR REPLACE INTO progress VALUES (?,?,?,?,?,?)",
                       (user, bvid, page, position, int(done), time.time()))

    def progress(self, user: str, bvid: str | None = None) -> list[dict]:
        sql = "SELECT bvid, page, position, done, updated FROM progress WHERE user=?"
        if bvid:
            return self._all(sql + " AND bvid=? ORDER BY page", user, bvid)
        return self._all(sql + " ORDER BY updated DESC", user)

    # history ------------------------------------------------------------------
    def visit(self, user: str, bvid: str, page: int) -> None:
        with self._write() as db:
            db.execute("INSERT OR REPLACE INTO visits VALUES (?,?,?,?)", (user, bvid, page, time.time()))

    def history(self, user: str, limit: int = 200) -> list[dict]:
        """Opened or played videos, latest first, with the page and time of the last use."""
        rows = self._all(
            # SQLite takes `page` from the row that holds MAX(at).
            "SELECT bvid, page, MAX(at) AS at FROM ("
            "SELECT bvid, page, at FROM visits WHERE user=? UNION ALL "
            "SELECT bvid, page, updated FROM progress WHERE user=?) GROUP BY bvid ORDER BY at DESC LIMIT ?",
            user, user, limit)
        return [{"video": video, "page": r["page"], "at": r["at"]} for r in rows if (video := self.video(r["bvid"]))]

    def forget(self, user: str, bvid: str) -> None:
        with self._write() as db:
            db.execute("DELETE FROM visits WHERE user=? AND bvid=?", (user, bvid))
            db.execute("DELETE FROM progress WHERE user=? AND bvid=?", (user, bvid))

    # cache --------------------------------------------------------------------
    def request_cache(self, user: str, bvid: str, page: int) -> bool:
        """Register interest. Return True when a download has to be queued."""
        with self._write() as db:
            db.execute("INSERT OR IGNORE INTO cache_users VALUES (?,?,?,?)", (user, bvid, page, time.time()))
            row = db.execute("SELECT status FROM caches WHERE bvid=? AND page=?", (bvid, page)).fetchone()
            if row and row["status"] != "failed":
                return False
            db.execute(
                "INSERT OR REPLACE INTO caches (bvid,page,status,created) VALUES (?,?,'queued',?)",
                (bvid, page, time.time()))
            return True

    def release_cache(self, user: str, bvid: str, page: int, *, pending_only: bool = False) -> bool | None:
        """Return True to delete files, False for a shared/running job, None for no change."""
        with self._write() as db:
            # The queue may have finished this page since the batch cancellation snapshot.
            dropped = db.execute(
                "DELETE FROM cache_users WHERE user=? AND bvid=? AND page=? AND (? OR NOT EXISTS "
                "(SELECT 1 FROM caches c WHERE c.bvid=cache_users.bvid AND c.page=cache_users.page "
                "AND c.status='ready'))", (user, bvid, page, not pending_only))
            if not dropped.rowcount:
                return None
            return self._drop_if_unused(db, bvid, page)

    @staticmethod
    def _drop_if_unused(db, bvid: str, page: int) -> bool:
        # A running download is dropped by finish_cache instead.
        return db.execute(
            "DELETE FROM caches WHERE bvid=? AND page=? AND status!='running' AND NOT EXISTS "
            "(SELECT 1 FROM cache_users u WHERE u.bvid=caches.bvid AND u.page=caches.page)",
            (bvid, page)).rowcount > 0

    def cache_concurrency(self, user: str, default: int = 2) -> int:
        row = self._one("SELECT concurrency FROM cache_settings WHERE user=?", user)
        return row["concurrency"] if row else default

    def set_cache_concurrency(self, user: str, value: int) -> None:
        if type(value) is not int or not 1 <= value <= MAX_CACHE_WORKERS:
            raise ValueError("Invalid cache concurrency")
        with self._write() as db:
            db.execute("INSERT OR REPLACE INTO cache_settings(user, concurrency) VALUES (?,?)", (user, value))

    def feedback_by_request(self, user: str, request_id: str) -> dict | None:
        return self._one(
            "SELECT id,user,body,request_id,source,created,todo_status,todo_id,todo_error "
            "FROM feedback WHERE user=? AND request_id=?", user, request_id)

    def add_feedback(self, user: str, body: str, feedback_id: str | None = None,
                     request_id: str | None = None, *, todo_status: str = "submitting") -> dict:
        """Store feedback locally and return the idempotent row."""
        feedback_id = feedback_id or secrets.token_hex(16)
        request_id = request_id or ""
        now = time.time()
        with self._write() as db:
            if request_id:
                existing = db.execute(
                    "SELECT id,body,request_id,source,created,todo_status,todo_id,todo_error "
                    "FROM feedback WHERE user=? AND request_id=?", (user, request_id)).fetchone()
                if existing:
                    return dict(existing)
            db.execute(
                "INSERT INTO feedback(id,user,body,request_id,source,created,todo_status,todo_id,todo_error) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                (feedback_id, user, body, request_id, "chatbili", now, todo_status, "", ""),
            )
        return {"id": feedback_id, "body": body, "request_id": request_id, "source": "chatbili",
                "created": now, "todo_status": todo_status, "todo_id": "", "todo_error": ""}

    def update_feedback_todo(self, user: str, feedback_id: str, *, status: str,
                             todo_id: str = "", error: str = "") -> dict:
        with self._write() as db:
            db.execute("UPDATE feedback SET todo_status=?,todo_id=?,todo_error=? WHERE id=? AND user=?",
                       (status, todo_id, error[:240], feedback_id, user))
            row = db.execute(
                "SELECT id,body,request_id,source,created,todo_status,todo_id,todo_error "
                "FROM feedback WHERE id=? AND user=?", (feedback_id, user)).fetchone()
        if row is None:
            raise LookupError("Feedback not found")
        return dict(row)

    def feedback(self, user: str) -> list[dict]:
        return self._all(
            "SELECT id,body,request_id,source,created,todo_status,todo_id,todo_error "
            "FROM feedback WHERE user=? ORDER BY created DESC", user)

    def next_cache(self, default: int = 2) -> dict | None:
        with self._write() as db:
            # Count and claim in the same transaction, even across SQLite connections.
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT COUNT(*) FROM caches WHERE status='running'").fetchone()[0] >= MAX_CACHE_WORKERS:
                return None
            # Shared downloads count once for every interested user. Keep the latest
            # request's session, skipping saturated accounts without blocking others.
            row = db.execute("""
                WITH active AS (
                    SELECT u.user, COUNT(*) AS n FROM cache_users u JOIN caches c USING (bvid,page)
                    WHERE c.status='running' GROUP BY u.user
                )
                SELECT c.*, u.user FROM caches c
                JOIN cache_users u ON u.rowid=(
                    SELECT rowid FROM cache_users WHERE bvid=c.bvid AND page=c.page
                    ORDER BY added DESC, rowid DESC LIMIT 1)
                LEFT JOIN cache_settings s ON s.user=u.user
                LEFT JOIN active a ON a.user=u.user
                WHERE c.status='queued' AND COALESCE(a.n,0)<COALESCE(s.concurrency,?)
                ORDER BY c.created,c.rowid LIMIT 1
            """, (default,)).fetchone()
            if not row:
                return None
            db.execute("UPDATE caches SET status='running' WHERE bvid=? AND page=?", (row["bvid"], row["page"]))
            return {**row, "status": "running"}

    def requeue_running(self) -> list[tuple[str, int]]:
        """Recover interrupted jobs without resurrecting discarded claims."""
        with self._write() as db:
            db.execute("UPDATE caches SET status='queued',size=0 WHERE status='running'")
            unused = db.execute(
                "SELECT bvid,page FROM caches c WHERE status='queued' AND NOT EXISTS "
                "(SELECT 1 FROM cache_users u WHERE u.bvid=c.bvid AND u.page=c.page)").fetchall()
            db.executemany("DELETE FROM caches WHERE bvid=? AND page=?", unused)
            return [(r["bvid"], r["page"]) for r in unused]

    def cache_exists(self, bvid: str, page: int) -> bool:
        return bool(self._one("SELECT 1 FROM caches WHERE bvid=? AND page=?", bvid, page))

    def cache_size(self, bvid: str, page: int, size: int) -> None:
        with self._write() as db:
            db.execute("UPDATE caches SET size=? WHERE bvid=? AND page=?", (size, bvid, page))

    def finish_cache(self, bvid: str, page: int, **values) -> bool:
        """Record the outcome. Return True when nobody wants the files any more."""
        row = {"path": None, "danmaku": None, "size": 0, "mesh_bytes": 0, "height": None, "error": None, **values}
        with self._write() as db:
            db.execute(
                "UPDATE caches SET status=:status,path=:path,danmaku=:danmaku,size=:size,height=:height,"
                "mesh_bytes=:mesh_bytes,error=:error WHERE bvid=:bvid AND page=:page", {**row, "bvid": bvid, "page": page})
            return self._drop_if_unused(db, bvid, page)

    def set_danmaku(self, bvid: str, page: int, path: str) -> None:
        with self._write() as db:
            db.execute("UPDATE caches SET danmaku=? WHERE bvid=? AND page=? AND status='ready'", (path, bvid, page))

    def caches(self, user: str, bvid: str | None = None) -> list[dict]:
        return self._all(
            "SELECT c.*, v.title, v.cover, v.owner_name FROM cache_users u JOIN caches c USING (bvid,page) "
            "LEFT JOIN videos v USING (bvid) WHERE u.user=? AND (? IS NULL OR u.bvid=?) ORDER BY u.added DESC",
            user, bvid, bvid)

    def user_cache(self, user: str, bvid: str, page: int) -> dict | None:
        return self._one(
            "SELECT c.* FROM cache_users u JOIN caches c USING (bvid,page) WHERE u.user=? AND u.bvid=? AND u.page=?",
            user, bvid, page)

    def usage(self, user: str) -> int:
        return self._one(
            "SELECT (SELECT COALESCE(SUM(c.size),0) FROM cache_users u JOIN caches c USING (bvid,page) "
            "WHERE u.user=?) + (SELECT COALESCE(SUM(size),0) FROM drafts WHERE user=?) AS n",
            user, user)["n"]

    # drafts: every query is limited to the author -------------------------------
    def create_draft(self, user: str, draft_id: str, title: str) -> None:
        now = time.time()
        with self._write() as db:
            db.execute("INSERT INTO drafts (id,user,title,created,updated) VALUES (?,?,?,?,?)",
                       (draft_id, user, title, now, now))

    def drafts(self, user: str) -> list[dict]:
        return self._all("SELECT * FROM drafts WHERE user=? ORDER BY updated DESC", user)

    def draft(self, user: str, draft_id: str) -> dict | None:
        return self._one("SELECT * FROM drafts WHERE user=? AND id=?", user, draft_id)

    def update_draft(self, user: str, draft_id: str, **values) -> None:
        columns = [c for c in ("title", "description", "tags", "video", "video_name", "size", "cover") if c in values]
        assignments = "".join(f"{c}=:{c}," for c in columns)
        with self._write() as db:
            db.execute(f"UPDATE drafts SET {assignments}updated=:now WHERE user=:user AND id=:id",
                       {**values, "now": time.time(), "user": user, "id": draft_id})

    def delete_draft(self, user: str, draft_id: str) -> bool:
        with self._write() as db:
            return db.execute("DELETE FROM drafts WHERE user=? AND id=?", (user, draft_id)).rowcount > 0

    # leisure / personal recommendation candidate lists --------------------------
    def create_pick_list(
        self,
        user: str,
        list_id: str,
        title: str,
        *,
        subtitle: str = "",
        kind: str = "leisure",
        temporary: bool = True,
    ) -> None:
        now = time.time()
        with self._write() as db:
            db.execute(
                "INSERT INTO pick_lists (id,user,title,subtitle,kind,temporary,created,updated) "
                "VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET "
                "title=excluded.title, subtitle=excluded.subtitle, kind=excluded.kind, "
                "temporary=excluded.temporary, updated=excluded.updated WHERE pick_lists.user=excluded.user",
                (list_id, user, title, subtitle, kind, int(temporary), now, now),
            )

    def pick_lists(self, user: str) -> list[dict]:
        rows = self._all(
            "SELECT l.*, "
            "SUM(CASE WHEN i.status='pending' THEN 1 ELSE 0 END) AS pending_count, "
            "SUM(CASE WHEN i.status='picked' THEN 1 ELSE 0 END) AS picked_count, "
            "SUM(CASE WHEN i.status='dismissed' THEN 1 ELSE 0 END) AS dismissed_count, "
            "COUNT(i.bvid) AS total_count "
            "FROM pick_lists l LEFT JOIN pick_items i ON i.list_id=l.id AND i.user=l.user "
            "WHERE l.user=? GROUP BY l.id ORDER BY l.updated DESC, l.created DESC",
            user,
        )
        return [
            {
                "id": r["id"],
                "title": r["title"],
                "subtitle": r["subtitle"] or "",
                "kind": r["kind"] or "leisure",
                "temporary": bool(r["temporary"]),
                "created": r["created"],
                "updated": r["updated"],
                "counts": {
                    "pending": int(r["pending_count"] or 0),
                    "picked": int(r["picked_count"] or 0),
                    "dismissed": int(r["dismissed_count"] or 0),
                    "total": int(r["total_count"] or 0),
                },
            }
            for r in rows
        ]

    def pick_list(self, user: str, list_id: str) -> dict | None:
        row = self._one("SELECT * FROM pick_lists WHERE user=? AND id=?", user, list_id)
        if not row:
            return None
        return {**row, "temporary": bool(row["temporary"])}

    def delete_pick_list(self, user: str, list_id: str) -> bool:
        with self._write() as db:
            db.execute("DELETE FROM pick_items WHERE user=? AND list_id=?", (user, list_id))
            return db.execute("DELETE FROM pick_lists WHERE user=? AND id=?", (user, list_id)).rowcount > 0

    def add_pick_item(
        self,
        user: str,
        list_id: str,
        bvid: str,
        *,
        tag: str = "",
        note: str = "",
        status: str = "pending",
        position: int | None = None,
    ) -> None:
        now = time.time()
        with self._write() as db:
            if position is None:
                row = db.execute(
                    "SELECT COALESCE(MAX(position), -1) + 1 AS pos FROM pick_items WHERE user=? AND list_id=?",
                    (user, list_id),
                ).fetchone()
                position = int(row["pos"])
            db.execute(
                "INSERT INTO pick_items (list_id,user,bvid,tag,note,status,position,added,updated) "
                "VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT(list_id,bvid) DO UPDATE SET "
                "tag=CASE WHEN excluded.tag!='' THEN excluded.tag ELSE pick_items.tag END, "
                "note=CASE WHEN excluded.note!='' THEN excluded.note ELSE pick_items.note END, "
                "updated=excluded.updated WHERE pick_items.user=excluded.user",
                (list_id, user, bvid, tag, note, status, position, now, now),
            )
            db.execute("UPDATE pick_lists SET updated=? WHERE user=? AND id=?", (now, user, list_id))

    def pick_item(self, user: str, list_id: str, bvid: str) -> dict | None:
        return self._one(
            "SELECT * FROM pick_items WHERE user=? AND list_id=? AND bvid=?",
            user, list_id, bvid,
        )

    def set_pick_status(self, user: str, list_id: str, bvid: str, status: str) -> str | None:
        """Update item status and return previous status, or None if missing."""
        now = time.time()
        with self._write() as db:
            row = db.execute(
                "SELECT status FROM pick_items WHERE user=? AND list_id=? AND bvid=?",
                (user, list_id, bvid),
            ).fetchone()
            if not row:
                return None
            prev = row["status"]
            db.execute(
                "UPDATE pick_items SET status=?, updated=? WHERE user=? AND list_id=? AND bvid=?",
                (status, now, user, list_id, bvid),
            )
            db.execute("UPDATE pick_lists SET updated=? WHERE user=? AND id=?", (now, user, list_id))
            return prev

    def remove_pick_item(self, user: str, list_id: str, bvid: str) -> bool:
        with self._write() as db:
            changed = db.execute(
                "DELETE FROM pick_items WHERE user=? AND list_id=? AND bvid=?",
                (user, list_id, bvid),
            ).rowcount > 0
            if changed:
                db.execute("UPDATE pick_lists SET updated=? WHERE user=? AND id=?", (time.time(), user, list_id))
            return changed

    def clear_dismissed_picks(self, user: str, list_id: str) -> int:
        with self._write() as db:
            removed = db.execute(
                "DELETE FROM pick_items WHERE user=? AND list_id=? AND status='dismissed'",
                (user, list_id),
            ).rowcount
            if removed:
                db.execute("UPDATE pick_lists SET updated=? WHERE user=? AND id=?", (time.time(), user, list_id))
            return removed

    def pick_items(self, user: str, list_id: str) -> list[dict]:
        rows = self._all(
            "SELECT i.tag, i.note, i.status, i.position, i.added, i.updated, "
            "v.bvid, v.title, v.cover, v.description, v.duration, v.published, "
            "v.owner_id, v.owner_name, v.parts, v.hydrated "
            "FROM pick_items i JOIN videos v USING (bvid) "
            "WHERE i.user=? AND i.list_id=? ORDER BY i.position ASC, i.added ASC",
            user, list_id,
        )
        result = []
        for r in rows:
            video = self._video({k: r[k] for k in (
                "bvid", "title", "cover", "description", "duration",
                "published", "owner_id", "owner_name", "parts", "hydrated",
            )})
            result.append({
                "video": video,
                "tag": r["tag"] or "",
                "note": r["note"] or "",
                "status": r["status"],
                "position": int(r["position"] or 0),
                "added": r["added"],
                "updated": r["updated"],
            })
        return result

    def pending_pick_count(self, user: str) -> int:
        row = self._one("SELECT COUNT(*) AS n FROM pick_items WHERE user=? AND status='pending'", user)
        return int(row["n"] if row else 0)

    def known_users(self) -> list[str]:
        rows = self._all(
            "SELECT DISTINCT user FROM ("
            "SELECT user FROM follows UNION "
            "SELECT user FROM saved UNION "
            "SELECT user FROM pick_lists UNION "
            "SELECT user FROM visits UNION "
            "SELECT user FROM topics UNION "
            "SELECT user FROM drafts) ORDER BY user"
        )
        return [r["user"] for r in rows if r["user"]]
