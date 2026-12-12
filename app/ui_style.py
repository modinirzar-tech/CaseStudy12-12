"""Design system for the console: tokens, CSS, and small HTML builders. All document text is HTML-escaped by callers via esc()."""
import html, re

# Categorical palette validated with the dataviz validator (light surface): CVD dE >= 12, contrast >= 3:1
INDIGO, TEAL, ORANGE, MAGENTA = "#4F46E5", "#0E9F8E", "#E07A1F", "#C2327D"
SERIES = [INDIGO, TEAL, ORANGE, MAGENTA]
INK, MUTED, LINE, BG = "#1B2030", "#5B6478", "#E6E8F0", "#F6F7FB"

CSS = f"""
<style>
@import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&display=swap');
html, body, [class*="css"], .stApp {{ font-family: 'Inter', system-ui, -apple-system, 'Segoe UI', Roboto, sans-serif; color:{INK}; }}
.stApp {{ background:{BG}; }}
.block-container {{ padding-top: 1.2rem; max-width: 1280px; }}
header[data-testid="stHeader"] {{ background: transparent; }}
section[data-testid="stSidebar"] {{ background:#fff; border-right:1px solid {LINE}; }}
h1,h2,h3,h4 {{ letter-spacing:-0.01em; color:{INK}; }}

.hero {{ background: linear-gradient(120deg,#3B34C9 0%,{INDIGO} 45%,#7C5CF0 100%); border-radius:18px; padding:20px 26px; color:#fff;
        box-shadow:0 8px 24px rgba(79,70,229,.25); margin-bottom:14px; display:flex; justify-content:space-between; align-items:center; gap:18px; flex-wrap:wrap; }}
.hero h1 {{ color:#fff; font-size:1.55rem; margin:0; font-weight:700; }}
.hero p {{ margin:4px 0 0 0; opacity:.88; font-size:.92rem; }}
.chips {{ display:flex; gap:8px; flex-wrap:wrap; }}
.chip {{ background:rgba(255,255,255,.16); border:1px solid rgba(255,255,255,.28); color:#fff; padding:5px 11px; border-radius:999px; font-size:.78rem; font-weight:600; }}

.card {{ background:#fff; border:1px solid {LINE}; border-radius:16px; padding:18px 20px; box-shadow:0 1px 2px rgba(20,24,40,.04); margin-bottom:12px; }}
.card h3 {{ margin:0 0 8px 0; font-size:1.02rem; }}
.muted {{ color:{MUTED}; font-size:.86rem; }}
.kpi {{ background:#fff; border:1px solid {LINE}; border-radius:14px; padding:12px 16px; }}
.kpi .v {{ font-size:1.5rem; font-weight:700; letter-spacing:-0.02em; }}
.kpi .l {{ color:{MUTED}; font-size:.76rem; text-transform:uppercase; letter-spacing:.06em; font-weight:600; }}

.pill {{ display:inline-flex; align-items:center; gap:6px; padding:4px 11px; border-radius:999px; font-size:.78rem; font-weight:700; border:1px solid transparent; }}
.pill.ok {{ background:#E6F6F1; color:#0B6B5E; border-color:#BFE8DD; }}
.pill.warn {{ background:#FFF3E3; color:#9A5200; border-color:#F6D7AB; }}
.pill.bad {{ background:#FDE8F0; color:#9B1D5A; border-color:#F5BBD3; }}
.pill.info {{ background:#EEF0FF; color:#3730A3; border-color:#D2D6FB; }}
.pill.gray {{ background:#F0F2F7; color:#475069; border-color:#DDE1EC; }}

.notsent {{ background:#FFF8E6; border:1px solid #F3DDA0; color:#7A5600; border-radius:12px; padding:9px 14px; font-weight:600; font-size:.88rem; display:flex; gap:8px; align-items:center; }}
.draft {{ background:#fff; border:1px solid {LINE}; border-left:5px solid {INDIGO}; border-radius:14px; padding:16px 20px; line-height:1.65; font-size:.97rem; }}
.draft.abstain {{ border-left-color:{ORANGE}; background:#FFFCF7; }}
.cite {{ display:inline-block; min-width:22px; text-align:center; font-size:.7rem; font-weight:700; color:#fff; padding:1px 6px; border-radius:6px; margin:0 2px; vertical-align:2px; }}
.warnbox {{ border-radius:12px; padding:9px 13px; font-size:.86rem; margin:6px 0; border:1px solid; display:flex; gap:9px; }}
.warnbox.info {{ background:#F4F6FF; border-color:#DCE1FB; color:#363F8F; }}
.warnbox.warn {{ background:#FFF6E9; border-color:#F5DDB5; color:#8A4B00; }}
.warnbox.danger {{ background:#FDEEF4; border-color:#F5C3D7; color:#8F1A52; }}
.src {{ border:1px solid {LINE}; border-radius:12px; padding:10px 13px; margin:6px 0; background:#FBFBFE; }}
.src .t {{ font-weight:600; font-size:.9rem; }}
.src .m {{ color:{MUTED}; font-size:.78rem; margin-top:2px; }}
.src .x {{ font-size:.86rem; margin-top:7px; padding:8px 10px; background:#fff; border:1px dashed #D9DDEA; border-radius:8px; color:#2A3145; }}
.sid {{ display:inline-block; color:#fff; font-weight:700; font-size:.72rem; padding:2px 8px; border-radius:6px; margin-right:6px; }}
.step {{ display:flex; align-items:center; gap:10px; font-size:.84rem; margin:4px 0; }}
.step .bar {{ height:8px; border-radius:6px; background:{INDIGO}; }}
.routebox {{ display:grid; grid-template-columns:auto 1fr; gap:4px 12px; font-size:.86rem; }}
.routebox b {{ color:{MUTED}; font-weight:600; }}
.stButton>button {{ border-radius:10px; font-weight:600; border:1px solid {LINE}; }}
.stButton>button[kind="primary"] {{ background:{INDIGO}; border-color:{INDIGO}; }}
.stTabs [data-baseweb="tab-list"] {{ gap:6px; background:#fff; padding:6px; border-radius:14px; border:1px solid {LINE}; }}
.stTabs [data-baseweb="tab"] {{ border-radius:10px; padding:8px 16px; font-weight:600; }}
.stTabs [aria-selected="true"] {{ background:#EEF0FF; color:{INDIGO}; }}
.vcard {{ border:1px solid {LINE}; border-radius:16px; padding:16px; background:#fff; height:100%; }}
.vcard.active {{ border:2px solid {INDIGO}; box-shadow:0 6px 18px rgba(79,70,229,.14); }}
.vcard .name {{ font-size:1.15rem; font-weight:700; }}
.mono {{ font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size:.78rem; color:{MUTED}; }}
</style>
"""


def esc(t) -> str:
    return html.escape(str(t if t is not None else ""))


def pill(text, kind="gray"):
    return f'<span class="pill {kind}">{esc(text)}</span>'


STATUS = {
    "draft_ready": ("Draft ready", "ok", "✓"), "degraded": ("Degraded mode", "warn", "⚠"), "conflict": ("Sources conflict", "bad", "⚡"),
    "needs_clarification": ("Needs clarification", "info", "?"), "insufficient_evidence": ("Insufficient evidence", "warn", "∅"), "error": ("Error", "bad", "!"),
}


def status_pill(status):
    t, k, i = STATUS.get(status, (status, "gray", ""))
    return f'<span class="pill {k}">{i} {esc(t)}</span>'


def render_draft(text: str, sources: list) -> str:
    """Escape everything, then turn [S#] into colored chips (colour is decoration; the chip text carries identity)."""
    ids = {s["id"]: i for i, s in enumerate(sources)}
    title = {s["id"]: s["title"] for s in sources}
    out = esc(text).replace("\n", "<br>")

    def sub(m):
        sid = f"S{m.group(1)}"
        if sid in ids:
            return f'<span class="cite" style="background:{SERIES[ids[sid] % 4]}" title="{esc(title[sid])}">{sid}</span>'
        return f'<span class="cite" style="background:#999">{sid}?</span>'
    return re.sub(r"\[S(\d+)\]", sub, out)


def kpi(label, value, sub=""):
    return f'<div class="kpi"><div class="l">{esc(label)}</div><div class="v">{esc(value)}</div><div class="muted">{esc(sub)}</div></div>'


def warn_html(w):
    icon = {"info": "ℹ", "warn": "⚠", "danger": "⛔"}[w["level"]]
    return f'<div class="warnbox {w["level"]}"><span>{icon}</span><span>{esc(w["text"])}</span></div>'


def source_html(s, idx):
    col = SERIES[idx % 4]
    bits = [s["source_type"].replace("_", " "), f"v{s['version']}" if s["version"] else None, f"p.{s['page']}" if s["page"] else None,
            s["section"], s["date"] or "undated", f"status: {s['status']}", f"tier: {s['tier']}", f"{s['score_kind']} {s['score']}"]
    meta = " · ".join(esc(b) for b in bits if b)
    flag = ' <span class="pill warn">instruction-like text</span>' if s.get("injection_flag") else ""
    return (f'<div class="src"><div class="t"><span class="sid" style="background:{col}">{s["id"]}</span>{esc(s["title"])}{flag}</div>'
            f'<div class="m">{meta}</div><div class="x">{esc(s["excerpt"])}</div></div>')
