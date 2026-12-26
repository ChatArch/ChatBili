import click
from click.testing import CliRunner

from chatbili import __version__
from chatbili.cli import main


def test_version_option_reports_package_version():
    result = CliRunner().invoke(main, ["--version"])

    assert result.exit_code == 0
    assert f"chatbili, version {__version__}" in result.output


def _add_signature_command(monkeypatch):
    @click.command("inspect")
    @click.argument("item")
    @click.option("--format", "output_format", default="text", help="Output format.")
    def inspect_item(item, output_format):
        """Inspect an item."""

    monkeypatch.setitem(main.commands, "inspect", inspect_item)


def test_tree_option_prints_registered_cli_tree_with_signatures(monkeypatch):
    _add_signature_command(monkeypatch)
    result = CliRunner().invoke(main, ["--tree"])

    assert result.exit_code == 0, result.output
    assert result.output == (
        "chatbili\n"
        "├── --help  # Show this message and exit.\n"
        "├── --version  # Show the version and exit.\n"
        "├── --tree  # Print the registered CLI tree and exit.\n"
        "├── --tree-brief  # Print the registered CLI tree without parameter signatures and exit.\n"
        "├── auth  # Manage Bilibili QR code login cookies.\n"
        "│   ├── login [--tokens-dir TOKENS-DIR] [--timeout TIMEOUT]"
        "  # Sign in to Bilibili by scanning an official QR code.\n"
        "│   ├── logout [--tokens-dir TOKENS-DIR]  # Delete stored Bilibili login cookies.\n"
        "│   └── status [--tokens-dir TOKENS-DIR] [--json]  # Check current Bilibili login and VIP status.\n"
        "├── download [TARGET] [--output-dir OUTPUT-DIR] [--page PAGE] [--quality QUALITY]"
        " [--audio-only] [--danmaku] [--cookies-from-browser COOKIES-FROM-BROWSER]"
        " [--cookies COOKIES] [--threads THREADS] [--engine ENGINE]"
        " [--interactive]  # Download a Bilibili video or bangumi by BV/av/ep/ss/md id or link.\n"
        "├── inspect <ITEM> [--format OUTPUT-FORMAT]  # Inspect an item.\n"
        "├── leisure  # Manage personal leisure recommendation candidate lists.\n"
        "│   ├── create <TITLE> [--id LIST-ID] [--subtitle SUBTITLE] [--permanent] [--home HOME] [--user USER]"
        "  # Create or update a leisure candidate list.\n"
        "│   ├── delete <LIST-ID> [--home HOME] [--user USER]"
        "  # Delete a leisure candidate list (keeps videos already saved).\n"
        "│   ├── export <LIST-ID> [--status STATUS] [--format FMT] [--output OUTPUT-PATH] [--home HOME] [--user USER]"
        "  # Export a leisure candidate list with BV ids and screening statuses.\n"
        "│   ├── import <LIST-ID> [SOURCE] [--title TITLE] [--subtitle SUBTITLE] [--tag TAG]"
        " [--min-minutes MIN-MINUTES] [--max-minutes MAX-MINUTES] [--home HOME] [--user USER] [--json]"
        "  # Batch-import BV ids, URLs, Markdown tables, or catalog JSON into a list.\n"
        "│   └── lists [--home HOME] [--user USER] [--json]"
        "  # List leisure recommendation candidate lists.\n"
        "└── serve [--host HOST] [--port PORT]  # Run the ChatBili website (needs the web extra).\n"
    )


def test_tree_brief_omits_signatures_but_keeps_commands_and_descriptions(monkeypatch):
    _add_signature_command(monkeypatch)
    result = CliRunner().invoke(main, ["--tree-brief"])

    assert result.exit_code == 0, result.output
    assert result.output == (
        "chatbili\n"
        "├── --help  # Show this message and exit.\n"
        "├── --version  # Show the version and exit.\n"
        "├── --tree  # Print the registered CLI tree and exit.\n"
        "├── --tree-brief  # Print the registered CLI tree without parameter signatures and exit.\n"
        "├── auth  # Manage Bilibili QR code login cookies.\n"
        "│   ├── login  # Sign in to Bilibili by scanning an official QR code.\n"
        "│   ├── logout  # Delete stored Bilibili login cookies.\n"
        "│   └── status  # Check current Bilibili login and VIP status.\n"
        "├── download  # Download a Bilibili video or bangumi by BV/av/ep/ss/md id or link.\n"
        "├── inspect  # Inspect an item.\n"
        "├── leisure  # Manage personal leisure recommendation candidate lists.\n"
        "│   ├── create  # Create or update a leisure candidate list.\n"
        "│   ├── delete  # Delete a leisure candidate list (keeps videos already saved).\n"
        "│   ├── export  # Export a leisure candidate list with BV ids and screening statuses.\n"
        "│   ├── import  # Batch-import BV ids, URLs, Markdown tables, or catalog JSON into a list.\n"
        "│   └── lists  # List leisure recommendation candidate lists.\n"
        "└── serve  # Run the ChatBili website (needs the web extra).\n"
    )
