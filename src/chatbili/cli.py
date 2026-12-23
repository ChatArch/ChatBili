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
    fields=(CommandField("target", prompt="BV id or video link", required=True),),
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
@add_interactive_option
def download(
    target, output_dir, page, quality, audio_only, danmaku, cookies_from_browser, interactive
):
    """Download a Bilibili video by BV id, av id, or link."""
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
        )
    except (BiliDownloadError, ValueError) as exc:
        raise click.ClickException(str(exc)) from exc
    for video in videos:
        click.echo(video.path)
        if video.danmaku_path:
            click.echo(video.danmaku_path)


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


if __name__ == "__main__":
    main()
