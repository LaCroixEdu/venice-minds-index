#!/usr/bin/env python3
"""Factual index of publicly listed Venice Minds.

The category HTML is a client shell. The minds pages load
https://outerface.venice.ai/api/v2/agents/search (cursor, the infinite-scroll
source) and /api/v2/agents/discover (category slugs and counts). This script
reads those public endpoints sequentially. It does not invent fields.
"""

from __future__ import annotations

import hashlib
import json
import random
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from derive import rebuild_facets

ROOT = Path(__file__).resolve().parent
API = "https://outerface.venice.ai"
UA = "venice-minds-index/1.0 (public catalog; sequential)"
KEYS = [
    "id",
    "slug",
    "name",
    "creator",
    "category",
    "access",
    "description",
    "reasoning",
    "released",
    "updated",
    "tools",
    "sub_agents",
    "privacy",
    "burn_counter",
    "url",
    "description_hash",
    "first_seen",
    "last_checked",
    "audit_status",
    "audit_ref",
]
WEI = 10**18
SLUG_RE = re.compile(r"^(.+)-(\d+)$")


def now_z() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def ymd(value: object) -> str | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%d")


def collapse(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().lower()


def description_hash(text: str) -> str:
    return hashlib.sha256(collapse(text).encode("utf-8")).hexdigest()


def snake(value: str) -> str:
    out = re.sub(r"[^a-z0-9]+", "_", value.strip().lower()).strip("_")
    return out


def burn_counter(value: object) -> int | None:
    if value is None or value == "":
        return None
    try:
        base = int(value)
    except (TypeError, ValueError):
        return None
    if base < 0:
        return None
    return base // WEI


def privacy_word(level: object) -> str | None:
    if level == "private":
        return "Private"
    if level == "anonymous":
        return "Anonymized"
    if level in ("TEE", "E2EE"):
        return level
    return None


def access_word(level: object, uses_credits: object) -> str | None:
    parts: list[str] = []
    tier = privacy_word(level)
    if tier:
        parts.append(tier)
    if uses_credits is True:
        parts.append("Premium")
    return "".join(parts) or None


def merge_record(item: dict, old: dict | None, checked: str) -> dict | None:
    """Refresh facts from the API. Audit fields belong to the audit pass.

    Unchanged means `updated` and `description_hash` both match the previous
    shard row: keep audit_status and audit_ref, keep first_seen, set
    last_checked to this run. A changed or new row is pending with a null ref.
    """
    first = checked
    if old and isinstance(old.get("first_seen"), str) and old["first_seen"]:
        first = old["first_seen"]
    rec = record_from_api(item, checked, first)
    if rec is None or old is None:
        return rec
    if old.get("updated") == rec["updated"] and old.get("description_hash") == rec["description_hash"]:
        rec["audit_status"] = old.get("audit_status", "pending")
        rec["audit_ref"] = old["audit_ref"] if "audit_ref" in old else None
    return rec


def record_from_api(item: dict, checked: str, first_seen: str) -> dict | None:
    api_slug = item.get("slug")
    if not isinstance(api_slug, str) or not SLUG_RE.fullmatch(api_slug):
        return None
    description = item.get("description")
    if not isinstance(description, str) or not description.strip():
        return None
    base, _num = SLUG_RE.fullmatch(api_slug).groups()
    tools_raw = item.get("tools") or []
    tools: list[str] = []
    if isinstance(tools_raw, list):
        for tool in tools_raw:
            if isinstance(tool, dict) and isinstance(tool.get("type"), str):
                slug = snake(tool["type"])
                if slug:
                    tools.append(slug)
    subs_raw = item.get("subAgents") or []
    subs: list[str] = []
    if isinstance(subs_raw, list):
        for sub in subs_raw:
            if isinstance(sub, dict) and isinstance(sub.get("name"), str) and sub["name"]:
                subs.append(sub["name"])
    creator = None
    creator_obj = item.get("creator")
    if isinstance(creator_obj, dict):
        name = creator_obj.get("userName")
        creator = name if isinstance(name, str) and name else None
    category = item.get("category") if isinstance(item.get("category"), str) else None
    reasoning = item.get("reasoningMode") if isinstance(item.get("reasoningMode"), str) else None
    name = item.get("name") if isinstance(item.get("name"), str) else None
    rec = {
        "id": api_slug,
        "slug": base,
        "name": name,
        "creator": creator,
        "category": category,
        "access": access_word(item.get("privacyLevel"), item.get("usesCredits")),
        "description": description,
        "reasoning": reasoning,
        "released": ymd(item.get("createdAt")),
        "updated": ymd(item.get("updatedAt")),
        "tools": tools,
        "sub_agents": subs,
        "privacy": privacy_word(item.get("privacyLevel")),
        "burn_counter": burn_counter(item.get("totalBurnedCryptoBaseUnit")),
        "url": f"https://venice.ai/minds/{api_slug}",
        "description_hash": description_hash(description),
        "first_seen": first_seen,
        "last_checked": checked,
        "audit_status": "pending",
        "audit_ref": None,
    }
    return {key: rec[key] for key in KEYS}


def dump_line(rec: dict) -> str:
    ordered = {key: rec[key] for key in KEYS if key in rec}
    if rec.get("gone") is True:
        ordered["gone"] = True
    return json.dumps(ordered, ensure_ascii=False, separators=(",", ":"))


class Fetcher:
    def __init__(self, log_path: Path) -> None:
        self.log_path = log_path
        self.failures = 0
        self._first = True

    def _pause(self) -> None:
        if self._first:
            self._first = False
            return
        time.sleep(random.uniform(0.6, 0.9))

    def get_json(self, url: str) -> dict | None:
        delay = 1.0
        last_status = "-"
        last_reason = "unknown"
        for _attempt in range(3):
            self._pause()
            req = urllib.request.Request(
                url,
                headers={"Accept": "application/json", "User-Agent": UA},
            )
            try:
                with urllib.request.urlopen(req, timeout=15) as resp:
                    status = resp.status
                    body = resp.read()
                if status == 429:
                    last_status, last_reason = "429", "rate limited"
                    time.sleep(3)
                    continue
                if status >= 400:
                    last_status, last_reason = str(status), "http error"
                    time.sleep(delay)
                    delay *= 2
                    continue
                return json.loads(body.decode("utf-8"))
            except urllib.error.HTTPError as exc:
                last_status = str(exc.code)
                last_reason = "http error"
                if exc.code == 429:
                    last_reason = "rate limited"
                    time.sleep(3)
                    continue
                if exc.code == 404:
                    self._log(url, "404", "not found")
                    return None
                time.sleep(delay)
                delay *= 2
            except Exception as exc:  # noqa: BLE001 — log and retry
                last_status = "-"
                last_reason = type(exc).__name__
                time.sleep(delay)
                delay *= 2
        self._log(url, last_status, last_reason)
        return None

    def _log(self, url: str, status: str, reason: str) -> None:
        self.failures += 1
        line = f"{url}\t{status}\t{reason}\n"
        with self.log_path.open("a", encoding="utf-8") as handle:
            handle.write(line)


def ensure_audits(root: Path) -> None:
    """Create audits/ if needed. Never delete or rewrite reports already there."""
    audits = root / "audits"
    audits.mkdir(exist_ok=True)
    gitkeep = audits / ".gitkeep"
    if not gitkeep.exists():
        gitkeep.write_text("", encoding="utf-8")


def load_seen(path: Path) -> set[tuple[str, str, str]]:
    found: set[tuple[str, str, str]] = set()
    if not path.exists():
        return found
    for line in path.read_text(encoding="utf-8").splitlines():
        parts = line.split()
        if len(parts) >= 3:
            found.add((parts[0], parts[1], parts[2]))
    return found


def append_seen(path: Path, records: list[dict]) -> int:
    """Append id, updated date, and description hash. Never rewrite earlier lines."""
    existing = load_seen(path)
    fresh: list[str] = []
    for rec in records:
        if rec.get("gone") is True:
            continue
        updated = rec.get("updated") or "-"
        key = (rec["id"], str(updated), rec["description_hash"])
        if key in existing:
            continue
        existing.add(key)
        fresh.append(f"{key[0]}\t{key[1]}\t{key[2]}")
    if not fresh:
        return 0
    needs_nl = False
    if path.exists() and path.stat().st_size > 0:
        with path.open("rb") as handle:
            handle.seek(-1, 2)
            needs_nl = handle.read(1) != b"\n"
    with path.open("a", encoding="utf-8") as handle:
        if needs_nl:
            handle.write("\n")
        handle.write("".join(line + "\n" for line in fresh))
    return len(fresh)


def load_previous(shard_dir: Path) -> dict[str, dict]:
    previous: dict[str, dict] = {}
    if not shard_dir.is_dir():
        return previous
    for path in sorted(shard_dir.glob("*.jsonl")):
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            rec = json.loads(line)
            previous[rec["id"]] = rec
    return previous


def search_category(fetcher: Fetcher, category: str) -> list[dict] | None:
    items: list[dict] = []
    cursor: str | None = None
    seen_cursors: set[str] = set()
    for _page in range(200):
        params = {"category": category, "limit": "100"}
        if cursor:
            params["cursor"] = cursor
        url = f"{API}/api/v2/agents/search?{urllib.parse.urlencode(params)}"
        payload = fetcher.get_json(url)
        if payload is None:
            return None
        batch = payload.get("data")
        if not isinstance(batch, list):
            fetcher._log(url, "200", "missing data array")
            return None
        items.extend(row for row in batch if isinstance(row, dict))
        nxt = payload.get("nextCursor")
        if not nxt:
            return items
        if not isinstance(nxt, str) or nxt in seen_cursors:
            fetcher._log(url, "200", "cursor did not advance")
            return None
        seen_cursors.add(nxt)
        cursor = nxt
    fetcher._log(f"{API}/api/v2/agents/search?category={category}", "-", "page cap")
    return None


def main() -> int:
    shard_dir = ROOT / "shards"
    state_dir = ROOT / "state"
    shard_dir.mkdir(parents=True, exist_ok=True)
    state_dir.mkdir(parents=True, exist_ok=True)
    ensure_audits(ROOT)
    log_path = ROOT / "errors.log"
    log_path.write_text("", encoding="utf-8")
    fetcher = Fetcher(log_path)
    checked = now_z()
    previous = load_previous(shard_dir)

    discover = fetcher.get_json(f"{API}/api/v2/agents/discover")
    if not discover or not isinstance(discover.get("categories"), dict):
        print("discover failed", file=sys.stderr)
        return 1
    categories: dict = discover["categories"]
    expected = {
        name: int(info.get("count") or 0)
        for name, info in categories.items()
        if isinstance(info, dict)
    }

    skipped_log: list[str] = []
    cap_hit: list[str] = []
    counts: dict[str, int] = {}
    current_ids: set[str] = set()
    written: dict[str, list[dict]] = {name: [] for name in expected}

    for name in expected:
        if expected[name] == 0:
            counts[name] = 0
            print(f"{name}\t0\texpected 0", flush=True)
            continue
        rows = search_category(fetcher, name)
        if rows is None:
            cap_hit.append(name)
            for old_id, old in previous.items():
                if old.get("category") == name:
                    current_ids.add(old_id)
                    written[name].append(old)
            counts[name] = len(written[name])
            print(f"{name}\tFAILED\tkept {counts[name]}", flush=True)
            continue
        if len(rows) < expected[name]:
            cap_hit.append(name)
        kept = 0
        for item in rows:
            api_slug = item.get("slug")
            if not isinstance(api_slug, str) or not SLUG_RE.fullmatch(api_slug):
                skipped_log.append(f"https://venice.ai/minds/{api_slug}\t-\tno numeric id")
                continue
            description = item.get("description")
            if not isinstance(description, str) or not description.strip():
                skipped_log.append(f"https://venice.ai/minds/{api_slug}\t-\tempty description")
                continue
            old = previous.get(api_slug)
            rec = merge_record(item, old, checked)
            if rec is None:
                skipped_log.append(f"https://venice.ai/minds/{api_slug}\t-\trejected record")
                continue
            if api_slug in current_ids:
                continue
            current_ids.add(api_slug)
            written[name].append(rec)
            kept += 1
        counts[name] = kept
        print(f"{name}\t{kept}\texpected {expected[name]}", flush=True)

    for old_id, old in previous.items():
        if old_id in current_ids:
            continue
        category = old.get("category") if isinstance(old.get("category"), str) else "uncategorized"
        if category not in written:
            written[category] = []
            counts.setdefault(category, 0)
        gone = dict(old)
        gone["gone"] = True
        gone["last_checked"] = checked
        written[category].append(gone)

    for name, rows in written.items():
        path = shard_dir / f"{name}.jsonl"
        text = "".join(dump_line(rec) + "\n" for rec in rows)
        path.write_text(text, encoding="utf-8")

    seen_records = [rec for rows in written.values() for rec in rows]
    appended = append_seen(state_dir / "seen.txt", seen_records)

    if skipped_log:
        with log_path.open("a", encoding="utf-8") as handle:
            for line in skipped_log:
                handle.write(line + "\n")

    owner_repo = "LaCroixEdu/venice-minds-index"
    catalog_root = f"https://raw.githubusercontent.com/{owner_repo}/main/"
    lines = [
        f"generated_at: {checked}",
        "SCHEMA: v1",
        f"audits: {catalog_root}audits/<id>.md",
        f"fetch_failures: {fetcher.failures}",
        f"derived: {catalog_root}derived/summary.md",
    ]
    for name in list(expected) + [n for n in written if n not in expected]:
        count = sum(1 for rec in written.get(name, []) if rec.get("gone") is not True)
        source = f"https://venice.ai/minds/category/{name}"
        raw = f"https://raw.githubusercontent.com/{owner_repo}/main/shards/{name}.jsonl"
        lines.append(f"{name}\t{count}\t{source}\t{raw}")
    (ROOT / "index.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    total = sum(counts.values())
    print(f"TOTAL\t{total}")
    print(f"SEEN_APPENDED\t{appended}")
    print(f"FAILURES\t{fetcher.failures}")
    print(f"SKIPPED\t{len(skipped_log)}")
    print(f"CAP\t{','.join(cap_hit) if cap_hit else '-'}")
    print(f"DISCOVER_TOTAL\t{discover.get('totalLiveCount')}")
    # Same generated_at as this crawl. Reads the shards just written; no extra site requests.
    if rebuild_facets(ROOT, generated_at=checked) != 0:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
