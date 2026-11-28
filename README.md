# neckbeard

Your AI-powered Reddit neckbeard. Ask a practical question and get back what Reddit actually thinks:
the consensus picks, pros/cons, how-to steps, hard-won tips, and the dissent, with every claim linked
to the specific thread or comment it came from.

```console
$ neckbeard ask "what's the best way to frame the floor of a 10x12 shed?"
$ neckbeard ask "best budget table saw for a garage shop?" --depth deep --time year
```

It runs as a **CLI** and as an **MCP server**, so other agents (Claude Code, Claude Desktop, …) can use it for research.

## How it works

```
question → plan (Claude) → discover → triage (Claude) → read threads → synthesize (Claude) → cited answer
```

1. **Plan:** Claude rewrites the question as Reddit-style search queries and picks likely subreddits.
2. **Discover:** Google searches (`site:reddit.com …`, through [Serper](https://serper.dev)) find the threads, plus Reddit's own search if you have API credentials. Results are deduped by post id and enriched with scores, comment counts and NSFW flags.
3. **Triage:** Claude picks the threads worth reading: 4 / 8 / 15 for `quick` / `normal` / `deep`.
4. **Read:** full threads come from the Reddit API, or from the [Arctic Shift](https://github.com/ArthurHeitmann/arctic_shift) archive (see [Data sources](#data-sources)). Deleted, removed and AutoModerator comments are pruned, and the best replies to each comment are kept.
5. **Synthesize:** Claude Opus 5.5 writes a structured answer that cites comment ids. neckbeard turns those ids into real permalinks itself, so source links can't be hallucinated.
6. **Deep mode** adds one gap-filling round of searches before the final synthesis.

**No Reddit credentials needed.** Threads are found through Google and read from the Arctic Shift archive.
You need an Anthropic login or key, plus a free Serper key. If neckbeard can't find or read any threads, it
says why instead of guessing an answer.

## Setup

Build and install from this checkout. It needs [uv](https://docs.astral.sh/uv/):

```bash
./install.sh                 # → ~/.local/share/neckbeard, commands linked into ~/.local/bin
neckbeard login              # sign in with your Anthropic account in the browser (or use an API key, below)
# then add your free Serper key (https://serper.dev) to ~/.config/neckbeard/config.toml: serper_api_key = "..."
neckbeard doctor             # checks credentials + connectivity
```

### Install location

The installer builds neckbeard into its own environment outside the source tree. Dependencies are pinned
exactly by `uv.lock`, and neckbeard is installed as a regular package rather than linked to the checkout,
so the install keeps working if the checkout moves or is deleted. Both locations are configurable:

| Option | Environment variable | Default | What it sets |
|---|---|---|---|
| `--prefix DIR` | `NECKBEARD_PREFIX` | `~/.local/share/neckbeard` (`$XDG_DATA_HOME/neckbeard`) | Where the environment is built |
| `--bin-dir DIR` | `NECKBEARD_BIN_DIR` | `~/.local/bin` | Where `neckbeard` and `neckbeard-mcp` are symlinked |
| `--uv PATH` | `UV` | `uv` on PATH, then common install locations | Which uv to build with |

```bash
./install.sh --prefix /mnt/databox/Apps/neckbeard --bin-dir ~/bin
./install.sh --uninstall [--prefix DIR --bin-dir DIR]   # removes only what the installer created
```

Re-run `./install.sh` (with the same options) after pulling changes to upgrade. The installer refuses to
use a prefix inside the checkout, or an existing directory it didn't create. It records the source path and
commit in `<prefix>/.neckbeard-install`.

### Anthropic credentials: account login or API key

neckbeard needs one of these to call Claude:

- **Account login (browser):** run `neckbeard login`. It runs Anthropic's [`ant` CLI](https://github.com/anthropics/anthropic-cli)
  (`ant auth login`), which opens a browser, lets you pick an organization and workspace, and saves a
  short-lived token that refreshes itself under `~/.config/anthropic/`. neckbeard never sees your password.
  - Use `--no-browser` on a machine without a browser: it prints a sign-in URL and you paste the code back.
  - `--profile NAME` keeps a separate login. Select it with `anthropic_profile = "NAME"` or `ANTHROPIC_PROFILE`.
  - `neckbeard logout` signs out. `ant` has to be installed; `neckbeard login` prints install steps if it isn't.
- **API key:** set `ANTHROPIC_API_KEY`, or put `anthropic_api_key` in `config.toml` (below).

If both are present, **the API key wins**. `neckbeard doctor` shows which credential is in use, and warns
when a key is overriding your login. Either way, usage is billed to the Anthropic API
organization/workspace behind the key or login, not to a Claude.ai Pro/Max subscription.

### Configuration

Set values as environment variables, or put them in `~/.config/neckbeard/config.toml`. Environment variables take precedence.

```toml
# ~/.config/neckbeard/config.toml
# anthropic_api_key = "sk-ant-..."         # API key; leave unset to use your `neckbeard login`
# anthropic_profile = "default"            # which `ant` login profile to use (ANTHROPIC_PROFILE)
serper_api_key = "..."                     # finds threads via Google (SERPER_API_KEY); free at https://serper.dev
# Optional: only if you already have Reddit API access (see Data sources)
# reddit_client_id     = "..."
# reddit_client_secret = "..."
# reddit_user_agent    = "linux:neckbeard:v0.1.0 (by /u/YOUR_REDDIT_USERNAME)"
# model        = "claude-opus-5-5"   # synthesis model (NECKBEARD_MODEL)
# triage_model = "claude-opus-5-5"   # planning/triage/discovery model (NECKBEARD_TRIAGE_MODEL)
# allow_nsfw   = false               # include NSFW (18+) posts by default (NECKBEARD_ALLOW_NSFW)
# archive_enabled = true             # read from the Arctic Shift archive (NECKBEARD_ARCHIVE)
```

| Env var | Purpose |
|---|---|
| `ANTHROPIC_API_KEY` | Claude API key (not needed if you use `neckbeard login`; overrides the login when set) |
| `ANTHROPIC_PROFILE` | Which `ant` login profile to use (default: the active one) |
| `SERPER_API_KEY` | [Serper](https://serper.dev) key for Google searches that find threads (2,500 free queries) |
| `REDDIT_CLIENT_ID`, `REDDIT_CLIENT_SECRET` | Existing Reddit app credentials (optional; live data and all-of-Reddit search) |
| `REDDIT_USER_AGENT` | `platform:app:version (by /u/username)`, as Reddit's API rules require |
| `NECKBEARD_MODEL`, `NECKBEARD_TRIAGE_MODEL` | Override models; point triage at a cheaper model to cut cost |
| `NECKBEARD_ALLOW_NSFW=true` | Include NSFW (18+) posts by default. Off unless set; override per query with `--nsfw` / `--no-nsfw` |
| `NECKBEARD_ARCHIVE=false` | Don't use the Arctic Shift archive |
| `NECKBEARD_CACHE=false` | Disable the local cache (`~/.cache/neckbeard/cache.sqlite3`; threads 24h, searches 6h) |

## Data sources

Reddit is closing its public API. It announced on 2026-09-30 that it stopped accepting new requests for
API access on 2026-10-31, ended RSS on 2026-11-13, starts removing unregistered apps on 2027-01-12, and
closes public API access in March 2027. Unauthenticated `.json` endpoints already return 403.

neckbeard reads from whatever is available, in this order:

| Source | Needs | Used for | Caveats |
|---|---|---|---|
| Reddit API (OAuth) | Existing app credentials | Search across all of Reddit, live scores, threads | No new access since 2026-10-31; ends March 2027 |
| [Arctic Shift](https://github.com/ArthurHeitmann/arctic_shift) archive | Nothing | Threads, post metadata, per-subreddit search | Third-party and volunteer-run, no uptime guarantee. Scores on recent posts lag. Search is per-subreddit and date-ordered, and big keyword searches get throttled. It collects data through Reddit's API, so new posts may stop arriving after March 2027 |
| Google via [Serper](https://serper.dev) | `SERPER_API_KEY` | Finding relevant threads anywhere on Reddit | Gives URLs, titles and snippets only, so threads are then read from a source above. One credit per query, about 3–8 per question. Serper scrapes Google's results, which is a terms-of-service gray area |
| Arctic Shift keyword search | Nothing | Finding threads when there's no Serper key | Per-subreddit, date-ordered, and often throttled to the point of failing. Last resort only |

Why Google: Reddit blocks most crawlers, including Anthropic's, so Claude's own web search returns no Reddit
results. Google's index has the freshest Reddit coverage.

When the Reddit API is configured it is used first, and the archive steps in if a thread fetch fails.
NSFW and quarantine filtering apply to every source. Answers built partly from archived threads say so.

### Reddit API access (if you can still get it)

Reddit no longer accepts new public API requests, so this only applies if your app was registered or
approved earlier, or Reddit offers you another route (Devvit, a commercial agreement, or the
Reddit for Researchers program). For an existing app, register it at
<https://developers.reddit.com/app-registration> before 2027-01-12.

Draft answers to the questions Reddit's data access form asked. They are upfront about the AI
summarization, because reviewers care most about where the data goes. Adjust the subreddit list
to match what you actually ask about.

**What benefit/purpose will the bot/app have for Redditors?**

> neckbeard is a personal, non-commercial research tool. When I have a practical question (which tool
> to buy, how to frame a shed floor, how people solved a specific problem), it finds the most relevant
> existing Reddit discussions, reads them, and gives me a summary that links back to the original
> posts and comments it drew from.
>
> For Redditors, the benefit is that their knowledge gets found and credited. Every point in a summary
> cites the specific comment it came from, by username and permalink, and the purpose is to send me to
> the original thread to read it, upvote it, or join in. It surfaces good older threads that Reddit's
> native search tends to miss, which means fewer repeat "what's the best X?" posts. It never posts,
> comments, votes, or messages, so it adds no noise to any community.

**Provide a detailed description of what the Bot/App will be doing on the Reddit platform.**

> The app is strictly read-only and uses application-only OAuth. It has no user login and takes no
> actions as any account.
>
> When I ask a question, the app:
> 1. Runs a few searches with `/search` and `/r/{subreddit}/search`, and looks up post metadata
>    (score, comment count, date) with `/api/info`.
> 2. Fetches the top comments of a small number of the most relevant threads with `/comments/{id}`:
>    typically 4–8 threads, at most 15.
> 3. Drops deleted, removed, and AutoModerator comments, then sends the remaining text to Anthropic's
>    Claude API to write a summary for me. Anthropic does not train its models on API inputs by
>    default. The summary is shown only to me and is never published anywhere.
>
> **Volume:** about 10–30 API requests per question and a few questions per day, far below the
> 100 QPM limit. The client reads the X-Ratelimit headers and backs off when it gets close to the limit.
>
> **Data handling:** Nothing is stored except a local cache on my own machine, which expires after
> 24 hours for threads and 6 hours for searches. The data is not redistributed, sold, or used to train
> any model. The app does not post, comment, vote, message, or moderate.

**What is missing from Devvit that prevents building on that platform?**

> Devvit apps run inside Reddit and are installed into specific subreddits by their moderators.
> They're designed for in-community experiences like custom posts, mod tools, and triggers. My tool
> runs outside Reddit: it's a command-line program on my own computer, and an MCP server that my local
> AI assistant calls during research. It has to:
> - search and read public threads in whichever subreddit is relevant to a question, without being
>   installed in those communities;
> - be invoked on demand from my terminal or desktop rather than from an event inside a subreddit;
> - send the thread text to an external API (Anthropic) for summarization.
>
> Devvit doesn't support an off-platform, user-invoked, read-only client like this, so the Data API
> is the right fit.

**Provide a link to source code or platform that will access the API.**

> https://github.com/FuManSchul/neckbeard. It's an open-source Python CLI and MCP server.
> The Reddit client is in `src/neckbeard/reddit.py`.

**What subreddits do you intend to use the bot/app in?**

> The app never posts or acts in any subreddit. It only reads public threads, and it chooses which
> subreddits to search based on each question. For my typical questions those would be r/DIY,
> r/HomeImprovement, r/sheds, r/woodworking, r/Carpentry, r/BuyItForLife, r/Tools, r/selfhosted,
> r/homelab, and similar hobby and how-to communities. It never reads private or quarantined
> subreddits, and it excludes NSFW (18+) posts by default.

With credentials, set the three `REDDIT_*` values and run `neckbeard doctor`; neckbeard switches to the API automatically.

## CLI

| Command | What it does |
|---|---|
| `neckbeard ask "question" [-d quick\|normal\|deep] [-s sub1,sub2] [-t day\|week\|month\|year\|all] [--nsfw] [--json]` | Full research + cited answer |
| `neckbeard search "query" [-s sub] [-t year] [-n 10] [--nsfw] [--json]` | Thread list, no synthesis (Reddit API; else Google via Serper; else the archive with `-s`) |
| `neckbeard thread <url-or-id> [-n 50] [--nsfw] [--json]` | Print a thread's post and top comments (Reddit API or archive) |
| `neckbeard login [--profile NAME] [--no-browser]` | Sign in with your Anthropic account in the browser (via `ant`) |
| `neckbeard logout [--all]` | Sign out of the browser login |
| `neckbeard doctor` | Check which credentials are in use, and connectivity |

Add `-v` before the command (`neckbeard -v ask …`) for pipeline logs.

### NSFW and quarantined content

- **NSFW (18+) posts are excluded by default.** Pass `--nsfw` to include them for one query, or set
  `allow_nsfw = true` / `NECKBEARD_ALLOW_NSFW=true` to change the default. `--no-nsfw` forces them off.
  MCP tools take an `allow_nsfw` argument, which falls back to the same setting.
- **Quarantined subreddits are always excluded**, whatever the setting.
- The filter is enforced in code, using Reddit's `over_18` / `quarantine` flags on every search result,
  every Google result (looked up in the archive or API), and every fetched thread.

## MCP server

Register it with Claude Code:

```bash
claude mcp add neckbeard -- ~/.local/bin/neckbeard-mcp     # use your --bin-dir if you changed it
```

`install.sh` prints this command with the right path at the end.

The MCP server uses the same credentials as the CLI: your `neckbeard login` profile, or an API key from
`~/.config/neckbeard/config.toml`. Shell exports don't reach it, so pass any environment variables
explicitly with `claude mcp add -e NAME=value …`.

| Tool | Cost | Description |
|---|---|---|
| `ask_reddit(question, depth, subreddits?, time_filter, response_format, allow_nsfw?)` | Claude credits, 30–90s | Synthesized, cited answer (markdown or JSON) |
| `search_reddit(query, subreddit?, time_filter, limit, allow_nsfw?)` | No Claude credits; 1 Serper credit when it searches Google | Thread list with scores, comment counts and age |
| `get_thread(url_or_id, max_comments, allow_nsfw?)` | Free | Post + pruned top comments as markdown (API or archive) |

Agents that want to do their own reasoning can chain `search_reddit` → `get_thread` and skip the second Claude bill.

Inspect it interactively with `npx @modelcontextprotocol/inspector ~/.local/bin/neckbeard-mcp`.

## Cost

With the defaults (Claude Opus 5.5 for every stage), a `normal` question reads about 8 threads and costs
roughly $0.25–0.40. `quick` costs about a third of that. Each question also uses 3–8 Serper credits
(one per Google query); the free 2,500 cover a few hundred questions.
Setting `NECKBEARD_TRIAGE_MODEL=claude-haiku-5-5` makes planning, discovery and triage much cheaper.

## Development

```bash
./test.sh                # offline tests: fake Reddit API + fake Claude; extra args go to pytest
```

`test.sh` keeps its dev environment outside the checkout (`NECKBEARD_DEV_ENV`, default
`~/.cache/neckbeard/dev-env`) and writes no `__pycache__` or `.pytest_cache`, so the repo stays source-only.

Layout: `auth.py` (Anthropic login/API key) · `serper.py` (Google discovery) · `reddit.py` (API client, pruning) · `archive.py` (Arctic Shift client) · `reader.py` (source routing) · `llm.py` (Claude stages) · `pipeline.py` (orchestration) ·
`render.py` (markdown/JSON, citation resolution) · `cli.py` · `mcp_server.py` · `service.py` (shared wiring).
