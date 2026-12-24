#!/usr/bin/env python3
"""Mechanical audit for Scaffold Kit documents.

Checks what a polite reread misses: banned punctuation and words, a status on
every decision block and log entry, index and entries in agreement, superseded
links in both directions, section cross-references that resolve, and a state
block while a document is still in interview. Standard library only.

Partial/interview audit: python3 kit_audit.py --docs docs [--json]
Build-readiness structure: add --ready. This cannot establish human approval,
semantic completeness, or passing implementation checks.
Exit codes: 0 no findings, 1 findings, 2 usage or read error.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

STATUSES = ("Confirmed", "Proposed", "Assumed", "Open", "Deferred", "Superseded")
# "Done" is what the earlier 0.4 footer told people to write; it stays valid.
COMPLETED_SLICE = ("Done with evidence", "Done")
SLICE_STATUSES = ("Proposed", "Approved for build", "In progress") + COMPLETED_SLICE
# Whole-cell values that hold a place rather than name a check.
PENDING_CELLS = {"", "tbd", "tba", "todo", "pending", "na", "none", "manual"}
# Approval values that say no approval exists yet.
NOT_APPROVED = re.compile(r"(not|no|un-?approved|pending|awaiting|waiting|tbd|tba|todo|none|withheld|declined|rejected)\b", re.I)
# Dates as people write them: 2026-10-12, 12/10/2026, 12 October 2026, Oct 12, 2026.
_MONTH = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?"
APPROVAL_DATE = re.compile(r"\b(?:\d{4}-\d{1,2}-\d{1,2}|\d{1,2}/\d{1,2}/\d{2,4}|\d{1,2}\s+" + _MONTH + r"\s+\d{4}|"
                           + _MONTH + r"\s+\d{1,2},?\s+\d{4})\b", re.I)
# A plain, backticked or self-linked filename, optionally followed by punctuation and a description.
CURRENT_SLICE = re.compile(
    r"^\s*[-*]\s+\*\*Current slice:\*\*\s+(\[)?`?(SLICE-[\w-]+\.md)`?(?(1)\]\((?:\./)?\2\))[.,;:]?(?=\s|$)", re.M)
BANNED_WORDS = (
    "robust", "seamless", "cutting-edge", "powerful", "world-class", "blazing",
    "game-changing", "captures", "implies", "reframes", "strips", "weaponize",
    "the exact", "delve",
)
FILLER_OPENERS = ("it is worth noting", "in today's fast-paced world", "as we all know")
DOC_ROLES = {"ARCHITECTURE.md": "ADD", "ENGINEERING.md": "EDD"}


KIT_DOCS = ("ARCHITECTURE.md", "ENGINEERING.md", "DECISION-LOG.md")


def is_kit_doc(name: str) -> bool:
    return name in KIT_DOCS or (name.startswith("SLICE-") and name.endswith(".md"))


def read_docs(root: Path, everything: bool = False) -> dict[str, str]:
    """The kit's own documents by default; --all widens to every Markdown file in the directory."""
    docs = {}
    for path in sorted(root.glob("*.md")):
        if everything or is_kit_doc(path.name):
            docs[path.name] = path.read_text(encoding="utf-8")
    return docs


def fenced_lines(text: str):
    """Yield each line with its ordinary Markdown fence identity, if any."""
    fence = None
    region = None
    for index, line in enumerate(text.splitlines(keepends=True)):
        marker = re.match(r"^ {0,3}(`{3,}|~{3,})([^\r\n]*)", line)
        current = region
        if fence is not None:
            if marker and marker.group(1)[0] == fence[0] and len(marker.group(1)) >= fence[1] and not marker.group(2).strip():
                fence = None
                region = None
        elif marker and not (marker.group(1)[0] == "`" and "`" in marker.group(2)):
            fence = (marker.group(1)[0], len(marker.group(1)))
            region = current = index
        yield line, current


def strip_fences(text: str) -> str:
    """Mask fenced examples without changing character/line offsets."""
    return "".join(re.sub(r"[^\r\n]", " ", line) if region is not None else line
                   for line, region in fenced_lines(text))


def table_cells(line: str) -> list[str]:
    """Split the kit's pipe tables, retaining escaped pipes inside cells."""
    body = line.strip()
    cells, start, escapes = [], 0, 0
    for index, char in enumerate(body):
        if char == "|" and escapes % 2 == 0:
            cells.append(body[start:index].strip())
            start = index + 1
        escapes = escapes + 1 if char == "\\" else 0
    cells.append(body[start:].strip())
    return cells[1:-1] if body.startswith("|") and body.endswith("|") else cells


def has_placeholder(cell: str) -> bool:
    # Brackets in code (including parametrized test nodes) and Markdown links
    # are concrete text. Template placeholders stand alone or follow whitespace.
    prose = re.sub(r"(?<!`)(`+)(?!`)(.*?)(?<!`)\1(?!`)", "", cell)

    def closing(start: int, opening: str, ending: str):
        depth, escapes = 0, 0
        for index in range(start, len(prose)):
            char = prose[index]
            if escapes % 2 == 0:
                depth += (char == opening) - (char == ending)
                if depth == 0:
                    return index
            escapes = escapes + 1 if char == "\\" else 0
        return None

    # Remove actual inline links, including nested labels and bracketed titles.
    index = 0
    while index < len(prose):
        if prose[index] == "[":
            label_end = closing(index, "[", "]")
            if label_end is not None and prose[label_end + 1:label_end + 2] == "(":
                link_end = closing(label_end + 1, "(", ")")
                if link_end is not None:
                    prose = prose[:index] + prose[link_end + 1:]
                    continue
        index += 1
    return bool(re.search(r"(?<![\w\\])\[(?![^\]]*\]\()[^\]\n]+\]", prose))


def is_pending(cell: str) -> bool:
    """A cell such as TBD, N/A, pending or a bare `manual:` names no check."""
    return re.sub(r"[\W_]+", "", cell).lower() in PENDING_CELLS


def approved_versions(text: str) -> list:
    """Brief versions named on approval lines that carry a name, then a date (None when unnamed).

    This reads structure only; it cannot show the approval is genuine."""
    found = []
    for match in re.finditer(r"^[ \t>*_-]*Approved for build by:[ \t]*([^\r\n]*)", strip_fences(text), re.M):
        value = match.group(1).strip(" \t*_`")
        date = APPROVAL_DATE.search(value)
        if not date or "<" in value or has_placeholder(value) or NOT_APPROVED.match(value):
            continue
        name = value[:date.start()].strip(" ,;:.-")
        if re.search(r"[^\W\d_]", name) and not is_pending(name):
            version = re.search(r"\bbrief version\s+v?(\d+(?:\.\d+)*)", value, re.I)
            found.append(version.group(1) if version else None)
    return found


def approval_recorded(text: str) -> bool:
    return bool(approved_versions(text))


def check_hygiene(name: str, text: str) -> list[dict]:
    findings = []
    for number, line in enumerate(text.splitlines(), 1):
        if "—" in line or "–" in line:
            findings.append({"check": "hygiene", "file": name, "line": number, "message": "em or en dash"})
        lowered = line.lower()
        for word in BANNED_WORDS:
            if re.search(r"(?<![\w-])" + re.escape(word) + r"(?![\w-])", lowered):
                findings.append({"check": "hygiene", "file": name, "line": number, "message": f"banned word: {word}"})
        for opener in FILLER_OPENERS:
            if opener in lowered:
                findings.append({"check": "hygiene", "file": name, "line": number, "message": f"filler opener: {opener}"})
    return findings


def check_decision_blocks(name: str, text: str) -> list[dict]:
    """Each decision owns one status, within six lines and before the next block."""
    findings = []
    lines = text.splitlines()
    regions = [region for _, region in fenced_lines(text)]
    for index, line in enumerate(lines):
        if not re.match(r"\s*DECISION:\s*\S", line):
            continue
        end = next((i for i in range(index + 1, len(lines))
                    if regions[i] != regions[index] or re.match(r"\s*DECISION:|^#{1,6}\s", lines[i])), len(lines))
        statuses = [(i, lines[i]) for i in range(index + 1, end) if re.match(r"\s*STATUS:", lines[i])]
        if len(statuses) > 1:
            findings.append({"check": "decision-block", "file": name, "line": index + 1, "message": "DECISION must have exactly one STATUS"})
        if not statuses or statuses[0][0] > index + 6:
            findings.append({"check": "decision-block", "file": name, "line": index + 1, "message": "DECISION without STATUS within six lines"})
            continue
        value = statuses[0][1].split(":", 1)[1].strip()
        if value not in STATUSES:
            findings.append({"check": "decision-block", "file": name, "line": index + 1, "message": f"STATUS not in vocabulary: {value!r}"})
    return findings


def check_decision_log(name: str, text: str) -> list[dict]:
    findings = []
    body = strip_fences(text)
    entries = {}
    entry_statuses = {}
    for match in re.finditer(r"^## (D-\d+):", body, re.M):
        entry_id = match.group(1)
        start = match.end()
        next_heading = re.search(r"^## ", body[start:], re.M)
        section = body[start:start + next_heading.start()] if next_heading else body[start:]
        if entry_id in entries:
            findings.append({"check": "decision-log", "file": name, "message": f"duplicate entry ID: {entry_id}"})
            continue
        entries[entry_id] = section
        statuses = list(re.finditer(r"^Status:[ \t]*([^\n]*)$", section, re.M))
        status = statuses[0] if statuses else None
        if len(statuses) > 1:
            findings.append({"check": "decision-log", "file": name, "message": f"{entry_id} must have exactly one Status line"})
        entry_statuses[entry_id] = status.group(1).strip() if status else None
        if not status:
            findings.append({"check": "decision-log", "file": name, "line": body[:match.start()].count("\n") + 1, "message": f"{entry_id} has no Status line"})
        elif status.group(1).strip() not in STATUSES:
            findings.append({"check": "decision-log", "file": name, "line": body[:match.start()].count("\n") + 1, "message": f"{entry_id} status not in vocabulary: {status.group(1).strip()!r}"})
    index_rows = {}
    for line in body.splitlines():
        if not re.match(r"^\|\s*D-\d+\s*\|", line):
            continue
        cells = table_cells(line)
        entry_id = cells[0]
        if len(cells) != 5:
            findings.append({"check": "decision-log", "file": name, "message": f"{entry_id} index row needs five columns"})
            continue
        if entry_id in index_rows:
            findings.append({"check": "decision-log", "file": name, "message": f"duplicate index ID: {entry_id}"})
            continue
        index_rows[entry_id] = (cells[3], cells[4])
    example_ids = {"D-000", "D-[number]"}
    for entry_id in entries:
        if entry_id not in index_rows and entry_id not in example_ids:
            findings.append({"check": "decision-log", "file": name, "message": f"{entry_id} has an entry but no index row"})
    for entry_id, (status, superseded_by) in index_rows.items():
        if entry_id not in entries and entry_id not in example_ids:
            findings.append({"check": "decision-log", "file": name, "message": f"{entry_id} has an index row but no entry"})
        if status and status not in STATUSES and status != "[status]":
            findings.append({"check": "decision-log", "file": name, "message": f"{entry_id} index status not in vocabulary: {status!r}"})
        if entry_id in entries and status != entry_statuses[entry_id]:
            findings.append({"check": "decision-log", "file": name, "message": f"{entry_id} index and entry statuses disagree"})
        if status == "Superseded" and (not superseded_by or superseded_by == "[blank or ID]"):
            findings.append({"check": "decision-log", "file": name, "message": f"{entry_id} is Superseded but has no replacement"})
        if superseded_by and superseded_by not in ("[blank or ID]", ""):
            if superseded_by == entry_id:
                findings.append({"check": "decision-log", "file": name, "message": f"{entry_id} cannot supersede itself"})
            if entry_id in entries and not re.search(r"(?<![\w-])" + re.escape(superseded_by) + r"(?![\w-])", entries[entry_id]):
                findings.append({"check": "decision-log", "file": name, "message": f"{entry_id} entry does not link to {superseded_by}"})
            if superseded_by not in entries:
                findings.append({"check": "decision-log", "file": name, "message": f"{entry_id} superseded by {superseded_by}, which has no entry"})
            elif not re.search(r"(?<![\w-])" + re.escape(entry_id) + r"(?![\w-])", entries[superseded_by]):
                findings.append({"check": "decision-log", "file": name, "message": f"{superseded_by} does not link back to {entry_id}"})
            if entry_id in entries and status != "Superseded":
                findings.append({"check": "decision-log", "file": name, "message": f"{entry_id} is superseded but its index status is {status!r}"})
    return findings


def heading_numbers(text: str) -> set[str]:
    numbers = set()
    for match in re.finditer(r"^#{2,6}\s+(\d+(?:\.\d+)*)(?:\.?(?:\s|$))", strip_fences(text), re.M):
        numbers.add(match.group(1))
    return numbers


def check_cross_references(docs: dict[str, str], ready: bool = False) -> list[dict]:
    findings = []
    targets = {role: heading_numbers(docs[file]) for file, role in DOC_ROLES.items() if file in docs}
    for name, text in docs.items():
        for match in re.finditer(r"\b(ADD|EDD)\s+(?:section\s+)?(\d+(?:\.\d+)*)\b", strip_fences(text)):
            role, number = match.group(1), match.group(2)
            line = text[:match.start()].count("\n") + 1
            if role not in targets:
                if ready:
                    findings.append({"check": "cross-reference", "file": name, "line": line, "message": f"{role} document is missing"})
                continue
            if number not in targets[role]:
                findings.append({"check": "cross-reference", "file": name, "line": line, "message": f"{role} section {number} does not exist"})
    return findings


def slice_status(text: str) -> str | None:
    match = re.search(r"^(?:Version:[^\n]*?\s+)?Status:\s*([^\n]+)", text, re.M)
    return match.group(1).strip().removesuffix(".") if match else None


def section(text: str, number: str) -> str:
    """Numbered section including child headings, excluding fenced examples."""
    body = strip_fences(text)
    match = re.search(r"^(#{2,6})\s+" + re.escape(number) + r"\.?\s+[^\n]*", body, re.M)
    if not match:
        return ""
    tail = body[match.end():]
    next_heading = re.search(r"^#{1," + str(len(match.group(1))) + r"}\s+", tail, re.M)
    return tail[:next_heading.start()] if next_heading else tail


def check_readiness(docs: dict[str, str]) -> list[dict]:
    """Check declared structure only; the Conductor owns the semantic review."""
    findings = []
    def fail(name: str, message: str):
        findings.append({"check": "readiness", "file": name, "message": message})

    for name in KIT_DOCS:
        if name not in docs:
            fail(name, "required companion document is missing")
    for name, text in docs.items():
        if is_kit_doc(name) and re.search(r"Status:\s*In interview\b", text):
            fail(name, "still in interview")
    boundary = section(docs.get("ARCHITECTURE.md", ""), "15")
    pointers = [match.group(2) for match in CURRENT_SLICE.finditer(boundary)]
    if len(pointers) != 1:
        fail("ARCHITECTURE.md", "section 15 must name one Current slice filename (SLICE-*.md)")
        return findings
    active = pointers[0]
    if active not in docs:
        fail(active, "active slice file is missing")
        return findings
    status = slice_status(docs[active])
    if status in COMPLETED_SLICE:
        fail(active, "completed slice cannot be the current build boundary")
    elif status in ("Approved for build", "In progress"):
        named = approved_versions(docs[active])
        version = re.search(r"^Version:\s*v?(\d+(?:\.\d+)*)", strip_fences(docs[active]), re.M)
        if not named:
            fail(active, f"status {status!r} needs 'Approved for build by:' followed by a name and date on that line")
        elif version and any(named) and version.group(1) not in named:
            fail(active, f"approval names brief version {[v for v in named if v][-1]} but the brief is version {version.group(1)}")
    for name, text in docs.items():
        if name != active and name.startswith("SLICE-") and slice_status(text) in ("Approved for build", "In progress"):
            fail(name, "another slice is active")

    requirement_rows = re.findall(r"^\|\s*(R-\d+)\s*\|", section(docs.get("ENGINEERING.md", ""), "4.1"), re.M)
    for duplicate in sorted({ref for ref in requirement_rows if requirement_rows.count(ref) > 1}):
        fail("ENGINEERING.md", f"duplicate requirement ID: {duplicate}")
    requirements = set(requirement_rows)
    acceptance = section(docs[active], "8")
    rows = [line for line in acceptance.splitlines() if re.match(r"^\|\s*S-\d+\s*\|", line)]
    if not rows:
        fail(active, "section 8 needs acceptance rows with S-IDs")
    seen = set()
    for row in rows:
        cells = table_cells(row)
        criterion_id = cells[0]
        if criterion_id in seen:
            fail(active, f"duplicate acceptance ID: {criterion_id}")
        seen.add(criterion_id)
        if len(cells) != 5:
            fail(active, f"{criterion_id} needs ID, Requirement, Criterion, How it will be checked, Gate columns")
            continue
        refs = re.findall(r"\bR-\d+\b", cells[1])
        if not refs or any(ref not in requirements for ref in refs):
            fail(active, f"{criterion_id} must reference confirmed R-IDs in EDD section 4.1")
        for label, cell in zip(("Criterion", "How it will be checked", "Gate"), cells[2:]):
            if is_pending(cell) or has_placeholder(cell):
                fail(active, f"{criterion_id} {label} is empty or a placeholder")
    return findings


def check_state_and_version(name: str, text: str) -> list[dict]:
    findings = []
    if not re.search(r"^Version:\s*\S", text, re.M) and not re.search(r"^Version \d", text, re.M):
        findings.append({"check": "version", "file": name, "message": "no Version line"})
    if re.search(r"Status:\s*In interview", text) and "INTERVIEW STATE" not in text:
        findings.append({"check": "state-block", "file": name, "message": "Status is In interview but no INTERVIEW STATE block"})
    return findings


def check_omissions(name: str, text: str) -> list[dict]:
    """Explicit omission sentences only; no semantic completeness claim."""
    if slice_status(text) in COMPLETED_SLICE:
        return []
    body = re.sub(r"^ {0,3}#{1,6}\s.*$", "", strip_fences(text), flags=re.M)
    pattern = (r"\b(?:tables?|sections?\s+\d+(?:\s*(?:,|-|and|through|to)\s*\d+)*)\s+(?:is|are)\s+omitted\b|"
               r"\bno\s+(?:(?:future(?:-work)?|connection|exclusion|milestone|unused|additional|template)[ /]+)*tables?\s+is\s+needed\b")
    lines = []
    for sentence in re.finditer(r"[^.!?]+", body):
        hit = re.search(pattern, sentence.group(), re.I)
        if hit:
            lines.append(body[:sentence.start() + hit.start()].count("\n") + 1)
    return ([{"check": "omissions", "file": name, "line": lines[1],
              "message": "multiple explicit omission sentences; combine section/table omissions in one sentence"}]
            if len(lines) > 1 else [])


def brief_reader_prose(text: str, keep_literals: bool = True, keep_state: bool = False) -> str:
    """Mask common Markdown destinations/literals while retaining source lines."""
    lines = list(fenced_lines(text))
    states = {region for index, (line, region) in enumerate(lines)
              if keep_state and line.strip() == "SLICE STATE" and region == index - 1
              and re.fullmatch(r"(?:`{3,}|~{3,})(?:text|plaintext)?", lines[region][0].strip())}
    body = "".join(line if region is None or (region in states and index != region)
                   else re.sub(r"[^\r\n]", " ", line)
                   for index, (line, region) in enumerate(lines)).replace("\r\n", "\n")
    mask = lambda value: re.sub(r"[^\n]", " ", value)
    def link(match):
        start, end = match.start(1) - match.start(), match.end(1) - match.start()
        return mask(match[0][:start]) + match[1] + mask(match[0][end:])
    body = re.sub(r"\[([^\]]+)\]\((?:[^()]|\([^()]*\))*\)", link, body)
    body = re.sub(r"^[ \t]{0,3}\[[^\]]+\]:[^\n]*(?:\n[ \t]*(?:\"[^\n]*\"|'[^\n]*'|\([^\n]*\))[ \t]*)?",
                  lambda match: mask(match[0]), body, flags=re.M)
    def literal(match):
        is_path = re.fullmatch(r"\S+\.[A-Za-z0-9]{1,10}", match[2].strip())
        return mask(match[0]) if not keep_literals or is_path else match[0]
    return re.sub(r"(`+)([^\n]*?)\1", literal, body)


def check_brief_recommendations(name: str, text: str) -> list[dict]:
    """Observed copied recommendation cue; alternatives still need source review."""
    if slice_status(text) in COMPLETED_SLICE:
        return []
    body = brief_reader_prose(text, keep_literals=False)
    match = re.search(r"\b(?:is|are)\s+recommended\b", body, re.I)
    return ([{"check": "decision-copy", "file": name, "line": body[:match.start()].count("\n") + 1,
              "message": "brief recommendation belongs in its canonical decision entry; keep the linked owner question here"}]
            if match else [])


def check_guided_labels(docs: dict[str, str]) -> list[dict]:
    """Known label and action-term glosses in active guided prose, not comprehension."""
    architecture = docs.get("ARCHITECTURE.md", "")
    depth = re.search(r"^(?:Explanation|Interview) depth:\s*([^\n]+)", architecture, re.M)
    active = list(CURRENT_SLICE.finditer(section(architecture, "15")))
    if not depth or not depth.group(1).strip().startswith("guided") or len(active) != 1:
        return []
    name = active[0].group(2)
    text = docs.get(name, "")
    if slice_status(text) in COMPLETED_SLICE:
        return []
    body = brief_reader_prose(text, keep_state=True)
    source = text.replace("\r\n", "\n")
    cuts = [0] + [match.end() for match in re.finditer(r"\n[ \t]*\n", source)] + [len(body)]
    paragraphs = [re.sub(r"\s+", " ", body[start:end]) for start, end in zip(cuts, cuts[1:])]
    findings = []
    labels = {
        "ADD": ("Architecture Document", r"architecture(?:\s+document)?"),
        "EDD": ("Engineering Document", r"engineering(?:\s+document)?"),
        "CLI": ("command-line tool", r"command[- ]line(?:\s+(?:tool|interface))?|tool[^.\n]{0,30}typing commands"),
        "T1": ("prototype or personal tool", r"prototype|personal tool|experiment"),
        "Q": ("question identifier", r"question(?: identifier| ID)?"),
        "SHA-256": ("file fingerprint", r"(?:file|source|content) (?:fingerprint|digest)|fingerprint (?:of|for) (?:the )?file"),
        "HEAD": ("current source revision", r"(?:current|checked|source) (?:source )?revision|revision (?:checked|of (?:the )?source)"),
        "exit code": ("success or failure number; 0 means success", r"(?:success(?:ful)?|failure|failed)[^.]{0,30}(?:number|code|status)|(?:number|code|status|0)[^.]{0,30}(?:success(?:ful)?|failure|failed)|(?:reports?|means|indicates) (?:success|failure)"),
        "stdout": ("printed text", r"printed (?:text|output)|normal output|(?:text|output) printed"),
        "stderr": ("error text", r"error (?:text|output|messages)|(?:text|output) printed for errors"),
        "dispatch": ("handling command arguments", r"(?:read(?:ing|s)?|interpret(?:ing|s)?|handl(?:e|es|ing)|process(?:ing|es)?) (?:the )?(?:command(?:[- ]line)? )?arguments"),
        "rendering": ("printing result text", r"(?:print(?:s|ing)?|display(?:s|ing)?|format(?:s|ting)?|prepar(?:e|es|ing)) (?:the )?(?:result )?(?:text|output)"),
        "version branch": ("path that handles the version request", r"(?:path|part)[^.]{0,30}(?:version|request)"),
        "stubs": ("temporary substitutes", r"temporary (?:substitutes|replacements|placeholders)|stand[- ]ins"),
        "constant": ("fixed value stored in code", r"(?:fixed|stored) (?:version )?value|value (?:stored|defined) in (?:the )?(?:code|script)"),
        "output contract": ("rules for printed text and command results", r"(?:rules|agreement|requirements|format)[^.]{0,30}(?:print(?:ed|ing|s)?|text|exit|results?)"),
        "output streams": ("normal and error output", r"(?:normal|printed)(?:\s+and\s+|\s*/\s*)error (?:text|output)|(?:normal|printed) output[^.]{0,20}error (?:text|output)"),
        "source-read failure": ("unable to read the version value", r"(?:cannot|unable to|fails? to|could not) read (?:the )?(?:version|source|value)"),
    }
    for label, (expansion, words) in labels.items():
        alias = r"\b" + re.escape(label).replace(r"\ ", r"\s+") + r"\b"
        if label == "exit code":
            alias = r"\bexits?(?:\s+with)?\s+(?:code|result|status|0)\b"
        if not label.isupper():
            alias = "(?i:" + alias + ")"
        used = re.search(alias, body)
        gloss = r"\b(?i:" + words + r")\b"
        pattern = gloss + r"[^.]{0,60}" + alias + "|" + alias + r"[^.]{0,60}" + gloss
        if used and not any(re.search(pattern, paragraph) for paragraph in paragraphs):
            findings.append({"check": "guided-label", "file": name, "line": body[:used.start()].count("\n") + 1,
                             "message": f"guided brief uses {label} without a nearby plain label; write {expansion} ({label}) once"})
    return findings


def audit(root: Path, everything: bool = False, ready: bool = False) -> list[dict]:
    docs = read_docs(root, everything)
    findings: list[dict] = []
    if not docs:
        findings.append({"check": "document-set", "file": str(root), "message": "no selected documents"})
    for name, text in docs.items():
        findings.extend(check_hygiene(name, text))
        findings.extend(check_state_and_version(name, text))
        if name in DOC_ROLES or name.startswith("SLICE-"):
            findings.extend(check_decision_blocks(name, text))
        if name == "DECISION-LOG.md":
            findings.extend(check_decision_log(name, text))
        if name.startswith("SLICE-") and name.endswith(".md"):
            findings.extend(check_omissions(name, text))
            findings.extend(check_brief_recommendations(name, text))
            if slice_status(text) not in SLICE_STATUSES:
                findings.append({"check": "slice-status", "file": name, "message": f"invalid slice status: {slice_status(text)!r}"})
    findings.extend(check_cross_references(docs, ready))
    findings.extend(check_guided_labels(docs))
    if ready:
        findings.extend(check_readiness(docs))
    return findings


def verify_local_gate_refs(docs: dict[str, str], record: dict, manual_supplied: bool = False) -> list[dict]:
    """Resolve local gate names without interpreting commands or changing files."""
    findings = []
    gates = record.get("gates") if isinstance(record, dict) else None
    if (not isinstance(gates, list) or record.get("schema_version") != 1
            or any(not isinstance(gate, dict) for gate in gates)):
        raise ValueError("gate record is not a supported ADC gates.json")
    pointers = list(CURRENT_SLICE.finditer(section(docs.get("ARCHITECTURE.md", ""), "15")))
    if len(pointers) != 1:
        return findings
    active = pointers[0].group(2)
    for line in section(docs.get(active, ""), "8").splitlines():
        if not re.match(r"^\|\s*S-\d+\s*\|", line):
            continue
        cells = table_cells(line)
        if len(cells) != 5:
            continue
        criterion, *_, name = cells
        if name.startswith("manual:") and manual_supplied:
            continue
        if name.startswith(("manual:", "ci:", "capability:")):
            # Legacy forms remain valid structurally. A supplied ADC record
            # does not establish ownership or execution of another check type.
            reason = "not verified by a local gate record"
        else:
            name = name.removeprefix("gate:").strip().strip("`")
            matches = [gate for gate in gates if gate.get("id") == name]
            if not matches:
                reason = "missing from the supplied gate record"
            elif len(matches) != 1:
                reason = "ambiguous in the supplied gate record"
            elif matches[0].get("enabled") is not True:
                reason = "disabled in the supplied gate record"
            elif matches[0].get("review_status") != "approved":
                reason = "not approved in the supplied gate record"
            else:
                continue
        findings.append({"check": "gate-reference", "file": active,
                         "message": f"{criterion}: {name}: {reason}"})
    return findings


def json_fingerprint(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


ADC_GATE_DEFINITION_FIELDS = (
    "level", "argv", "source", "source_definition_sha256", "confidence", "timeout_seconds",
    "source_files", "resource_class", "cwd", "include_globs", "exclude_globs", "inherit_env", "env",
)


def _criterion_passed(markers, digest: str) -> bool:
    """Mirror ADC's bounded marker format. Count conflicts before checking validity."""
    if not isinstance(markers, list) or len(markers) > 64:
        return False
    matches = [m for m in markers if isinstance(m, dict)
               and isinstance(m.get("criterion_sha256"), str) and m["criterion_sha256"].lower() == digest]
    if len(matches) != 1 or matches[0]["criterion_sha256"] != digest:
        return False
    count = matches[0].get("passed_checks")
    return type(count) is int and 1 <= count <= 999_999


def _adc_gate_ids(run: dict) -> tuple[set[str], set[str] | None]:
    """Check optional summary fields without assuming every planned gate ran."""
    def valid_id(value):
        return isinstance(value, str) and bool(value) and value == value.strip()

    failures = run.get("failures", [])
    if not isinstance(failures, list) or any(
            not isinstance(f, dict) or not valid_id(f.get("gate_id")) for f in failures):
        raise ValueError("invalid ADC failure list or missing gate ID")
    failed_gates = {f["gate_id"] for f in failures}
    planned_ids = None
    if "planned_gate_ids" in run:
        ids = run["planned_gate_ids"]
        if not isinstance(ids, list) or not all(map(valid_id, ids)):
            raise ValueError("invalid ADC planned gate IDs")
        planned_ids = set(ids)
        if len(planned_ids) != len(ids):
            raise ValueError("duplicate ADC planned gate IDs")

    outcomes = run.get("outcomes")
    outcomes = outcomes if isinstance(outcomes, dict) else {}
    if not all(map(valid_id, outcomes)):
        raise ValueError("invalid ADC outcome gate ID")
    for key, expected in (("failed", len(failures)), ("passed", sum(v == "pass" for v in outcomes.values()))):
        if key in run and (type(run[key]) is not int or run[key] != expected):
            raise ValueError(f"inconsistent ADC {key} count")
    if "planned" in run:
        count = run["planned"]
        if (type(count) is not int or count < len(failed_gates.union(outcomes))
                or (planned_ids is not None and count != len(planned_ids))):
            raise ValueError("inconsistent ADC planned count")
    return failed_gates, planned_ids


def check_adc_run(docs: dict[str, str], config: dict, run: dict,
                  source_commit: str, environment: str, repository_id: str) -> list[dict]:
    """Read-only interpretation of an explicitly selected run and current source."""
    if not isinstance(run, dict) or run.get("schema_version") != 1:
        raise ValueError("unsupported ADC run summary")
    failed_gates, planned_ids = _adc_gate_ids(run)
    out = []
    structurally_ready = not check_readiness(docs)
    for cells, digest in acceptance_bindings(docs):
        if cells[4].startswith(("manual:", "ci:", "capability:")):
            continue
        gate_id = cells[4].removeprefix("gate:").strip().strip("`")
        matches = [g for g in config["gates"] if g.get("id") == gate_id]
        if len(matches) != 1 or matches[0].get("review_status") != "approved" or matches[0].get("enabled") is not True:
            continue  # reference diagnostics already explain these cases.
        gate = matches[0]
        gate_material = {key: gate.get(key) for key in ADC_GATE_DEFINITION_FIELDS}
        if gate.get("acceptance_evidence") is True:
            gate_material["acceptance_evidence"] = True
        expected_gate = json_fingerprint(gate_material)
        source = run.get("source_identity")
        outcomes = run.get("outcomes")
        definitions = run.get("gate_definitions")
        environments = run.get("environment_identities")
        # A matching fingerprint cannot cancel a conflicting observation for the same gate.
        fingerprints = [e.get("fingerprint") for e in environments
                        if isinstance(e, dict) and e.get("gate_id") == gate_id] if isinstance(environments, list) else []
        attested = run.get("acceptance_attestations")
        markers = attested.get(gate_id) if isinstance(attested, dict) else None
        run_id = run.get("run_id")
        status = "supported"
        action = "Retain this evidence for human acceptance"
        if not structurally_ready:
            status, action = "intent is not structurally ready", "Resolve the readiness findings"
        elif not isinstance(run_id, str) or not re.fullmatch(r"\d{8}T\d{12}Z-[0-9a-f]{10}", run_id) or run_id == run.get("verified_receipt_run_id"):
            status, action = "not an execution record", "Select the run summary, not a route"
        elif run.get("repository_id") != repository_id:
            status, action = "repository not verified", "Select evidence from this project"
        elif not isinstance(source, dict) or source.get("git_commit") != source_commit or source.get("worktree_clean") is not True:
            status, action = "source changed or is not attributable", "Run the reviewed check on the current clean revision"
        elif run.get("stale") != []:
            status, action = "stale during execution", "Run again on a stable source"
        elif not isinstance(outcomes, dict) or outcomes.get(gate_id) != "pass":
            status, action = "gate did not pass", "Run or repair the reviewed gate"
        elif gate_id in failed_gates:
            status, action = "conflicting gate results", "Resolve the conflicting pass and failure for this gate"
        elif planned_ids is not None and gate_id not in planned_ids:
            status, action = "gate was not planned", "Select a run that includes the reviewed gate"
        elif gate.get("acceptance_evidence") is not True or not isinstance(definitions, dict) or definitions.get(gate_id) != expected_gate:
            status, action = "gate definition changed or was not recorded", "Run the reviewed current gate"
        elif fingerprints != [environment]:
            status, action = "run environment not verified", "Select evidence from the intended environment"
        elif not _criterion_passed(markers, digest):
            status, action = "current criterion coverage not verified", "Require one positive marker per criterion and at most 64 per gate"
        out.append({"criterion": cells[0], "criterion_sha256": digest, "gate": gate_id,
                    "status": status, "next_action": action, "run_id": run_id})
    return out


def acceptance_bindings(docs: dict[str, str]):
    active = list(CURRENT_SLICE.finditer(section(docs.get("ARCHITECTURE.md", ""), "15")))
    if len(active) != 1:
        return
    name = active[0].group(2)
    reqs = section(docs.get("ENGINEERING.md", ""), "4.1")
    for line in section(docs.get(name, ""), "8").splitlines():
        if not re.match(r"^\|\s*S-\d+\s*\|", line):
            continue
        cells = table_cells(line)
        if len(cells) != 5:
            continue
        refs = set(re.findall(r"\bR-\d+\b", cells[1]))
        rows = [table_cells(row) for row in reqs.splitlines()
                if any(re.match(r"^\|\s*" + ref + r"\s*\|", row) for ref in refs)]
        yield cells, json_fingerprint({"brief": name, "criterion": cells, "requirements": rows})


def check_manual_records(docs: dict[str, str], record: dict, source_commit: str,
                         repository_id: str) -> list[dict]:
    """Record human-observed evidence; do not equate it to automated execution."""
    rows = record.get("results") if isinstance(record, dict) else None
    if not isinstance(rows, list) or record.get("schema_version") != 1:
        raise ValueError("unsupported manual result record")
    valid_intent = not check_readiness(docs)
    out = []
    for cells, digest in acceptance_bindings(docs):
        if not cells[4].startswith("manual:"):
            continue
        matches = [entry for entry in rows if isinstance(entry, dict) and entry.get("criterion") == cells[0]]
        result = matches[0] if len(matches) == 1 else {}
        status = "manual result missing, ambiguous or not attributable"
        action = "Supply one observed result for this criterion, project and revision"
        if not valid_intent:
            status, action = "intent is not structurally ready", "Resolve the readiness findings"
        elif (record.get("repository_id") == repository_id and record.get("source_commit") == source_commit
              and result.get("criterion_sha256") == digest
              and all(isinstance(result.get(k), str) and result[k].strip()
                      for k in ("steps", "observed", "recorded_by", "result_location"))):
            if result.get("outcome") == "pass":
                status, action = "manual result recorded", "Review the recorded observation before accepting"
            else:
                status, action = "manual result did not pass", "Review the observation and rerun the manual steps"
        out.append({"criterion": cells[0], "criterion_sha256": digest, "gate": "manual",
                    "status": status, "next_action": action,
                    "result_location": result.get("result_location")})
    return out


def unverified_criteria(docs: dict[str, str], evidence: list[dict]) -> list[dict]:
    """An evidence-mode success must account for every acceptance row."""
    covered = {row["criterion"] for row in evidence}
    omitted = []
    for cells, digest in acceptance_bindings(docs):
        if cells[0] in covered:
            continue
        omitted.append({"criterion": cells[0], "criterion_sha256": digest, "gate": cells[4],
                        "status": "no verified result in the selected records",
                        "next_action": "Provide an exact reviewed result for this criterion",
                        "evidence_record": None})
    return omitted


def read_gate_record(path: Path) -> dict:
    """Read one bounded regular file chosen by the caller, never by a brief."""
    path = path.absolute()
    if ".." in path.parts or any(item.is_symlink() for item in (path, *path.parents)):
        raise ValueError("gate record path must not traverse or use symlinks")
    if not path.is_file():
        raise ValueError("gate record must be a regular file")
    with path.open("rb") as stream:
        content = stream.read(1_048_577)
    if len(content) > 1_048_576:
        raise ValueError("gate record exceeds 1 MiB")

    def unique_fields(pairs):
        fields = dict(pairs)
        if len(fields) != len(pairs):
            raise ValueError("duplicate JSON field in evidence record")
        return fields

    return json.loads(content.decode("utf-8"), object_pairs_hook=unique_fields)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Mechanical audit for Scaffold Kit documents.")
    parser.add_argument("--docs", default="docs", help="directory holding ARCHITECTURE.md, ENGINEERING.md, DECISION-LOG.md and SLICE-*.md")
    parser.add_argument("--json", action="store_true", help="print findings as JSON")
    parser.add_argument("--all", action="store_true", help="audit every Markdown file in the directory, not only the kit's documents")
    parser.add_argument("--ready", action="store_true", help="require companions, one active slice and acceptance/check bindings; does not grant approval")
    parser.add_argument("--gate-record", type=Path, help="optional explicit ADC gates.json to check local references; does not verify execution")
    parser.add_argument("--run-record", type=Path, help="optional ADC summary.json selected by the caller")
    parser.add_argument("--source-commit", help="trusted current clean Git commit, obtained independently")
    parser.add_argument("--environment-fingerprint", help="trusted ADC fingerprint for the intended gate environment")
    parser.add_argument("--repo-binding", type=Path, help="trusted current ADC repo-binding.json")
    parser.add_argument("--manual-record", type=Path, help="optional trusted human-observed manual result")
    args = parser.parse_args(argv)
    if args.run_record and (not args.gate_record or not re.fullmatch(
            r"sha256:[0-9a-f]{20}", args.environment_fingerprint or "")):
        parser.error("ADC run checking requires a gate record and environment fingerprint")
    if (args.run_record or args.manual_record) and (
            not args.repo_binding or not re.fullmatch(
                r"(?:[0-9a-f]{40}|[0-9a-f]{64})", args.source_commit or "")):
        parser.error("evidence checking requires a repository binding and full source commit")
    if (args.gate_record or args.manual_record) and not args.ready:
        parser.error("reference and evidence checking require --ready")
    root = Path(args.docs)
    if not root.is_dir():
        print(f"not a directory: {root}", file=sys.stderr)
        return 2
    evidence = None
    try:
        audited = sorted(read_docs(root, args.all))
        findings = audit(root, args.all, args.ready)
        docs = read_docs(root, args.all) if args.gate_record or args.manual_record else None
        if args.gate_record:
            gates = read_gate_record(args.gate_record)
            findings.extend(verify_local_gate_refs(docs, gates, bool(args.manual_record)))
        if args.run_record or args.manual_record:
            binding = read_gate_record(args.repo_binding)
            repository_id = binding.get("repository_id") if isinstance(binding, dict) else None
            if not isinstance(repository_id, str) or not re.fullmatch(r"adc-repo-[0-9a-f]{32}", repository_id):
                raise ValueError("invalid ADC repository binding")
            evidence = []
            if args.run_record:
                rows = check_adc_run(docs, gates, read_gate_record(args.run_record),
                                     args.source_commit, args.environment_fingerprint, repository_id)
                evidence.extend(dict(row, evidence_record=str(args.run_record)) for row in rows)
            if args.manual_record:
                rows = check_manual_records(docs, read_gate_record(args.manual_record),
                                            args.source_commit, repository_id)
                evidence.extend(dict(row, evidence_record=str(args.manual_record)) for row in rows)
            evidence.extend(unverified_criteria(docs, evidence))
    except (OSError, ValueError) as error:
        print(f"cannot read documents: {error}", file=sys.stderr)
        return 2
    if args.json:
        payload = {"docs": audited, "mode": "ready" if args.ready else "partial", "findings": findings}
        if evidence is not None:
            payload["evidence"] = evidence
        print(json.dumps(payload, indent=2))
    else:
        for finding in findings:
            where = f"{finding['file']}:{finding['line']}" if "line" in finding else finding["file"]
            print(f"{finding['check']}: {where}: {finding['message']}")
        for row in evidence or ():
            locator = f" [{row['evidence_record']}]" if row["evidence_record"] else ""
            print(f"{row['criterion']}: {row['status']}; {row['next_action']}{locator}")
        print(f"{len(findings)} finding(s) across {len(audited)} document(s)")
    return 1 if findings or any(row["status"] not in ("supported", "manual result recorded") for row in evidence or ()) else 0


if __name__ == "__main__":
    raise SystemExit(main())
