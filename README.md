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
2. **Discover:** Claude's built-in web search (restricted to reddit.com) runs in parallel with Reddit's own search API. Results are deduped by post id and enriched with scores and comment counts.
3. **Triage:** Claude picks the threads worth reading: 4 / 8 / 15 for `quick` / `normal` / `deep`.
4. **Read:** full threads come from the Reddit API. Deleted, removed and AutoModerator comments are pruned, and the best replies to each comment are kept.
5. **Synthesize:** Claude Opus 5.5 writes a structured answer that cites comment ids. neckbeard turns those ids into real permalinks itself, so source links can't be hallucinated.
6. **Deep mode** adds one gap-filling round of searches before the final synthesis.

**Lite mode.** Without Reddit API credentials, `ask` still works. Claude searches reddit.com and answers from the search results, without reading full comment trees. Output is labeled `Lite mode`.

## Setup

```bash
uv sync                      # or: uv tool install .   (puts `neckbeard` and `neckbeard-mcp` on PATH)
uv run neckbeard doctor      # checks credentials + connectivity
```

### Credentials

Set them as environment variables, or put them in `~/.config/neckbeard/config.toml`. Environment variables take precedence.

```toml
# ~/.config/neckbeard/config.toml
anthropic_api_key    = "sk-ant-..."          # or rely on ANTHROPIC_API_KEY / `ant auth login`
reddit_client_id     = "..."
reddit_client_secret = "..."
reddit_user_agent    = "linux:neckbeard:v0.1.0 (by /u/YOUR_REDDIT_USERNAME)"
# model        = "claude-opus-5-5"   # synthesis model (NECKBEARD_MODEL)
# triage_model = "claude-opus-5-5"   # planning/triage/discovery model (NECKBEARD_TRIAGE_MODEL)
# allow_nsfw   = false               # include NSFW (18+) posts by default (NECKBEARD_ALLOW_NSFW)
```

| Env var | Purpose |
|---|---|
| `ANTHROPIC_API_KEY` | Claude API key (optional if you've run `ant auth login`) |
| `REDDIT_CLIENT_ID`, `REDDIT_CLIENT_SECRET` | Reddit app credentials (enables full mode) |
| `REDDIT_USER_AGENT` | `platform:app:version (by /u/username)`, as Reddit's API rules require |
| `NECKBEARD_MODEL`, `NECKBEARD_TRIAGE_MODEL` | Override models; point triage at a cheaper model to cut cost |
| `NECKBEARD_ALLOW_NSFW=true` | Include NSFW (18+) posts by default. Off unless set; override per query with `--nsfw` / `--no-nsfw` |
| `NECKBEARD_CACHE=false` | Disable the local cache (`~/.cache/neckbeard/cache.sqlite3`; threads 24h, searches 6h) |

### Getting Reddit API access

Since November 2025, new Reddit API apps need approval under Reddit's **Responsible Builder Policy**.
Unauthenticated `.json` endpoints return 403.

1. Log in and create an app at <https://www.reddit.com/prefs/apps>. Choose type **script**, and set the redirect URI to `http://localhost:8080` (unused).
2. Submit a data access request through Reddit's Responsible Builder Policy / developer support form.
   Draft answers to its questions are below. They are upfront about the AI summarization, because
   reviewers care most about where the data goes. Adjust the subreddit list to match what you actually ask about.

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

3. Once approved, set the three `REDDIT_*` values and run `neckbeard doctor`. Full mode switches on automatically.

## CLI

| Command | What it does |
|---|---|
| `neckbeard ask "question" [-d quick\|normal\|deep] [-s sub1,sub2] [-t day\|week\|month\|year\|all] [--nsfw] [--json]` | Full research + cited answer |
| `neckbeard search "query" [-s sub] [-t year] [-n 10] [--nsfw] [--json]` | Ranked thread list, no synthesis (Reddit API, or web search if unconfigured) |
| `neckbeard thread <url-or-id> [-n 50] [--nsfw] [--json]` | Print a thread's post and top comments (needs Reddit API) |
| `neckbeard doctor` | Check credentials and connectivity |

Add `-v` before the command (`neckbeard -v ask …`) for pipeline logs.

### NSFW and quarantined content

- **NSFW (18+) posts are excluded by default.** Pass `--nsfw` to include them for one query, or set
  `allow_nsfw = true` / `NECKBEARD_ALLOW_NSFW=true` to change the default. `--no-nsfw` forces them off.
  MCP tools take an `allow_nsfw` argument, which falls back to the same setting.
- **Quarantined subreddits are always excluded**, whatever the setting.
- In full mode the filter is enforced in code, using Reddit's `over_18` / `quarantine` flags on every
  search result, enriched web result, and fetched thread. In lite mode and on the web-search fallback
  for `search`, results carry no NSFW metadata, so exclusion is only an instruction to Claude (best-effort).

## MCP server

Register it with Claude Code:

```bash
claude mcp add neckbeard -- uv run --directory /mnt/databox/Development/neckbeard neckbeard-mcp
# or, after `uv tool install .`:
claude mcp add neckbeard -- neckbeard-mcp
```

Credentials come from `~/.config/neckbeard/config.toml`, or pass them with `claude mcp add -e REDDIT_CLIENT_ID=… …`.

| Tool | Cost | Description |
|---|---|---|
| `ask_reddit(question, depth, subreddits?, time_filter, response_format, allow_nsfw?)` | Claude credits, 30–90s | Synthesized, cited answer (markdown or JSON) |
| `search_reddit(query, subreddit?, time_filter, limit, allow_nsfw?)` | Free with Reddit API | Thread list with scores, comment counts and age |
| `get_thread(url_or_id, max_comments, allow_nsfw?)` | Free | Post + pruned top comments as markdown |

Agents that want to do their own reasoning can chain `search_reddit` → `get_thread` and skip the second Claude bill.

Inspect it interactively with `npx @modelcontextprotocol/inspector uv run neckbeard-mcp`.

## Cost

With the defaults (Claude Opus 5.5 for every stage), a `normal` question reads about 8 threads and costs
roughly $0.25–0.40. `quick` costs about a third of that. Lite mode is a single call with up to 6 web searches.
Setting `NECKBEARD_TRIAGE_MODEL=claude-haiku-5-5` makes planning, discovery and triage much cheaper.

## Development

```bash
uv run pytest            # offline tests: fake Reddit API + fake Claude
```

Layout: `reddit.py` (API client, pruning) · `llm.py` (Claude stages) · `pipeline.py` (orchestration) ·
`render.py` (markdown/JSON, citation resolution) · `cli.py` · `mcp_server.py` · `service.py` (shared wiring).
