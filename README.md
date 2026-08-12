# export-digest

A Claude Code skill that turns your **Claude.ai chat history**, **Claude Code sessions**, and **Cowork sessions** into one organized ZIP — grouped by project, with a single `onboarding.md` per project that lets you resume any past conversation on a fresh account without re-explaining anything.

## What it does

Every session gets sorted into `<source>/<project-title>/`. Each project folder contains:

- **`onboarding.md`** — a synthesized history of that project across all its sessions, ending with your exact last message, verbatim. Read this one file and you're ready to continue.
- One dated `.md` file per individual session, for anyone who wants a specific past conversation rather than the project's current state.

A top-level `_INDEX.md` links every project's `onboarding.md`, and lists anything skipped or written with a fallback so nothing is silently missing.

All writing is done by your own Claude Code session — nothing calls an external API, and no `ANTHROPIC_API_KEY` is required.

## Sources covered

| Source | How it's found |
|---|---|
| Claude.ai chats | Cloud-only — export from Settings → Privacy → Export data, then point this skill at the ZIP |
| Claude Code sessions | Local — auto-detected from the default per-OS location |
| Cowork sessions | Local — auto-detected the same way |

## Usage

Install this skill in your Claude Code skills directory, then in a Claude Code session (recommended model: **Sonnet** — reliable enough to follow the multi-step orchestration, without needing Opus-level cost) run:

```
/export-digest
```

It will ask for your Claude.ai export path (or you can skip and only process Claude Code / Cowork), ask what your resume summaries should emphasize, and then produce `claude_sessions.zip` in your working directory.

## Cost discipline

Per-session briefings (potentially hundreds) run on the cheapest/fastest model (`haiku`). Per-project synthesis (far fewer calls) runs on a stronger model (`sonnet`). Folder/file naming and the final compile step are deterministic scripts, never left to a model.

## Structure

```
export-digest/
├── SKILL.md              — the skill definition Claude Code reads
└── scripts/
    ├── extract_conversations.py     — parses a Claude.ai export
    ├── extract_local_sessions.py    — parses local Claude Code / Cowork sessions
    ├── plan_folders.py              — deterministically decides folder/file layout
    └── compile_digest.py            — assembles the final onboarding.md + _INDEX.md
```

## License

MIT — see [LICENSE](LICENSE).

## Author

[Nitin Ajayakumar](https://github.com/nitinajayakumar)
