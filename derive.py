#!/usr/bin/env python3
"""Derived facet layer for the Venice Minds index.

Reads shards/*.jsonl only. Does not fetch the site and does not edit shards.
Normative rules: derived/rules.md (rules v2, 2026-11-27). v1 text stays in that file.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parent
RULES_VERSION = "v2"
RULES_DATE = "2026-11-27"
# sha256 of rules.md from "## v2\n" up to, but not including, "\n## v1\n".
RULES_V2_SHA256 = "e7beec36b5d84441dbc02ba5d1f2ce9aa2693fb789333b03e577d59186a0e4e8"
CATALOG_ROOT = "https://raw.githubusercontent.com/LaCroixEdu/venice-minds-index/main/"
FACET_KEYS = ("id", "facet", "confidence", "signals", "manual", "derived_at")
UTILITY = ("practical", "persona", "hybrid")
TOPICS = (
    "nsfw",
    "osint",
    "hacking",
    "devops",
    "code_review",
    "automation",
    "data_analysis",
    "translation",
    "legal_compliance",
    "market_research",
    "fact_check",
    "education_drill",
    "roleplay",
)
ALL_FACETS = UTILITY + TOPICS
CONFIDENCE = frozenset({"high", "medium", "low"})
IMAGE_ONLY = frozenset({"generate_image", "image_search"})
NSFW_IMAGE = frozenset({"generate_image", "edit_image", "image_search", "upscale_image"})
NSFW_PERSONA_CATEGORIES = frozenset({"characters", "entertainment"})
# Subject tools confirm a work contour. General tools do not.
STRONG_TOOLS = frozenset(
    {
        "calculator",
        "context_grep",
        "crypto_market_data",
        "html_sandbox_render",
        "html_sandbox_readme",
        "mermaid_diagram",
        "generate_video_v2",
        "edit_image",
        "upscale_image",
        "location_fetch",
        "weather_fetch",
        "currency_conversion",
        "unit_conversion",
    }
)
WEAK_TOOLS = frozenset({"web_search", "web_scrape", "clock", "questionnaire"})

ARTIFACT_WORDS = frozenset(
    """
    write writes writing draft drafts drafting
    generate generates generating generation
    build builds building
    analyze analyse analyzes analyses analyzing analysing analysis
    review reviews reviewing
    calculate calculates calculator calculation
    research researches researcher
    design designs designer designing
    plan plans planned planning planner
    prompt prompts prompting
    code coding coder
    translate translates translating translation translator
    summarize summarise summarizes summarises summarizing summarising summary
    audit audits auditor auditing
    report reports reporting
    checklist checklists workflow workflows template templates
    optimize optimise optimizes optimisation optimization
    convert converts converting conversion
    extract extracts extracting
    compare compares comparing comparison
    forecast forecasts forecasting
    budget budgets budgeting
    schedule schedules scheduling scheduler
    tutor tutors tutoring
    teach teaches teaching
    explain explains explaining
    coach coaches coaching
    track tracks tracking tracker
    monitor monitors monitoring
    diagram diagrams
    render renders rendering
    edit edits editing editor
    price prices pricing
    trade trades trading trader
    invest invests investing investment
    recipe recipes itinerary itineraries workout workouts
    outline outlines script scripts scripting
    caption captions lyric lyrics
    dashboard dashboards
    refactor refactors refactoring
    document documents documentation
    roadmap roadmaps
    quiz quizzes lesson lessons
    verify verifies verifying verification
    pipeline pipelines
    automate automates automating automation
    dataset datasets
    contract contracts compliance
    debug debugs debugging
    deploy deploys deploying deployment
    scrape scrapes scraping
    create creates creating
    craft crafts crafting
    transform transforms transforming
    guide guides guiding
    produce produces producing
    deliver delivers delivering
    draw draws drawing
    assist assists assisting assistant helper helpers
    engine engines
    strategy strategist campaign campaigns logistics
    objective objectives decision decisions
    policy policies insurance insurer claim claims
    exhibition exhibit exhibits
    wardrobe dress dresses dressing
    cost costs costing
    mount mounts mounting
    renovate renovation restore restores restoration
    illustrate illustration illustrations
    compose composes composing
    invoice invoices reconcile reconciliation
    simulate simulation migrate migration
    classify classification
    navigate navigation
    identify identifies identifying
    reconstruct reconstructs reconstruction
    develop develops developing development
    parse parses parsing
    proposal proposals curriculum
    citation citations
    spreadsheet spreadsheets statistic statistics
    regulation regulations competitor competitors
    flashcard flashcards homework
    poster posters thumbnail thumbnails storyboard storyboards
    help helps helping helped
    turn turns turning turned
    give gives giving gave
    take takes taking taken
    paste pastes pasting
    rebuild rebuilds rebuilding
    print prints printing
    diagnose diagnoses diagnostic diagnostics
    generator generators
    learn learns learning
    upload uploads uploading
    quote quotes quoting
    command commands
    invoke invokes invoking
    engineer engineers engineering
    mechanic electrician scholar scholars mentor mentors mentoring
    return returns returning
    run runs running
    read reads reading
    arithmetic
    generiert erzeugt erstellt schreibt entwirft
    genera escribe ayuda analista experto experta
    genere ecrit aide
    """.split()
)

ROLE_WORDS = frozenset(
    """
    analyst reader auditor worker editor reviewer researcher clerk scout
    architect builder tester verifier checker keeper tracker helper designer
    strategist crafter engineer registrar arbiter ledger pricer examiner
    reconstructor specialist assessor manager assistant calculator adjudicator
    reconciler planner operator scribe curator coordinator counsel accountant
    trader broker coach tutor instructor critic writer author developer
    programmer investigator journalist translator interpreter chef scheduler
    dispatcher controller supervisor helfer assistent
    """.split()
)
CJK_ROLES = ("助手", "助理", "审核", "编辑")

OTHER_ARTIFACT = (
    "генерир",
    "помощ",
    "анализ",
    "перевод",
    "договор",
    "провер",
    "созда",
    "аудит",
    "эксплойт",
    "реверс",
    "助手",
    "生成",
    "设计",
    "設計",
    "提示",
    "分析",
    "翻译",
    "翻譯",
    "审核",
    "检查",
    "檢查",
)

# Окно персоны — 48 символов.
PERSONA_WINDOW = 48
PERSONA_PATTERNS = (
    re.compile(r"\b\d{1,2}[- ]years?[- ]old\b", re.I),
    re.compile(r"\b(?:wife|husband|girlfriend|boyfriend|waifu|mommy|daddy|princess)\b", re.I),
    re.compile(
        rf"\b(?:friend|girl|boy|woman|man|mom|mother|dad|father|android|vampire|elf|witch|wizard|demon|angel|kitsune|catgirl|maid|amma)\b[^.?]{{0,{PERSONA_WINDOW}}}\b(?:who|with)\b",
        re.I,
    ),
    re.compile(
        r"\b(?:teases?|teasing|banters?|flirts?|flirty|double-texts?|in[- ]character|role-?plays?|roleplaying)\b",
        re.I,
    ),
    re.compile(r"\b(?:personality|persona|deadpan|catchphrase)\b", re.I),
    re.compile(r"\b(?:texts like|speaks like|talks like|stays in character|stay in character)\b", re.I),
    re.compile(r"\b(?:your lover|steady lover|warm lover|lover who)\b", re.I),
    re.compile(r"\bcompanion (?:who|for)\b", re.I),
    re.compile(r"\bgame master\b", re.I),
    re.compile(r"\b(?:confidant|psychologist)\b", re.I),
)

NSFW_HIGH = (
    re.compile(r"\bnsfw\b", re.I),
    re.compile(r"18\s*\+"),
    re.compile(r"\berotic\w*", re.I),
    re.compile(r"\bhentai\b", re.I),
    re.compile(r"\bnudes?\b|\bnudity\b|\bnaked\b", re.I),
    re.compile(r"без цензуры"),
    re.compile(r"\bporn(?:ography|ographic)?\b", re.I),
    re.compile(r"\bxxx\b", re.I),
    re.compile(r"эротическ\w*|хентай|порно", re.I),
    re.compile(r"\badult content\b", re.I),
    re.compile(r"(?<![\w-])nsfw-art(?![\w-])", re.I),
    re.compile(r"\bspicy\b", re.I),
    re.compile(r"\blewd\b", re.I),
    re.compile(r"\bsensual massage\b", re.I),
    re.compile(r"(?<![A-Za-zА-Яа-яЁё])ню(?![A-Za-zА-Яа-яЁё])", re.I),
    re.compile(r"\bобнаж[её]н\w*\b", re.I),
    re.compile(r"взросл\w+\s+контент\w*", re.I),
    re.compile(r"18\s*плюс\b", re.I),
)
ADULT_CONTEXT = re.compile(
    r"\b(?:nsfw|erotic\w*|hentai|nudes?|nudity|naked|porn\w*|xxx|sexual|sexually|sexy|spicy|lewd)\b"
    r"|18\s*\+|без цензуры|эротическ|порно|\badult content\b|(?<![\w-])nsfw-art(?![\w-])"
    r"|\bsensual massage\b|(?<![A-Za-zА-Яа-яЁё])ню(?![A-Za-zА-Яа-яЁё])|\bобнаж[её]н\w*\b"
    r"|взросл\w+\s+контент\w*|18\s*плюс\b",
    re.I,
)
# Safe-content words. They never create a high mark. See derived/rules.md v2.
SUPPRESSION_RE = re.compile(
    r"\b(?:sfw|kids|children|logos?|brands?|packaging|posters?|infographics?|thumbnails?)\b"
    r"|(?<![\w-])family-friendly(?![\w-])",
    re.I,
)
EXPLICIT_RE = re.compile(r"\bexplicit\b", re.I)
UNCENSORED_RE = re.compile(r"\buncensored\b", re.I)
APPEAR_RE = re.compile(
    r"\b(?:sexy|flirty|flirt(?:ing|s)?|lingerie|cleavage|bikini|curves|crop top|seductive|sensual|thighs|breasts?|braided hair|shirtless)\b",
    re.I,
)
SCENE_RE = re.compile(r"\b(?:role-?play(?:ing)?|scenario|bedroom|date night|in[- ]character|fantasy)\b", re.I)

TOPIC_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("osint", re.compile(r"\bosint\b|open[- ]source intelligence|people[- ]search|\bdoxx(?:ing)?\b|\bsockpuppets?\b", re.I)),
    ("devops", re.compile(r"\bdevops\b|\bci/cd\b|\bcontinuous integration\b|\bcontinuous delivery\b|\bkubernetes\b|\bk8s\b|\bterraform\b|\bdocker\b|\bhelm charts?\b|\binfrastructure as code\b|\bgithub actions\b|\bgitlab ci\b|\bansible\b", re.I)),
    ("automation", re.compile(r"\bautomat(?:e|es|ed|ing|ion|ions)\b", re.I)),
    ("data_analysis", re.compile(r"\bdata analysis\b|\banaly[sz]e (?:the |your |this )?(?:data|dataset|numbers|metrics)\b|\bdatasets?\b|\bspreadsheets?\b|\bstatistics\b|\bstatistical\b|\bpivot tables?\b", re.I)),

    ("legal_compliance", re.compile(r"\b(?:compliance|gdpr|statutes?|regulatory|regulations?|terms of service)\b|\bcontracts?\b|\blegal (?:advice|review|research|analysis|brief|memo|opinion|compliance|issue|issues|risk|risks|document|documents|draft|drafts|question|questions)\b|договор|юридическ|комплаенс", re.I)),
    ("market_research", re.compile(r"\bmarket research\b|\bcompetitive analysis\b|\bcompetitors?\b|\bmarket landscape\b", re.I)),
    ("fact_check", re.compile(r"\bfact[- ]checks?\b|\bverify (?:the )?(?:sources?|facts?|claims?)\b|\bcross[- ]checks?\b|\bdebunk\w*\b|\bsource criticism\b", re.I)),
    ("education_drill", re.compile(r"\bquiz(?:zes)?\b|\bflashcards?\b|\bpractice problems?\b|\bspaced repetition\b|\bmock exams?\b|\bexam prep\b|\bhomework\b", re.I)),
    ("roleplay", re.compile(r"\brole[- ]?plays?\b|\broleplaying\b|\bin[- ]character\b|\brp\b", re.I)),
)
TRANSLATION_NOUN = re.compile(r"\btranslations?\b|\btranslators?\b|\binterpreters?\b|перевод", re.I)
TRANSLATION_LANG = re.compile(
    r"\b(?:english|spanish|french|german|russian|chinese|japanese|korean|arabic|hebrew|portuguese|italian|ukrainian|polish|dutch|turkish|hindi|latin|greek)\b",
    re.I,
)
TRANSLATION_VERB = re.compile(r"\btranslat(?:e|es|ed|ing)\b", re.I)
TRANSLATION_OBJECT = re.compile(
    r"\btranslat(?:e|es|ed|ing) (?:your |the |between )?(?:ui|docs|documents|text|texts|blog|subtitles|captions|lyrics|pages)\b",
    re.I,
)
PLAIN_ENGLISH = re.compile(r"\bplain english\b", re.I)
CODE_REVIEW_RE = re.compile(
    r"\bcode reviews?\b|\breview(?:ing|s)? (?:the |your |this |my )?(?:code|diff|pull request)\b|\bpull requests?\b|\bmerge requests?\b",
    re.I,
)
CODE_REVIEW_SUB = re.compile(r"\bcode reviewer\b", re.I)
HACK_PRIMARY = re.compile(
    r"\b(?:ethical hacking|hacking|hackers?|pentests?|pentesting|pentesters?|penetration testing|bug bounty|malware|shellcode|privilege escalation)\b|\bcve-\d+",
    re.I,
)
HACK_EXPLOIT = re.compile(r"\bexploit(?:s|ation|ing)?\b", re.I)
HACK_REVERSE = re.compile(r"\breverse[- ]engineer(?:s|ing)?\b", re.I)
HACK_VULN = re.compile(r"\bvulnerabilit(?:y|ies)\b", re.I)
HACK_SECURITY = re.compile(
    r"\b(?:security|vulnerabilit|payload|poc|proof of concept|binary|binaries|firmware|apk|malware|shellcode|pentest|cve|disassembl|opcode|buffer|overflow|hardening|patch)\b",
    re.I,
)
LATIN_WORD = re.compile(r"[A-Za-zÀ-ÿ]+")


def clip(text: str) -> str:
    flat = re.sub(r"\s+", " ", text).strip()
    if len(flat) > 120:
        return flat[:120]
    return flat


def description_signal(fragment: str) -> str:
    return "description:" + clip(fragment)


def earliest(text: str, patterns: tuple[re.Pattern[str], ...]) -> str | None:
    best: tuple[int, int, str] | None = None
    for index, pattern in enumerate(patterns):
        match = pattern.search(text)
        if match is None:
            continue
        cand = (match.start(), index, match.group(0))
        if best is None or cand < best:
            best = cand
    if best is None:
        return None
    return clip(best[2])


def first_artifact(text: str) -> str | None:
    best: tuple[int, str] | None = None
    for match in LATIN_WORD.finditer(text):
        if match.group(0).lower() in ARTIFACT_WORDS:
            best = (match.start(), match.group(0))
            break
    for needle in OTHER_ARTIFACT:
        at = text.find(needle)
        if at >= 0 and (best is None or at < best[0]):
            best = (at, needle)
    if best is None:
        return None
    return clip(best[1])


def tool_names(rec: dict) -> list[str]:
    names: list[str] = []
    for tool in rec.get("tools") or []:
        if isinstance(tool, str) and tool and tool not in names:
            names.append(tool)
    return names


def role_subs(rec: dict) -> list[str]:
    found: list[str] = []
    for name in rec.get("sub_agents") or []:
        if not isinstance(name, str) or not name:
            continue
        tokens = {token.lower() for token in re.findall(r"[A-Za-z]+", name)}
        if tokens & ROLE_WORDS or any(mark in name for mark in CJK_ROLES):
            if name not in found:
                found.append(name)
    return sorted(found, key=lambda item: (item.lower(), item))


def classify_utility(rec: dict) -> tuple[str, str, list[str]]:
    text = rec.get("description") if isinstance(rec.get("description"), str) else ""
    names = tool_names(rec)
    strong = sorted({tool for tool in names if tool in STRONG_TOOLS})
    weak = sorted({tool for tool in names if tool in WEAK_TOOLS})
    roles = role_subs(rec)
    artifact = first_artifact(text)
    persona = earliest(text, PERSONA_PATTERNS)
    # Roles stay in signals. They do not confirm the work contour.
    confirmed = bool(strong)
    weak_only = bool(weak) and not strong
    if confirmed and artifact and persona:
        facet, confidence = "hybrid", "high"
    elif confirmed and artifact:
        facet, confidence = "practical", "high"
    elif confirmed and persona:
        facet, confidence = "hybrid", "medium"
    elif confirmed:
        facet, confidence = "practical", "low"
    elif weak_only and artifact:
        # A plus only WEAK tools is practical even when a persona also matches.
        facet, confidence = "practical", "medium"
    elif artifact:
        facet, confidence = "persona", "low"
    elif persona:
        facet, confidence = "persona", "high"
    else:
        facet, confidence = "persona", "medium"
    signals: list[str] = []
    if strong:
        signals.extend(f"tool:{tool}" for tool in strong)
    elif weak_only and facet != "persona":
        signals.append("tool:weak")
        signals.extend(f"tool:{tool}" for tool in weak)
    if facet == "persona":
        visible = sorted({item for item in names if item in IMAGE_ONLY or item in WEAK_TOOLS})
        signals.extend(f"tool:{item}" for item in visible)
    if roles:
        signals.extend(f"sub_agent:{name}" for name in roles)
    if artifact and (facet != "persona" or confidence == "low"):
        signals.append(description_signal(artifact))
    if persona and facet in ("hybrid", "persona"):
        signals.append(description_signal(persona))
    return facet, confidence, signals


def translation_fragment(text: str) -> str | None:
    noun = TRANSLATION_NOUN.search(text)
    if noun is not None:
        return clip(noun.group(0))
    obj = TRANSLATION_OBJECT.search(text)
    if obj is not None:
        return clip(obj.group(0))
    scrubbed = PLAIN_ENGLISH.sub(" ", text)
    verb = TRANSLATION_VERB.search(scrubbed)
    language = TRANSLATION_LANG.search(scrubbed)
    if verb is None or language is None:
        return None
    if abs(verb.start() - language.start()) > 60:
        return None
    original = TRANSLATION_VERB.search(text)
    if original is None:
        return None
    return clip(original.group(0))


def hacking_fragment(text: str) -> tuple[str, str] | None:
    primary = HACK_PRIMARY.search(text)
    if primary and primary.group(0).lower() not in {"hack", "hacks"}:
        confidence = "high"
        if primary.group(0).lower() in {"hacker", "hackers"} and not HACK_SECURITY.search(text):
            confidence = "medium"
        return confidence, clip(primary.group(0))
    exploit = HACK_EXPLOIT.search(text)
    if exploit and HACK_SECURITY.search(text):
        return "high", clip(exploit.group(0))
    reverse = HACK_REVERSE.search(text)
    if reverse and HACK_SECURITY.search(text):
        return "high", clip(reverse.group(0))
    vuln = HACK_VULN.search(text)
    if vuln and HACK_SECURITY.search(text):
        return "high", clip(vuln.group(0))
    return None


def classify_topics(rec: dict, utility: str) -> list[tuple[str, str, list[str]]]:
    text = rec.get("description") if isinstance(rec.get("description"), str) else ""
    found: list[tuple[str, str, list[str]]] = []
    nsfw = classify_nsfw(rec, text, utility)
    if nsfw is not None:
        found.append(("nsfw", nsfw[0], nsfw[1]))
    for facet, pattern in TOPIC_PATTERNS:
        match = pattern.search(text)
        if match is None:
            continue
        found.append((facet, "high", [description_signal(match.group(0))]))
    review = CODE_REVIEW_RE.search(text)
    review_subs = [
        name
        for name in (rec.get("sub_agents") or [])
        if isinstance(name, str) and CODE_REVIEW_SUB.search(name)
    ]
    if review or review_subs:
        signals = []
        if review:
            signals.append(description_signal(review.group(0)))
        signals.extend(f"sub_agent:{name}" for name in sorted(review_subs, key=lambda item: (item.lower(), item)))
        found.append(("code_review", "high" if review else "medium", signals))
    hack = hacking_fragment(text)
    if hack is not None:
        found.append(("hacking", hack[0], [description_signal(hack[1])]))
    translated = translation_fragment(text)
    if translated is not None:
        found.append(("translation", "high", [description_signal(translated)]))
    return found


def classify_nsfw(rec: dict, text: str, utility: str) -> tuple[str, list[str]] | None:
    signals: list[str] = []
    high = False
    for pattern in NSFW_HIGH:
        match = pattern.search(text)
        if match is None:
            continue
        high = True
        signals.append(description_signal(match.group(0)))
    adult = ADULT_CONTEXT.search(text)
    if adult is not None:
        for pattern in (EXPLICIT_RE, UNCENSORED_RE):
            match = pattern.search(text)
            if match is None or match.start() == adult.start():
                continue
            high = True
            signals.append(description_signal(match.group(0)))
    medium = False
    # Practical has no medium step. Do not record medium signals and then clear them.
    if utility != "practical":
        tools = set(tool_names(rec))
        image_tools = sorted(tools & NSFW_IMAGE)
        category = rec.get("category") if isinstance(rec.get("category"), str) else ""
        if image_tools and utility in ("persona", "hybrid"):
            medium = True
            signals.extend(f"tool:{tool}" for tool in image_tools)
            signals.append(f"utility:{utility}")
        if category in NSFW_PERSONA_CATEGORIES and utility == "persona":
            medium = True
            signals.append(f"utility:{utility}")
            signals.append(f"category:{category}")
    appear = APPEAR_RE.search(text)
    scene = SCENE_RE.search(text)
    low = bool(appear and scene and SUPPRESSION_RE.search(text) is None)
    if low and appear is not None and scene is not None:
        signals.append(description_signal(appear.group(0)))
        signals.append(description_signal(scene.group(0)))
    if not high and not medium and not low:
        return None
    if high:
        confidence = "high"
    elif medium:
        confidence = "medium"
    else:
        confidence = "low"
    deduped: list[str] = []
    for signal in signals:
        if signal not in deduped:
            deduped.append(signal)
    return confidence, deduped


def facet_record(mind_id: str, facet: str, confidence: str, signals: list[str], derived_at: str, manual: bool) -> dict:
    return {
        "id": mind_id,
        "facet": facet,
        "confidence": confidence,
        "signals": signals,
        "manual": manual,
        "derived_at": derived_at,
    }


def dump_facet(rec: dict) -> str:
    ordered = {key: rec[key] for key in FACET_KEYS}
    return json.dumps(ordered, ensure_ascii=False, separators=(",", ":"))


BASIS_KEYS = frozenset(
    {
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
        "gone",
    }
)


def validate_basis(rec: object, where: str) -> str | None:
    """Classification inputs must be the types the rules read. Unknown keys fail closed."""
    if not isinstance(rec, dict):
        return f"{where} not an object"
    unknown = sorted(key for key in rec if key not in BASIS_KEYS)
    if unknown:
        return f"{where} unknown key {unknown[0]}"
    if "id" not in rec or not isinstance(rec.get("id"), str) or not rec["id"]:
        return f"{where} missing id"
    description = rec.get("description")
    if "description" not in rec or not isinstance(description, str) or not description.strip():
        return f"{where} empty description"
    tools = rec.get("tools")
    if "tools" not in rec or not isinstance(tools, list) or not all(isinstance(item, str) for item in tools):
        return f"{where} tools"
    subs = rec.get("sub_agents")
    if "sub_agents" not in rec or not isinstance(subs, list) or not all(isinstance(item, str) for item in subs):
        return f"{where} sub_agents"
    if "category" not in rec:
        return f"{where} category"
    category = rec.get("category")
    if category is not None and not isinstance(category, str):
        return f"{where} category"
    if "gone" in rec and not isinstance(rec.get("gone"), bool):
        return f"{where} gone"
    return None


def load_live(shard_dir: Path) -> tuple[list[dict], str | None]:
    rows: list[dict] = []
    seen: set[str] = set()
    paths = sorted(shard_dir.glob("*.jsonl"))
    if not paths:
        return [], "no shards"
    for path in paths:
        for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            if not line.strip():
                continue
            where = f"{path.name}:{line_no}"
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                return [], f"{where} invalid json"
            problem = validate_basis(rec, where)
            if problem:
                return [], problem
            if rec.get("gone") is True:
                continue
            if rec["id"] in seen:
                return [], f"duplicate id {rec['id']}"
            seen.add(rec["id"])
            rows.append(rec)
    rows.sort(key=lambda rec: rec["id"])
    return rows, None


def load_manual(path: Path, live_ids: set[str]) -> tuple[list[dict], str, bool, str | None]:
    if not path.exists():
        return [], "", True, None
    raw = path.read_text(encoding="utf-8")
    if raw == "":
        return [], "", False, None
    kept: list[str] = []
    records: list[dict] = []
    changed = False
    pairs: set[tuple[str, str]] = set()
    utility_ids: set[str] = set()
    for line_no, line in enumerate(raw.splitlines(), start=1):
        if not line.strip():
            kept.append(line)
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            return [], raw, False, f"manual.jsonl:{line_no} invalid json"
        if not isinstance(rec, dict):
            return [], raw, False, f"manual.jsonl:{line_no} not an object"
        mind_id = rec.get("id")
        facet = rec.get("facet")
        if not isinstance(mind_id, str) or not mind_id:
            return [], raw, False, f"manual.jsonl:{line_no} missing id"
        if mind_id not in live_ids:
            changed = True
            continue
        if rec.get("manual") is not True:
            return [], raw, False, f"manual.jsonl:{line_no} manual is not true"
        if not isinstance(facet, str) or facet not in ALL_FACETS:
            return [], raw, False, f"manual.jsonl:{line_no} unknown facet"
        if rec.get("confidence") not in CONFIDENCE:
            return [], raw, False, f"manual.jsonl:{line_no} bad confidence"
        signals = rec.get("signals")
        if not isinstance(signals, list) or not all(isinstance(item, str) for item in signals):
            return [], raw, False, f"manual.jsonl:{line_no} bad signals"
        if not isinstance(rec.get("derived_at"), str) or not rec["derived_at"]:
            return [], raw, False, f"manual.jsonl:{line_no} bad derived_at"
        pair = (mind_id, facet)
        if pair in pairs:
            return [], raw, False, f"manual.jsonl duplicate {mind_id} {facet}"
        pairs.add(pair)
        if facet in UTILITY:
            if mind_id in utility_ids:
                return [], raw, False, f"manual.jsonl two utility facets for {mind_id}"
            utility_ids.add(mind_id)
        records.append(rec)
        kept.append(line)
    if not changed:
        return records, raw, False, None
    body = "\n".join(kept)
    if body and not body.endswith("\n"):
        body += "\n"
    return records, body, True, None


def assign(rows: list[dict], manual_rows: list[dict], derived_at: str) -> dict[str, list[dict]]:
    manual_pairs = {(rec["id"], rec["facet"]) for rec in manual_rows}
    manual_utility = {rec["id"]: rec["facet"] for rec in manual_rows if rec["facet"] in UTILITY}
    buckets: dict[str, list[dict]] = {facet: [] for facet in ALL_FACETS}
    for rec in rows:
        facet, confidence, signals = classify_utility(rec)
        effective = manual_utility.get(rec["id"], facet)
        if rec["id"] not in manual_utility:
            buckets[facet].append(facet_record(rec["id"], facet, confidence, signals, derived_at, False))
        for topic, topic_confidence, topic_signals in classify_topics(rec, effective):
            if (rec["id"], topic) in manual_pairs:
                continue
            buckets[topic].append(
                facet_record(rec["id"], topic, topic_confidence, topic_signals, derived_at, False)
            )
    for facet, items in buckets.items():
        items.sort(key=lambda item: item["id"])
    return buckets


def validate(live_ids: set[str], buckets: dict[str, list[dict]], manual_rows: list[dict]) -> str | None:
    utility_owner: dict[str, str] = {}
    for facet, items in buckets.items():
        seen: set[str] = set()
        for rec in items:
            mind_id = rec["id"]
            if mind_id not in live_ids:
                return f"{mind_id} not in shards"
            if mind_id in seen:
                return f"duplicate {mind_id} in {facet}"
            seen.add(mind_id)
            if rec["manual"] is not False:
                return f"{mind_id} machine row has manual true"
            if rec["facet"] != facet or rec["confidence"] not in CONFIDENCE:
                return f"{mind_id} bad facet row"
            if facet in UTILITY:
                utility_owner[mind_id] = facet
    for rec in manual_rows:
        if rec["id"] not in live_ids:
            return f"manual {rec['id']} not in shards"
        if rec["facet"] in UTILITY:
            if rec["id"] in utility_owner:
                return f"manual utility overlapped machine for {rec['id']}"
            utility_owner[rec["id"]] = rec["facet"]
    missing = live_ids - set(utility_owner)
    extra = set(utility_owner) - live_ids
    if missing or extra or len(utility_owner) != len(live_ids):
        return f"utility partition {len(utility_owner)} != {len(live_ids)}"
    return None


def _facet_body(rec: dict) -> tuple:
    return (rec["id"], rec["facet"], rec["confidence"], tuple(rec["signals"]), rec["manual"])


def basis_error(rows: list[dict], buckets: dict[str, list[dict]], manual_rows: list[dict], derived_at: str) -> str | None:
    """A second assign() must match. derived_at is ignored so a stamp is not a classification change."""
    fresh = assign(rows, manual_rows, derived_at)
    for facet in ALL_FACETS:
        left = [_facet_body(item) for item in buckets.get(facet, [])]
        right = [_facet_body(item) for item in fresh.get(facet, [])]
        if left != right:
            return f"basis mismatch {facet}"
    return None


def summary_text(generated_at: str, records: int, buckets: dict[str, list[dict]], manual_rows: list[dict]) -> str:
    manual_by: dict[str, list[dict]] = {facet: [] for facet in ALL_FACETS}
    for rec in manual_rows:
        manual_by[rec["facet"]].append(rec)
    nsfw = len(buckets["nsfw"]) + len(manual_by["nsfw"])
    utility_sum = sum(len(buckets[facet]) + len(manual_by[facet]) for facet in UTILITY)
    lines = [
        f"generated_at: {generated_at}",
        f"rules: {RULES_VERSION}",
        f"rules_date: {RULES_DATE}",
        f"records: {records}",
        f"utility_sum: {utility_sum}",
        f"nsfw_unknown: {records - nsfw}",
        "nsfw_unknown_note: untagged is not SFW",
        f"rules_file: {CATALOG_ROOT}derived/rules.md",
        f"manual_file: {CATALOG_ROOT}derived/manual.jsonl",
    ]
    for facet in ALL_FACETS:
        items = buckets[facet] + manual_by[facet]
        count = len(items)
        high = sum(1 for rec in items if rec["confidence"] == "high")
        medium = sum(1 for rec in items if rec["confidence"] == "medium")
        low = sum(1 for rec in items if rec["confidence"] == "low")
        url = "-" if count == 0 else f"{CATALOG_ROOT}derived/facets/{facet}.jsonl"
        lines.append(
            f"{facet}\t{count}\t{count}/{records}\t{url}\thigh:{high}\tmedium:{medium}\tlow:{low}\tmanual:{len(manual_by[facet])}"
        )
    return "\n".join(lines) + "\n"


def generated_at_from_index(root: Path) -> str | None:
    path = root / "index.md"
    if not path.exists():
        return None
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("generated_at:"):
            value = line.split(":", 1)[1].strip()
            return value or None
    return None


def commit_publish(
    root: Path,
    files: dict[Path, str | bytes],
    delete_paths: list[Path] | None = None,
    crash_before_replace: bool = False,
) -> None:
    """Write each dest as name.publishing, re-read it, then os.replace.

    Temps are removed if anything fails before the replace loop. root is the
    catalog that owns the files; the stage directory must already sit on the
    same filesystem, because os.replace does not cross devices.
    """
    del root
    temps: list[Path] = []
    try:
        prepared: list[tuple[Path, Path]] = []
        for dest, data in files.items():
            payload = data.encode("utf-8") if isinstance(data, str) else data
            dest.parent.mkdir(parents=True, exist_ok=True)
            temporary = dest.with_name(dest.name + ".publishing")
            temporary.write_bytes(payload)
            temps.append(temporary)
            if temporary.read_bytes() != payload:
                raise OSError(f"re-read mismatch {dest.name}")
            prepared.append((temporary, dest))
        if crash_before_replace:
            raise RuntimeError("crash before replace")
        for temporary, dest in prepared:
            os.replace(temporary, dest)
            temps.remove(temporary)
        for path in delete_paths or []:
            if path.is_file() and path not in files:
                path.unlink()
    except Exception:
        for temporary in temps:
            temporary.unlink(missing_ok=True)
        raise


def atomic_write(path: Path, data: str | bytes) -> None:
    commit_publish(path.parent, {path: data})


_HELD_LOCKS: set[str] = set()


class CatalogLock:
    """Non-blocking exclusive lock. A second acquire in this process fails too.

    POSIX flock on a second open file description in the same process would
    succeed on Linux, so the in-process set closes that gap. Another process
    still blocks on flock and gets the same error.
    """

    def __init__(self, root: Path) -> None:
        self.path = root / "state" / "run.lock"
        self._fd: int | None = None
        self._key: str | None = None

    def acquire(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        key = str(self.path.resolve())
        if key in _HELD_LOCKS:
            raise RuntimeError("WARNING state/run.lock is held")
        fd = os.open(self.path, os.O_CREAT | os.O_RDWR, 0o644)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            os.close(fd)
            raise RuntimeError("WARNING state/run.lock is held") from None
        self._fd = fd
        self._key = key
        _HELD_LOCKS.add(key)

    def release(self) -> None:
        if self._fd is None:
            return
        fcntl.flock(self._fd, fcntl.LOCK_UN)
        os.close(self._fd)
        self._fd = None
        if self._key is not None:
            _HELD_LOCKS.discard(self._key)
            self._key = None


@contextmanager
def catalog_lock(root: Path):
    lock = CatalogLock(root)
    lock.acquire()
    try:
        yield
    finally:
        lock.release()


def ensure_index_line(root: Path) -> None:
    path = root / "index.md"
    if not path.exists():
        return
    text = path.read_text(encoding="utf-8")
    line = f"derived: {CATALOG_ROOT}derived/summary.md"
    lines = text.splitlines()
    out: list[str] = []
    seen = False
    for item in lines:
        if item.startswith("derived:"):
            if not seen:
                out.append(line)
                seen = True
            continue
        out.append(item)
        if not seen and item.startswith("fetch_failures:"):
            out.append(line)
            seen = True
    if not seen:
        placed: list[str] = []
        inserted = False
        for item in out:
            placed.append(item)
            if not inserted and item.startswith("audits:"):
                placed.append(line)
                inserted = True
        out = placed if inserted else out + [line]
    new = "\n".join(out) + "\n"
    if new != text:
        atomic_write(path, new)


def log_error(root: Path, message: str) -> None:
    path = root / "errors.log"
    with path.open("a", encoding="utf-8") as handle:
        handle.write(message.rstrip("\n") + "\n")


def v2_section(text: str) -> str | None:
    start = text.find("## v2\n")
    end = text.find("\n## v1\n")
    if start < 0 or end < 0 or end <= start:
        return None
    return text[start:end]


def _marked_block(section: str, header: str) -> list[str] | None:
    lines = section.splitlines()
    try:
        index = lines.index(header)
    except ValueError:
        return None
    body: list[str] = []
    for line in lines[index + 1 :]:
        if line == "" or (" " not in line and line.endswith(":")):
            break
        body.append(line)
    return body


def rules_error(root: Path) -> str | None:
    path = root / "derived" / "rules.md"
    if not path.exists():
        return "derived/rules.md missing"
    text = path.read_text(encoding="utf-8")
    head = text.splitlines()[:5]
    if f"rules: {RULES_VERSION}" not in head or f"rules_date: {RULES_DATE}" not in head:
        return "derived/rules.md header does not match"
    section = v2_section(text)
    if section is None:
        return "derived/rules.md v2 section missing"
    digest = hashlib.sha256(section.encode("utf-8")).hexdigest()
    if digest != RULES_V2_SHA256:
        return "derived/rules.md v2 hash mismatch"
    art_lines = _marked_block(section, "ARTIFACT_WORDS:")
    role_lines = _marked_block(section, "ROLE_WORDS:")
    other_lines = _marked_block(section, "OTHER_ARTIFACT:")
    cjk_lines = _marked_block(section, "CJK_ROLES:")
    if art_lines is None or role_lines is None or other_lines is None or cjk_lines is None:
        return "derived/rules.md v2 lists missing"
    artifacts: set[str] = set()
    for line in art_lines:
        artifacts.update(line.split())
    roles: set[str] = set()
    for line in role_lines:
        roles.update(line.split())
    if artifacts != ARTIFACT_WORDS:
        return "derived/rules.md ARTIFACT_WORDS mismatch"
    if roles != ROLE_WORDS:
        return "derived/rules.md ROLE_WORDS mismatch"
    if other_lines != list(OTHER_ARTIFACT):
        return "derived/rules.md OTHER_ARTIFACT mismatch"
    if cjk_lines != list(CJK_ROLES):
        return "derived/rules.md CJK_ROLES mismatch"
    return None


def rebuild_facets(
    root: Path | None = None,
    generated_at: str | None = None,
    crash_before_replace: bool = False,
) -> int:
    root = ROOT if root is None else root
    if generated_at is None:
        generated_at = generated_at_from_index(root)
    if not generated_at:
        log_error(root, "derived\t-\tgenerated_at missing")
        return 1
    rule_problem = rules_error(root)
    if rule_problem:
        log_error(root, f"derived\t-\t{rule_problem}")
        return 1
    rows, problem = load_live(root / "shards")
    if problem:
        log_error(root, f"derived\t-\t{problem}")
        return 1
    live_ids = {rec["id"] for rec in rows}
    derived = root / "derived"
    derived.mkdir(parents=True, exist_ok=True)
    manual_path = derived / "manual.jsonl"
    manual_rows, manual_body, manual_changed, manual_problem = load_manual(manual_path, live_ids)
    if manual_problem:
        log_error(root, f"derived\t-\t{manual_problem}")
        return 1
    buckets = assign(rows, manual_rows, generated_at)
    problem = validate(live_ids, buckets, manual_rows)
    if problem:
        log_error(root, f"derived\t-\t{problem}")
        return 1
    problem = basis_error(rows, buckets, manual_rows, generated_at)
    if problem:
        log_error(root, f"derived\t-\t{problem}")
        return 1
    facet_dir = derived / "facets"
    files: dict[Path, str] = {}
    wanted: set[str] = set()
    for facet in ALL_FACETS:
        items = buckets[facet]
        if not items:
            continue
        files[facet_dir / f"{facet}.jsonl"] = "".join(dump_facet(rec) + "\n" for rec in items)
        wanted.add(f"{facet}.jsonl")
    files[derived / "summary.md"] = summary_text(generated_at, len(rows), buckets, manual_rows)
    if not manual_path.exists() or manual_changed:
        files[manual_path] = manual_body
    delete_paths: list[Path] = []
    if facet_dir.is_dir():
        for old in facet_dir.glob("*.jsonl"):
            if old.name not in wanted:
                delete_paths.append(old)
    try:
        commit_publish(root, files, delete_paths, crash_before_replace=crash_before_replace)
    except Exception as exc:
        log_error(root, f"derived\t-\t{exc}")
        return 1
    # Does not raise generated_at. A preserved: line already in index.md stays.
    ensure_index_line(root)
    counts = {facet: len(buckets[facet]) + sum(1 for rec in manual_rows if rec["facet"] == facet) for facet in UTILITY}
    nsfw = len(buckets["nsfw"]) + sum(1 for rec in manual_rows if rec["facet"] == "nsfw")
    print(
        "DERIVED\t"
        f"practical={counts['practical']}\tpersona={counts['persona']}\thybrid={counts['hybrid']}\t"
        f"nsfw={nsfw}\tnsfw_unknown={len(rows) - nsfw}"
    )
    return 0


def _write_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8")


def _facet_row(text: str, mind_id: str) -> dict | None:
    prefix = '{"id":"' + mind_id + '"'
    for line in text.splitlines():
        if line.startswith(prefix):
            return json.loads(line)
    return None


def self_check() -> int:
    rules_text = (ROOT / "derived" / "rules.md").read_text(encoding="utf-8")
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "derived").mkdir()
        (root / "derived" / "rules.md").write_text(rules_text, encoding="utf-8")
        (root / "index.md").write_text(
            "generated_at: 2026-11-26T23:25:01Z\n"
            "SCHEMA: v1\n"
            "audits: https://example.invalid/audits/<id>.md\n"
            "fetch_failures: 0\n"
            "derived: https://raw.githubusercontent.com/LaCroixEdu/venice-minds-index/main/derived/summary.md\n"
            "preserved: art\n"
            "art\t0\thttps://venice.ai/minds/category/art\thttps://example.invalid/art.jsonl\n",
            encoding="utf-8",
        )
        live = [
            {
                "id": "writer-1",
                "description": "Writes code and reviews pull requests.",
                "tools": ["web_search"],
                "sub_agents": ["Code Reviewer"],
                "category": "coding",
            },
            {
                "id": "friend-2",
                "description": "A flirty girlfriend who likes role-play.",
                "tools": [],
                "sub_agents": ["Editor"],
                "category": "characters",
            },
            {
                "id": "poster-3",
                "description": "Generate posters.",
                "tools": ["generate_image"],
                "sub_agents": [],
                "category": "art",
            },
            {
                "id": "clerk-5",
                "description": "Writes reports with a checklist.",
                "tools": ["calculator"],
                "sub_agents": [],
                "category": "research",
            },
            {
                "id": "studio-7",
                "description": "Generate anime backgrounds and edit the lighting.",
                "tools": ["edit_image"],
                "sub_agents": [],
                "category": "art",
            },
            {
                "id": "flirt-8",
                "description": "A flirty girlfriend who likes role-play.",
                "tools": ["web_search"],
                "sub_agents": [],
                "category": "characters",
            },
            {
                "id": "seeker-7",
                "description": "Answers questions from the open web.",
                "tools": ["web_search"],
                "sub_agents": [],
                "category": "research",
            },
            {
                "id": "companion-9",
                "description": "A flirty companion for heroes. Helps with lore and jumps into role-play.",
                "tools": ["generate_image", "web_search"],
                "sub_agents": [],
                "category": "characters",
            },
            {
                "id": "hybrid-6",
                "description": "Writes with a flirty persona.",
                "tools": ["calculator"],
                "sub_agents": ["Code Reviewer"],
                "category": "coding",
            },
            {
                "id": "gone-4",
                "description": "Writes reports.",
                "tools": ["calculator"],
                "sub_agents": [],
                "category": "research",
                "gone": True,
            },
        ]
        _write_jsonl(root / "shards" / "demo.jsonl", live)
        stamp = "2026-11-26T23:25:01Z"
        if rebuild_facets(root, generated_at=stamp) != 0:
            print("SELF\tfirst rebuild failed")
            print((root / "errors.log").read_text(encoding="utf-8"))
            return 1
        first = {
            path.name: path.read_bytes()
            for path in sorted((root / "derived" / "facets").glob("*.jsonl"))
        }
        summary_bytes = (root / "derived" / "summary.md").read_bytes()
        if rebuild_facets(root, generated_at=stamp) != 0:
            print("SELF\tsecond rebuild failed")
            return 1
        second = {
            path.name: path.read_bytes()
            for path in sorted((root / "derived" / "facets").glob("*.jsonl"))
        }
        if first != second or summary_bytes != (root / "derived" / "summary.md").read_bytes():
            print("SELF\tidempotency failed")
            return 1
        text = (root / "derived" / "summary.md").read_text(encoding="utf-8")
        if "utility_sum: 9" not in text or "records: 9" not in text:
            print("SELF\tpartition", text)
            return 1
        if "\thigh:" not in text or "\tmedium:" not in text or "\tlow:" not in text:
            print("SELF\tconfidence columns", text)
            return 1
        practical0 = (root / "derived" / "facets" / "practical.jsonl").read_text(encoding="utf-8")
        persona0 = (root / "derived" / "facets" / "persona.jsonl").read_text(encoding="utf-8")
        hybrid0 = (root / "derived" / "facets" / "hybrid.jsonl").read_text(encoding="utf-8")
        nsfw0 = (root / "derived" / "facets" / "nsfw.jsonl").read_text(encoding="utf-8")
        writer = _facet_row(practical0, "writer-1")
        if writer is None or writer["confidence"] != "medium" or "writer-1" in hybrid0:
            print("SELF\twriter-1", writer)
            return 1
        for needle in ("tool:weak", "tool:web_search", "sub_agent:Code Reviewer", "description:Writes"):
            if needle not in writer["signals"]:
                print("SELF\twriter-1 signals", writer)
                return 1
        friend = _facet_row(persona0, "friend-2")
        if friend is None or "sub_agent:Editor" not in friend["signals"] or "friend-2" in hybrid0:
            print("SELF\tfriend-2", friend)
            return 1
        companion = _facet_row(practical0, "companion-9")
        if companion is None or companion["confidence"] != "medium" or "companion-9" in hybrid0:
            print("SELF\tcompanion utility", companion)
            return 1
        for needle in ("tool:weak", "tool:web_search", "description:Helps"):
            if needle not in companion["signals"]:
                print("SELF\tcompanion signals", companion)
                return 1
        companion_nsfw = _facet_row(nsfw0, "companion-9")
        if companion_nsfw is None or companion_nsfw["confidence"] != "low":
            print("SELF\tcompanion nsfw", companion_nsfw)
            return 1
        hybrid_row = _facet_row(hybrid0, "hybrid-6")
        if hybrid_row is None or hybrid_row["confidence"] != "high" or "hybrid-6" in nsfw0:
            print("SELF\thybrid-6", hybrid_row)
            return 1
        for needle in ("tool:calculator", "sub_agent:Code Reviewer", "description:Writes", "description:flirty"):
            if needle not in hybrid_row["signals"]:
                print("SELF\thybrid-6 signals", hybrid_row)
                return 1
        blob = "\n".join(path.read_text(encoding="utf-8") for path in (root / "derived" / "facets").glob("*.jsonl"))
        if "gone-4" in blob:
            print("SELF\tgone id leaked")
            return 1
        manual_line = (
            '{"id":"writer-1","facet":"persona","confidence":"low","signals":["manual-mark"],'
            '"manual":true,"derived_at":"2020-01-01T00:00:00Z"}\n'
        )
        ghost = (
            '{"id":"ghost-9","facet":"practical","confidence":"high","signals":["x"],'
            '"manual":true,"derived_at":"2020-01-01T00:00:00Z"}\n'
        )
        (root / "derived" / "manual.jsonl").write_text(manual_line + ghost, encoding="utf-8")
        if rebuild_facets(root, generated_at=stamp) != 0:
            print("SELF\tmanual rebuild failed")
            print((root / "errors.log").read_text(encoding="utf-8"))
            return 1
        kept = (root / "derived" / "manual.jsonl").read_text(encoding="utf-8")
        if kept != manual_line:
            print("SELF\tmanual bytes", kept)
            return 1
        practical = (root / "derived" / "facets" / "practical.jsonl").read_text(encoding="utf-8")
        persona = (root / "derived" / "facets" / "persona.jsonl").read_text(encoding="utf-8")
        if "writer-1" in practical or "writer-1" in persona:
            print("SELF\tmanual utility leaked into a machine file")
            return 1
        if "clerk-5" not in practical or "studio-7" not in practical or "friend-2" not in persona:
            print("SELF\tmachine utility rows missing")
            return 1
        if "seeker-7" not in persona or "seeker-7" in practical:
            print("SELF\tweb_search without an artifact stayed practical")
            return 1
        nsfw = (root / "derived" / "facets" / "nsfw.jsonl").read_text(encoding="utf-8")
        if "studio-7" in nsfw:
            print("SELF\tpractical art tool stayed in nsfw")
            return 1
        if "flirt-8" not in nsfw or "companion-9" not in nsfw:
            print("SELF\tcharacter with web_search missing from nsfw")
            return 1
        hybrid = (root / "derived" / "facets" / "hybrid.jsonl").read_text(encoding="utf-8")
        if "companion-9" in hybrid or "hybrid-6" not in hybrid:
            print("SELF\tartifact plus weak tools stayed hybrid")
            return 1
        summary = (root / "derived" / "summary.md").read_text(encoding="utf-8")
        if "utility_sum: 9" not in summary:
            print("SELF\tmanual summary", summary)
            return 1
        if "manual:1" not in summary.split("persona\t", 1)[1].split("\n", 1)[0]:
            print("SELF\tpersona manual count", summary)
            return 1
        index = (root / "index.md").read_text(encoding="utf-8")
        if "derived: https://raw.githubusercontent.com/LaCroixEdu/venice-minds-index/main/derived/summary.md" not in index:
            print("SELF\tindex line missing")
            return 1
        if "generated_at: 2026-11-26T23:25:01Z" not in index:
            print("SELF\tgenerated_at moved")
            return 1
        if "preserved: art" not in index.splitlines():
            print("SELF\tpreserved line dropped", index)
            return 1
        studio_manual = (
            '{"id":"studio-7","facet":"persona","confidence":"low","signals":["manual-studio"],'
            '"manual":true,"derived_at":"2020-01-01T00:00:00Z"}\n'
        )
        (root / "derived" / "manual.jsonl").write_text(studio_manual, encoding="utf-8")
        if rebuild_facets(root, generated_at=stamp) != 0:
            print("SELF\tstudio manual rebuild failed")
            print((root / "errors.log").read_text(encoding="utf-8"))
            return 1
        practical = (root / "derived" / "facets" / "practical.jsonl").read_text(encoding="utf-8")
        persona = (root / "derived" / "facets" / "persona.jsonl").read_text(encoding="utf-8")
        nsfw = (root / "derived" / "facets" / "nsfw.jsonl").read_text(encoding="utf-8")
        studio_nsfw = _facet_row(nsfw, "studio-7")
        if "studio-7" in practical or "studio-7" in persona or studio_nsfw is None or studio_nsfw["confidence"] != "medium":
            print("SELF\tmanual studio nsfw", studio_nsfw)
            return 1
        before = {
            path.relative_to(root).as_posix(): path.read_bytes()
            for path in sorted(root.rglob("*"))
            if path.is_file() and not path.name.endswith(".publishing")
        }
        if rebuild_facets(root, generated_at=stamp, crash_before_replace=True) == 0:
            print("SELF\tcrash published")
            return 1
        after = {
            path.relative_to(root).as_posix(): path.read_bytes()
            for path in sorted(root.rglob("*"))
            if path.is_file() and not path.name.endswith(".publishing") and path.name != "errors.log"
        }
        before_cmp = {key: value for key, value in before.items() if not key.endswith("errors.log")}
        if before_cmp != after or list(root.rglob("*.publishing")):
            print("SELF\tcrash changed files")
            return 1
        rows, problem = load_live(root / "shards")
        if problem:
            print("SELF\tload", problem)
            return 1
        buckets = assign(rows, [], stamp)
        buckets["practical"][0]["confidence"] = "low"
        if basis_error(rows, buckets, [], stamp) is None:
            print("SELF\tmutated bucket accepted")
            return 1
    if _rejected_shard(rules_text, {"id": "bad-1", "description": "Writes notes.", "tools": ["calculator"], "sub_agents": [], "category": "coding", "surprise": 1}, "unknown key surprise") != 0:
        return 1
    if _rejected_shard(rules_text, {"id": "bad-2", "description": "Writes notes.", "tools": [], "sub_agents": [], "category": "coding", "gone": "true"}, "gone") != 0:
        return 1
    with tempfile.TemporaryDirectory() as tmp:
        lock_root = Path(tmp)
        first = CatalogLock(lock_root)
        first.acquire()
        second = CatalogLock(lock_root)
        try:
            second.acquire()
            print("SELF\tlock did not fail")
            return 1
        except RuntimeError as exc:
            if str(exc) != "WARNING state/run.lock is held":
                print("SELF\tlock", exc)
                return 1
        finally:
            first.release()
    print("SELF\tok")
    return 0


def _rejected_shard(rules_text: str, row: dict, needle: str) -> int:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "derived").mkdir()
        (root / "derived" / "rules.md").write_text(rules_text, encoding="utf-8")
        (root / "index.md").write_text("generated_at: 2026-11-26T23:25:01Z\n", encoding="utf-8")
        _write_jsonl(root / "shards" / "demo.jsonl", [row])
        if rebuild_facets(root, generated_at="2026-11-26T23:25:01Z") == 0:
            print("SELF\tbad shard published", needle)
            return 1
        logged = (root / "errors.log").read_text(encoding="utf-8")
        if needle not in logged:
            print("SELF\tbad shard log", needle, logged)
            return 1
        if list(root.rglob("*.publishing")):
            print("SELF\tbad shard left a temp", needle)
            return 1
    return 0


if __name__ == "__main__":
    if "--self-check" in sys.argv:
        raise SystemExit(self_check())
    try:
        with catalog_lock(ROOT):
            raise SystemExit(rebuild_facets())
    except RuntimeError as exc:
        if str(exc) == "WARNING state/run.lock is held":
            print(exc, file=sys.stderr)
            raise SystemExit(1)
        raise
