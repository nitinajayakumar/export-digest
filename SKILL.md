---
name: export-digest
description: Turns Claude.ai chat history, Claude Code sessions, and Claude Cowork sessions into one ZIP, grouped into one folder per project/title, each folder containing an onboarding.md (a synthesized history of every session in that project, ending with the exact last message from the most recent one) plus one dated file per individual session — so the user can select any single project folder, read onboarding.md, and be ready to continue exactly where they left off. Uses the current Claude Code session's own model access (cheap model for bulk extraction, a stronger model only for the smaller number of cross-session syntheses) — no separate Anthropic API key required. Trigger on "summarize my claude export", "export-digest", "/export-digest", "continue my claude sessions", "resume my claude chats", "summary of my code, cowork and chat sessions".
user_invocable: true
license: MIT
metadata:
  author: https://github.com/nitinajayakumar
---

# Export Digest — Resumable Onboarding from Claude Chat/Code/Cowork

The end goal, stated plainly: after an account migration (or just time
passing), the user must be able to pick up **any lost session of their
choice** and continue it on a fresh account. The deliverable is a ZIP,
organized `<source>/<project-title>/`, where **every folder has one
`onboarding.md`** — read that one file and you're ready to continue that
project. Individual sessions still exist as dated `.md` files inside the
same folder, for anyone who wants a specific past session rather than the
project's current state. All writing is done by this session's own
agents — nothing calls an external API and no `ANTHROPIC_API_KEY` is needed.

Three sources, two very different situations:
- **Claude.ai chats** are cloud-only — the user must export them first
  (Settings → Privacy → Export data → emailed link, expires in 24h → ZIP).
- **Claude Code** and **Cowork** sessions already live as local files on this
  machine — no export step, auto-detected from their default OS locations.

**Non-negotiable requirements, all enforced by code, never by a model:**
1. Every session's exact, word-for-word last message must appear verbatim
   somewhere real — never a paraphrase, never AI-regenerated. `onboarding.md`
   shows the **most recent** session's last message as "where you left off";
   each dated file shows *its own* session's last message.
2. Every folder/filename and every verbatim quote is decided by
   deterministic code (`plan_folders.py` then `compile_digest.py`), never by
   an agent re-deriving a name from a title. Two sessions sharing a title
   land in the same folder (grouped, not merged — separate dated files
   inside); two *different* titles that happen to slug identically must get
   disambiguated folders, never merge into one. Agents never choose or touch
   a folder/filename — they only ever write prose to a file already named by
   an id `plan_folders.py` fixed in advance.
3. **Every folder gets an `onboarding.md`, no exceptions** — including
   single-session folders (built free, from that session's own briefing —
   no agent call needed) and any folder whose synthesis agent call fails
   (falls back to a plain concatenation of that folder's briefings, so the
   file always exists even if it's not as polished).

**Token/cost discipline, tiered by stakes:** Step 5's per-session briefings
(potentially hundreds of calls) run on the **cheapest/fastest model**
(`haiku`) — this is flat extraction, not reasoning. Step 6's per-folder
onboarding synthesis (far fewer calls — one per multi-session project, not
per session) runs on a **stronger model** (`sonnet`) — this is the document
the whole feature exists for, weaving several sessions into one coherent
narrative is a harder task than flat extraction, and there are few enough
of these calls that the cost delta is small. Combined with the extraction
scripts' built-in transcript truncation (~40K chars/session, head+tail),
this keeps spend well below running everything on a frontier model with
untruncated transcripts.

---

## Step 1 — Locate sources

Ask the user for the path to their Claude.ai export (`.zip` or extracted
folder) — or confirm they want to skip chat history and only do Code/Cowork.
Claude Code and Cowork need no path from the user; they're read from their
default per-OS locations automatically in Step 2.

If the export might be a Team-plan org-wide export (only a Primary Owner
can produce one, and it mixes every member's conversations in a single
`conversations.json`) rather than a personal Free/Pro/Max export, ask whose
account this run is for before Step 2, and pass that as `--only-account` —
never process every member's data just because the file on disk contains
it. This is enforced by the script itself, not just guidance: if
`conversations.json` contains more than one distinct account and neither
`--only-account` nor `--all-accounts` is passed, `extract_conversations.py`
hard-errors before writing anything, rather than silently defaulting to
exporting everyone. A quick structural check (does `users.json` inside the
export list more than one entry?) confirms which situation you're in if
it's unclear.

## Step 2 — Extract (no API, stdlib only, exact last message captured)

Run whichever of these apply, into separate scratch directories:

```
python "<skill dir>/scripts/extract_conversations.py" --export <export path> --workdir <scratch dir A>
python "<skill dir>/scripts/extract_local_sessions.py" --workdir <scratch dir B>
```

Both accept `--max-chars` (default 40000) if the user wants richer/thinner
context per session — mention this exists, don't ask unless they bring it up.
`extract_local_sessions.py` defaults to `--source both`; pass `--source
code` or `--source cowork` to run just one; `--code-root`/`--cowork-root`
override auto-detection for unusual installs.

Each produces a `manifest.json`. Every entry has `id`, `title`, `date`,
`file`, `chars`, `empty`, `last_user_message`, `source` (`"chat"` /
`"claude-code"` / `"cowork"`), and — for code/cowork — `project`. If a
source turns up nothing (no export path given, no Cowork folder on this
machine), that's not an error — say so and continue with what exists.

Chat entries also carry `account_uuid`/`account_label`. A Team-plan
org-wide export's `conversations.json` is one array mixing every member's
conversations, distinguished only by a nested `account.uuid` — a personal
export just happens to have exactly one distinct value. `extract_conversations.py`
cross-references `users.json` from the same export to
resolve a human-readable label, writes each account's `.txt` files into
its own subfolder under the chat workdir, and scopes filename-collision
handling per account — so two different people's identically-titled
conversations can never land in the same file or get flattened together.

`extract_conversations.py --only-account <uuid|email|full name>` restricts
extraction to one account — every other account's conversations are
skipped before extraction, never transcribed or written to disk. Use this
whenever the export might contain more than one person's data and the run
is on behalf of a single employee (see Step 1). An ambiguous or unmatched
`--only-account` value is a hard error, not a silent fall-through to
processing everyone — and so is omitting it entirely against a multi-account
export; pass `--all-accounts` instead if processing every account is
genuinely intended.

## Step 3 — Plan folders (deterministic script, not an agent)

```
python "<skill dir>/scripts/plan_folders.py" --manifest <scratch dir A>/manifest.json --manifest <scratch dir B>/manifest.json --out <scratch>/plan.json
```

(Omit a `--manifest` flag for any source not run in Step 2.) This decides,
once and for all, where every non-empty session will live —
`<source>/<folder-slug>/<date>.md`, or one level deeper,
`<source>/<account-slug>/<folder-slug>/<date>.md`, for any entry carrying
an `account_uuid` (chat sessions) — and groups them by folder. Folders are
keyed on `(source, account_uuid, title-slug)`, never on title alone, so two
different accounts' identically-titled conversations always get separate
folders while repeat sessions from the *same* account with the same title
still land together (grouped, not merged — each keeps its own dated file).
Its printed summary tells you how many folders have 2+ sessions (need a
Step 6 synthesis call) versus exactly 1 (don't), and how many distinct
accounts were found. Everything downstream reads this plan; nothing
recomputes grouping.

## Step 4 — Ask what the resume context should emphasize

Ask via `AskUserQuestion` (multiSelect: true) — this shapes both the
per-session briefings (Step 5) and the per-folder synthesis (Step 6):
- Technical/code decisions and implementation state
- Action items and what's still pending
- Key decisions made and the reasoning behind them
- People, clients, and stakeholders involved
- Deadlines and scheduling
- Open questions and unresolved blockers
- Budgets, metrics, and other quantities
- General context only, no particular focus

The user can also give free text instead of/alongside picking options — fold
that into the focus instruction given to agents in Steps 5 and 6.

## Step 5 — Per-session briefings (parallel agents, cheap model)

Create a scratch directory for briefings (e.g. `<scratch>/briefings`).

Before dispatching, tell the user the scale (e.g. "142 sessions found across
chat/code/cowork → roughly 36 agent calls on the cheap model, plus ~9 folder
syntheses on a stronger model") so they know what they're kicking off.

Batch the plan's non-empty sessions into groups of ~3-4 (small batches —
this model is doing focused extraction, not deep reasoning). Dispatch one
agent per batch, all in parallel, **always on the cheapest/fastest model**
(`model: "haiku"` on the Agent tool; `{model: 'haiku', effort: 'low'}` on
the Workflow tool): if the Workflow tool is available this session, use it
(one `pipeline()`/`parallel()` call over the batches); otherwise issue the
batch Agent tool calls together in a single message.

Each agent's prompt must include: the extracted-`.txt` working directory
and the exact filenames + ids in its batch; the briefings directory path;
the chosen focus from Step 4; and this instruction — "For each file, read
it, then write a context briefing (not a generic summary) to `<briefings
dir>/{id}.txt` — a completely fresh Claude session would need this to pick
up the exact session/conversation and keep working on it without
re-explanation: what the goal/task was, what was decided or built so far,
the current state, and any open threads. If the file has a PROJECT line,
mention it if relevant. Be concrete — name specifics, not generic
descriptions. Pay special attention to: {focus}. Write ONLY the briefing
prose to that file — no title, no headers, no restating the session's last
message (that's added separately from exact source data). Use the
session's own `id`, not its title, for the output filename."

No parsing of agent output afterward — each agent writes its own file
directly, keyed by id.

## Step 6 — Per-folder onboarding synthesis (parallel agents, stronger model)

Create a scratch directory for these (e.g. `<scratch>/onboarding_briefings`).
Only folders with **2+ sessions** need a call here — skip single-session
folders entirely (`compile_digest.py` builds their `onboarding.md` for free
from the one briefing that already exists).

Dispatch one agent per multi-session folder, in parallel, **on a stronger
model** (`model: "sonnet"` on the Agent tool; `{model: 'sonnet'}` on the
Workflow tool — no `effort` override needed, this is the step worth the
extra reasoning). Use the Workflow tool if available, otherwise batch the
Agent tool calls together in one message.

Each agent's prompt must include: for every session in that folder, in date
order — its date and the content of its `<briefings dir>/{id}.txt` (already
written in Step 5, so this agent never re-reads raw transcripts, only the
short briefings — that's what keeps this step cheap despite the stronger
model); the chosen focus from Step 4; and this instruction — "Write a
chronological synthesis of this project across all these sessions: what
happened over time, how the work evolved session to session, and the
current state as of the most recent one. Pay special attention to: {focus}.
Write ONLY the synthesis prose to `<onboarding-briefings dir>/{folder
slug}.txt` — no title, no headers, no restating any session's last message
(the most recent one is added separately from exact source data)." Give it
the folder's `folder_slug` (from `plan.json`) as the exact output filename,
not something it derives itself.

## Step 7 — Compile (deterministic script, not an agent)

```
python "<skill dir>/scripts/compile_digest.py" --plan <scratch>/plan.json --briefings <briefings dir> --onboarding-briefings <onboarding_briefings dir> --out <output folder>
```

For every folder in the plan this writes: one dated `.md` per session (as
before), plus one `onboarding.md` — synthesis from Step 6 if the folder had
one, or the lone session's own briefing if the folder only had one session,
or a plain concatenation of that folder's briefings if a Step 6 call was
expected but its output is missing. `onboarding.md` always ends with the
**most recent** session's exact verbatim last message. One `_INDEX.md` at
the top links every folder's `onboarding.md` first, then its individual
dated sessions, then lists any skipped (empty) sessions and any fallback
cases so nothing is silently missing.

Do not hand-write or re-derive any of this — if the script's output looks
wrong, fix the script or its inputs, don't patch the result by hand.

## Step 8 — Zip and clean up

Zip the entire output folder from Step 7 into one deliverable file (ask the
user where, default `claude_sessions.zip` in the current directory). Then
delete every scratch directory from Steps 2/3/5/6 and the unzipped Step 7
output folder — only the final ZIP should remain. Report the ZIP's path,
folder/session counts per source (from `compile_digest.py`'s own printed
summary), and any skipped or fallback cases.

---

## Notes

- On a Team plan, regular members have no self-serve export — only the
  org's Primary Owner can export, and doing so produces a single
  org-wide `conversations.json` mixing every member's conversations (see
  Step 2/3 above for how `account_uuid` keeps them from ever merging).
  This was confirmed by inspecting a real Team-plan org export, not
  assumed from Anthropic's documentation, which doesn't specify the
  multi-user shape. `design_chats/*.json` and `memories.json` also
  appeared in that export (the latter keyed by `account_uuid`, the same
  way) — neither is currently read by any script here; treat them as
  out of scope until a future revision adds support, don't assume they're
  covered.
- Claude Code stores per-subagent execution logs alongside real sessions
  (`subagents/agent-*.jsonl`) — these are internal delegated work, not
  something the human directly typed into, and the bundled script already
  excludes them. If a future Claude Code version changes this layout, watch
  for a sudden spike in "empty" sessions as the tell.
- On Windows, the Store-installed Claude app can expose the same Cowork
  session files under two different paths (an AppData\Roaming path and an
  AppData\Local\Packages MSIX path pointing at the same underlying files).
  The script dedupes by resolved file path — if a source's count looks
  doubled, that dedup is what to check first.
- For Claude Code/Cowork specifically, "the user's message" means genuinely
  human-typed text — not a tool result (tool outputs are technically sent
  back as `user`-role turns in the underlying transcript format), and not
  any of several harness-injected patterns that also arrive as `user`-role
  turns: slash-command echoes, auto-generated continuation summaries,
  `<task-notification>` blocks (a background agent's own completion event,
  fed back into the transcript — not something typed), or a Skill-tool
  invocation's full injected file content (starts `Base directory for this
  skill:`). All of these were found by running this skill against real
  session data, not guessed — if a future Claude Code version introduces
  another synthetic-content pattern, expect it to show up the same way: a
  `last_user_message` that's implausibly long or structurally odd for
  something a person typed. The extraction script already filters the
  known patterns — trust its `last_user_message` field over anything an
  agent thinks it read in the raw transcript.
- Large collections (dozens to hundreds of Claude Code/Cowork sessions are
  normal for an active user) are exactly why Step 5 uses small batches on
  the cheap model, Step 6 only runs for folders that actually need a
  synthesis, and Step 7 is a script, not an agent — all three are cost and
  correctness safeguards that matter more as scale grows, not less.
- Never guess at session or folder content if agent output is missing —
  that's what `compile_digest.py`'s fallback paths (per-session and
  per-folder) are for; both are visible in `_INDEX.md`, never silent.
