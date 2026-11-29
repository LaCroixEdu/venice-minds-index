#!/usr/bin/env python3
"""Factual index of publicly listed Venice Minds.

The category HTML is a client shell. The minds pages load
https://outerface.venice.ai/api/v2/agents/search (cursor, the infinite-scroll
source) and /api/v2/agents/discover (category slugs and counts). This script
reads those public endpoints sequentially. It does not invent fields.

A crawl decides everything in memory. Shards, seen.txt, index.md and the
derived layer are published together, each file via a temp name and os.replace.
A short page, a transport failure, or a category whose every card was skipped
keeps the previous shard. generated_at moves only when that publish happens.
"""

from __future__ import annotations

import hashlib
import json
import os
import random
import re
import shutil
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from derive import CATALOG_ROOT, CatalogLock, atomic_write, catalog_lock, commit_publish, rebuild_facets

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
CATEGORY_RE = re.compile(r"^[a-z0-9_]+$")
SEARCH_KEYS = frozenset({"data", "limit", "nextCursor"})
ITEM_KEYS = frozenset(
    {
        "avatarHash",
        "category",
        "coverHash",
        "createdAt",
        "creator",
        "description",
        "isFavorite",
        "longDescription",
        "mindNumber",
        "model",
        "name",
        "openingInstruction",
        "privacyLevel",
        "reasoningMode",
        "reasoningVisibility",
        "slug",
        "state",
        "subAgents",
        "tools",
        "totalBurnedCryptoBaseUnit",
        "updatedAt",
        "usesCredits",
    }
)
CREATOR_KEYS = frozenset({"avatarUrl", "id", "userName"})
MODEL_KEYS = frozenset({"id", "name"})
TOOL_KEYS = frozenset({"icon", "label", "type"})
SUB_KEYS = frozenset({"icon", "name"})
DISCOVER_KEYS = frozenset({"categories", "favoritesCount", "totalLiveCount"})
INFO_KEYS = frozenset({"count", "recent"})
RECENT_KEYS = frozenset({"slug"})


class SchemaError(Exception):
    def __init__(self, field: str) -> None:
        super().__init__(field)
        self.field = field


class RunLog:
    def __init__(self, path: Path, run_id: str) -> None:
        self.path = path
        self.run_id = run_id
        self.failures = 0
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()

    def write(self, shard: str, status: str, reason: str, count_failure: bool = True) -> None:
        if count_failure:
            self.failures += 1
        line = f"{self.run_id}\t{shard}\t{status}\t{reason}\n"
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(line)


def now_z() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def run_id_now() -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return f"{stamp}-{os.getpid()}"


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


def shard_of_url(url: str) -> str:
    parsed = urllib.parse.urlparse(url)
    if parsed.path.rstrip("/").endswith("/discover"):
        return "discover"
    query = urllib.parse.parse_qs(parsed.query)
    values = query.get("category") or []
    if values and isinstance(values[0], str) and values[0]:
        return values[0]
    return "-"


def _unknown(obj: dict, allowed: frozenset[str]) -> str | None:
    extra = [key for key in obj if key not in allowed]
    if not extra:
        return None
    return sorted(extra)[0]


def _count(value: object, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise SchemaError(field)
    return value


def check_discover(payload: object) -> tuple[dict[str, int], int]:
    if not isinstance(payload, dict):
        raise SchemaError("discover")
    extra = _unknown(payload, DISCOVER_KEYS)
    if extra:
        raise SchemaError(extra)
    if "totalLiveCount" not in payload:
        raise SchemaError("totalLiveCount")
    total = _count(payload["totalLiveCount"], "totalLiveCount")
    categories = payload.get("categories")
    if not isinstance(categories, dict):
        raise SchemaError("categories")
    expected: dict[str, int] = {}
    for name, info in categories.items():
        if not isinstance(name, str) or not CATEGORY_RE.fullmatch(name) or not isinstance(info, dict):
            raise SchemaError("categories")
        extra = _unknown(info, INFO_KEYS)
        if extra:
            raise SchemaError(extra)
        if "count" not in info:
            raise SchemaError(f"categories.{name}.count")
        expected[name] = _count(info["count"], f"categories.{name}.count")
        if "recent" not in info:
            continue
        recent = info["recent"]
        if not isinstance(recent, list):
            raise SchemaError(f"categories.{name}.recent")
        for item in recent:
            if not isinstance(item, dict):
                raise SchemaError(f"categories.{name}.recent")
            extra = _unknown(item, RECENT_KEYS)
            if extra:
                raise SchemaError(extra)
    return expected, total


def check_item(item: object) -> None:
    if not isinstance(item, dict):
        raise SchemaError("data")
    extra = _unknown(item, ITEM_KEYS)
    if extra:
        raise SchemaError(extra)
    if "creator" in item and item["creator"] is not None:
        creator = item["creator"]
        if not isinstance(creator, dict):
            raise SchemaError("creator")
        extra = _unknown(creator, CREATOR_KEYS)
        if extra:
            raise SchemaError(extra)
    if "model" in item and item["model"] is not None:
        model = item["model"]
        if not isinstance(model, dict):
            raise SchemaError("model")
        extra = _unknown(model, MODEL_KEYS)
        if extra:
            raise SchemaError(extra)
    if "tools" in item and item["tools"] is not None:
        tools = item["tools"]
        if not isinstance(tools, list):
            raise SchemaError("tools")
        for tool in tools:
            if not isinstance(tool, dict):
                raise SchemaError("tools")
            extra = _unknown(tool, TOOL_KEYS)
            if extra:
                raise SchemaError(extra)
            kind = tool.get("type")
            if not isinstance(kind, str) or not kind:
                raise SchemaError("tools.type")
    if "subAgents" in item and item["subAgents"] is not None:
        subs = item["subAgents"]
        if not isinstance(subs, list):
            raise SchemaError("subAgents")
        for sub in subs:
            if not isinstance(sub, dict):
                raise SchemaError("subAgents")
            extra = _unknown(sub, SUB_KEYS)
            if extra:
                raise SchemaError(extra)
            if "name" in sub and not isinstance(sub.get("name"), str):
                raise SchemaError("subAgents.name")


def check_page(payload: object) -> tuple[list[dict], str | None]:
    if not isinstance(payload, dict):
        raise SchemaError("data")
    extra = _unknown(payload, SEARCH_KEYS)
    if extra:
        raise SchemaError(extra)
    data = payload.get("data")
    if not isinstance(data, list):
        raise SchemaError("data")
    items: list[dict] = []
    for row in data:
        check_item(row)
        items.append(row)
    if "nextCursor" not in payload or payload["nextCursor"] is None:
        return items, None
    nxt = payload["nextCursor"]
    if not isinstance(nxt, str):
        raise SchemaError("nextCursor")
    return items, nxt


class Fetcher:
    def __init__(self, run_log: RunLog) -> None:
        self.run_log = run_log
        self._first = True

    def _pause(self) -> None:
        if self._first:
            self._first = False
            return
        time.sleep(random.uniform(0.6, 0.9))

    def get_json(self, url: str) -> dict | list | None:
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
                    self.run_log.write(shard_of_url(url), "404", "not found")
                    return None
                time.sleep(delay)
                delay *= 2
            except Exception as exc:  # noqa: BLE001 — log and retry
                last_status = "-"
                last_reason = type(exc).__name__
                time.sleep(delay)
                delay *= 2
        self.run_log.write(shard_of_url(url), last_status, last_reason)
        return None


class ScriptedFetcher:
    """In-memory responses for --self-check. No sleep and no network."""

    def __init__(self, payloads: list[dict | None], run_log: RunLog) -> None:
        self.payloads = list(payloads)
        self.run_log = run_log
        self.calls: list[str] = []

    def get_json(self, url: str) -> dict | None:
        self.calls.append(url)
        if not self.payloads:
            self.run_log.write(shard_of_url(url), "-", "transport")
            return None
        item = self.payloads.pop(0)
        if item is None:
            self.run_log.write(shard_of_url(url), "-", "transport")
            return None
        return item


def ensure_audits(root: Path) -> None:
    """Create audits/ if needed. Never delete or rewrite reports already there."""
    audits = root / "audits"
    audits.mkdir(exist_ok=True)
    gitkeep = audits / ".gitkeep"
    if not gitkeep.exists():
        gitkeep.write_text("", encoding="utf-8")


def parse_seen_line(line: str) -> tuple[str, str, str] | None:
    if line.count("\t") != 2:
        return None
    ident, updated, digest = line.split("\t")
    if not ident or not updated or not digest:
        return None
    return ident, updated, digest


def load_seen(path: Path) -> tuple[set[tuple[str, str, str]], list[str]]:
    found: set[tuple[str, str, str]] = set()
    bad: list[str] = []
    if not path.exists():
        return found, bad
    for line in path.read_text(encoding="utf-8").splitlines():
        if line == "":
            continue
        parsed = parse_seen_line(line)
        if parsed is None:
            bad.append(line)
            continue
        found.add(parsed)
    return found, bad


def seen_update(path: Path, records: list[dict]) -> str:
    """Full file text: previous bytes plus new tab-separated lines. Does not write."""
    existing, _bad = load_seen(path)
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
    prior = path.read_text(encoding="utf-8") if path.exists() else ""
    if not fresh:
        return prior
    if prior and not prior.endswith("\n"):
        prior += "\n"
    return prior + "".join(line + "\n" for line in fresh)


def load_previous(shard_dir: Path) -> dict[str, dict]:
    previous: dict[str, dict] = {}
    if not shard_dir.is_dir():
        return previous
    for path in sorted(shard_dir.glob("*.jsonl")):
        for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            if not line.strip():
                continue
            where = f"{path.name}:{line_no}"
            try:
                rec = json.loads(line)
            except json.JSONDecodeError as exc:
                raise SchemaError(where) from exc
            if not isinstance(rec, dict) or not isinstance(rec.get("id"), str) or not rec["id"]:
                raise SchemaError(where)
            if rec["id"] in previous:
                raise SchemaError(f"duplicate id {rec['id']}")
            previous[rec["id"]] = rec
    return previous


def search_category(fetcher, category: str, resume_dir: Path, run_log: RunLog) -> list[dict] | None:
    resume_path = resume_dir / f"{category}.json"
    items: list[dict] = []
    cursor: str | None = None
    seen_cursors: set[str] = set()
    if resume_path.exists():
        try:
            saved = json.loads(resume_path.read_text(encoding="utf-8"))
            if (
                not isinstance(saved, dict)
                or not isinstance(saved.get("cursor"), str)
                or not saved["cursor"]
                or not isinstance(saved.get("items"), list)
            ):
                raise ValueError("corrupt")
            for row in saved["items"]:
                check_item(row)
            items = list(saved["items"])
            cursor = saved["cursor"]
            seen_cursors.add(cursor)
        except (OSError, ValueError, TypeError, SchemaError):
            run_log.write(category, "resume", "corrupt", count_failure=False)
            resume_path.unlink(missing_ok=True)
            items = []
            cursor = None
            seen_cursors = set()
    for _page in range(200):
        params = {"category": category, "limit": "100"}
        if cursor:
            params["cursor"] = cursor
        url = f"{API}/api/v2/agents/search?{urllib.parse.urlencode(params)}"
        payload = fetcher.get_json(url)
        if payload is None:
            return None
        batch, nxt = check_page(payload)
        items.extend(batch)
        if not nxt:
            resume_path.unlink(missing_ok=True)
            return items
        if nxt in seen_cursors:
            run_log.write(category, "200", "cursor did not advance")
            return None
        seen_cursors.add(nxt)
        resume_dir.mkdir(parents=True, exist_ok=True)
        atomic_write(
            resume_path,
            json.dumps({"cursor": nxt, "items": items}, ensure_ascii=False, separators=(",", ":")),
        )
        cursor = nxt
    run_log.write(category, "-", "page cap")
    return None


def index_text(
    checked: str,
    failures: int,
    preserved: set[str],
    discover_order: list[str],
    written: dict[str, list[dict]],
) -> str:
    names = list(discover_order)
    for name in written:
        if name not in discover_order:
            names.append(name)
    preserved_label = "-" if not preserved else ",".join(sorted(preserved))
    lines = [
        f"generated_at: {checked}",
        "SCHEMA: v1",
        f"audits: {CATALOG_ROOT}audits/<id>.md",
        f"fetch_failures: {failures}",
        f"derived: {CATALOG_ROOT}derived/summary.md",
        f"preserved: {preserved_label}",
    ]
    for name in names:
        count = sum(1 for rec in written.get(name, []) if rec.get("gone") is not True)
        source = f"https://venice.ai/minds/category/{name}"
        raw = f"{CATALOG_ROOT}shards/{name}.jsonl"
        lines.append(f"{name}\t{count}\t{source}\t{raw}")
    return "\n".join(lines) + "\n"


def _read_shard(path: Path) -> list[dict]:
    if not path.exists():
        return []
    rows: list[dict] = []
    for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError as exc:
            raise SchemaError(f"{path.name}:{line_no}") from exc
        if not isinstance(rec, dict) or not isinstance(rec.get("id"), str):
            raise SchemaError(f"{path.name}:{line_no}")
        rows.append(rec)
    return rows


def crawl(
    root: Path,
    fetcher,
    discover: object,
    checked: str,
    run_log: RunLog,
    crash_before_replace: bool = False,
) -> int:
    """Fetch, decide, then publish. Returns 1 without replacing the live catalog."""
    stage = root / ".publish-stage"

    def refuse(preserved_names: set[str] | None = None) -> int:
        if preserved_names:
            print(f"WARNING preserved: {','.join(sorted(preserved_names))}", file=sys.stderr)
        print("WARNING not published", file=sys.stderr)
        return 1

    try:
        if stage.exists():
            shutil.rmtree(stage)
        try:
            expected, total_live = check_discover(discover)
        except SchemaError as exc:
            run_log.write("discover", "schema", exc.field)
            return refuse()
        try:
            previous = load_previous(root / "shards")
        except SchemaError as exc:
            run_log.write("shards", "schema", exc.field)
            return refuse()
        seen_path = root / "state" / "seen.txt"
        _keys, bad_lines = load_seen(seen_path)
        for _line in bad_lines:
            run_log.write("seen.txt", "parse", "bad line", count_failure=False)

        resume_dir = root / "state" / "resume"
        written: dict[str, list[dict]] = {name: [] for name in expected}
        preserved: set[str] = set()
        preserved_bytes: dict[str, bytes] = {}
        all_skipped: list[str] = []
        current_ids: set[str] = set()
        fetched: dict[str, list[dict] | None] = {}

        for name, count in expected.items():
            if count == 0:
                fetched[name] = []
                continue
            try:
                fetched[name] = search_category(fetcher, name, resume_dir, run_log)
            except SchemaError as exc:
                run_log.write(name, "schema", exc.field)
                return refuse()

        decisions: dict[str, str] = {}
        parsed_kept: dict[str, list[dict]] = {}
        for name, count in expected.items():
            rows = fetched[name]
            if count == 0:
                decisions[name] = "empty"
                continue
            if rows is None:
                decisions[name] = "fail"
                continue
            if len(rows) != count:
                decisions[name] = "short"
                run_log.write(name, "short", f"{len(rows)}!={count}")
                continue
            skipped = 0
            kept_items: list[dict] = []
            for item in rows:
                api_slug = item.get("slug")
                description = item.get("description")
                if not isinstance(api_slug, str) or not SLUG_RE.fullmatch(api_slug):
                    run_log.write(name, "skip", "no numeric id", count_failure=False)
                    skipped += 1
                    continue
                if not isinstance(description, str) or not description.strip():
                    run_log.write(name, "skip", "empty description", count_failure=False)
                    skipped += 1
                    continue
                kept_items.append(item)
            if rows and skipped == len(rows):
                decisions[name] = "all-skip"
                all_skipped.append(name)
                run_log.write(name, "skip", "all cards skipped")
                continue
            decisions[name] = "keep"
            parsed_kept[name] = kept_items

        def preserve(name: str) -> None:
            preserved.add(name)
            path = root / "shards" / f"{name}.jsonl"
            preserved_bytes[name] = path.read_bytes() if path.exists() else b""
            rows = _read_shard(path)
            for rec in rows:
                current_ids.add(rec["id"])
            written[name] = rows

        for name, decision in decisions.items():
            if decision in ("short", "fail", "all-skip"):
                preserve(name)

        for name, decision in decisions.items():
            if decision == "empty":
                written[name] = []
                continue
            if decision != "keep":
                continue
            for item in parsed_kept[name]:
                api_slug = item["slug"]
                if not isinstance(api_slug, str):
                    continue
                if api_slug in current_ids:
                    run_log.write(name, "duplicate", "duplicate id across categories", count_failure=False)
                    continue
                old = previous.get(api_slug)
                rec = merge_record(item, old, checked)
                if rec is None:
                    run_log.write(name, "skip", "rejected record", count_failure=False)
                    continue
                current_ids.add(api_slug)
                written[name].append(rec)

        for old_id, old in previous.items():
            if old_id in current_ids:
                continue
            category = old.get("category") if isinstance(old.get("category"), str) and old["category"] else "uncategorized"
            if category in preserved:
                continue
            if not CATEGORY_RE.fullmatch(category):
                category = "uncategorized"
            if category not in written:
                written[category] = []
            gone = dict(old)
            gone["gone"] = True
            gone["last_checked"] = checked
            written[category].append(gone)
            current_ids.add(old_id)

        live_ids = [rec["id"] for rows in written.values() for rec in rows if rec.get("gone") is not True]
        if len(live_ids) != len(set(live_ids)):
            run_log.write("shards", "duplicate", "duplicate id across categories")
            return refuse(preserved)
        if len(live_ids) != total_live:
            run_log.write("discover", "total", f"{len(live_ids)}!={total_live}")
            return refuse(preserved)

        rules_src = root / "derived" / "rules.md"
        if not rules_src.is_file():
            run_log.write("derived", "rules", "derived/rules.md missing")
            return refuse(preserved)
        stage.mkdir(parents=True)
        (stage / "shards").mkdir()
        (stage / "derived").mkdir()
        (stage / "derived" / "rules.md").write_bytes(rules_src.read_bytes())
        manual_src = root / "derived" / "manual.jsonl"
        manual_text = manual_src.read_bytes() if manual_src.is_file() else b""
        (stage / "derived" / "manual.jsonl").write_bytes(manual_text)

        shard_payloads: dict[str, bytes] = {}
        for name, rows in written.items():
            if name in preserved_bytes:
                blob = preserved_bytes[name]
            else:
                ordered = sorted(rows, key=lambda rec: rec["id"])
                blob = "".join(dump_line(rec) + "\n" for rec in ordered).encode("utf-8")
            shard_payloads[name] = blob
            (stage / "shards" / f"{name}.jsonl").write_bytes(blob)

        if rebuild_facets(stage, generated_at=checked) != 0:
            stage_log = stage / "errors.log"
            if stage_log.is_file():
                for line in stage_log.read_text(encoding="utf-8").splitlines():
                    if line:
                        run_log.write("derived", "facet", line, count_failure=False)
            return refuse(preserved)

        files: dict[Path, str | bytes] = {}
        for name, blob in shard_payloads.items():
            files[root / "shards" / f"{name}.jsonl"] = blob
        delete_paths: list[Path] = []
        shard_dir = root / "shards"
        keep_shards = {f"{name}.jsonl" for name in shard_payloads}
        if shard_dir.is_dir():
            for old in shard_dir.glob("*.jsonl"):
                if old.name not in keep_shards:
                    delete_paths.append(old)
        files[root / "state" / "seen.txt"] = seen_update(
            seen_path,
            [rec for rows in written.values() for rec in rows],
        )
        files[root / "index.md"] = index_text(checked, run_log.failures, preserved, list(expected), written)
        facet_dir = stage / "derived" / "facets"
        live_facets = root / "derived" / "facets"
        if facet_dir.is_dir():
            for path in sorted(facet_dir.glob("*.jsonl")):
                files[live_facets / path.name] = path.read_bytes()
        summary_path = stage / "derived" / "summary.md"
        if summary_path.is_file():
            files[root / "derived" / "summary.md"] = summary_path.read_bytes()
        staged_manual = stage / "derived" / "manual.jsonl"
        files[root / "derived" / "manual.jsonl"] = staged_manual.read_bytes() if staged_manual.is_file() else b""
        keep_facets = {path.name for path in files if path.parent == live_facets}
        if live_facets.is_dir():
            for old in live_facets.glob("*.jsonl"):
                if old.name not in keep_facets:
                    delete_paths.append(old)
        try:
            commit_publish(root, files, delete_paths, crash_before_replace=crash_before_replace)
        except Exception as exc:
            run_log.write("publish", "crash", type(exc).__name__, count_failure=False)
            return refuse(preserved)
        os.replace(run_log.path, root / "errors.log")
        if preserved:
            print(f"WARNING preserved: {','.join(sorted(preserved))}", file=sys.stderr)
        if all_skipped:
            print(f"WARNING all skipped: {','.join(sorted(all_skipped))}", file=sys.stderr)
        print(f"TOTAL\t{len(live_ids)}")
        print(f"FAILURES\t{run_log.failures}")
        print(f"PRESERVED\t{','.join(sorted(preserved)) if preserved else '-'}")
        return 0
    finally:
        if stage.exists():
            shutil.rmtree(stage)


def run_crawl() -> int:
    ensure_audits(ROOT)
    (ROOT / "shards").mkdir(parents=True, exist_ok=True)
    (ROOT / "state").mkdir(parents=True, exist_ok=True)
    checked = now_z()
    run_id = run_id_now()
    run_log = RunLog(ROOT / f"errors.{run_id}.log", run_id)
    return _run_with_log(checked, run_log)


def _run_with_log(checked: str, run_log: RunLog) -> int:
    fetcher = Fetcher(run_log)
    discover = fetcher.get_json(f"{API}/api/v2/agents/discover")
    if not isinstance(discover, dict):
        print("discover failed", file=sys.stderr)
        print("WARNING not published", file=sys.stderr)
        return 1
    return crawl(ROOT, fetcher, discover, checked, run_log)


def main() -> int:
    if "--self-check" in sys.argv:
        return self_check()
    try:
        with catalog_lock(ROOT):
            return run_crawl()
    except RuntimeError as exc:
        if str(exc) == "WARNING state/run.lock is held":
            print(exc, file=sys.stderr)
            return 1
        raise


def _run_log(root: Path, run_id: str) -> RunLog:
    return RunLog(root / f"errors.{run_id}.log", run_id)


def _run_blob(root: Path) -> str:
    return "".join(path.read_text(encoding="utf-8") for path in sorted(root.glob("errors.*.log")))


def _api_item(slug: str, description: str = "Hello there.", category: str = "art", tools: object | None = None) -> dict:
    item = {
        "slug": slug,
        "name": slug,
        "description": description,
        "category": category,
        "subAgents": [],
        "creator": {"avatarUrl": None, "id": "u", "userName": "user"},
        "usesCredits": False,
        "privacyLevel": "private",
        "createdAt": "2026-11-01T00:00:00.000Z",
        "updatedAt": "2026-11-02T00:00:00.000Z",
        "totalBurnedCryptoBaseUnit": "0",
    }
    if tools is not None:
        item["tools"] = tools
    return item


def _page(items: list[dict], cursor: str | None = None) -> dict:
    return {"data": items, "limit": 100, "nextCursor": cursor}


def _discover(counts: dict[str, int], total: int | bool) -> dict:
    return {
        "categories": {name: {"count": count, "recent": []} for name, count in counts.items()},
        "favoritesCount": 0,
        "totalLiveCount": total,
    }


def _shard_rec(mind_id: str, description: str = "Hello.", category: str = "art") -> dict:
    return {
        "id": mind_id,
        "slug": mind_id.rsplit("-", 1)[0],
        "name": mind_id,
        "creator": None,
        "category": category,
        "access": None,
        "description": description,
        "reasoning": None,
        "released": None,
        "updated": "2026-11-01",
        "tools": [],
        "sub_agents": [],
        "privacy": None,
        "burn_counter": None,
        "url": f"https://venice.ai/minds/{mind_id}",
        "description_hash": description_hash(description),
        "first_seen": "2026-11-26T23:25:01Z",
        "last_checked": "2026-11-26T23:25:01Z",
        "audit_status": "pending",
        "audit_ref": None,
    }


def _fresh(root: Path) -> None:
    (root / "derived").mkdir()
    (root / "shards").mkdir()
    (root / "state").mkdir()
    (root / "derived" / "rules.md").write_bytes((ROOT / "derived" / "rules.md").read_bytes())
    (root / "derived" / "manual.jsonl").write_bytes(b"")
    (root / "errors.log").write_text("keep-me\n", encoding="utf-8")


def _write_shard(root: Path, name: str, records: list[dict]) -> bytes:
    text = "".join(dump_line(rec) + "\n" for rec in records)
    path = root / "shards" / f"{name}.jsonl"
    path.write_text(text, encoding="utf-8")
    return path.read_bytes()


def self_check() -> int:
    import tempfile

    checked = "2026-11-26T23:25:01Z"
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        _fresh(root)
        before = _write_shard(
            root,
            "art",
            [_shard_rec("alpha-1", "OLD-SHARD"), _shard_rec("beta-2", "OLD-SHARD")],
        )
        run_log = _run_log(root, "short1")
        fetcher = ScriptedFetcher([_page([_api_item("alpha-1")])], run_log)
        code = crawl(root, fetcher, _discover({"art": 2}, 99), checked, run_log)
        shard = (root / "shards" / "art.jsonl").read_bytes()
        if code != 1 or shard != before or b'"gone":true' in shard or (root / "errors.log").read_text(encoding="utf-8") != "keep-me\n" or "short" not in _run_blob(root):
            print("BUILD\tshort page")
            return 1
        if list(root.rglob("*.publishing")):
            print("BUILD\tshort left a temp")
            return 1
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        _fresh(root)
        before = _write_shard(root, "art", [_shard_rec("alpha-1")])
        run_log = _run_log(root, "surprise")
        bad = _api_item("alpha-1")
        bad["surprise"] = 1
        code = crawl(root, ScriptedFetcher([_page([bad])], run_log), _discover({"art": 1}, 1), checked, run_log)
        if code != 1 or (root / "shards" / "art.jsonl").read_bytes() != before or "surprise" not in _run_blob(root):
            print("BUILD\tunknown field")
            return 1
        if (root / "errors.log").read_text(encoding="utf-8") != "keep-me\n":
            print("BUILD\tunknown field published")
            return 1
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        _fresh(root)
        before = _write_shard(root, "art", [_shard_rec("alpha-1", "OLD-SHARD")])
        run_log = _run_log(root, "tools")
        bad = _api_item("alpha-1", tools=["web_search"])
        code = crawl(root, ScriptedFetcher([_page([bad])], run_log), _discover({"art": 1}, 1), checked, run_log)
        if code != 1 or (root / "shards" / "art.jsonl").read_bytes() != before or "\ttools" not in _run_blob(root):
            print("BUILD\ttools shape", _run_blob(root))
            return 1
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        _fresh(root)
        run_log = _run_log(root, "booltotal")
        code = crawl(root, ScriptedFetcher([], run_log), _discover({"art": 0}, True), checked, run_log)
        if code != 1 or "totalLiveCount" not in _run_blob(root) or (root / "errors.log").read_text(encoding="utf-8") != "keep-me\n":
            print("BUILD\tbool total")
            return 1
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        _fresh(root)
        before = _write_shard(root, "art", [_shard_rec("alpha-1", "KEEP-ME")])
        run_log = _run_log(root, "allskip")
        blank = _api_item("alpha-1", description="  ")
        code = crawl(root, ScriptedFetcher([_page([blank])], run_log), _discover({"art": 1}, 1), checked, run_log)
        index = (root / "index.md").read_text(encoding="utf-8") if (root / "index.md").exists() else ""
        shard = (root / "shards" / "art.jsonl").read_bytes()
        errors = (root / "errors.log").read_text(encoding="utf-8")
        if code != 0 or shard != before or "preserved: art" not in index.splitlines() or "all cards skipped" not in errors or b'"gone":true' in shard:
            print("BUILD\tall skip", code, index, errors)
            return 1
        if "generated_at: 2026-11-26T23:25:01Z" not in index.splitlines():
            print("BUILD\tall skip stamp")
            return 1
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        _fresh(root)
        before = _write_shard(root, "art", [_shard_rec("alpha-1", "MARKER")])
        rules_before = (root / "derived" / "rules.md").read_bytes()
        run_log = _run_log(root, "crash")
        code = crawl(
            root,
            ScriptedFetcher([_page([_api_item("zeta-2")])], run_log),
            _discover({"art": 1}, 1),
            checked,
            run_log,
            crash_before_replace=True,
        )
        if (
            code != 1
            or (root / "shards" / "art.jsonl").read_bytes() != before
            or (root / "errors.log").read_text(encoding="utf-8") != "keep-me\n"
            or list(root.rglob("*.publishing"))
            or (root / "index.md").exists()
        ):
            print("BUILD\tcrash")
            return 1
        if (root / "derived" / "rules.md").read_bytes() != rules_before:
            print("BUILD\tcrash touched rules")
            return 1
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        _fresh(root)
        rules_before = (root / "derived" / "rules.md").read_bytes()
        page = _page([_api_item("zeta-2"), _api_item("alpha-1")])
        run_log = _run_log(root, "happy")
        code = crawl(root, ScriptedFetcher([page], run_log), _discover({"art": 2}, 2), checked, run_log)
        shard = (root / "shards" / "art.jsonl").read_text(encoding="utf-8") if code == 0 else ""
        ids = [json.loads(line)["id"] for line in shard.splitlines()] if shard else []
        seen = (root / "state" / "seen.txt").read_text(encoding="utf-8") if (root / "state" / "seen.txt").exists() else ""
        seen_ok = all(parse_seen_line(line) is not None for line in seen.splitlines() if line)
        index = (root / "index.md").read_text(encoding="utf-8") if (root / "index.md").exists() else ""
        if code != 0 or ids != ["alpha-1", "zeta-2"] or not seen_ok or seen.count("\t") < 2 or "preserved: -" not in index.splitlines():
            print("BUILD\thappy", code, ids, seen, index)
            return 1
        if list((root / "state" / "resume").glob("*.json")):
            print("BUILD\thappy left a resume")
            return 1
        first_facets = {
            path.name: path.read_bytes()
            for path in sorted((root / "derived" / "facets").glob("*.jsonl"))
        }
        summary_bytes = (root / "derived" / "summary.md").read_bytes()
        seen_bytes = (root / "state" / "seen.txt").read_bytes()
        shard_bytes = (root / "shards" / "art.jsonl").read_bytes()
        run_log2 = _run_log(root, "happy2")
        code2 = crawl(root, ScriptedFetcher([page], run_log2), _discover({"art": 2}, 2), checked, run_log2)
        second_facets = {
            path.name: path.read_bytes()
            for path in sorted((root / "derived" / "facets").glob("*.jsonl"))
        }
        if (
            code2 != 0
            or first_facets != second_facets
            or summary_bytes != (root / "derived" / "summary.md").read_bytes()
            or seen_bytes != (root / "state" / "seen.txt").read_bytes()
            or shard_bytes != (root / "shards" / "art.jsonl").read_bytes()
            or (root / "derived" / "rules.md").read_bytes() != rules_before
            or (root / "derived" / "manual.jsonl").read_bytes() != b""
        ):
            print("BUILD\thappy idempotent")
            return 1
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        first = CatalogLock(root)
        first.acquire()
        second = CatalogLock(root)
        try:
            second.acquire()
            print("BUILD\tlock did not fail")
            return 1
        except RuntimeError as exc:
            if str(exc) != "WARNING state/run.lock is held":
                print("BUILD\tlock", exc)
                return 1
        finally:
            first.release()
    spaced = parse_seen_line("alpha-1 2026-11-02 abc")
    tabbed = parse_seen_line("alpha-1\t2026-11-02\tabc def")
    if spaced is not None or tabbed != ("alpha-1", "2026-11-02", "abc def"):
        print("BUILD\tseen parse", spaced, tabbed)
        return 1
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        _fresh(root)
        seen_path = root / "state" / "seen.txt"
        seen_path.write_text("alpha-1 2026-11-02 abc\nalpha-1\t2026-11-02\tabc\n", encoding="utf-8")
        found, bad = load_seen(seen_path)
        if bad != ["alpha-1 2026-11-02 abc"] or found != {("alpha-1", "2026-11-02", "abc")}:
            print("BUILD\tseen load", found, bad)
            return 1
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        _fresh(root)
        resume = root / "state" / "resume" / "art.json"
        resume.parent.mkdir(parents=True)
        resume.write_text("{", encoding="utf-8")
        item1 = _api_item("alpha-1")
        item2 = _api_item("beta-2")
        run_log = _run_log(root, "cursor1")
        code = crawl(
            root,
            ScriptedFetcher([_page([item1], "c1"), None], run_log),
            _discover({"art": 2}, 2),
            checked,
            run_log,
        )
        saved = resume.read_text(encoding="utf-8") if resume.exists() else ""
        if code != 1 or not resume.exists() or "c1" not in saved or "alpha-1" not in saved or "corrupt" not in _run_blob(root):
            print("BUILD\tcursor first", code, saved, _run_blob(root))
            return 1
        if (root / "shards" / "art.jsonl").exists() or (root / "errors.log").read_text(encoding="utf-8") != "keep-me\n":
            print("BUILD\tcursor published early")
            return 1
        run_log2 = _run_log(root, "cursor2")
        calls: list[str] = []
        fetcher = ScriptedFetcher([_page([item2])], run_log2)
        code2 = crawl(root, fetcher, _discover({"art": 2}, 2), checked, run_log2)
        calls = fetcher.calls
        shard = (root / "shards" / "art.jsonl").read_text(encoding="utf-8") if code2 == 0 else ""
        ids = [json.loads(line)["id"] for line in shard.splitlines()] if shard else []
        if code2 != 0 or ids != ["alpha-1", "beta-2"] or resume.exists() or not any("cursor=c1" in url for url in calls):
            print("BUILD\tcursor second", code2, ids, calls)
            return 1
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        _fresh(root)
        item = _api_item("alpha-1", category="art")
        run_log = _run_log(root, "dup")
        code = crawl(
            root,
            ScriptedFetcher([_page([item]), _page([item])], run_log),
            _discover({"art": 1, "coding": 1}, 1),
            checked,
            run_log,
        )
        art = (root / "shards" / "art.jsonl").read_text(encoding="utf-8") if code == 0 else ""
        coding = (root / "shards" / "coding.jsonl").read_text(encoding="utf-8") if (root / "shards" / "coding.jsonl").exists() else "missing"
        log = (root / "errors.log").read_text(encoding="utf-8") if (root / "errors.log").exists() else ""
        if code != 0 or "alpha-1" not in art or coding != "" or "duplicate id across categories" not in log or '"gone":true' in art:
            print("BUILD\tduplicate", code, art, coding, log)
            return 1
    print("BUILD\tok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
