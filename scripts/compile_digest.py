#!/usr/bin/env python3
"""
Deterministically assembles the final continuation files from plan.json
(written by plan_folders.py). No AI, no API key, no third-party packages
-- this is the step that decides filenames, folders, and verbatim
content, and it must stay pure code.

Output layout per folder (<out>/<source>/<folder-slug>/, or
<out>/<source>/<account-slug>/<folder-slug>/ for folders that carry an
account_uuid -- see plan_folders.py's docstring for why):
    onboarding.md      -- the folder's single entry point: synthesized
                           history across every session in the folder,
                           ending with the LATEST session's exact verbatim
                           last message. Always present, one per folder.
    <date>.md           -- one per session, unchanged from before, for
                           anyone who wants a specific past session.

Nothing here is sourced from an agent except two kinds of prose, both
read from plain text files keyed by an id that plan.json already fixed
-- never re-derived, so content can never attach to the wrong file:
  - per-session briefings:   <briefings>/{session id}.txt
  - per-folder synthesis:    <onboarding-briefings>/{folder_slug, sanitized}.txt
    (only present for folders with 2+ sessions; single-session folders
    fall back to that session's own briefing automatically.)

Usage:
    python compile_digest.py --plan plan.json --briefings path/to/briefings \
        --onboarding-briefings path/to/onboarding_briefings --out path/to/output_folder
"""

import argparse
import json
import re
from pathlib import Path


def safe_id(raw_id: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_-]+", "_", str(raw_id))


def read_if_exists(path: Path):
    return path.read_text(encoding="utf-8").strip() if path.exists() else None


def render_session_file(session: dict) -> str:
    header_lines = [f"# {session['title']}", f"*{session['date']}*"]
    if session.get("project"):
        header_lines[-1] += f" — project: `{session['project']}`"
    header = "\n".join(header_lines)

    last_msg = session.get("last_user_message") or (
        "No user-authored message was found for this session "
        "(it may have been command-only, or all activity was tool output)."
    )
    briefing = session.get("_briefing") or "[No context briefing was generated for this session.]"

    return (
        f"{header}\n\n"
        f"> To resume: paste this entire file into a new Claude conversation, then continue from there.\n\n"
        f"## Context — where this left off\n{briefing}\n\n"
        f"## Your last message in this session (verbatim)\n{last_msg}\n"
    )


def folder_path_parts(folder: dict) -> list:
    """path_parts is written by plan_folders.py; falls back to the old
    two-level layout for a plan.json produced by a version predating
    per-account nesting."""
    return folder.get("path_parts") or [folder["source"], folder["folder_slug"]]


def render_onboarding(folder: dict, synthesis: str) -> str:
    sessions = folder["sessions"]
    latest = sessions[-1]
    earliest = sessions[0]
    n = len(sessions)
    span = f"one session ({latest['date']})" if n == 1 else f"{n} sessions, from {earliest['date']} to {latest['date']}"

    heading = f"# {folder['title']} — Onboarding"
    if folder.get("account_label"):
        heading += f" ({folder['account_label']})"

    lines = [
        heading,
        "",
        f"This project has {span}.",
        "",
        "> To resume: paste this entire file into a new Claude conversation, then continue from there.",
        "",
        "## History & current state",
        synthesis,
        "",
        "## Sessions in this folder",
    ]
    for s in sessions:
        lines.append(f"- [{s['date']}]({s['filename']})")
    lines += [
        "",
        f"## Your last message ({latest['date']}, most recent session, verbatim)",
        latest.get("last_user_message") or "No user-authored message was found for the most recent session.",
        "",
    ]
    return "\n".join(lines)


def fallback_synthesis(folder: dict, briefings_dir: Path) -> str:
    """Used only if a 2+-session folder's synthesis file is missing (e.g. the
    agent call failed) -- a plain concatenation beats a missing document."""
    parts = []
    for s in folder["sessions"]:
        brief = read_if_exists(briefings_dir / f"{safe_id(s['id'])}.txt") or "[no briefing available]"
        parts.append(f"**{s['date']}:** {brief}")
    return "\n\n".join(parts)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--plan", required=True, help="Path to plan.json from plan_folders.py")
    ap.add_argument("--briefings", required=True, help="Directory of <session id>.txt per-session briefings")
    ap.add_argument("--onboarding-briefings", required=True, help="Directory of <folder slug>.txt per-folder syntheses (2+ session folders only)")
    ap.add_argument("--out", required=True, help="Output folder to write into")
    args = ap.parse_args()

    plan = json.loads(Path(args.plan).read_text(encoding="utf-8"))
    briefings_dir = Path(args.briefings)
    onboarding_dir = Path(args.onboarding_briefings)
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    partial_sessions = []       # sessions with no per-session briefing found
    partial_onboarding = []     # 2+ session folders with no synthesis found (used fallback)

    for folder in plan["folders"]:
        folder_dir = out_dir.joinpath(*folder_path_parts(folder))
        folder_dir.mkdir(parents=True, exist_ok=True)

        for session in folder["sessions"]:
            briefing = read_if_exists(briefings_dir / f"{safe_id(session['id'])}.txt")
            if briefing is None:
                partial_sessions.append(session)
            session["_briefing"] = briefing
            (folder_dir / session["filename"]).write_text(render_session_file(session), encoding="utf-8")

        if len(folder["sessions"]) == 1:
            synthesis = folder["sessions"][0]["_briefing"] or "[No context briefing was generated for this session.]"
        else:
            synthesis = read_if_exists(onboarding_dir / f"{safe_id(folder['folder_slug'])}.txt")
            if synthesis is None:
                synthesis = fallback_synthesis(folder, briefings_dir)
                partial_onboarding.append(folder)

        (folder_dir / "onboarding.md").write_text(render_onboarding(folder, synthesis), encoding="utf-8")

    # _INDEX.md
    lines = ["# Index of continuation files", ""]
    by_source = {}
    for folder in plan["folders"]:
        by_source.setdefault(folder["source"], []).append(folder)

    total_sessions = sum(len(f["sessions"]) for f in plan["folders"])
    lines.append(f"{len(plan['folders'])} project folder(s), {total_sessions} session(s) total, "
                 f"across {len(by_source)} source(s). Every folder has an onboarding.md — start there.")
    lines.append(f"{len(plan['skipped_empty'])} session(s) skipped (empty).")
    lines.append("")

    for source, folders in sorted(by_source.items()):
        lines.append(f"## {source} ({len(folders)} project(s))")
        lines.append("")
        for folder in sorted(folders, key=lambda f: (f.get("account_label") or "", f["title"])):
            rel = "/".join(folder_path_parts(folder))
            title_line = f"### {folder['title']}"
            if folder.get("account_label"):
                title_line += f" — {folder['account_label']}"
            title_line += f" — **[onboarding]({rel}/onboarding.md)**"
            lines.append(title_line)
            for s in folder["sessions"]:
                lines.append(f"  - [{s['date']}]({rel}/{s['filename']})")
            lines.append("")

    if plan["skipped_empty"]:
        lines.append("## Skipped (empty, no content)")
        lines.append("")
        for e in plan["skipped_empty"]:
            lines.append(f"- {e['title']} — {e['date']} — {e.get('source', 'unknown')}")
        lines.append("")

    if partial_sessions or partial_onboarding:
        lines.append("## Written with a fallback (agent output was missing)")
        lines.append("")
        for s in partial_sessions:
            lines.append(f"- session without a briefing: {s['title']} — {s['date']}")
        for f in partial_onboarding:
            lines.append(f"- folder without a synthesized onboarding (used concatenated briefings instead): {f['title']}")
        lines.append("")

    (out_dir / "_INDEX.md").write_text("\n".join(lines), encoding="utf-8")

    print(f"Wrote {len(plan['folders'])} folder(s), {total_sessions} session(s) to {out_dir}")
    for source, folders in sorted(by_source.items()):
        print(f"  {source}/: {len(folders)} project folder(s)")
    print(f"Skipped (empty): {len(plan['skipped_empty'])}")
    print(f"Sessions without a briefing: {len(partial_sessions)}")
    print(f"Folders without a synthesized onboarding: {len(partial_onboarding)}")


if __name__ == "__main__":
    main()
