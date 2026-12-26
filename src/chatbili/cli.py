"""CLI entrypoint for chatbili."""

from __future__ import annotations

import click
from chatstyle import (
    CommandField,
    CommandSchema,
    add_interactive_option,
    add_tree_option,
    resolve_command_inputs,
)

from chatbili import __version__

DOWNLOAD_SCHEMA = CommandSchema(
    name="download",
    fields=(CommandField("target", prompt="BV/av/ep/ss/md id or video/bangumi link", required=True),),
)


@click.group(invoke_without_command=True, no_args_is_help=True)
@click.version_option(__version__, prog_name="chatbili")
@add_tree_option(renderer_options={"root_name": "chatbili"})
def main() -> None:
    """chatbili command line interface."""


@main.command("download")
@click.argument("target", required=False)
@click.option(
    "-o",
    "--output-dir",
    type=click.Path(file_okay=False),
    default=".",
    show_default=True,
    help="Directory for downloaded files.",
)
@click.option(
    "-p", "--page", type=click.IntRange(min=1), help="Download only this part (default: all)."
)
@click.option(
    "-q",
    "--quality",
    type=click.IntRange(min=1),
    default=1080,
    show_default=True,
    help="Maximum resolution, such as 1080 or 720.",
)
@click.option("--audio-only", is_flag=True, help="Download only the audio track.")
@click.option("--danmaku", is_flag=True, help="Also save danmaku comments as XML.")
@click.option(
    "--cookies-from-browser",
    metavar="BROWSER",
    help="Use the Bilibili login of a local browser, such as chrome.",
)
@click.option(
    "--cookies",
    type=click.Path(dir_okay=False),
    help="Path to a Netscape cookies.txt file for Bilibili login/VIP tiers.",
)
@click.option(
    "--threads",
    type=click.IntRange(min=1, max=32),
    default=6,
    show_default=True,
    help="Parallel HTTP chunk connections for the native downloader.",
)
@click.option(
    "--engine",
    type=click.Choice(["native", "yt-dlp"]),
    default="native",
    show_default=True,
    help="Download backend (native Bili23-style engine or yt-dlp).",
)
@add_interactive_option
def download(
    target, output_dir, page, quality, audio_only, danmaku, cookies_from_browser, cookies, threads, engine, interactive
):
    """Download a Bilibili video or bangumi by BV/av/ep/ss/md id or link."""
    inputs = resolve_command_inputs(
        schema=DOWNLOAD_SCHEMA,
        provided={"target": target},
        interactive=interactive,
        usage="Usage: chatbili download [TARGET] [-i|-I]",
    )
    from chatbili.download import BiliDownloadError, download_video

    try:
        videos = download_video(
            inputs["target"],
            output_dir,
            page=page,
            quality=quality,
            audio_only=audio_only,
            danmaku=danmaku,
            cookies_from_browser=cookies_from_browser,
            cookies=cookies,
            threads=threads,
            engine=engine,
        )
    except (BiliDownloadError, ValueError) as exc:
        raise click.ClickException(str(exc)) from exc
    for video in videos:
        click.echo(video.path)
        if video.danmaku_path:
            click.echo(video.danmaku_path)


@main.group("auth")
def auth() -> None:
    """Manage Bilibili QR code login cookies."""


@auth.command("login")
@click.option(
    "--tokens-dir",
    type=click.Path(file_okay=False),
    help="Token directory (default: $CHATARCH_HOME/tokens/ChatBili).",
)
@click.option(
    "--timeout",
    type=click.IntRange(min=10, max=300),
    default=180,
    show_default=True,
    help="Seconds to wait for QR confirmation.",
)
def auth_login(tokens_dir, timeout):
    """Sign in to Bilibili by scanning an official QR code."""
    import time
    from pathlib import Path

    from chatbili.auth import (
        BiliAuthError,
        default_cli_cookie_path,
        generate_qrcode,
        poll_qrcode,
        render_terminal_qr,
    )

    dest = default_cli_cookie_path(Path(tokens_dir).expanduser() if tokens_dir else None)
    try:
        qr = generate_qrcode()
    except BiliAuthError as exc:
        raise click.ClickException(str(exc)) from exc
    click.echo(render_terminal_qr(qr.url))
    click.echo(f"URL: {qr.url}")
    click.echo("请使用手机 B 站 App 扫码并在手机上确认登录…", err=True)

    deadline = time.monotonic() + timeout
    last_status = ""
    while time.monotonic() < deadline:
        time.sleep(2)
        try:
            res = poll_qrcode(qr.qrcode_key, cookie_path=dest)
        except BiliAuthError as exc:
            raise click.ClickException(str(exc)) from exc
        if res.status != last_status:
            last_status = res.status
            click.echo(res.message, err=True)
        if res.status == "confirmed":
            acc = res.account
            if acc and acc.logged_in:
                vip = f" ({acc.vip_label or '大会员'})" if acc.is_vip else ""
                click.echo(f"Logged in as {acc.uname or acc.mid} (UID {acc.mid}){vip}")
            else:
                click.echo("Logged in.")
            click.echo(f"Saved cookies (0600): {dest}")
            return
        if res.status in ("expired", "error"):
            raise click.ClickException(res.message)
    raise click.ClickException("Timed out waiting for QR code confirmation.")


@auth.command("status")
@click.option(
    "--tokens-dir",
    type=click.Path(file_okay=False),
    help="Token directory (default: $CHATARCH_HOME/tokens/ChatBili).",
)
@click.option("--json", "as_json", is_flag=True, help="Output JSON.")
def auth_status(tokens_dir, as_json):
    """Check current Bilibili login and VIP status."""
    import json
    from pathlib import Path

    from chatbili.auth import default_cli_cookie_path, inspect_account

    path = default_cli_cookie_path(Path(tokens_dir).expanduser() if tokens_dir else None)
    acc = inspect_account(path)
    if as_json:
        click.echo(json.dumps(acc.to_dict(), ensure_ascii=False, indent=2))
        return
    if not acc.logged_in:
        click.echo("Not logged in.")
        return
    vip = f" · {acc.vip_label or '大会员'}" if acc.is_vip else ""
    click.echo(f"{acc.uname or acc.mid} (UID {acc.mid}){vip}")


@auth.command("logout")
@click.option(
    "--tokens-dir",
    type=click.Path(file_okay=False),
    help="Token directory (default: $CHATARCH_HOME/tokens/ChatBili).",
)
def auth_logout(tokens_dir):
    """Delete stored Bilibili login cookies."""
    from pathlib import Path

    from chatbili.auth import BiliAuthError, clear_cookies, default_cli_cookie_path

    path = default_cli_cookie_path(Path(tokens_dir).expanduser() if tokens_dir else None)
    try:
        removed = clear_cookies(path)
    except BiliAuthError as exc:
        raise click.ClickException(str(exc)) from exc
    click.echo("Logged out." if removed else "No stored Bilibili cookies found.")


@main.command("serve")
@click.option("--host", default="127.0.0.1", show_default=True, help="Address to listen on.")
@click.option("--port", type=int, default=18097, show_default=True, help="Port to listen on.")
def serve(host, port):
    """Run the ChatBili website (needs the web extra)."""
    try:
        import uvicorn

        from chatbili.web.server import create_app
    except ImportError as exc:
        raise click.ClickException('Install the website first: pip install "ChatBili[web]"') from exc
    uvicorn.run(create_app(), host=host, port=port, proxy_headers=False)


def _open_leisure_store(home: str | None, user: str | None):
    from chatbili.web.leisure import default_home, resolve_user_id
    from chatbili.web.store import Store

    home_dir = default_home(home)
    home_dir.mkdir(parents=True, exist_ok=True)
    store = Store(home_dir / "chatbili.sqlite3")
    try:
        user_id = resolve_user_id(home_dir, user, store=store)
    except ValueError as exc:
        store.close()
        raise click.ClickException(str(exc)) from exc
    return store, user_id


@main.group("leisure")
def leisure() -> None:
    """Manage personal leisure recommendation candidate lists."""


@leisure.command("lists")
@click.option("--home", type=click.Path(file_okay=False), help="ChatBili home directory (default: $CHATBILI_HOME or ~/.chatarch/chatbili).")
@click.option("--user", help="Target ChatBili username or user_id (auto-detected if single user).")
@click.option("--json", "as_json", is_flag=True, help="Output JSON.")
def leisure_lists(home, user, as_json):
    """List leisure recommendation candidate lists."""
    import json

    store, user_id = _open_leisure_store(home, user)
    try:
        rows = store.pick_lists(user_id)
    finally:
        store.close()
    if as_json:
        click.echo(json.dumps(rows, ensure_ascii=False, indent=2))
        return
    if not rows:
        click.echo("No leisure candidate lists.")
        return
    for row in rows:
        c = row["counts"]
        temp = "temp" if row["temporary"] else "perm"
        click.echo(f"{row['id']}  [{temp}]  pending={c['pending']} picked={c['picked']} dismissed={c['dismissed']}  {row['title']}")


@leisure.command("create")
@click.argument("title")
@click.option("--id", "list_id", help="Custom list id (4-48 letters/digits/_/-).")
@click.option("--subtitle", default="", help="Short list description.")
@click.option("--permanent", is_flag=True, help="Mark list as non-temporary.")
@click.option("--home", type=click.Path(file_okay=False), help="ChatBili home directory.")
@click.option("--user", help="Target ChatBili username or user_id.")
def leisure_create(title, list_id, subtitle, permanent, home, user):
    """Create or update a leisure candidate list."""
    import re
    import secrets

    cid = (list_id or secrets.token_hex(8)).strip()
    if not re.fullmatch(r"[0-9A-Za-z_-]{4,48}", cid):
        raise click.ClickException("List id must be 4-48 characters of letters, digits, '_' or '-'.")
    store, user_id = _open_leisure_store(home, user)
    try:
        store.create_pick_list(user_id, cid, title.strip(), subtitle=subtitle.strip(), temporary=not permanent)
    finally:
        store.close()
    click.echo(cid)


@leisure.command("import")
@click.argument("list_id")
@click.argument("source", required=False, default="-")
@click.option("--title", help="Auto-create/update the list title if missing.")
@click.option("--subtitle", default="", help="List subtitle when auto-creating.")
@click.option("--tag", default="", help="Default tag applied to imported items.")
@click.option("--min-minutes", type=float, help="Skip videos shorter than this many minutes.")
@click.option("--max-minutes", type=float, help="Skip videos longer than this many minutes.")
@click.option("--home", type=click.Path(file_okay=False), help="ChatBili home directory.")
@click.option("--user", help="Target ChatBili username or user_id.")
@click.option("--json", "as_json", is_flag=True, help="Output JSON result.")
def leisure_import(list_id, source, title, subtitle, tag, min_minutes, max_minutes, home, user, as_json):
    """Batch-import BV ids, URLs, Markdown tables, or catalog JSON into a list."""
    import json
    from pathlib import Path
    import re
    import sys

    from chatbili.web.leisure import import_batch, parse_catalog_payload

    if not re.fullmatch(r"[0-9A-Za-z_-]{4,48}", list_id):
        raise click.ClickException("List id must be 4-48 characters of letters, digits, '_' or '-'.")
    if source == "-":
        raw = sys.stdin.read()
    elif Path(source).is_file():
        raw = Path(source).read_text(encoding="utf-8")
    else:
        raw = source

    meta, entries = parse_catalog_payload(raw, default_tag=tag)
    if not entries:
        raise click.ClickException("No BV ids or Bilibili video links found in input.")

    store, user_id = _open_leisure_store(home, user)
    try:
        existing = store.pick_list(user_id, list_id)
        resolved_title = (title or meta.get("title") or "").strip()
        resolved_sub = (subtitle or meta.get("subtitle") or "").strip()
        if existing is None:
            if not resolved_title:
                raise click.ClickException(f"List {list_id!r} does not exist; pass --title or include title in catalog JSON.")
            store.create_pick_list(
                user_id, list_id, resolved_title,
                subtitle=resolved_sub,
                kind=str(meta.get("kind") or "leisure"),
                temporary=bool(meta.get("temporary", True)),
            )
        elif title or subtitle:
            store.create_pick_list(
                user_id, list_id, resolved_title or existing["title"],
                subtitle=resolved_sub or (existing["subtitle"] or ""),
                kind=existing["kind"] or "leisure",
                temporary=bool(existing["temporary"]),
            )
        min_sec = int(min_minutes * 60) if min_minutes is not None else None
        max_sec = int(max_minutes * 60) if max_minutes is not None else None
        result = import_batch(store, user_id, list_id, entries, min_duration=min_sec, max_duration=max_sec)
    finally:
        store.close()

    if as_json:
        click.echo(json.dumps(result.to_dict(), ensure_ascii=False, indent=2))
    else:
        click.echo(f"added={len(result.added)} skipped={len(result.skipped)} errors={len(result.errors)}")
        for err in result.errors:
            click.echo(f"ERROR {err['target']}: {err['error']}", err=True)


@leisure.command("export")
@click.argument("list_id")
@click.option("--status", type=click.Choice(["all", "pending", "picked", "dismissed"]), default="all", show_default=True, help="Filter exported items by status.")
@click.option("--format", "fmt", type=click.Choice(["json", "text"]), default="json", show_default=True, help="Output format.")
@click.option("-o", "--output", "output_path", type=click.Path(dir_okay=False), help="Write output to a file instead of stdout.")
@click.option("--home", type=click.Path(file_okay=False), help="ChatBili home directory.")
@click.option("--user", help="Target ChatBili username or user_id.")
def leisure_export(list_id, status, fmt, output_path, home, user):
    """Export a leisure candidate list with BV ids and screening statuses."""
    import json
    from pathlib import Path

    from chatbili.web.leisure import export_list, format_list_text

    store, user_id = _open_leisure_store(home, user)
    try:
        try:
            exported = export_list(store, user_id, list_id, status=status)
        except KeyError as exc:
            raise click.ClickException(f"List not found: {list_id}") from exc
    finally:
        store.close()

    rendered = json.dumps(exported, ensure_ascii=False, indent=2) if fmt == "json" else format_list_text(exported)
    if output_path:
        Path(output_path).write_text(rendered + "\n", encoding="utf-8")
    else:
        click.echo(rendered)


@leisure.command("delete")
@click.argument("list_id")
@click.option("--home", type=click.Path(file_okay=False), help="ChatBili home directory.")
@click.option("--user", help="Target ChatBili username or user_id.")
def leisure_delete(list_id, home, user):
    """Delete a leisure candidate list (keeps videos already saved)."""
    store, user_id = _open_leisure_store(home, user)
    try:
        removed = store.delete_pick_list(user_id, list_id)
    finally:
        store.close()
    if not removed:
        raise click.ClickException(f"List not found: {list_id}")
    click.echo(f"deleted {list_id}")


if __name__ == "__main__":
    main()
