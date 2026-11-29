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


def _show_answer(answer, streamed: bool) -> None:
    from jarvis.answer import short_label

    if not streamed:
        console.print(f"\n[bold]{answer.text}[/]")
    if answer.sources:
        console.print()
        for s in answer.sources:
            cited = s.number in answer.cited
            where = s.hit.rel + (f" · p{s.hit.page}" if s.hit.page else "")
            style = "" if cited else "dim"
            label = short_label(s.label)
            console.print(f"[{style}][{s.number}] {s.hit.title} [cyan]{where}[/cyan] [italic]{label}[/italic][/{style}]" if style
                          else f"[{s.number}] {s.hit.title} [cyan]{where}[/cyan] [italic]{label}[/italic]")
    t = answer.seconds
    console.print(f"[dim]plan {t.get('plan', 0):.2f}s · search {t.get('search', 0):.2f}s · think {t.get('think', 0):.2f}s"
                  + (f" · filters: {answer.plan.where()}" if answer.plan and answer.plan.where() else "") + "[/dim]")


@app.command()
def ask(question: str, root: Optional[str] = typer.Option(None)) -> None:
    """Ask one question; get a short answer with numbered sources."""
    from jarvis.answer import ask as run_ask

    settings = load_settings(root)
    console.print()
    answer = run_ask(settings, question, on_token=lambda piece: console.print(piece, end="", style="bold", markup=False, highlight=False))
    console.print()
    _show_answer(answer, streamed=True)


@app.command()
def chat(root: Optional[str] = typer.Option(None)) -> None:
    """A conversation: follow-ups remember the last few turns. 'open 2', 'open it', 'show 3 in finder', 'quit'."""
    from jarvis.actions import open_file, parse_open
    from jarvis.answer import ask as run_ask
    from jarvis.index.store import Store

    settings = load_settings(root)
    store = Store(settings.data_dir)
    history: list[dict] = []
    last = None
    console.print("[bold]Jarvis[/] at your service. Ask about anything in "
                  f"{settings.root}. Type 'open 2', 'open it', 'show 1 in finder', or 'quit'.\n")
    while True:
        try:
            question = console.input("[bold cyan]you ›[/] ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if not question:
            continue
        if question.lower() in {"quit", "exit", "bye", "goodbye"}:
            console.print("Very good. I shall be here.")
            break
        command = parse_open(question)
        if command is not None:
            number, reveal = command
            if not last or not last.sources:
                console.print("There is nothing to open yet; ask me something first.")
                continue
            if number is None:
                number = (last.cited or [1])[0]
            if number == -1:
                number = len(last.sources)
            source = next((s for s in last.sources if s.number == number), None)
            if source is None:
                console.print(f"There is no source {number}; I gave you {len(last.sources)}.")
                continue
            receipt = open_file(settings, source.hit.rel, reveal=reveal)
            console.print(receipt.message if receipt.ok else f"[red]{receipt.message}[/]")
            continue
        console.print("[bold]jarvis ›[/] ", end="")
        last = run_ask(settings, question, history=history, store=store,
                       on_token=lambda piece: console.print(piece, end="", style="bold", markup=False, highlight=False))
        console.print()
        _show_answer(last, streamed=True)
        console.print()
        history += [{"role": "user", "content": last.plan.standalone if last.plan else question},
                    {"role": "assistant", "content": last.text}]


versions_app = typer.Typer(no_args_is_help=True, help="Find superseded versions and choose canonical documents (plan.md 6c).")
app.add_typer(versions_app, name="versions")


@versions_app.command("scan")
def versions_scan(
    root: Optional[str] = typer.Option(None),
    notes: bool = typer.Option(True, "--notes/--no-notes", help="Summarise what changed between versions (local brain; cached)."),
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
def evaluate(
    k: int = typer.Option(5, help="Count a hit if found in the top k."),
    planner: bool = typer.Option(True, "--planner/--no-planner", help="Rewrite questions into searches with the local brain."),
    answers: bool = typer.Option(False, "--answers", help="Also answer each question and mark it against its required facts."),
    only: Optional[str] = typer.Option(None, help="Only this question id (answers mode)."),
    repeat: int = typer.Option(1, help="Answer each question N times and report pass rates (answers vary run to run)."),
    root: Optional[str] = typer.Option(None),
) -> None:
    """Score retrieval (and optionally answers) against eval/golden.yaml."""
    from jarvis.evaluate import run_answer_eval, run_eval

    settings = load_settings(root)
    if answers and repeat > 1:
        from collections import defaultdict

        runs = [run_answer_eval(settings, only=only) for _ in range(repeat)]
        rate, missing = defaultdict(int), defaultdict(set)
        for results in runs:
            for r in results:
                rate[r.id] += r.passed
                missing[r.id] |= set(r.missing) | set(r.violations)
        for qid, n in rate.items():
            mark = "[green]✔[/]" if n == repeat else ("[yellow]~[/]" if n else "[red]✘[/]")
            console.print(f"{mark} {qid:<28} {n}/{repeat}")
            if n < repeat:
                for m in sorted(missing[qid]):
                    console.print(f"    [dim]{m}[/]")
        per_run = [sum(r.passed for r in results) for results in runs]
        console.print(f"\n[bold]core facts correct per run: {per_run} of {len(runs[0])}[/]  ·  "
                      f"always right: {sum(n == repeat for n in rate.values())}  ·  sometimes: {sum(0 < n < repeat for n in rate.values())}  ·  never: {sum(n == 0 for n in rate.values())}")
        return
    if answers:
        results = run_answer_eval(settings, only=only)
        for r in results:
            console.print(f"{'[green]✔[/]' if r.passed else '[red]✘[/]'} {r.id:<28} {r.seconds:.1f}s")
            for m in r.missing:
                console.print(f"    [yellow]missing:[/] {m}")
            for v in r.violations:
                console.print(f"    [red]forbidden:[/] {v}")
            for d in r.details_missing:
                console.print(f"    [dim]detail not mentioned: {d}[/]")
            if not r.passed or only:
                console.print(f"    [dim]{r.answer}[/]")
        passed = sum(r.passed for r in results)
        found, total = sum(r.details_found for r in results), sum(r.details_total for r in results)
        console.print(f"\n[bold]core facts correct: {passed}/{len(results)}[/]  ·  details mentioned: {found}/{total}"
                      f"  ·  mean {sum(r.seconds for r in results) / max(1, len(results)):.1f}s per question")
        return
        console.print(f"\n[bold]answers correct: {passed}/{len(results)}[/]  ·  mean {sum(r.seconds for r in results) / max(1, len(results)):.1f}s per question")
        return
    results = run_eval(settings, k=k, use_planner=planner)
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
