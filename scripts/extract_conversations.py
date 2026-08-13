#!/usr/bin/env python3
"""
Stdlib-only preprocessor for a Claude.ai data export. No network calls, no
API key, no third-party packages. Unpacks conversations.json into one plain
text file per conversation, named after the conversation's own title, plus a
manifest that includes each conversation's exact last user message (needed
so the final continuation file can quote it verbatim, not paraphrase it).

A Team-plan org-wide export's conversations.json is a single array mixing
every member's conversations, disambiguated only by a nested account.uuid
field -- a personal Free/Pro/Max export just happens to have exactly one
distinct account.uuid. Rather than special-case that, every conversation is
always written under a per-account subdirectory (workdir/<account-slug>/...)
and tagged with account_uuid/account_label in the manifest, so two different
people's identically-titled conversations can never collide or get merged
downstream. account_label is resolved against users.json from the same
export when present, falling back to the bare uuid.

SAFE BY DEFAULT: if the export contains more than one distinct account,
this script REFUSES to run unless you pass either --only-account (uuid,
email, or full name -- every other account's conversations are skipped
before extraction: never transcribed, never written to disk, never handed
to any downstream agent) or the explicit --all-accounts opt-in for the rare
case where processing everyone really is intended (e.g. an inspection/audit
run by the Primary Owner). A run against a shared org-wide export must
never silently default to exporting more than the one account it's for.

Usage:
    python extract_conversations.py --export path/to/data-export.zip --workdir path/to/workdir
    python extract_conversations.py --export path/to/org-export.zip --workdir path/to/workdir --only-account jane@company.com
    python extract_conversations.py --export path/to/org-export.zip --workdir path/to/workdir --all-accounts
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


def load_users(export_path: Path) -> dict:
    """Best-effort load of users.json from the same export. Returns {uuid: user-dict}.
    Missing/unparseable users.json just means labels fall back to bare uuids -- never fatal."""
    try:
        if export_path.is_file() and export_path.suffix == ".zip":
            with zipfile.ZipFile(export_path) as zf:
                name = next((n for n in zf.namelist() if n.endswith("users.json")), None)
                if not name:
                    return {}
                with zf.open(name) as f:
                    data = json.load(f)
        elif export_path.is_dir():
            candidate = export_path / "users.json"
            if not candidate.exists():
                return {}
            data = json.loads(candidate.read_text(encoding="utf-8"))
        else:
            return {}
    except (json.JSONDecodeError, KeyError, OSError):
        return {}
    if not isinstance(data, list):
        return {}
    return {u["uuid"]: u for u in data if isinstance(u, dict) and u.get("uuid")}


def account_info(conversation: dict, users_by_uuid: dict):
    """Returns (account_uuid, account_label) for a conversation, or (None, None)
    if it carries no account field at all (unexpected, but not fatal)."""
    uuid = (conversation.get("account") or {}).get("uuid")
    if not uuid:
        return None, None
    user = users_by_uuid.get(uuid) or {}
    email = user.get("email_address")
    label = user.get("full_name") or (email.split("@")[0] if email else None) or uuid[:8]
    return uuid, label


def resolve_account_filter(filter_str: str, users_by_uuid: dict) -> str:
    """Resolve --only-account to a single account uuid. Accepts an exact
    uuid, or an email/full_name match (exact first, then substring) from
    users.json. Exits on zero or multiple matches -- an org-wide export
    mixes multiple people's conversations, so an ambiguous filter must
    never fall back to silently processing everyone (or the wrong person)."""
    if filter_str in users_by_uuid:
        return filter_str
    needle = filter_str.strip().lower()

    def matches(pred):
        return [uuid for uuid, u in users_by_uuid.items() if pred(u)]

    exact = matches(lambda u: needle in ((u.get("email_address") or "").lower(), (u.get("full_name") or "").lower()))
    found = exact or matches(
        lambda u: needle in (u.get("email_address") or "").lower() or needle in (u.get("full_name") or "").lower()
    )
    if len(found) == 1:
        return found[0]
    if not found:
        sys.exit(f"--only-account '{filter_str}' matched no account in users.json.")
    sys.exit(f"--only-account '{filter_str}' matched {len(found)} accounts -- use the exact email address or uuid instead.")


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


def account_slug_for(uuid: str, label: str, slug_by_uuid: dict, uuid_by_slug: dict) -> str:
    """Stable, collision-safe slug for an account_uuid. Two different accounts
    that happen to share a display label (e.g. two "Jane"s) must never
    resolve to the same slug -- that would silently merge their folders."""
    if uuid in slug_by_uuid:
        return slug_by_uuid[uuid]
    base = safe_slug(label)
    slug = base if base not in uuid_by_slug else f"{base}-{uuid[:6]}"
    slug_by_uuid[uuid] = slug
    uuid_by_slug[slug] = uuid
    return slug


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--export", required=True, help="Path to the export .zip or an already-extracted folder")
    ap.add_argument("--workdir", required=True, help="Directory to write one .txt per conversation + manifest.json")
    ap.add_argument("--max-chars", type=int, default=DEFAULT_MAX_CHARS, help="Truncate each conversation's transcript to this many characters (keeps head+tail) before agents read it")
    ap.add_argument("--only-account", default=None, help="Restrict extraction to one account (uuid, email, or full name from users.json) -- every other account's conversations are skipped entirely, never read, transcribed, or written to disk. Required whenever the export contains more than one account, unless --all-accounts is passed instead.")
    ap.add_argument("--all-accounts", action="store_true", help="Explicit opt-in to process every account in a multi-account export (e.g. a Primary Owner's own inspection/audit run). Without this or --only-account, a multi-account export is a hard error -- never silently processed as if it were one person's data.")
    args = ap.parse_args()

    export_path = Path(args.export)
    workdir = Path(args.workdir)
    workdir.mkdir(parents=True, exist_ok=True)

    conversations = load_conversations(export_path)
    if not isinstance(conversations, list):
        sys.exit("Unexpected conversations.json shape (expected a list).")
    users_by_uuid = load_users(export_path)

    distinct_account_uuids = {
        (c.get("account") or {}).get("uuid") for c in conversations if (c.get("account") or {}).get("uuid")
    }

    only_account_uuid = None
    if args.only_account:
        if not users_by_uuid:
            sys.exit("--only-account was given but no users.json was found in this export -- cannot resolve which account that is.")
        only_account_uuid = resolve_account_filter(args.only_account, users_by_uuid)
    elif len(distinct_account_uuids) > 1:
        if not args.all_accounts:
            sys.exit(
                f"This export contains {len(distinct_account_uuids)} distinct accounts, but no --only-account was "
                "given. Refusing to run: a shared/org-wide export must never be exported as if it belonged to one "
                "person, and must never silently default to exporting everyone either. Pass --only-account "
                "<your email> to export just your own conversations, or --all-accounts if you really intend to "
                "process every account (e.g. a Primary Owner audit run)."
            )

    manifest = []
    used_names = {}          # account_slug (or None) -> {base_slug: count}, scoped per account
    slug_by_uuid = {}
    uuid_by_slug = {}
    account_counts = {}      # account_slug (or None) -> conversation count, for the summary print
    skipped_other_accounts = 0
    for i, convo in enumerate(conversations, 1):
        conv_id = convo.get("uuid") or convo.get("id") or str(i)
        account_uuid, account_label = account_info(convo, users_by_uuid)

        if only_account_uuid and account_uuid != only_account_uuid:
            skipped_other_accounts += 1
            continue

        account_slug = account_slug_for(account_uuid, account_label, slug_by_uuid, uuid_by_slug) if account_uuid else None

        title, date, transcript, last_user_message = extract_conversation(convo)
        transcript = truncate(transcript, args.max_chars)

        target_dir = (workdir / account_slug) if account_slug else workdir
        target_dir.mkdir(parents=True, exist_ok=True)
        account_used_names = used_names.setdefault(account_slug, {})
        filename = unique_filename(title, account_used_names)
        filepath = target_dir / filename
        content = f"TITLE: {title}\nDATE: {date}\nID: {conv_id}\n---\n{transcript}"
        filepath.write_text(content, encoding="utf-8")

        account_counts[account_slug] = account_counts.get(account_slug, 0) + 1
        manifest.append({
            "id": conv_id,
            "title": title,
            "date": date,
            "file": f"{account_slug}/{filename}" if account_slug else filename,
            "chars": len(transcript),
            "empty": not transcript.strip(),
            "last_user_message": last_user_message,
            "source": "chat",
            "account_uuid": account_uuid,
            "account_label": account_label,
        })

    (workdir / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    empty_count = sum(1 for m in manifest if m["empty"])
    no_last_msg = sum(1 for m in manifest if not m["empty"] and not m["last_user_message"])
    print(f"Extracted {len(manifest)} conversation(s) to {workdir}")
    print(f"manifest.json written ({empty_count} empty; {no_last_msg} non-empty with no identifiable user message)")
    if only_account_uuid:
        label = next((m["account_label"] for m in manifest if m["account_uuid"] == only_account_uuid), only_account_uuid)
        print(f"--only-account filter active: kept {label} ({only_account_uuid}) only; "
              f"skipped {skipped_other_accounts} conversation(s) belonging to other accounts (never transcribed or written to disk).")
    elif len(account_counts) > 1:
        print(f"Multi-account export detected: {len(account_counts)} distinct accounts, kept in separate subfolders:")
        for slug, count in sorted(account_counts.items(), key=lambda kv: kv[1], reverse=True):
            print(f"  {slug or '(no account field)'}: {count} conversation(s)")
    elif None in account_counts:
        print("No account field found on any conversation -- conversations.json shape may have changed; verify before trusting downstream grouping.")


if __name__ == "__main__":
    main()
