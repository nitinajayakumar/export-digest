#!/usr/bin/env python3
"""
Deterministic grouping step. No AI, no API key, no third-party packages.
Reads manifest.json file(s) and decides, once, where every session will
live: <source>/<folder-slug>/<date>.md (or, for manifest entries carrying
an account_uuid -- i.e. chat sessions from a Claude.ai export, which may be
a Team-plan org export mixing multiple people -- one level deeper:
<source>/<account-slug>/<folder-slug>/<date>.md). This is the single source
of truth other steps read from -- nothing downstream recomputes grouping,
so there is never a risk of two independently-computed groupings
disagreeing about where a session belongs.

Folders are keyed on (source, account_uuid, title-slug), never on title
alone: two different accounts' identically-titled conversations must never
land in the same folder, while repeat sessions with the same title from the
SAME account are still meant to share one folder (grouped, not merged --
each keeps its own dated file inside).

Usage:
    python plan_folders.py --manifest chatdir/manifest.json --manifest localdir/manifest.json --out plan.json
"""

import argparse
import json
import re
import sys
from pathlib import Path


def safe_slug(text: str, max_len: int = 60) -> str:
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", text).strip("-").lower()
    return slug[:max_len] or "untitled"


def date_slug(date_str) -> str:
    if not date_str or date_str == "unknown date":
        return "undated"
    m = re.match(r"^(\d{4}-\d{2}-\d{2})", str(date_str))
    if m:
        return m.group(1)
    return safe_slug(str(date_str), max_len=20)


def load_manifest(path: Path):
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, list):
        sys.exit(f"Unexpected manifest shape in {path} (expected a list).")
    return data


def unique_in(used: dict, base: str) -> str:
    if base not in used:
        used[base] = 1
        return base
    used[base] += 1
    return f"{base}-{used[base]}"


def account_slug_for(uuid: str, label: str, slug_by_uuid: dict, uuid_by_slug: dict) -> str:
    """Stable, collision-safe slug for an account_uuid, mirroring the same
    logic in extract_conversations.py. Two different accounts sharing a
    display label (e.g. two "Jane"s) must never resolve to the same slug --
    that would silently merge their folders back together."""
    if uuid in slug_by_uuid:
        return slug_by_uuid[uuid]
    base = safe_slug(label or uuid[:8])
    slug = base if base not in uuid_by_slug else f"{base}-{uuid[:6]}"
    slug_by_uuid[uuid] = slug
    uuid_by_slug[slug] = uuid
    return slug


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--manifest", action="append", required=True, help="Path to a manifest.json (repeatable)")
    ap.add_argument("--out", required=True, help="Where to write plan.json")
    args = ap.parse_args()

    entries = []
    for mpath in args.manifest:
        entries.extend(load_manifest(Path(mpath)))

    folder_owner = {}       # (source, account_uuid, base_slug) -> title that claimed it first
    folder_dupe_counter = {}
    file_used_names = {}    # folder_key -> {date_slug: count}
    folders = {}            # folder_key -> folder record
    slug_by_uuid = {}
    uuid_by_slug = {}
    skipped_empty = []

    for entry in entries:
        if entry.get("empty"):
            skipped_empty.append(entry)
            continue

        source = entry.get("source", "unknown")
        title = entry.get("title") or "Untitled"
        base_slug = safe_slug(title)
        account_uuid = entry.get("account_uuid")
        account_label = entry.get("account_label")
        owner_key = (source, account_uuid, base_slug)

        if owner_key in folder_owner and folder_owner[owner_key] != title:
            folder_dupe_counter[owner_key] = folder_dupe_counter.get(owner_key, 1) + 1
            folder_slug = f"{base_slug}-{folder_dupe_counter[owner_key]}"
        else:
            folder_owner[owner_key] = title
            folder_slug = base_slug

        if account_uuid:
            account_slug = account_slug_for(account_uuid, account_label, slug_by_uuid, uuid_by_slug)
            path_parts = [source, account_slug, folder_slug]
        else:
            path_parts = [source, folder_slug]
        folder_key = "/".join(path_parts)

        used_files = file_used_names.setdefault(folder_key, {})
        filename = unique_in(used_files, date_slug(entry.get("date"))) + ".md"

        folder = folders.setdefault(folder_key, {
            "source": source,
            "folder_slug": folder_slug,
            "path_parts": path_parts,
            "account_uuid": account_uuid,
            "account_label": account_label,
            "title": title,
            "sessions": [],
        })
        folder["sessions"].append({
            "id": entry["id"],
            "title": title,
            "date": entry.get("date"),
            "project": entry.get("project"),
            "last_user_message": entry.get("last_user_message"),
            "filename": filename,
        })

    for folder in folders.values():
        folder["sessions"].sort(key=lambda s: s.get("date") or "")

    plan = {
        "folders": list(folders.values()),
        "skipped_empty": skipped_empty,
    }
    Path(args.out).write_text(json.dumps(plan, indent=2), encoding="utf-8")

    multi = sum(1 for f in folders.values() if len(f["sessions"]) > 1)
    total_sessions = sum(len(f["sessions"]) for f in folders.values())
    print(f"Planned {len(folders)} folder(s) for {total_sessions} session(s) "
          f"({multi} folder(s) have 2+ sessions and need onboarding synthesis; "
          f"{len(folders) - multi} are single-session and don't need an agent call).")
    print(f"Skipped (empty): {len(skipped_empty)}")

    distinct_accounts = {f["account_uuid"] for f in folders.values() if f["account_uuid"]}
    if distinct_accounts:
        print(f"Accounts represented across chat folders: {len(distinct_accounts)} "
              f"(each kept in its own <source>/<account-slug>/ subtree, never merged by title alone).")


if __name__ == "__main__":
    main()
