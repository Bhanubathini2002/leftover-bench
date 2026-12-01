"""``leftover-bench`` command-line interface."""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from leftover_bench import __version__
from leftover_bench.benchmarks.registry import get_suite, load_suites
from leftover_bench.benchmarks.runner import run_suite
from leftover_bench.budget import BudgetExceeded, BudgetTracker
from leftover_bench.cli.client import CoordinatorClient, CoordinatorError
from leftover_bench.config import DEFAULT_CONFIG_PATH, ContributorConfig, load_config, save_config
from leftover_bench.hashing import sha256_text
from leftover_bench.providers import PROVIDERS, ProviderError, get_provider

app = typer.Typer(
    name="leftover-bench",
    help="Burn leftover AI tokens on open frontier benchmarks - and get paid back for verified work.",
    no_args_is_help=True,
    add_completion=False,
)
console = Console()

ConfigOpt = Annotated[Path, typer.Option("--config", "-c", help="Config file path.")]


def _version(value: bool) -> None:
    if value:
        console.print(f"leftover-bench {__version__}")
        raise typer.Exit()


@app.callback()
def main(
    version: Annotated[bool, typer.Option("--version", callback=_version, is_eager=True)] = False,
) -> None:
    """leftover-bench contributor CLI."""


def _fail(msg: str) -> None:
    console.print(f"[bold red]error:[/] {msg}")
    raise typer.Exit(1)


# ---------------------------------------------------------------- init
@app.command()
def init(
    config: ConfigOpt = DEFAULT_CONFIG_PATH,
    provider: Annotated[str, typer.Option(help=f"One of: {', '.join(PROVIDERS)}")] = "mock",
    model: Annotated[str, typer.Option(help="Model name, e.g. gpt-4o-mini, grok-3-mini, claude-sonnet-4")] = (
        "mock-oracle"
    ),
    base_url: Annotated[str | None, typer.Option(help="Override API base URL (OpenAI-compatible).")] = None,
    api_key_env: Annotated[str | None, typer.Option(help="Env var holding your provider API key.")] = None,
    max_tokens: Annotated[int, typer.Option(help="Hard cap on total tokens to burn.")] = 200_000,
    max_usd: Annotated[float, typer.Option(help="Hard cap on USD of tokens to burn.")] = 2.0,
    coordinator_url: Annotated[str, typer.Option(help="Coordinator base URL.")] = "http://127.0.0.1:8787",
    name: Annotated[str, typer.Option(help="Public contributor display name.")] = "anonymous",
    email: Annotated[str | None, typer.Option(help="Optional contact email for payouts.")] = None,
    reset_day: Annotated[int | None, typer.Option(help="Day of month your token allowance resets.")] = None,
    force: Annotated[bool, typer.Option("--force", help="Overwrite an existing config.")] = False,
) -> None:
    """Write a contributor config (provider, model, caps, coordinator, reset schedule)."""
    if config.exists() and not force:
        _fail(f"{config} already exists (use --force to overwrite)")
    if provider.lower() not in PROVIDERS:
        _fail(f"unknown provider {provider!r}; choose from {PROVIDERS}")
    default_env = {
        "openai": "OPENAI_API_KEY",
        "anthropic": "ANTHROPIC_API_KEY",
        "xai": "XAI_API_KEY",
        "openrouter": "OPENROUTER_API_KEY",
        "together": "TOGETHER_API_KEY",
        "groq": "GROQ_API_KEY",
    }
    cfg = ContributorConfig(
        provider=provider.lower(),
        model=model,
        base_url=base_url,
        api_key_env=api_key_env or default_env.get(provider.lower()),
        max_tokens=max_tokens,
        max_usd=max_usd,
        coordinator_url=coordinator_url,
        contributor_name=name,
        contributor_email=email,
        reset_day_of_month=reset_day,
    )
    path = save_config(cfg, config)
    console.print(
        Panel.fit(
            f"[green]Saved[/] {path}\nprovider=[bold]{cfg.provider}[/] model=[bold]{cfg.model}[/]\n"
            f"caps: {cfg.max_tokens:,} tokens / ${cfg.max_usd:.2f}\ncoordinator: {cfg.coordinator_url}"
            + (f"\nAPI key read from ${cfg.api_key_env} (never stored)" if cfg.api_key_env else ""),
            title="leftover-bench init",
        )
    )


# ---------------------------------------------------------------- server
@app.command()
def server(
    host: Annotated[str, typer.Option()] = "127.0.0.1",
    port: Annotated[int, typer.Option()] = 8787,
    db: Annotated[str | None, typer.Option(help="SQLite path (default $LB_DB_PATH or ./leftover-bench.db)")] = None,
    canary_rate: Annotated[float | None, typer.Option(help="Fraction of claims that are canaries.")] = None,
    min_payout: Annotated[float | None, typer.Option(help="Minimum payout in USD.")] = None,
) -> None:
    """Run the coordinator API + live dashboard (uvicorn)."""
    import uvicorn

    from leftover_bench.coordinator import CoordinatorSettings, create_app

    settings = CoordinatorSettings()
    if db:
        settings.db_path = db
    if canary_rate is not None:
        settings.canary_rate = canary_rate
    if min_payout is not None:
        settings.min_payout_usd = min_payout
    console.print(f"[bold]leftover-bench coordinator[/] on http://{host}:{port}  (dashboard: /, API docs: /docs)")
    uvicorn.run(create_app(settings), host=host, port=port, log_level="info")


# ---------------------------------------------------------------- run
@app.command()
def run(
    config: ConfigOpt = DEFAULT_CONFIG_PATH,
    once: Annotated[bool, typer.Option("--once", help="Run a single task then exit.")] = False,
    max_tasks: Annotated[int | None, typer.Option(help="Stop after N tasks.")] = None,
    max_tokens: Annotated[int | None, typer.Option(help="Override the token cap for this session.")] = None,
    max_usd: Annotated[float | None, typer.Option(help="Override the USD cap for this session.")] = None,
    suite: Annotated[list[str] | None, typer.Option(help="Restrict to suite id(s).")] = None,
    dry_run: Annotated[bool, typer.Option("--dry-run", help="Check config + coordinator; spend nothing.")] = False,
) -> None:
    """Claim benchmark tasks, run them on your leftover tokens within caps, submit, get credited."""
    cfg = load_config(config)
    budget = BudgetTracker(
        max_tokens=max_tokens or cfg.max_tokens, max_usd=max_usd if max_usd is not None else cfg.max_usd
    )
    client = CoordinatorClient(cfg.coordinator_url, cfg.coordinator_api_key)
    try:
        health = client.health()
    except Exception as exc:  # noqa: BLE001
        _fail(f"cannot reach coordinator at {cfg.coordinator_url}: {exc}")
    if dry_run:
        console.print(
            Panel.fit(
                f"coordinator {cfg.coordinator_url} v{health['version']} - {health['tasks']} tasks\n"
                f"would run [bold]{cfg.provider}/{cfg.model}[/] within {budget.max_tokens:,} tokens / "
                f"${budget.max_usd:.2f}\nregistered: {'yes' if cfg.coordinator_api_key else 'no (will register)'}",
                title="dry run - nothing spent",
            )
        )
        return
    if not cfg.coordinator_api_key:
        reg = client.register(cfg.contributor_name, cfg.contributor_email)
        cfg.coordinator_api_key = reg["api_key"]
        save_config(cfg, config)
        console.print(f"[green]Registered[/] as contributor #{reg['contributor_id']} (key saved to {config})")
    provider = get_provider(cfg.provider, cfg.model, api_key=cfg.provider_api_key(), base_url=cfg.base_url)
    limit = 1 if once else max_tasks
    done = 0
    earned = 0.0
    table = Table("task", "passed", "score", "tokens", "reward $", "trust", title=f"{cfg.provider}/{cfg.model}")
    stop_reason = "finished"
    while limit is None or done < limit:
        if budget.exhausted():
            stop_reason = "budget cap reached"
            break
        hint = budget.tokens_remaining if budget.tokens_remaining is not None else 4096
        try:
            lease = client.claim(
                cfg.provider, cfg.model, max_tokens=hint, suites=suite, idempotency_key=uuid.uuid4().hex
            )
        except CoordinatorError as exc:
            stop_reason = f"claim refused: {exc.detail}"
            break
        if lease is None:
            stop_reason = "no more tasks available"
            break
        try:
            max_out = budget.plan(lease["prompt"], cfg.model, lease["max_tokens"])
        except BudgetExceeded as exc:
            stop_reason = f"budget: {exc}"
            break
        try:
            comp = provider.complete(lease["prompt"], system=lease.get("system"), max_tokens=max_out)
        except ProviderError as exc:
            stop_reason = f"provider error: {exc}"
            break
        budget.record(cfg.model, comp.prompt_tokens, comp.completion_tokens)
        res = client.submit(
            lease["lease_id"],
            output=comp.text,
            prompt_sha256=lease["prompt_sha256"],
            output_sha256=sha256_text(comp.text),
            prompt_tokens=comp.prompt_tokens,
            completion_tokens=comp.completion_tokens,
            latency_ms=comp.latency_ms,
        )
        done += 1
        earned += res["reward_usd"]
        table.add_row(
            lease["lease_id"][:11],
            "yes" if res["passed"] else "no",
            f"{res['score']:.2f}",
            str(res["credited_tokens"]),
            f"{res['reward_usd']:.6f}",
            f"{res['trust']:.2f}",
        )
    console.print(table)
    console.print(
        f"[bold]{done}[/] tasks · {budget.tokens_used:,} tokens · ${budget.usd_used:.4f} burned · "
        f"[green]${earned:.6f} earned[/] · stopped: {stop_reason}"
    )


# ---------------------------------------------------------------- bench-local
@app.command("bench-local")
def bench_local(
    suite: Annotated[list[str] | None, typer.Option(help="Suite id(s); default = all non-canary suites.")] = None,
    provider: Annotated[str, typer.Option()] = "mock",
    model: Annotated[str, typer.Option()] = "mock-oracle",
    base_url: Annotated[str | None, typer.Option()] = None,
    api_key_env: Annotated[str | None, typer.Option(help="Env var holding the API key.")] = None,
    limit: Annotated[int | None, typer.Option(help="Max tasks per suite.")] = None,
    max_tokens: Annotated[int | None, typer.Option(help="Token cap.")] = None,
    max_usd: Annotated[float | None, typer.Option(help="USD cap.")] = None,
    output: Annotated[Path | None, typer.Option("--output", "-o", help="Write JSON report here.")] = None,
) -> None:
    """Run benchmark suites locally (no coordinator) - instant with --provider mock."""
    import os

    suites = suite or [s.id for s in load_suites().values() if s.kind != "canary"]
    key = os.environ.get(api_key_env) if api_key_env else None
    prov = get_provider(provider, model, api_key=key, base_url=base_url)
    budget = BudgetTracker(max_tokens=max_tokens, max_usd=max_usd)
    table = Table(
        "suite", "tasks", "passed", "pass rate", "mean score", "tokens", "cost $", title=f"{provider}/{model}"
    )
    report = []
    for sid in suites:
        try:
            s = get_suite(sid)
        except KeyError as exc:
            _fail(str(exc))
        try:
            r = run_suite(s, prov, budget=budget, limit=limit)
        except ProviderError as exc:
            _fail(f"provider error: {exc}")
        table.add_row(
            sid,
            str(len(r.results)),
            str(r.passed),
            f"{r.pass_rate:.1%}",
            f"{r.mean_score:.3f}",
            f"{r.prompt_tokens + r.completion_tokens:,}",
            f"{r.cost_usd:.5f}",
        )
        report.append(
            {
                "suite": sid,
                "model": model,
                "provider": provider,
                "tasks": len(r.results),
                "passed": r.passed,
                "pass_rate": r.pass_rate,
                "mean_score": r.mean_score,
                "tokens": r.prompt_tokens + r.completion_tokens,
                "cost_usd": r.cost_usd,
                "stopped_reason": r.stopped_reason,
                "results": [x.model_dump() for x in r.results],
            }
        )
        if r.stopped_reason:
            console.print(f"[yellow]stopped early:[/] {r.stopped_reason}")
            break
    console.print(table)
    if output:
        output.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
        console.print(f"report written to {output}")


# ---------------------------------------------------------------- status
@app.command()
def status(config: ConfigOpt = DEFAULT_CONFIG_PATH) -> None:
    """Show tokens burned, verified tasks, trust score and balance."""
    cfg = load_config(config)
    if not cfg.coordinator_api_key:
        _fail("not registered yet - run `leftover-bench run` first")
    try:
        me = CoordinatorClient(cfg.coordinator_url, cfg.coordinator_api_key).me()
    except CoordinatorError as exc:
        _fail(exc.detail)
    b = me["balance"]
    t = Table(show_header=False, title=f"contributor #{me['id']} · {me['name']}")
    rows = [
        ("tokens contributed", f"{me['tokens_contributed']:,}"),
        ("verified tasks", str(me["verified_tasks"])),
        ("trust score", f"{me['trust']:.2f}  (canaries {me['canary_passed']} ok / {me['canary_failed']} failed)"),
        ("earned", f"${b['earned_usd']:.6f}"),
        ("penalties", f"${b['penalties_usd']:.6f}"),
        ("paid out", f"${b['settled_usd']:.6f}"),
        ("available", f"[green]${b['available_usd']:.6f}[/]"),
        ("suspended", "yes" if me["suspended"] else "no"),
        ("model", f"{cfg.provider}/{cfg.model}"),
    ]
    days = cfg.days_until_reset()
    if days is not None:
        rows.append(("allowance resets in", f"{days} days - burn leftovers before then!"))
    for k, v in rows:
        t.add_row(k, v)
    console.print(t)


# ---------------------------------------------------------------- payout
@app.command()
def payout(
    config: ConfigOpt = DEFAULT_CONFIG_PATH,
    request: Annotated[bool, typer.Option("--request", help="Submit a payout request.")] = False,
    amount: Annotated[float | None, typer.Option(help="USD amount (default: full available balance).")] = None,
    method: Annotated[str, typer.Option(help="Payout method label (local, stripe, usdc, ...).")] = "local",
    destination: Annotated[str | None, typer.Option(help="Payout destination (acct id, address, ...).")] = None,
) -> None:
    """View your ledger, and optionally request a payout."""
    cfg = load_config(config)
    if not cfg.coordinator_api_key:
        _fail("not registered yet - run `leftover-bench run` first")
    client = CoordinatorClient(cfg.coordinator_url, cfg.coordinator_api_key)
    try:
        if request:
            res = client.request_payout(amount, method, destination)
            p = res["payout"]
            console.print(
                f"[green]Payout #{p['id']}[/] {p['status']}: ${p['amount_usd']:.6f} via {p['method']}"
                + (f" ({p['external_ref']})" if p.get("external_ref") else "")
            )
        data = client.payouts()
    except CoordinatorError as exc:
        _fail(exc.detail)
    t = Table("id", "type", "amount $", "reference", "when", title="ledger")
    for e in data["ledger"][-25:]:
        t.add_row(str(e["id"]), e["type"], f"{e['amount_usd']:.6f}", e["reference"], e["created_at"])
    console.print(t)
    b = data["balance"]
    console.print(
        f"available [green]${b['available_usd']:.6f}[/] · pending ${b['pending_usd']:.6f} · "
        f"paid ${b['settled_usd']:.6f} · min payout ${data['min_payout_usd']:.2f}"
    )


if __name__ == "__main__":  # pragma: no cover
    app()
