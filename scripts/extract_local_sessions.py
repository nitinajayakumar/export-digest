#!/usr/bin/env python3
"""
Stdlib-only preprocessor for Claude Code and Claude Cowork sessions. Both
already live as local JSONL files (no export/download needed) and, because
Cowork tasks run Claude Code sandboxes internally, both use the same
transcript event schema -- this script parses both with one code path.

No network calls, no API key, no third-party packages.

Usage:
    python extract_local_sessions.py --workdir path/to/workdir
    python extract_local_sessions.py --workdir path/to/workdir --source code
    python extract_local_sessions.py --workdir path/to/workdir --code-root X --cowork-root Y
"""

import argparse
import json
import re
import sys
from pathlib import Path

DEFAULT_MAX_CHARS = 40_000

# Content that LOOKS like a user-typed message but isn't -- harness-injected
# wrapper text (slash-command echoes) or an auto-generated compaction summary.
SYNTHETIC_PREFIXES = (
    "<local-command-caveat>",
    "<command-name>",
    "<command-message>",
    "<command-args>",
    "<local-command-stdout>",
    "This session is being continued from a previous conversation",
    "<task-notification>",  # background-agent completion event, fed back as a user turn
    "Base directory for this skill:",  # Skill-tool invocation injects the full skill file as user content
)


def default_code_root() -> Path:
    return Path.home() / ".claude" / "projects"


def default_cowork_roots() -> list:
    home = Path.home()
    candidates = [
        home / "Library" / "Application Support" / "Claude" / "local-agent-mode-sessions",  # macOS
        home / ".config" / "Claude" / "local-agent-mode-sessions",  # Linux
        Path.home() / "AppData" / "Roaming" / "Claude" / "local-agent-mode-sessions",  # Windows native
    ]
    packages_dir = Path.home() / "AppData" / "Local" / "Packages"
    if packages_dir.is_dir():
        for pkg in packages_dir.glob("Claude_*"):
            candidates.append(pkg / "LocalCache" / "Roaming" / "Claude" / "local-agent-mode-sessions")
    return [c for c in candidates if c.is_dir()]


def find_transcript_files(root: Path):
    if not root.is_dir():
        return []
    return [
        p for p in root.rglob("*.jsonl")
        if p.name != "audit.jsonl"
        and not p.name.startswith("agent-")  # subagent execution logs, not a human-facing session
        and "subagents" not in p.parts
    ]


def is_synthetic(text: str) -> bool:
    stripped = text.lstrip()
    return any(stripped.startswith(p) for p in SYNTHETIC_PREFIXES)


def message_text_and_markers(content):
    """Returns (text, markers) for one message's content, whether str or block list."""
    if isinstance(content, str):
        return content, []
    if not isinstance(content, list):
        return "", []

    text_parts = []
    markers = []
    for block in content:
        if not isinstance(block, dict):
            continue
        btype = block.get("type")
        if btype == "text":
            text_parts.append(block.get("text", ""))
        elif btype == "tool_use":
            markers.append(f"[used tool: {block.get('name', 'unknown')}]")
        elif btype == "tool_result":
            markers.append("[tool result received]")
        elif btype == "image":
            markers.append("[image attached]")
        elif btype in ("thinking", "redacted_thinking"):
            pass  # internal reasoning, not part of the visible transcript
    return "\n".join(text_parts), markers


def parse_session(path: Path, source: str, max_chars: int):
    custom_title = None
    ai_title = None
    first_timestamp = None
    project = None
    lines_out = []
    last_user_message = None
    first_user_text = None

    with path.open(encoding="utf-8") as f:
        for raw in f:
            raw = raw.strip()
            if not raw:
                continue
            try:
                e = json.loads(raw)
            except json.JSONDecodeError:
                continue

            if e.get("type") == "custom-title":
                custom_title = e.get("customTitle") or custom_title
                continue
            if e.get("type") == "ai-title":
                ai_title = e.get("aiTitle") or ai_title
                continue
            if e.get("isSidechain"):
                continue

            ts = e.get("timestamp")
            if ts and first_timestamp is None:
                first_timestamp = ts
            if not project and e.get("cwd"):
                project = e["cwd"]

            etype = e.get("type")
            if etype not in ("user", "assistant"):
                continue
            message = e.get("message") or {}
            content = message.get("content")
            text, markers = message_text_and_markers(content)
            text = (text or "").strip()

            if etype == "user" and text and not is_synthetic(text):
                if first_user_text is None:
                    first_user_text = text
                last_user_message = text  # keeps overwriting -> ends up as the LAST genuine one

            display = text if text else ""
            for m in markers:
                display = f"{display}\n{m}" if display else m
            if display:
                lines_out.append(f"{etype}: {display}")

    title = custom_title or ai_title
    if not title and first_user_text:
        m = re.match(r"^Session Name:\s*(.+?)\s*(?:\n|$)", first_user_text)
        if m:
            title = m.group(1).strip()
    if not title and first_user_text:
        title = first_user_text[:60].strip()
    if not title:
        title = f"Untitled {source} session"

    transcript = "\n\n".join(lines_out)
    if len(transcript) > max_chars:
        head = transcript[: max_chars // 2]
        tail = transcript[-max_chars // 2 :]
        transcript = f"{head}\n\n[... transcript truncated for length ...]\n\n{tail}"

    return {
        "title": title,
        "date": first_timestamp or "unknown date",
        "project": project,
        "transcript": transcript,
        "last_user_message": last_user_message,
    }


def safe_slug(text: str, max_len: int = 60) -> str:
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", text).strip("-").lower()
    return slug[:max_len] or "untitled"


def unique_filename(title: str, used: dict) -> str:
    base = safe_slug(title)
    if base not in used:
        used[base] = 1
        return f"{base}.txt"
    used[base] += 1
    return f"{base}-{used[base]}.txt"


def process_root(root: Path, source: str, workdir: Path, manifest: list, used_names: dict, seen_real_paths: set, max_chars: int):
    files = find_transcript_files(root)
    new_files = []
    for p in files:
        real = p.resolve()
        if real in seen_real_paths:
            continue  # same file reached via a different path (e.g. Windows Store symlinking)
        seen_real_paths.add(real)
        new_files.append(p)
    files = new_files
    for path in files:
        parsed = parse_session(path, source, max_chars)
        filename = unique_filename(parsed["title"], used_names)
        filepath = workdir / filename
        header = f"TITLE: {parsed['title']}\nDATE: {parsed['date']}\nSOURCE: {source}\nPROJECT: {parsed['project']}\nID: {path.stem}\n---\n"
        filepath.write_text(header + parsed["transcript"], encoding="utf-8")
        manifest.append({
            "id": path.stem,
            "title": parsed["title"],
            "date": parsed["date"],
            "project": parsed["project"],
            "file": filename,
            "chars": len(parsed["transcript"]),
            "empty": not parsed["transcript"].strip(),
            "last_user_message": parsed["last_user_message"],
            "source": source,
        })
    return len(files)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--workdir", required=True)
    ap.add_argument("--source", choices=["code", "cowork", "both"], default="both")
    ap.add_argument("--code-root", default=None, help="Override the Claude Code projects directory")
    ap.add_argument("--cowork-root", action="append", default=None, help="Override Cowork sessions directory (repeatable)")
    ap.add_argument("--max-chars", type=int, default=DEFAULT_MAX_CHARS, help="Truncate each session's transcript to this many characters (keeps head+tail) before agents read it -- keep this modest, the summarizing agent doesn't need the whole thing")
    args = ap.parse_args()

    workdir = Path(args.workdir)
    workdir.mkdir(parents=True, exist_ok=True)

    manifest = []
    used_names = {}
    seen_real_paths = set()

    if args.source in ("code", "both"):
        code_root = Path(args.code_root) if args.code_root else default_code_root()
        n = process_root(code_root, "claude-code", workdir, manifest, used_names, seen_real_paths, args.max_chars)
        print(f"Claude Code: {n} session file(s) found under {code_root}")

    if args.source in ("cowork", "both"):
        cowork_roots = [Path(p) for p in args.cowork_root] if args.cowork_root else default_cowork_roots()
        if not cowork_roots:
            print("Cowork: no local-agent-mode-sessions folder found on this machine.")
        for root in cowork_roots:
            n = process_root(root, "cowork", workdir, manifest, used_names, seen_real_paths, args.max_chars)
            print(f"Cowork: {n} session file(s) found under {root}")

    (workdir / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    empty_count = sum(1 for m in manifest if m["empty"])
    no_last_msg = sum(1 for m in manifest if not m["empty"] and not m["last_user_message"])
    print(f"\nExtracted {len(manifest)} session(s) total to {workdir}")
    print(f"manifest.json written ({empty_count} empty; {no_last_msg} non-empty with no identifiable user message)")


if __name__ == "__main__":
    main()
