#!/usr/bin/env python3
"""
Stdlib-only preprocessor for a Claude.ai data export. No network calls, no
API key, no third-party packages. Unpacks conversations.json into one plain
text file per conversation, named after the conversation's own title, plus a
manifest that includes each conversation's exact last user message (needed
so the final continuation file can quote it verbatim, not paraphrase it).

Usage:
    python extract_conversations.py --export path/to/data-export.zip --workdir path/to/workdir
"""

import argparse
import json
import re
import sys
import zipfile
from pathlib import Path

DEFAULT_MAX_CHARS = 40_000


def load_conversations(export_path: Path):
    if export_path.is_file() and export_path.suffix == ".zip":
        with zipfile.ZipFile(export_path) as zf:
            name = next((n for n in zf.namelist() if n.endswith("conversations.json")), None)
            if not name:
                sys.exit("conversations.json not found inside the ZIP.")
            with zf.open(name) as f:
                return json.load(f)
    elif export_path.is_dir():
        candidate = export_path / "conversations.json"
        if not candidate.exists():
            sys.exit(f"conversations.json not found in {export_path}")
        return json.loads(candidate.read_text(encoding="utf-8"))
    else:
        sys.exit(f"--export must be a .zip file or an extracted folder: {export_path}")


def message_text(m: dict) -> str:
    text = m.get("text")
    if not text and isinstance(m.get("content"), list):
        text = "\n".join(
            block.get("text", "") for block in m["content"] if isinstance(block, dict) and block.get("type") == "text"
        )
    if not text and isinstance(m.get("content"), str):
        text = m["content"]
    return text or ""


def is_user_message(m: dict) -> bool:
    sender = (m.get("sender") or m.get("role") or "").lower()
    return sender in ("human", "user")


def extract_conversation(conversation: dict):
    title = conversation.get("name") or conversation.get("title") or "Untitled conversation"
    date = conversation.get("created_at") or conversation.get("updated_at") or "unknown date"
    messages = conversation.get("chat_messages") or conversation.get("messages") or []

    lines = []
    last_user_message = None
    for m in messages:
        text = message_text(m)
        if not text:
            continue
        sender = m.get("sender") or m.get("role") or "unknown"
        lines.append(f"{sender}: {text}")
        if is_user_message(m):
            last_user_message = text  # keeps overwriting -> ends up as the LAST one

    return title, date, "\n\n".join(lines), last_user_message


def truncate(text: str, max_chars: int) -> str:
    if len(text) <= max_chars:
        return text
    head = text[: max_chars // 2]
    tail = text[-max_chars // 2 :]
    return f"{head}\n\n[... conversation truncated for length ...]\n\n{tail}"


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


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--export", required=True, help="Path to the export .zip or an already-extracted folder")
    ap.add_argument("--workdir", required=True, help="Directory to write one .txt per conversation + manifest.json")
    ap.add_argument("--max-chars", type=int, default=DEFAULT_MAX_CHARS, help="Truncate each conversation's transcript to this many characters (keeps head+tail) before agents read it")
    args = ap.parse_args()

    export_path = Path(args.export)
    workdir = Path(args.workdir)
    workdir.mkdir(parents=True, exist_ok=True)

    conversations = load_conversations(export_path)
    if not isinstance(conversations, list):
        sys.exit("Unexpected conversations.json shape (expected a list).")

    manifest = []
    used_names = {}
    for i, convo in enumerate(conversations, 1):
        conv_id = convo.get("uuid") or convo.get("id") or str(i)
        title, date, transcript, last_user_message = extract_conversation(convo)
        transcript = truncate(transcript, args.max_chars)
        filename = unique_filename(title, used_names)
        filepath = workdir / filename
        content = f"TITLE: {title}\nDATE: {date}\nID: {conv_id}\n---\n{transcript}"
        filepath.write_text(content, encoding="utf-8")
        manifest.append({
            "id": conv_id,
            "title": title,
            "date": date,
            "file": filename,
            "chars": len(transcript),
            "empty": not transcript.strip(),
            "last_user_message": last_user_message,
            "source": "chat",
        })

    (workdir / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    empty_count = sum(1 for m in manifest if m["empty"])
    no_last_msg = sum(1 for m in manifest if not m["empty"] and not m["last_user_message"])
    print(f"Extracted {len(manifest)} conversation(s) to {workdir}")
    print(f"manifest.json written ({empty_count} empty; {no_last_msg} non-empty with no identifiable user message)")


if __name__ == "__main__":
    main()
