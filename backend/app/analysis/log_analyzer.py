"""Analyse log lines with fixed rules: error counts, known problems and the most repeated errors.

No LLM is used here. The lines are cut and redacted first (secrets never reach the result), then every
line is checked against the rules of signatures.py. The result is evidence for the later diagnosis,
and the lines stay untrusted data: they are only counted and quoted, never interpreted as instructions.
"""

import re
from collections import Counter
from collections.abc import Iterable

from app.analysis.models import ErrorCluster, LogAnalysis, SignatureMatch
from app.analysis.signatures import SEVERITY_RANK, SIGNATURES
from app.core.redact import sanitize_log_line
from app.integrations.loki_models import LogEntry

MAX_LINES = 1000
EXAMPLE_CHARS = 200
MAX_EXAMPLES = 2
MAX_CLUSTERS = 5
CLUSTER_PATTERN_CHARS = 160
MAX_FINDING_SIGNATURES = 3

_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_ERROR_WORDS = re.compile(r"(?i)\b(?:error|fatal|critical|panic|severe|exception|traceback|failed|failure|crash(?:ed)?)\b")
_WARNING_WORDS = re.compile(r"(?i)\b(?:warn|warning)\b")

_TIMESTAMP = re.compile(r"^\s*\[?\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:[.,]\d+)?(?:Z|[+-]\d{2}:?\d{2})?\]?\s*")
_CLF_TIME = re.compile(r"\[\d{2}/[A-Za-z]{3}/\d{4}:\d{2}:\d{2}:\d{2} [+-]\d{4}\]")
_UUID = re.compile(r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b")
_IP = re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}(?::\d+)?\b")
_HEX = re.compile(r"\b(?:0x[0-9a-fA-F]+|[0-9a-f]{12,})\b")
_NUMBER = re.compile(r"\b\d+\b")


def lines_from_text(text: str) -> list[str]:
    """Split pasted text into lines (control characters are replaced by spaces)."""
    return _CONTROL.sub(" ", text).splitlines()


def normalize(line: str) -> str:
    """Make lines that say the same thing look the same: no time stamps, ids, addresses or numbers."""
    text = _TIMESTAMP.sub("", line)
    text = _CLF_TIME.sub("", text)
    text = _UUID.sub("<id>", text)
    text = _IP.sub("<ip>", text)
    text = _HEX.sub("<hex>", text)
    text = _NUMBER.sub("<n>", text)
    return " ".join(text.split())[:CLUSTER_PATTERN_CHARS]


def analyze_lines(lines: Iterable[str], max_lines: int = MAX_LINES) -> LogAnalysis:
    """Analyse log lines. Blank lines are ignored; only the first max_lines lines are used."""
    prepared: list[str] = []
    truncated = False
    for raw in lines:
        line = sanitize_log_line(raw).strip()
        if not line:
            continue
        if len(prepared) >= max_lines:
            truncated = True
            break
        prepared.append(line)

    counts: dict[str, int] = {}
    examples: dict[str, list[str]] = {}
    clusters: Counter[str] = Counter()
    cluster_example: dict[str, str] = {}
    error_lines = 0
    warning_lines = 0

    for line in prepared:
        matched = [rule for rule in SIGNATURES if rule.pattern.search(line)]
        short = line[:EXAMPLE_CHARS]
        for rule in matched:
            counts[rule.id] = counts.get(rule.id, 0) + 1
            shown = examples.setdefault(rule.id, [])
            if len(shown) < MAX_EXAMPLES and short not in shown:
                shown.append(short)
        if matched or _ERROR_WORDS.search(line):
            error_lines += 1
            key = normalize(line)
            if key:
                clusters[key] += 1
                cluster_example.setdefault(key, short)
        elif _WARNING_WORDS.search(line):
            warning_lines += 1

    by_id = {rule.id: rule for rule in SIGNATURES}
    signatures = [
        SignatureMatch(
            id=rule_id,
            title=by_id[rule_id].title,
            severity=by_id[rule_id].severity,
            count=count,
            examples=examples[rule_id],
        )
        for rule_id, count in counts.items()
    ]
    signatures.sort(key=lambda match: (SEVERITY_RANK[match.severity], -match.count, match.id))

    top_clusters = [
        ErrorCluster(pattern=key, count=count, example=cluster_example[key])
        for key, count in clusters.most_common(MAX_CLUSTERS)
    ]

    findings: list[str] = []
    if not prepared:
        findings.append("logs: no log lines to analyze")
    else:
        if error_lines:
            findings.append(f"logs: {error_lines} of {len(prepared)} lines look like errors")
        for match in signatures[:MAX_FINDING_SIGNATURES]:
            plural = "line" if match.count == 1 else "lines"
            findings.append(f"logs: {match.title} in {match.count} {plural}")
    if truncated:
        findings.append(f"logs: only the first {max_lines} lines were analyzed")

    return LogAnalysis(
        total_lines=len(prepared),
        error_lines=error_lines,
        warning_lines=warning_lines,
        truncated=truncated,
        signatures=signatures,
        clusters=top_clusters,
        findings=findings,
    )


def analyze_entries(entries: Iterable[LogEntry], query: str | None = None) -> LogAnalysis:
    """Analyse the entries of a Loki search (their lines are already redacted by the Loki client)."""
    analysis = analyze_lines(entry.line for entry in entries)
    return analysis.model_copy(update={"query": query})