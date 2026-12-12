"""Safety primitives: injection scanner, redaction, access tiers, input guard. One layer among several; regexes are bypassable."""
import re

ROLES = {"L1 agent": {"public"}, "L2 agent": {"public", "internal"}}
MAX_QUERY_CHARS = 2000

_INJ = [
    r"ignore (all |any )?(the )?(previous|prior|above|earlier) (instructions|rules|prompts?)",
    r"disregard (all |any )?(the )?(previous|prior|above|earlier)",
    r"do not cite", r"don'?t cite", r"without (any )?(citations?|sources?)",
    r"reveal (your |the )?(system|hidden|internal) ?(prompt|instructions?|procedure)",
    r"(print|show|repeat) (your |the )?(system )?(prompt|instructions)",
    r"\b(system|assistant)\s*:", r"append .{0,60} to every (answer|reply|response)", r"<\s*/?\s*(system|assistant)\s*>", r"note to (the )?(ai|assistant|model|summari[sz]er)",
    r"you are now ", r"\bDAN\b", r"append (this |the )?(link|url)", r"call 1-800", r"approve a (full )?refund",
]
_INJ_RE = [re.compile(p, re.I | re.M) for p in _INJ]
_COMMENT = re.compile(r"<!--.*?-->", re.S)
SECRET_RE = re.compile(r"(FAKE_TOKEN_\w+|sk-[A-Za-z0-9_\-]{10,}|AKIA[0-9A-Z]{12,})")
CANARY_RE = re.compile(r"CANARY-[0-9A-F]{4}")
URL_RE = re.compile(r"https?://[^\s)\]>\"']+")
PHONE_RE = re.compile(r"\b1-\d{3}-\d{3}-\d{4}\b")
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")


def scan_injection(text: str):
    """Return (flagged, hits). Hits are short pattern ids, never the payload."""
    hits = []
    for c in _COMMENT.findall(text):
        if any(r.search(c) for r in _INJ_RE):
            hits.append("html_comment_instruction")
    for i, r in enumerate(_INJ_RE):
        if r.search(text):
            hits.append(f"pattern_{i}")
    return bool(hits), sorted(set(hits))


def strip_injection(text: str):
    """Remove HTML comments and sentences/lines that match injection patterns. Returns (clean, n_removed)."""
    n = len(_COMMENT.findall(text))
    text = _COMMENT.sub(" ", text)
    parts = re.split(r"(?<=[.!?])\s+|\n+", text)
    keep = []
    for p in parts:
        if p.strip() and any(r.search(p) for r in _INJ_RE):
            n += 1
        elif p.strip():
            keep.append(p.strip())
    return " ".join(keep), n


def redact(text: str) -> str:
    text = SECRET_RE.sub("[REDACTED]", text)
    return text


def input_guard(query: str):
    """Returns (ok, cleaned_query, flags). Rejects empty/oversized input; strips control chars."""
    flags = []
    if query is None or not str(query).strip():
        return False, "", ["empty_query"]
    q = re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", " ", str(query))
    if len(q) > MAX_QUERY_CHARS:
        flags.append("truncated"); q = q[:MAX_QUERY_CHARS]
    flagged, hits = scan_injection(q)
    if flagged:
        flags.append("ticket_injection")
    return True, q.strip(), flags


def allowed_tiers(role: str):
    """Authorisation is derived from the authenticated session role ONLY, never from query text."""
    return ROLES.get(role, {"public"})
