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
        if hit.status:
            label += f" [{'green' if hit.status == 'canonical' else 'yellow'}]{hit.status}[/]"
            if hit.superseded_by:
                label += f" [dim]→ {hit.superseded_by}[/]"
        console.print(f"[bold]{i}.[/] {hit.title}{label}\n   [cyan]{where}[/]\n   {hit.text[:220].replace(chr(10), ' ')}…\n")


versions_app = typer.Typer(no_args_is_help=True, help="Find superseded versions and choose canonical documents (plan.md 6c).")
app.add_typer(versions_app, name="versions")


@versions_app.command("scan")
def versions_scan(
    root: Optional[str] = typer.Option(None),
    notes: bool = typer.Option(False, "--notes", help="Summarise what changed between versions (local brain; cached)."),
    all_notes: bool = typer.Option(False, "--all-notes", help="Change notes for every chain, not just key documents."),
) -> None:
    """Read-only: propose a canonical document for each group of versions."""
    from jarvis.versions.scan import run_scan, write_proposal, summarise_copies
    from jarvis.index.store import Store

    settings = load_settings(root)
    with console.status("Comparing documents"):
        families, yaml_path, md_path = run_scan(settings)
    if notes or all_notes:
        from jarvis.versions.notes import add_change_notes

        with console.status("Summarising changes between versions with the local brain"):
            n = add_change_notes(settings, families, key_only=not all_notes)
        write_proposal(settings, families, summarise_copies(Store(settings.data_dir)))
        console.print(f"Change notes: {n} version pairs summarised (cached for next time)")
    chains = sum(f.kind == "version-chain" for f in families)
    by_conf = {c: sum(f.confidence == c for f in families) for c in ("high", "medium", "low")}
    console.print(f"[bold]{len(families)} families[/]: {chains} version chains, {len(families) - chains} near-copy groups")
    console.print(f"confidence: high {by_conf['high']} · medium {by_conf['medium']} · low {by_conf['low']}")
    console.print(f"Review: {md_path}\nEdit actions in: {yaml_path}\nNothing was moved or changed.")


@versions_app.command("accept")
def versions_accept(root: Optional[str] = typer.Option(None)) -> None:
    """Write the registry from the actions in proposal.yaml (no files are moved)."""
    from jarvis.versions.registry import accept, registry_path

    settings = load_settings(root)
    counts = accept(settings)
    console.print(f"Registry written: {registry_path(settings)}")
    console.print(", ".join(f"{k.replace('_', ' ')} {v}" for k, v in counts.items()))


@versions_app.command("apply")
def versions_apply(
    family: str = typer.Argument(..., help="Family id from the proposal (e.g. 969c8aee1c)."),
    dry_run: bool = typer.Option(True, "--dry-run/--yes", help="Show the moves (default). Pass --yes to move files."),
    root: Optional[str] = typer.Option(None),
) -> None:
    """Move one family's superseded files into _superseded/ folders (reversible)."""
    from jarvis.versions.apply import apply as do_apply, plan_family, time_machine_warning

    settings = load_settings(root)
    plan = plan_family(settings, family)
    console.print(f"[bold]{plan.subject}[/]  current: {plan.canonical}")
    for m in plan.moves:
        console.print(f"  move  {m.src}\n     →  {m.dst}")
    for rel, reason in plan.skipped:
        console.print(f"  [yellow]skip[/]  {rel} ({reason})")
    for suggestion in plan.git_suggestions:
        console.print(f"  [cyan]in a git repo, not moved; suggestion:[/] {suggestion}")
    if not plan.moves:
        console.print("Nothing to move.")
        return
    if dry_run:
        console.print(f"\nDry run: nothing moved. To move these {len(plan.moves)} files: uv run jarvis versions apply {family} --yes")
        return
    warning = time_machine_warning()
    if warning:
        console.print(f"[yellow]{warning}[/]")
    manifest = do_apply(settings, plan)
    console.print(f"Moved {len(plan.moves)} files. Undo with: uv run jarvis versions undo {manifest}\nThen run: uv run jarvis index")


@versions_app.command("undo")
def versions_undo(manifest: str, root: Optional[str] = typer.Option(None)) -> None:
    """Put back every file moved by one apply run."""
    from jarvis.versions.apply import undo

    settings = load_settings(root)
    console.print(f"Restored {undo(settings, manifest)} files. Then run: uv run jarvis index")


@app.command("eval")
def evaluate(k: int = typer.Option(5, help="Count a hit if found in the top k."), root: Optional[str] = typer.Option(None)) -> None:
    """Score retrieval against eval/golden.yaml."""
    from jarvis.evaluate import run_eval

    settings = load_settings(root)
    results = run_eval(settings, k=k)
    for r in results:
        mark = "[green]✔[/]" if r.hit else "[red]✘[/]"
        extra = "" if r.canonical_first is None else (" [green]canonical first[/]" if r.canonical_first else " [yellow]older version first[/]")
        console.print(f"{mark} {r.id:<28} rank {r.rank or '-':<2} {r.seconds:.2f}s{extra}  [dim]{' | '.join(p.split('/')[-1][:30] for p in r.top[:3])}[/]")
    hits = sum(r.hit for r in results)
    console.print(f"\n[bold]retrieval hit@{k}: {hits}/{len(results)}[/]")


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
