"""``jarvis memory`` — memory management subcommands."""

from __future__ import annotations

import time
from pathlib import Path

import click
from rich.console import Console
from rich.markup import escape
from rich.progress import track
from rich.table import Table

from openjarvis.core.config import load_config
from openjarvis.core.registry import MemoryRegistry
from openjarvis.memory.store import classify_document_trust
from openjarvis.tools.storage.chunking import ChunkConfig
from openjarvis.tools.storage.ingest import ingest_path
from openjarvis.tools.storage.lifecycle import document_age_label


def _get_backend(backend_key: str | None = None):
    """Instantiate the configured (or overridden) memory backend."""
    config = load_config()
    key = backend_key or config.memory.default_backend

    # Ensure backends are registered
    import openjarvis.tools.storage  # noqa: F401

    if not MemoryRegistry.contains(key):
        raise click.ClickException(
            f"Memory backend '{key}' not found. "
            f"Available: {', '.join(MemoryRegistry.keys())}"
        )

    if key == "sqlite":
        return MemoryRegistry.create(key, db_path=config.memory.db_path)
    return MemoryRegistry.create(key)


@click.group()
def memory() -> None:
    """Manage the memory store."""


@memory.command()
@click.argument("path")
@click.option(
    "--backend",
    "-b",
    default=None,
    help="Override the default memory backend.",
)
@click.option(
    "--chunk-size",
    default=512,
    type=click.IntRange(min=1),
    help="Chunk size in tokens.",
)
@click.option(
    "--chunk-overlap",
    default=64,
    type=click.IntRange(min=0),
    help="Overlap between chunks in tokens.",
)
def index(
    path: str,
    backend: str | None,
    chunk_size: int,
    chunk_overlap: int,
) -> None:
    """Index documents from a file or directory."""
    console = Console(stderr=True)
    target = Path(path)

    if not target.exists():
        console.print(f"[red]Path not found:[/red] {path}")
        raise SystemExit(1)

    t0 = time.time()
    cfg = ChunkConfig(
        chunk_size=chunk_size,
        chunk_overlap=chunk_overlap,
    )

    console.print(f"[cyan]Indexing[/cyan] {path} ...")
    chunks = ingest_path(target, config=cfg)

    if not chunks:
        console.print("[yellow]No indexable content found.[/yellow]")
        return

    mem = _get_backend(backend)
    try:
        replace_source = getattr(mem, "replace_source", None)
        if callable(replace_source):
            documents_by_source = {}
            for chunk in chunks:
                documents_by_source.setdefault(chunk.source, []).append(
                    (
                        chunk.content,
                        {
                            "offset": chunk.offset,
                            "index": chunk.index,
                            # Recall filters out documents without a trust tier
                            # (strict paths pass allow_legacy=False), so an
                            # untagged chunk is write-only: stored and paid for,
                            # never retrieved. Classify it exactly as the tool
                            # write path does.
                            "trust": classify_document_trust(chunk.content),
                        },
                    )
                )
            for source, documents in track(
                documents_by_source.items(),
                description="Replacing sources...",
                console=console,
            ):
                replace_source(source, documents)
        else:
            for chunk in track(
                chunks,
                description="Storing chunks...",
                console=console,
            ):
                mem.store(
                    chunk.content,
                    source=chunk.source,
                    metadata={
                        "offset": chunk.offset,
                        "index": chunk.index,
                        "trust": classify_document_trust(chunk.content),
                    },
                )
    finally:
        if hasattr(mem, "close"):
            mem.close()

    elapsed = time.time() - t0
    sources = {c.source for c in chunks}
    console.print(
        f"[green]Indexed {len(chunks)} chunks "
        f"from {len(sources)} file(s) "
        f"in {elapsed:.1f}s.[/green]"
    )


@memory.command()
@click.argument("query", nargs=-1, required=True)
@click.option(
    "--top-k",
    "-k",
    default=5,
    type=int,
    help="Number of results to return.",
)
@click.option(
    "--backend",
    "-b",
    default=None,
    help="Override the default memory backend.",
)
def search(
    query: tuple[str, ...],
    top_k: int,
    backend: str | None,
) -> None:
    """Search the memory store."""
    console = Console()
    query_text = " ".join(query)

    mem = _get_backend(backend)
    try:
        results = mem.retrieve(query_text, top_k=top_k)
    finally:
        if hasattr(mem, "close"):
            mem.close()

    if not results:
        console.print("[yellow]No results found.[/yellow]")
        return

    # The title and every cell carry captured text (the query the user typed and
    # document content). Rich deletes anything that parses as a style tag —
    # measured on this host that includes almost every `[word]` — so both are
    # escaped; otherwise a stored note or a query like "[todo] list" would lose
    # its bracketed part silently.
    table = Table(title=escape(f"Search: {query_text}"))
    table.add_column("#", style="dim", width=3)
    table.add_column("Score", width=8)
    table.add_column("Source", style="cyan")
    table.add_column("Content")

    for i, r in enumerate(results, 1):
        # Truncate content for display
        preview = r.content[:200]
        if len(r.content) > 200:
            preview += "..."
        table.add_row(
            str(i),
            f"{r.score:.4f}",
            escape(r.source or "-"),
            escape(preview),
        )

    console.print(table)


def _get_fact_store():
    """Instantiate the automatic-memory fact store from config."""
    from openjarvis.memory.store import create_fact_store

    config = load_config()
    mem = config.memory
    return create_fact_store(
        getattr(mem, "backend", "local"),
        path=getattr(mem, "facts_path", "~/.openjarvis/memory_facts.jsonl"),
        max_facts=getattr(mem, "max_facts", 1000),
    )


def _age_label(created_at: float) -> str:
    """Human age for a fact, or ``"?"`` when the timestamp is unknown.

    Facts written before timestamps existed have ``created_at == 0.0``. They are
    shown as unknown rather than as "very old", because expiry treats them the
    same way: unknown age is never expired.
    """
    if not created_at or created_at <= 0:
        return "?"
    days = (time.time() - created_at) / 86400.0
    if days < 0:
        # Clock skew (a fact stamped in the future) is a data problem worth
        # surfacing instead of printing a negative age.
        return "future?"
    if days < 1:
        return "<1d"
    return f"{int(days)}d"


@memory.command(name="list")
@click.option(
    "--user",
    "user_id",
    default="",
    help="Only show global facts plus facts scoped to this user.",
)
def list_facts(user_id: str) -> None:
    """List durable facts captured by the automatic memory service."""
    console = Console()

    from openjarvis.memory.store import user_in_scope

    store = _get_fact_store()
    facts = store.list()
    if (user_id or "").strip():
        facts = [fact for fact in facts if user_in_scope(fact, user_id)]
    if not facts:
        console.print("[yellow]No memory facts stored yet.[/yellow]")
        return

    table = Table(title=f"Memory Facts ({len(facts)})")
    table.add_column("#", style="dim", width=4)
    table.add_column("Fact")
    table.add_column("Project", style="magenta")
    table.add_column("Kind", style="dim")
    table.add_column("Source", style="cyan")
    table.add_column("Trust")
    table.add_column("State", style="dim")
    table.add_column("Age", style="dim", width=7)
    any_quarantined = False
    for i, fact in enumerate(facts, 1):
        quarantined = not fact.trusted_for_recall
        any_quarantined = any_quarantined or quarantined
        trust_disp = (
            "[red]⚠ quarantined[/red]"
            if quarantined
            else f"[green]{fact.trust or 'legacy'}[/green]"
        )
        # Every row states its scope and state, because "why is this fact not in
        # my prompt?" is answered by exactly those two columns: another project
        # owns it, or it is awaiting a decision / was replaced.
        scope_label = fact.project or "global"
        if getattr(fact, "user_id", ""):
            scope_label = f"{scope_label} @ {fact.user_id}"
        table.add_row(
            str(i),
            escape(fact.text),
            escape(scope_label),
            escape(fact.kind or "fact"),
            fact.source or "-",
            trust_disp,
            escape(fact.status or "active"),
            _age_label(fact.created_at),
        )
    console.print(table)
    if any_quarantined:
        console.print(
            "[red]⚠ quarantined[/red] facts are retained for audit but excluded "
            "from model recall because they may contain hostile input. Review "
            "one and run [bold]jarvis memory trust <#>[/bold] to allow recall."
        )


@memory.command()
@click.argument("query")
@click.option(
    "--dry-run",
    is_flag=True,
    default=False,
    help="Show what would be removed without removing it.",
)
@click.option(
    "--yes",
    "-y",
    is_flag=True,
    default=False,
    help="Skip the confirmation prompt.",
)
def forget(query: str, dry_run: bool, yes: bool) -> None:
    """Remove facts whose text contains QUERY (case-insensitive).

    This is the human-initiated erasure path ("forget where I used to live").
    It is deliberately not exposed as an agent tool: a model must not be able to
    delete the user's durable memory.
    """
    console = Console()

    if not query.strip():
        console.print("[red]QUERY cannot be empty.[/red]")
        raise SystemExit(2)

    store = _get_fact_store()
    try:
        matched = store.forget(query, dry_run=True)
    except (ValueError, NotImplementedError) as exc:
        console.print(f"[red]{exc}[/red]")
        raise SystemExit(1)

    if not matched:
        console.print("[yellow]No stored fact matches that query.[/yellow]")
        return

    console.print(
        f"[bold]{len(matched)}[/bold] fact(s) match "
        f"[cyan]{escape(query)}[/cyan]:"
    )
    for fact in matched:
        tier = fact.trust or "legacy"
        console.print(f"  [dim]{tier:11}[/dim] {escape(fact.text)}")

    if dry_run:
        console.print("[dim]Dry run: nothing removed.[/dim]")
        return

    if not yes and not click.confirm(f"Remove these {len(matched)} fact(s)?"):
        console.print("[dim]Aborted.[/dim]")
        return

    removed = store.forget(query)
    console.print(f"[green]Removed {len(removed)} memory fact(s).[/green]")


@memory.command()
@click.option(
    "--days",
    type=float,
    default=None,
    help="Expire auto facts older than this many days (default: [memory] ttl_days).",
)
@click.option(
    "--dry-run",
    is_flag=True,
    default=False,
    help="Show what would be expired without removing it.",
)
@click.option(
    "--yes",
    "-y",
    is_flag=True,
    default=False,
    help="Skip the confirmation prompt.",
)
def expire(days: float | None, dry_run: bool, yes: bool) -> None:
    """Remove `auto` facts older than the configured TTL.

    Only `auto` facts expire. `trusted` facts were vouched for by a person,
    `untrusted` ones are audit evidence, and a fact with no recorded timestamp
    counts as unknown age — none of them is ever removed here.
    """
    console = Console()

    store = _get_fact_store()
    if days is None:
        configured = float(getattr(load_config().memory, "ttl_days", 0.0) or 0.0)
        if configured <= 0:
            console.print(
                "[yellow]No TTL configured.[/yellow] Set "
                "[bold]\\[memory] ttl_days[/bold] or pass [bold]--days N[/bold]."
            )
            raise SystemExit(2)
        days = configured
    if days <= 0:
        console.print("[red]--days must be positive.[/red]")
        raise SystemExit(2)

    ttl_seconds = days * 86400.0
    try:
        doomed = store.expire(ttl_seconds=ttl_seconds, dry_run=True)
    except (ValueError, NotImplementedError) as exc:
        console.print(f"[red]{exc}[/red]")
        raise SystemExit(1)

    if not doomed:
        console.print(f"[yellow]No auto fact is older than {days:g} day(s).[/yellow]")
        return

    console.print(
        f"[bold]{len(doomed)}[/bold] auto fact(s) older than {days:g} day(s):"
    )
    for fact in doomed:
        console.print(f"  [dim]{_age_label(fact.created_at):>7}[/dim] {escape(fact.text)}")

    if dry_run:
        console.print("[dim]Dry run: nothing removed.[/dim]")
        return

    if not yes and not click.confirm(f"Remove these {len(doomed)} fact(s)?"):
        console.print("[dim]Aborted.[/dim]")
        return

    removed = store.expire(ttl_seconds=ttl_seconds)
    console.print(f"[green]Expired {len(removed)} memory fact(s).[/green]")


@memory.command(name="trust")
@click.argument("index", type=int)
def trust_fact(index: int) -> None:
    """Promote quarantined fact INDEX (as shown by `memory list`) to trusted.

    Only do this after reading the fact: a quarantined fact matched an
    injection pattern, and promoting it puts its text into future prompts.
    """
    console = Console()

    store = _get_fact_store()
    facts = store.list()
    if not 1 <= index <= len(facts):
        console.print(
            f"[red]No fact #{index}.[/red] "
            f"{len(facts)} fact(s) stored — see [bold]jarvis memory list[/bold]."
        )
        raise SystemExit(1)

    fact = facts[index - 1]
    if fact.trusted_for_recall:
        console.print(f"[yellow]Fact #{index} is already recallable.[/yellow]")
        return
    if not store.promote_reviewed(index - 1, fact.text):
        console.print(f"[red]Could not update fact #{index}.[/red]")
        raise SystemExit(1)
    console.print(f"[green]Fact #{index} is now trusted for recall:[/green]")
    console.print(f"  {fact.text}")


@memory.command()
@click.option(
    "--yes",
    "-y",
    is_flag=True,
    default=False,
    help="Skip the confirmation prompt.",
)
def clear(yes: bool) -> None:
    """Remove all durable facts captured by the automatic memory service."""
    console = Console()

    store = _get_fact_store()
    count = store.count()
    if count == 0:
        console.print("[yellow]No memory facts to clear.[/yellow]")
        return

    if not yes:
        if not click.confirm(f"Remove all {count} stored memory fact(s)?"):
            console.print("[dim]Aborted.[/dim]")
            return

    removed = store.clear()
    console.print(f"[green]Cleared {removed} memory fact(s).[/green]")


@memory.command()
@click.option(
    "--backend",
    "-b",
    default=None,
    help="Override the default memory backend.",
)
def stats(backend: str | None) -> None:
    """Show memory store statistics."""
    console = Console()

    mem = _get_backend(backend)
    try:
        count = 0
        if hasattr(mem, "count"):
            count = mem.count()

        table = Table(title="Memory Statistics")
        table.add_column("Property", style="cyan")
        table.add_column("Value")
        table.add_row("Backend", mem.backend_id)
        table.add_row("Documents", str(count))

        # Ageing/erasure is a backend capability, not a retrieval requirement.
        # Report it when available; otherwise stats stays exactly what it was.
        documents = None
        if hasattr(mem, "list_documents"):
            try:
                documents = mem.list_documents()
            except NotImplementedError:
                documents = None
            except Exception as exc:  # noqa: BLE001 - stats must still print
                table.add_row("Document ages", f"unavailable: {exc}")
                documents = None
        if documents is not None:
            known = [d.created_at for d in documents if d.created_at is not None]
            unknown = len(documents) - len(known)
            table.add_row("Unknown age", str(unknown))
            if known:
                table.add_row("Oldest document", document_age_label(min(known)))
                table.add_row("Newest document", document_age_label(max(known)))
            tiers: dict[str, int] = {}
            for document in documents:
                tier = document.trust or "legacy"
                tiers[tier] = tiers.get(tier, 0) + 1
            if tiers:
                table.add_row(
                    "Trust",
                    " / ".join(
                        f"{escape(tier)}: {n}" for tier, n in sorted(tiers.items())
                    ),
                )

        if hasattr(mem, "_db_path"):
            db_path = Path(mem._db_path)
            if db_path.exists():
                size_kb = db_path.stat().st_size / 1024
                table.add_row(
                    "Database size",
                    f"{size_kb:.1f} KB",
                )
            table.add_row("Database path", str(db_path))

        console.print(table)
    finally:
        if hasattr(mem, "close"):
            mem.close()


def _document_preview(content: str, width: int = 120) -> str:
    """One-line preview of stored content, safe for Rich."""
    text = " ".join(content.split())
    if len(text) > width:
        text = text[: width - 3] + "..."
    return escape(text)


@memory.command(name="documents")
@click.option(
    "--limit",
    "-n",
    type=click.IntRange(min=1),
    default=20,
    show_default=True,
    help="Maximum number of documents to show.",
)
@click.option(
    "--backend",
    "-b",
    default=None,
    help="Override the default memory backend.",
)
def documents(limit: int, backend: str | None) -> None:
    """List indexed documents with their trust tier and age.

    ``?`` means the stored timestamp could not be interpreted, so the document
    is treated as unknown age and is never aged out.
    """
    console = Console()

    mem = _get_backend(backend)
    try:
        try:
            listed = mem.list_documents(limit=limit)
            total = mem.count() if hasattr(mem, "count") else len(listed)
        except NotImplementedError as exc:
            console.print(f"[red]{exc}[/red]")
            raise SystemExit(1)

        if not listed:
            console.print("[yellow]No documents stored yet.[/yellow]")
            return

        table = Table(title=f"Documents ({len(listed)} of {total})")
        table.add_column("#", style="dim", width=4)
        table.add_column("Age", style="dim", width=7)
        table.add_column("Trust")
        table.add_column("Source", style="cyan")
        table.add_column("Content")
        for i, document in enumerate(listed, 1):
            table.add_row(
                str(i),
                document_age_label(document.created_at),
                escape(document.trust or "legacy"),
                escape(document.source or "-"),
                _document_preview(document.content),
            )
        console.print(table)
    finally:
        if hasattr(mem, "close"):
            mem.close()


@memory.command(name="forget-docs")
@click.argument("query")
@click.option(
    "--dry-run",
    is_flag=True,
    default=False,
    help="Show what would be removed without removing it.",
)
@click.option(
    "--yes",
    "-y",
    is_flag=True,
    default=False,
    help="Skip the confirmation prompt.",
)
@click.option(
    "--backend",
    "-b",
    default=None,
    help="Override the default memory backend.",
)
def forget_docs(query: str, dry_run: bool, yes: bool, backend: str | None) -> None:
    """Remove indexed documents whose content contains QUERY (case-insensitive).

    This is the human-initiated erasure path for document memory. It is
    deliberately not exposed as an agent tool: a model must not be able to
    delete the user's knowledge store. Erasure removes documents of any trust
    tier -- "forget this" is a user right, not a privilege of `auto`.
    """
    console = Console()

    if not query.strip():
        console.print("[red]QUERY cannot be empty.[/red]")
        raise SystemExit(2)

    mem = _get_backend(backend)
    try:
        try:
            matched = mem.forget_documents(query, dry_run=True)
        except (ValueError, NotImplementedError) as exc:
            console.print(f"[red]{exc}[/red]")
            raise SystemExit(1)

        if not matched:
            console.print("[yellow]No stored document matches that query.[/yellow]")
            return

        console.print(
            f"[bold]{len(matched)}[/bold] document chunk(s) match "
            f"[cyan]{escape(query)}[/cyan]:"
        )
        for document in matched:
            tier = escape(document.trust or "legacy")
            console.print(
                f"  [dim]{tier:11}[/dim] {_document_preview(document.content)}"
            )

        if dry_run:
            console.print("[dim]Dry run: nothing removed.[/dim]")
            return

        if not yes and not click.confirm(
            f"Remove these {len(matched)} document chunk(s)?"
        ):
            console.print("[dim]Aborted.[/dim]")
            return

        removed = mem.forget_documents(query)
        console.print(
            f"[green]Removed {len(removed)} document chunk(s).[/green]"
        )
    finally:
        if hasattr(mem, "close"):
            mem.close()


@memory.command(name="expire-docs")
@click.option(
    "--days",
    type=float,
    default=None,
    help=(
        "Expire auto documents older than this many days "
        "(default: [tools.storage] document_ttl_days)."
    ),
)
@click.option(
    "--dry-run",
    is_flag=True,
    default=False,
    help="Show what would be expired without removing it.",
)
@click.option(
    "--yes",
    "-y",
    is_flag=True,
    default=False,
    help="Skip the confirmation prompt.",
)
@click.option(
    "--backend",
    "-b",
    default=None,
    help="Override the default memory backend.",
)
def expire_docs(
    days: float | None,
    dry_run: bool,
    yes: bool,
    backend: str | None,
) -> None:
    """Remove `auto` document chunks older than the configured TTL.

    Only `auto` chunks expire. `trusted` chunks were vouched for by a person,
    `untrusted` ones are audit evidence, and a chunk whose stored timestamp
    cannot be interpreted counts as unknown age -- none of them is ever removed
    here.
    """
    console = Console()

    if days is None:
        configured = float(
            getattr(load_config().memory, "document_ttl_days", 0.0) or 0.0
        )
        if configured <= 0:
            console.print(
                "[yellow]No document TTL configured.[/yellow] Set "
                "[bold]\\[tools.storage] document_ttl_days[/bold] or pass "
                "[bold]--days N[/bold]."
            )
            raise SystemExit(2)
        days = configured
    if days <= 0:
        console.print("[red]--days must be positive.[/red]")
        raise SystemExit(2)

    ttl_seconds = days * 86400.0
    mem = _get_backend(backend)
    try:
        try:
            doomed = mem.expire_documents(ttl_seconds=ttl_seconds, dry_run=True)
        except (ValueError, NotImplementedError) as exc:
            console.print(f"[red]{exc}[/red]")
            raise SystemExit(1)

        if not doomed:
            console.print(
                f"[yellow]No auto document is older than {days:g} day(s).[/yellow]"
            )
            return

        console.print(
            f"[bold]{len(doomed)}[/bold] auto document chunk(s) older than "
            f"{days:g} day(s):"
        )
        for document in doomed:
            console.print(
                f"  [dim]{document_age_label(document.created_at):>7}[/dim] "
                f"{_document_preview(document.content)}"
            )

        if dry_run:
            console.print("[dim]Dry run: nothing removed.[/dim]")
            return

        if not yes and not click.confirm(
            f"Remove these {len(doomed)} document chunk(s)?"
        ):
            console.print("[dim]Aborted.[/dim]")
            return

        removed = mem.expire_documents(ttl_seconds=ttl_seconds)
        console.print(
            f"[green]Expired {len(removed)} document chunk(s).[/green]"
        )
    finally:
        if hasattr(mem, "close"):
            mem.close()


@memory.command(name="retag-docs")
@click.option(
    "--dry-run",
    is_flag=True,
    default=False,
    help="Show which chunks would be retagged without writing anything.",
)
@click.option(
    "--yes",
    "-y",
    is_flag=True,
    default=False,
    help="Skip the confirmation prompt.",
)
@click.option(
    "--backend",
    "-b",
    default=None,
    help="Override the default memory backend.",
)
def retag_docs(dry_run: bool, yes: bool, backend: str | None) -> None:
    """Backfill a trust tier on legacy document chunks.

    `memory index` used to store chunks with no trust tier, and strict recall
    drops untiered content, so those chunks were stored but never recalled.
    This re-scans each untiered chunk's text exactly as the writer would:
    scanner-clean text becomes `auto` (recallable), flagged text stays
    `untrusted` (quarantined). Existing tiers are never overwritten and content
    is not modified.
    """
    console = Console()

    mem = _get_backend(backend)
    try:
        try:
            before = mem.list_documents()
            pending = mem.retag_documents(dry_run=True)
        except NotImplementedError as exc:
            console.print(f"[red]{exc}[/red]")
            raise SystemExit(1)

        if not pending:
            console.print("[green]Every stored document already has a tier.[/green]")
            return

        legacy_total = sum(1 for document in before if not document.trust)
        skipped = max(0, legacy_total - len(pending))

        console.print(
            f"[bold]{len(pending)}[/bold] legacy document chunk(s) can be retagged:"
        )
        for document in pending:
            console.print(
                f"  [dim]{escape(document.trust):9}[/dim] "
                f"{_document_preview(document.content)}"
            )
        if skipped:
            console.print(
                f"[yellow]{skipped}[/yellow] legacy chunk(s) have unparseable "
                "metadata and will be left untouched."
            )

        if dry_run:
            console.print("[dim]Dry run: nothing written.[/dim]")
            return

        if not yes and not click.confirm(
            f"Write a trust tier for these {len(pending)} document chunk(s)?"
        ):
            console.print("[dim]Aborted.[/dim]")
            return

        written = mem.retag_documents()
        counts: dict[str, int] = {}
        for document in written:
            counts[document.trust] = counts.get(document.trust, 0) + 1
        summary = " / ".join(
            f"{escape(tier)}: {n}" for tier, n in sorted(counts.items())
        )
        console.print(
            f"[green]Retagged {len(written)} document chunk(s)[/green]"
            + (f" ({summary})" if summary else "")
            + "."
        )
    finally:
        if hasattr(mem, "close"):
            mem.close()



# ---------------------------------------------------------------------------
# Persistent intelligence: projects, scoped recall, conflicts, consolidation.
# ---------------------------------------------------------------------------


def _intelligence():
    """Build the memory intelligence facade from the configured fact store."""
    from openjarvis.memory.intelligence import MemoryIntelligence
    from openjarvis.memory.projects import ProjectStore

    return MemoryIntelligence(_get_fact_store(), projects=ProjectStore())


def _describe_record(record, *, show_status: bool = True) -> str:
    """One-line record description with provenance, safe for Rich."""
    parts = [escape(record.text)]
    meta = [record.project or "global", record.kind or "fact"]
    if getattr(record, "user_id", ""):
        meta.append(f"user={record.user_id}")
    if record.source:
        meta.append(record.source)
    if record.created_at:
        meta.append(time.strftime("%Y-%m-%d %H:%M", time.localtime(record.created_at)))
    if show_status and record.status and record.status != "active":
        meta.append(record.status)
    return f"{parts[0]}  [dim]({' + '.join(escape(m) for m in meta)})[/dim]"


@memory.group(name="project")
def project_group() -> None:
    """Manage named memory scopes."""


@project_group.command(name="add")
@click.argument("slug")
@click.option("--name", default="", help="Human-readable project name.")
@click.option("--description", default="", help="What this project is.")
def project_add(slug: str, name: str, description: str) -> None:
    """Register a project scope."""
    console = Console()
    from openjarvis.memory.projects import ProjectSlugError, ProjectStore

    try:
        project = ProjectStore().add(
            slug, name=name, description=description, update=True
        )
    except ProjectSlugError as exc:
        console.print(f"[red]{exc}[/red]")
        raise SystemExit(2)
    console.print(
        f"[green]Project[/green] [cyan]{escape(project.slug)}[/cyan] "
        f"({escape(project.label)}) is ready."
    )


@project_group.command(name="list")
def project_list() -> None:
    """List project scopes."""
    console = Console()
    from openjarvis.memory.projects import ProjectStore

    projects = ProjectStore().list()
    if not projects:
        console.print(
            "[yellow]No projects yet.[/yellow] Run "
            "[bold]jarvis memory project add <slug>[/bold]."
        )
        return
    table = Table(title=f"Projects ({len(projects)})")
    table.add_column("Slug", style="cyan")
    table.add_column("Name")
    table.add_column("Description")
    for project in projects:
        table.add_row(
            escape(project.slug), escape(project.label), escape(project.description)
        )
    console.print(table)


@project_group.command(name="remove")
@click.argument("slug")
@click.option("--yes", "-y", is_flag=True, default=False)
def project_remove(slug: str, yes: bool) -> None:
    """Forget a project definition. Stored records are never deleted."""
    console = Console()
    from openjarvis.memory.projects import ProjectSlugError, ProjectStore

    if not yes and not click.confirm(f"Forget project '{slug}'?"):
        console.print("[dim]Aborted.[/dim]")
        return
    try:
        removed = ProjectStore().remove(slug)
    except ProjectSlugError as exc:
        console.print(f"[red]{exc}[/red]")
        raise SystemExit(2)
    console.print(
        "[green]Project removed.[/green] Records are kept; they are no longer "
        "scoped to it."
        if removed
        else "[yellow]No such project.[/yellow]"
    )


@memory.command(name="remember")
@click.argument("text", nargs=-1, required=True)
@click.option("--project", "-p", default="", help="Project scope for this memory.")
@click.option("--user", "user_id", default="", help="User/tenant scope for this memory.")
@click.option("--source", default="user", help="Where this statement came from.")
@click.option(
    "--kind",
    type=click.Choice(["fact", "event"]),
    default="fact",
    help="A current value (fact) or something that happened (event).",
)
@click.option("--importance", type=click.FloatRange(0.0, 1.0), default=0.5)
@click.option("--trust", type=click.Choice(["", "auto", "trusted"]), default="")
def remember(
    text: tuple[str, ...],
    project: str,
    user_id: str,
    source: str,
    kind: str,
    importance: float,
    trust: str,
) -> None:
    """Remember a statement, with provenance and conflict handling."""
    console = Console()
    from openjarvis.memory.projects import ProjectSlugError

    statement = " ".join(text).strip()
    if not statement:
        console.print("[red]Nothing to remember.[/red]")
        raise SystemExit(2)

    memory = _intelligence()
    try:
        if kind == "event":
            outcome = memory.remember_event(
                statement,
                source=source,
                project=project,
                user_id=user_id,
                importance=importance,
            )
        else:
            outcome = memory.remember(
                statement,
                source=source,
                project=project,
                user_id=user_id,
                kind=kind,
                importance=importance,
                trust=trust,
            )
    except ProjectSlugError as exc:
        console.print(f"[red]{exc}[/red]")
        raise SystemExit(2)

    if outcome.record is None:
        if kind == "event" and not outcome.conflicts:
            console.print(
                "[yellow]Nothing worth recording as an episode.[/yellow] "
                "An event needs at least two identifying words."
            )
            raise SystemExit(2)
        console.print("[red]Could not store that statement.[/red]")
        raise SystemExit(1)

    if outcome.duplicate:
        if outcome.conflicts:
            # Re-stating a claim that is already awaiting a decision changes
            # nothing, but the user still has to settle it. Exit 3 keeps the
            # shell contract: non-zero means "a decision is needed".
            console.print(
                "[yellow]Already stored and still awaiting a decision:[/yellow] "
                + _describe_record(outcome.record)
            )
            for conflict in outcome.conflicts:
                console.print("  " + _describe_record(conflict))
            console.print(
                f"Decide with [bold]jarvis memory resolve {outcome.record.id} "
                f"--keep {outcome.conflicts[0].id}[/bold] or "
                f"[bold]--discard {outcome.record.id}[/bold]."
            )
            raise SystemExit(3)
        console.print("[yellow]Already remembered:[/yellow] " + _describe_record(outcome.record))
        return

    if outcome.quarantined:
        console.print(
            "[red]Stored as quarantined.[/red] It matched an injection pattern, "
            "so it will not be recalled. Review it with [bold]jarvis memory list[/bold]."
        )
        return

    for old in outcome.superseded:
        console.print(
            "[dim]Superseded:[/dim] " + _describe_record(old, show_status=False)
        )
    if outcome.conflicts:
        console.print(
            "[yellow]Conflicting information already stored:[/yellow] "
            "nothing was overwritten and this statement is not recalled until "
            "you decide."
        )
        for conflict in outcome.conflicts:
            console.print("  " + _describe_record(conflict))
        console.print(
            f"Decide with [bold]jarvis memory resolve {outcome.record.id} "
            f"--keep {outcome.conflicts[0].id}[/bold] or "
            f"[bold]--discard {outcome.record.id}[/bold]."
        )
        raise SystemExit(3)

    console.print("[green]Remembered:[/green] " + _describe_record(outcome.record))


@memory.command(name="recall")
@click.argument("query", nargs=-1, required=True)
@click.option("--project", "-p", default="", help="Project scope to recall from.")
@click.option("--user", "user_id", default="", help="User/tenant scope to recall from.")
@click.option("--limit", "-k", type=click.IntRange(min=1), default=5)
@click.option("--json", "as_json", is_flag=True, default=False)
def recall(
    query: tuple[str, ...],
    project: str,
    user_id: str,
    limit: int,
    as_json: bool,
) -> None:
    """Recall relevant memories for QUERY, with their sources."""
    import json as json_module

    console = Console()
    from openjarvis.memory.projects import ProjectSlugError

    question = " ".join(query).strip()
    memory = _intelligence()
    try:
        result = memory.recall(
            question,
            project=project,
            user_id=user_id,
            limit=limit,
        )
    except ProjectSlugError as exc:
        console.print(f"[red]{exc}[/red]")
        raise SystemExit(2)

    if as_json:
        payload = {
            "query": result.query,
            "project": result.project,
            "user_id": result.user_id,
            "empty": result.empty,
            "withheld": result.withheld,
            "memories": [
                {
                    "text": item.record.text,
                    "source": item.record.source,
                    "project": item.record.project,
                    "user_id": getattr(item.record, "user_id", ""),
                    "kind": item.record.kind,
                    "trust": item.record.trust,
                    "created_at": item.record.created_at,
                    "importance": item.record.importance,
                    "score": round(item.score, 4),
                    "id": item.record.id,
                }
                for item in result.items
            ],
            "conflicts": [
                {"id": record.id, "text": record.text, "source": record.source}
                for record in result.conflicts
            ],
        }
        console.print_json(json_module.dumps(payload))
        return

    if result.empty:
        scope = f" for project '{result.project}'" if result.project else ""
        console.print(f"[yellow]No memories match that{escape(scope)}.[/yellow]")
        if result.withheld:
            console.print(
                f"[dim]{result.withheld} matching record(s) were withheld "
                "(quarantined or awaiting a decision).[/dim]"
            )
        return

    table = Table(title=f"Recalled ({len(result.items)})")
    table.add_column("Score", width=6)
    table.add_column("Memory")
    table.add_column("Source", style="cyan")
    table.add_column("When", style="dim")
    for item in result.items:
        table.add_row(
            f"{item.score:.2f}",
            escape(item.record.text),
            escape(item.record.source or "-"),
            (
                time.strftime("%Y-%m-%d", time.localtime(item.record.created_at))
                if item.record.created_at
                else "?"
            ),
        )
    console.print(table)
    if result.conflicts:
        console.print(
            "[yellow]? Conflicting statements are stored and withheld:[/yellow]"
        )
        for record in result.conflicts:
            console.print("  " + _describe_record(record))


@memory.command(name="show")
@click.argument("record_id")
def show(record_id: str) -> None:
    """Show one record and its supersede chain."""
    console = Console()
    memory = _intelligence()
    chain = memory.history(record_id)
    if not chain:
        console.print(f"[red]No memory record {escape(record_id)}.[/red]")
        raise SystemExit(1)
    console.print(f"[bold]History for {escape(record_id)}[/bold]")
    for index, record in enumerate(chain):
        marker = "current" if record.recallable else (record.status or "active")
        console.print(f"  {index + 1}. {_describe_record(record)} [dim]{marker}[/dim]")


@memory.command(name="conflicts")
@click.option("--project", "-p", default="", help="Only this project's conflicts.")
@click.option("--user", "user_id", default="", help="Only this user's conflicts.")
def conflicts(project: str, user_id: str) -> None:
    """List statements waiting for a decision."""
    console = Console()
    from openjarvis.memory.projects import ProjectSlugError

    memory = _intelligence()
    try:
        pending = memory.pending_conflicts(project=project, user_id=user_id)
    except ProjectSlugError as exc:
        console.print(f"[red]{exc}[/red]")
        raise SystemExit(2)
    if not pending:
        console.print("[green]No unresolved conflicts.[/green]")
        return
    for record in pending:
        console.print(_describe_record(record))
        console.print(
            f"  [dim]resolve: jarvis memory resolve {record.id} "
            f"[--keep <id> | --discard][/dim]"
        )


@memory.command(name="resolve")
@click.argument("record_id")
@click.option("--keep", "keep_id", default="", help="The record id to keep as current.")
@click.option("--discard", is_flag=True, default=False, help="Drop this statement.")
def resolve(record_id: str, keep_id: str, discard: bool) -> None:
    """Settle a conflict with an explicit decision."""
    console = Console()
    memory = _intelligence()
    if not discard and not keep_id:
        console.print(
            "[red]Say which value wins:[/red] --keep <record id>, or --discard "
            f"{escape(record_id)}."
        )
        raise SystemExit(2)
    if memory.resolve(record_id, keep=keep_id or None, discard=discard):
        console.print("[green]Decision recorded.[/green]")
        return
    console.print(
        f"[red]Could not resolve {escape(record_id)}.[/red] "
        "It must be a conflicted record, and --keep must name an existing one."
    )
    raise SystemExit(1)


@memory.command(name="consolidate")
@click.option("--dry-run", is_flag=True, default=False)
@click.option("--yes", "-y", is_flag=True, default=False)
def consolidate(dry_run: bool, yes: bool) -> None:
    """Merge duplicate records without losing provenance (safe to re-run)."""
    console = Console()
    memory = _intelligence()
    report = memory.consolidate(dry_run=True)
    if not report.merged_groups:
        console.print("[green]Nothing to consolidate.[/green]")
        return
    console.print(
        f"[bold]{report.merged_groups}[/bold] duplicate group(s), "
        f"{report.records_retired} record(s) to retire."
    )
    for note in report.notes:
        console.print(f"  [dim]{escape(note)}[/dim]")
    if dry_run:
        console.print("[dim]Dry run: nothing changed.[/dim]")
        return
    if not yes and not click.confirm("Merge these duplicates?"):
        console.print("[dim]Aborted.[/dim]")
        return
    applied = memory.consolidate()
    console.print(
        f"[green]Merged {applied.merged_groups} group(s); "
        f"retired {applied.records_retired} duplicate(s).[/green]"
    )


@memory.command(name="history")
@click.argument("record_id")
def history_cmd(record_id: str) -> None:
    """Show the supersede chain for a record (alias of `memory show`)."""
    show.callback(record_id)
