"""`neckbeard` command-line interface."""

from __future__ import annotations

import asyncio
import json
import logging
from enum import Enum
from typing import Annotated

import anthropic
import typer
from rich.console import Console
from rich.markdown import Markdown

from .auth import ANT_INSTALL_HELP, find_ant, resolve_credential_source, run_ant
from .config import CONFIG_FILE, DEFAULT_USER_AGENT, get_settings
from .llm import LLMError, describe_api_error
from .pipeline import ResearchError
from .reddit import RedditError, RedditNotConfigured
from .render import render_candidates, render_markdown, render_thread, result_to_json
from .serper import SerperError
from .service import open_researcher, search_threads

app = typer.Typer(help="neckbeard: ask Reddit's collective wisdom anything.", no_args_is_help=True,
                  add_completion=False)
out = Console()
err = Console(stderr=True)


class DepthOpt(str, Enum):
    quick = "quick"
    normal = "normal"
    deep = "deep"


class TimeOpt(str, Enum):
    day = "day"
    week = "week"
    month = "month"
    year = "year"
    all = "all"


NsfwOpt = Annotated[
    bool | None,
    typer.Option("--nsfw/--no-nsfw", help="Include NSFW (18+) posts. Default: NECKBEARD_ALLOW_NSFW (off). "
                                          "Quarantined subreddits are always excluded."),
]


def _nsfw(flag: bool | None) -> bool:
    return get_settings().allow_nsfw if flag is None else flag


def _split(subs: str | None) -> list[str]:
    return [s.strip().removeprefix("r/") for s in (subs or "").split(",") if s.strip()]


def _run(coro):  # type: ignore[no-untyped-def]
    try:
        return asyncio.run(coro)
    except (LLMError, RedditError, ResearchError, SerperError) as e:
        err.print(f"[bold red]error:[/] {e}")
        raise typer.Exit(1)
    except anthropic.AnthropicError as e:
        err.print(f"[bold red]error:[/] {describe_api_error(e)}")
        raise typer.Exit(1)


@app.callback()
def _main(verbose: Annotated[bool, typer.Option("--verbose", "-v", help="Log pipeline details to stderr.")] = False) -> None:
    logging.basicConfig(level=logging.INFO if verbose else logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    if not verbose:
        logging.getLogger("httpx").setLevel(logging.WARNING)


@app.command()
def ask(
    question: Annotated[str, typer.Argument(help="Your question, e.g. 'best budget table saw for a garage shop?'")],
    depth: Annotated[DepthOpt, typer.Option("--depth", "-d", help="How many threads to read.")] = DepthOpt.normal,
    sub: Annotated[str | None, typer.Option("--sub", "-s", help="Comma-separated subreddits to include.")] = None,
    time: Annotated[TimeOpt, typer.Option("--time", "-t", help="Only consider posts from this window.")] = TimeOpt.all,
    as_json: Annotated[bool, typer.Option("--json", help="Emit JSON instead of formatted text.")] = False,
    nsfw: NsfwOpt = None,
) -> None:
    """Research a question across Reddit and synthesize an answer with sources."""

    async def go():  # type: ignore[no-untyped-def]
        async with open_researcher() as r:
            with err.status("Starting…", spinner="dots") as status:
                return await r.research(question, depth=depth.value, subreddits=_split(sub),
                                        time_filter=time.value, allow_nsfw=_nsfw(nsfw),
                                        progress=lambda m: status.update(f"{m}…"))

    result = _run(go())
    if as_json:
        print(json.dumps(result_to_json(result), indent=2))
    else:
        out.print(Markdown(render_markdown(result)))


@app.command()
def search(
    query: Annotated[str, typer.Argument(help="Search query.")],
    sub: Annotated[str | None, typer.Option("--sub", "-s", help="Restrict to one subreddit.")] = None,
    time: Annotated[TimeOpt, typer.Option("--time", "-t")] = TimeOpt.year,
    limit: Annotated[int, typer.Option("--limit", "-n")] = 10,
    as_json: Annotated[bool, typer.Option("--json")] = False,
    nsfw: NsfwOpt = None,
) -> None:
    """List matching Reddit threads (no synthesis)."""

    async def go():  # type: ignore[no-untyped-def]
        async with open_researcher() as r:
            with err.status("Searching…", spinner="dots"):
                return await search_threads(r, query, subreddit=sub, time_filter=time.value, limit=limit,
                                            allow_nsfw=_nsfw(nsfw))

    cands, backend = _run(go())
    if as_json:
        print(json.dumps({"backend": backend, "threads": [c.model_dump() for c in cands]}, indent=2))
    else:
        out.print(Markdown(render_candidates(cands)))
        err.print(f"[dim]backend: {backend}[/]")


@app.command()
def thread(
    url: Annotated[str, typer.Argument(help="Reddit thread URL or post id.")],
    max_comments: Annotated[int, typer.Option("--max-comments", "-n")] = 50,
    as_json: Annotated[bool, typer.Option("--json")] = False,
    nsfw: NsfwOpt = None,
) -> None:
    """Fetch and print a thread's post and top comments (Reddit API, else the Arctic Shift archive)."""

    async def go():  # type: ignore[no-untyped-def]
        async with open_researcher() as r:
            return await r.reddit.get_thread(url, allow_nsfw=_nsfw(nsfw))

    t = _run(go())
    if as_json:
        print(t.model_dump_json(indent=2))
    else:
        out.print(Markdown(render_thread(t, max_comments)))


@app.command()
def login(
    profile: Annotated[str | None, typer.Option("--profile", "-p", help="Name of the `ant` profile to create or "
                                                                      "refresh. Default: the active profile.")] = None,
    no_browser: Annotated[bool, typer.Option("--no-browser", help="Print the sign-in URL and paste the code back "
                                                                 "here (for machines without a browser).")] = False,
) -> None:
    """Sign in to your Anthropic account in the browser (alternative to an API key)."""
    if find_ant() is None:
        typer.echo(ANT_INSTALL_HELP, err=True)  # plain text: keep the command copy-pasteable
        raise typer.Exit(1)
    args = ["auth", "login"]
    if profile:
        args += ["--profile", profile]
    if no_browser:
        args.append("--no-browser")
    code = run_ant(args)
    if code != 0:
        err.print(f"[bold red]error:[/] `ant auth login` exited with status {code}.")
        raise typer.Exit(code)
    src = resolve_credential_source(get_settings())
    out.print(f"[green]✓[/] Signed in. neckbeard will use: {src.description}")
    if profile and src.profile != profile:
        out.print(f"  To use this profile, set `anthropic_profile = \"{profile}\"` in {CONFIG_FILE} "
                  f"or ANTHROPIC_PROFILE={profile}.")
    if src.warning:
        out.print(f"[yellow]![/] {src.warning}")
    out.print("Run `neckbeard doctor` to check the connection.")


@app.command()
def logout(
    all_profiles: Annotated[bool, typer.Option("--all", help="Sign out of every `ant` profile.")] = False,
) -> None:
    """Sign out of the Anthropic browser login (API keys are not affected)."""
    if find_ant() is None:
        typer.echo(ANT_INSTALL_HELP, err=True)  # plain text: keep the command copy-pasteable
        raise typer.Exit(1)
    raise typer.Exit(run_ant(["auth", "logout", *(["--all"] if all_profiles else [])]))


@app.command()
def doctor() -> None:
    """Check Anthropic and Reddit credentials and connectivity."""
    s = get_settings()
    out.print(f"config file: {CONFIG_FILE} ({'found' if CONFIG_FILE.exists() else 'not found'})")
    out.print(f"model: {s.model}   triage model: {s.effective_triage_model}")
    src = resolve_credential_source(s)
    out.print(f"Anthropic credentials: {src.description}")
    if src.warning:
        out.print(f"[yellow]![/] {src.warning}")
    out.print(f"cache: {s.cache_dir if s.cache_enabled else 'disabled'}")
    out.print(f"NSFW results: {'included' if s.allow_nsfw else 'excluded'} by default (quarantined: always excluded)")

    async def go() -> int:
        failures = 0
        async with open_researcher(s) as r:
            try:
                info = await r.claude.check()
                out.print(f"[green]✓[/] Anthropic API reachable ({info['display_name']})")
            except anthropic.AnthropicError as e:
                failures += 1
                out.print(f"[red]✗[/] {describe_api_error(e)}")
            if r.serper is not None:
                out.print("[green]✓[/] Serper key set (Google search for finding threads; checked on first use)")
            else:
                out.print("[yellow]![/] SERPER_API_KEY not set → can't search all of Reddit for threads. "
                          "Free key: https://serper.dev")
            if r.reddit.archive is not None:
                try:
                    await r.reddit.archive.check()
                    out.print("[green]✓[/] Arctic Shift archive reachable (keyless thread reads)")
                except RedditError as e:
                    out.print(f"[yellow]![/] Arctic Shift archive: {e}")
            else:
                out.print("[dim]-[/] Arctic Shift archive disabled (NECKBEARD_ARCHIVE=false)")
            if not s.reddit_configured:
                out.print("[dim]-[/] Reddit API not configured (Reddit stopped accepting new access requests "
                          "on 2026-10-31).")
                if r.reddit.archive is None:
                    out.print("[yellow]![/] No Reddit data source → `ask` runs in lite mode; `thread` unavailable.")
            else:
                try:
                    info = await r.reddit.check()
                    out.print(f"[green]✓[/] Reddit API reachable (rate limit remaining: {info['ratelimit_remaining']})")
                except (RedditError, RedditNotConfigured) as e:
                    failures += 1
                    out.print(f"[red]✗[/] Reddit API: {e}")
                if s.reddit_user_agent == DEFAULT_USER_AGENT:
                    out.print("[yellow]![/] REDDIT_USER_AGENT is the default; Reddit asks you to include your username.")
        return failures

    raise typer.Exit(1 if asyncio.run(go()) else 0)


if __name__ == "__main__":
    app()
