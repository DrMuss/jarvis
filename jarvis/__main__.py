"""Jarvis command line.

    uv run jarvis index                 # index the whole folder (incremental)
    uv run jarvis index --subdir Legal-and-Terms
    uv run jarvis status                # what is in the index
    uv run jarvis search "how do SPRs work"
"""

from __future__ import annotations

import json
import sqlite3
from typing import Optional

import typer
from rich.console import Console
from rich.table import Table

from jarvis.config import load_settings
from jarvis.ingest.walker import ForbiddenFolderError

app = typer.Typer(add_completion=False, no_args_is_help=True, help="Jarvis: a local second brain for a company folder.")
console = Console()


@app.command()
def index(
    root: Optional[str] = typer.Option(None, help="Folder to index (default: JARVIS_ROOT or ~/silvatree)."),
    subdir: Optional[str] = typer.Option(None, help="Only index this sub-folder (relative to root)."),
    limit: Optional[int] = typer.Option(None, help="Only the first N files (for testing)."),
    no_cards: bool = typer.Option(False, "--no-cards", help="Don't write library cards into the folder."),
) -> None:
    """Build or update the search index."""
    from jarvis.index.indexer import run_index

    settings = load_settings(root)
    console.print(f"[bold]Indexing[/] {settings.root}{'/' + subdir if subdir else ''}")
    console.print(f"  index: {settings.data_dir}")
    try:
        report = run_index(settings, subdir=subdir, limit=limit, write_cards=not no_cards)
    except ForbiddenFolderError as exc:
        console.print(f"[red bold]Refused:[/] {exc}")
        raise typer.Exit(2)
    _print_report(report)


@app.command()
def status(root: Optional[str] = typer.Option(None)) -> None:
    """Show what is in the index."""
    from jarvis.index.store import Store

    settings = load_settings(root)
    store = Store(settings.data_dir)
    table = Table(title=f"Index for {settings.root}", show_header=False)
    for key, value in store.stats().items():
        table.add_row(key.replace("_", " "), f"{value:,}")
    console.print(table)
    report = settings.data_dir / "last-index-report.json"
    if report.exists():
        data = json.loads(report.read_text())
        console.print(f"Last run: scope '{data['scope']}', {data['seconds']}s")


@app.command()
def search(query: str, k: int = typer.Option(8, help="Number of results."), root: Optional[str] = typer.Option(None)) -> None:
    """Search the index (raw results, no answer)."""
    from jarvis.search.retrieve import search as run_search

    settings = load_settings(root)
    for i, hit in enumerate(run_search(settings, query, k), start=1):
        where = hit.rel + (f" · p{hit.page}" if hit.page else "") + (f" · {hit.heading}" if hit.heading else "")
        label = f" [dim]({hit.era or '-'}/{hit.authority})[/]" if hit.authority else ""
        console.print(f"[bold]{i}.[/] {hit.title}{label}\n   [cyan]{where}[/]\n   {hit.text[:220].replace(chr(10), ' ')}…\n")


def _print_report(report) -> None:
    table = Table(title=f"Index run · {report.seconds}s", show_header=False)
    rows = [
        ("files seen", report.files_seen),
        ("  documents (text)", report.by_kind.get("content", 0)),
        ("  name-only (images etc.)", report.by_kind.get("name_only", 0)),
        ("  skipped", report.by_kind.get("skip", 0)),
        ("documents parsed now", report.docs_parsed),
        ("documents from card cache", report.docs_from_card_cache),
        ("documents unchanged", report.docs_unchanged),
        ("originals with a Markdown twin", report.twins),
        ("exact-duplicate groups", report.duplicate_groups),
        ("redundant copies", report.redundant_copies),
        ("chunks written", report.chunks_written),
        ("documents removed", report.docs_removed),
        ("failed", len(report.failed)),
        ("need OCR (scanned)", len(report.needs_ocr)),
        ("truncated (very large)", len(report.truncated)),
    ]
    for key, value in rows:
        table.add_row(key, f"{value:,}")
    console.print(table)
    if report.skipped:
        console.print("[bold]Skipped by reason:[/] " + ", ".join(f"{r} {n}" for r, n in report.skipped.most_common()))
    if report.credential_skips:
        console.print(f"[yellow]Credential safety net skipped {len(report.credential_skips)}:[/] " + ", ".join(report.credential_skips[:10]))
    for rel, error in report.failed[:15]:
        console.print(f"[red]failed[/] {rel}: {error}")
    if len(report.failed) > 15:
        console.print(f"… {len(report.failed) - 15} more in last-index-report.json")


if __name__ == "__main__":
    app()
