"""
desk_report.py — the evaluation report PDF (Topper IAS branding).

    python mains_desk.py report C T S            # DRAFT, for the teacher to check
    python mains_desk.py send   C T S            # final PDF → evaluated copy → return (teacher said so)

One PDF per copy, in the Topper IAS colours — the answer copy layout of 15 Dec 2026
(same as the AdaptIQ web page and the AI copy):
  • page 1: score card only — total, percentage, band, marks table, overall remark
  • then the student's OWN pages in order, the pen marks drawn on the handwriting
    (red ring + correct fact, ^ + what to add, green highlight ★ for the one strong
    point, ticks); no comments in a side margin
  • right after the LAST page of each question, that question's feedback block —
    under the page image if it fits, else on a page inserted right after it:
    what impressed, note, points to improve, missed, add, better introduction /
    conclusion. A Kannada answer gets Kannada labels.
The DRAFT has a "DRAFT — awaiting teacher approval" stamp on every page; the
final one carries "Evaluated by <name>, <date>" and is what the student receives.
"""

from __future__ import annotations

import html
import re
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ASSETS = HERE / "assets"
SITE = "www.TopperIAS.com"
BRAND = "Topper IAS"
ADDRESS = "Mahendra Towers, near Vijayanagar Metro, Bengaluru 560040"
PHONE = "Mob: +91 63632 19044"

# Topper IAS palette (logo: navy ring, saffron / green / blue pen)
NAVY = "#123a5e"
BLUE = "#1155cc"
SAFFRON = "#e8771e"
GREEN = "#1e8c3a"
RED = "#c0392b"
AMBER = "#d68910"
SOFT_BLUE = "#eaf1fb"
SOFT_SAFFRON = "#fdf0e4"
SOFT_GREEN = "#e8f6ec"

_MARKS_RE = re.compile(r"\(\s*\d+(\.\d+)?\s*marks?\s*\)", re.I)
_KN_RE = re.compile(r"[ಀ-೿]")


def _esc(s) -> str:
    return html.escape(str(s or ""))


def _fmt(n) -> str:
    if n is None:
        return "—"
    return f"{n:g}" if isinstance(n, (int, float)) else str(n)


def _kn(s: str) -> str:
    """Wrap text so Kannada uses the Kannada font."""
    e = _esc(s)
    return f"<span class='kn'>{e}</span>" if _KN_RE.search(s or "") else e


def _band(mark, mx, lang: str = "en") -> tuple[str, str, str]:
    """(colour, soft colour, label) by the share of marks — Mains scale."""
    if not isinstance(mark, (int, float)) or not mx:
        return "#6b7280", "#f1f3f5", _L(lang, "not_marked")
    r = mark / mx
    if r >= 0.55:
        return GREEN, SOFT_GREEN, _L(lang, "very_good")
    if r >= 0.45:
        return BLUE, SOFT_BLUE, _L(lang, "good")
    if r >= 0.30:
        return AMBER, SOFT_SAFFRON, _L(lang, "avg")
    return RED, "#fbeaea", _L(lang, "weak")


# Labels of a question's feedback block, in the answer's language (Kannada terms as in the
# AdaptIQ AI copy, mains_redpen/render.py, plus the owner's words of 15 Dec 2026).
LABELS = {
    "en": {"not_marked": "Not marked", "very_good": "Very good", "good": "Good", "avg": "Average",
           "weak": "Needs work", "not_att": "not attempted", "impressed": "What impressed:",
           "note": "Note:", "improve": "Points to improve:", "missed": "Missed:", "add": "Add to score more:",
           "intro": "Introduction", "concl": "Conclusion", "yours": "Yours:", "better": "Better:",
           "why": "Why this mark:"},
    "kn": {"not_marked": "ಅಂಕ ನೀಡಿಲ್ಲ", "very_good": "ಬಹಳ ಉತ್ತಮ", "good": "ಉತ್ತಮ", "avg": "ಸಾಧಾರಣ",
           "weak": "ಸುಧಾರಣೆ ಬೇಕು", "not_att": "ಉತ್ತರಿಸಿಲ್ಲ", "impressed": "ಮೆಚ್ಚುಗೆ ಪಡೆದ ಅಂಶ:",
           "note": "ಟಿಪ್ಪಣಿ:", "improve": "ಸುಧಾರಿಸಬೇಕಾದ ಅಂಶಗಳು:", "missed": "ಬಿಟ್ಟುಹೋದ ಅಂಶಗಳು:",
           "add": "ಹೆಚ್ಚು ಅಂಕ ಪಡೆಯಲು ಸೇರಿಸಿ:", "intro": "ಪೀಠಿಕೆ", "concl": "ಉಪಸಂಹಾರ", "yours": "ನಿಮ್ಮದು:",
           "better": "ಉತ್ತಮ:", "why": "ಈ ಅಂಕ ಏಕೆ:"},
}


# Feedback points stay stored in English (stable ids); a Kannada answer shows them in Kannada.
# Same map as MAINS_POINTS_KN in the AdaptIQ worker (cloudflare/worker.js) and kMainsPointsKn in the app.
POINTS_KN = {
    "Add more points / dimensions": "ಇನ್ನಷ್ಟು ಅಂಶಗಳು / ಆಯಾಮಗಳನ್ನು ಸೇರಿಸಿ",
    "Give examples / case studies": "ಉದಾಹರಣೆ / ಪ್ರಕರಣ ಅಧ್ಯಯನ ನೀಡಿ",
    "Add data / facts / reports": "ದತ್ತಾಂಶ / ವಾಸ್ತವಾಂಶ / ವರದಿಗಳನ್ನು ಸೇರಿಸಿ",
    "Better introduction": "ಪೀಠಿಕೆಯನ್ನು ಉತ್ತಮಪಡಿಸಿ",
    "Better conclusion / way forward": "ಉಪಸಂಹಾರ / ಮುಂದಿನ ದಾರಿಯನ್ನು ಉತ್ತಮಪಡಿಸಿ",
    "Use a diagram / flowchart / map": "ರೇಖಾಚಿತ್ರ / ಹರಿವು ನಕ್ಷೆ / ನಕ್ಷೆ ಬಳಸಿ",
    "Quote articles / acts / committees": "ಅನುಚ್ಛೇದ / ಅಧಿನಿಯಮ / ಸಮಿತಿಗಳನ್ನು ಉಲ್ಲೇಖಿಸಿ",
    "Stay within the word limit": "ಪದಮಿತಿಯೊಳಗೆ ಬರೆಯಿರಿ",
    "Answer what the question asks": "ಪ್ರಶ್ನೆ ಕೇಳಿದ್ದಕ್ಕೆ ಉತ್ತರಿಸಿ",
    "Improve structure / sub-headings": "ರಚನೆ / ಉಪಶೀರ್ಷಿಕೆಗಳನ್ನು ಉತ್ತಮಪಡಿಸಿ",
    "Link each point to the question": "ಪ್ರತಿಯೊಂದು ಅಂಶವನ್ನು ಪ್ರಶ್ನೆಗೆ ಜೋಡಿಸಿ",
    "Give the other side / both views": "ಇನ್ನೊಂದು ಬದಿಯನ್ನೂ / ಎರಡೂ ದೃಷ್ಟಿಕೋನಗಳನ್ನು ನೀಡಿ",
}


def _L(lang: str, key: str) -> str:
    return LABELS["kn" if lang == "kn" else "en"][key]


def q_lang(q: dict) -> str:
    """'kn' for a Kannada answer: the draft's own field, else the language of what was written."""
    if q.get("lang") in ("kn", "en"):
        return q["lang"]
    if str(q.get("note") or "").strip():          # the note is the surest sign of the answer's language
        return "kn" if _KN_RE.search(q["note"]) else "en"
    parts = [] + [str(m.get("text") or "") for m in q.get("pen") or [] if isinstance(m, dict)]
    for k in ("intro", "conclusion"):
        v = q.get(k)
        if isinstance(v, dict):
            parts += [str(v.get("theirs") or ""), str(v.get("better") or "")]
    return "kn" if _KN_RE.search(" ".join(parts)) else "en"


# ── images: question crops + the student's answer pages ──────────────────────

def question_crops(qp: Path, labels: list[str], out_dir: Path) -> dict[str, tuple]:
    """PNG of each question exactly as printed (number line → '(… marks)' line)."""
    import fitz
    out_dir.mkdir(parents=True, exist_ok=True)
    nums = {str(int(re.sub(r"\D", "", l) or 0)): l for l in labels if re.sub(r"\D", "", l)}
    crops: dict[str, tuple] = {}
    if not qp.exists():
        return crops
    with fitz.open(qp) as doc:
        for page in doc:
            text = page.get_text()
            if not _MARKS_RE.search(text):
                continue
            blocks = page.get_text("blocks")
            start = end = None
            lab = None
            for b in blocks:
                t = b[4].strip()
                m = re.match(r"^(\d{1,2})\s*\.", t)
                if start is None and m and nums.get(m.group(1)) and nums[m.group(1)] not in crops:
                    lab, start = nums[m.group(1)], b[1]
                if start is not None and _MARKS_RE.search(t):
                    end = b[3]
                    break
            if lab and start is not None and end is not None:
                r = page.rect
                clip = fitz.Rect(52, max(0, start - 3), min(r.width - 40, 552), min(r.height, end + 4))
                pix = page.get_pixmap(clip=clip, dpi=170)
                name = f"q_{re.sub(r'[^A-Za-z0-9]', '', lab)}.png"
                pix.save(str(out_dir / name))
                crops[lab] = (name, pix.width, pix.height)
    return crops


def answer_images(sd: Path, pages: list[int], out_dir: Path) -> dict[int, tuple]:
    """Smaller JPEG of each answer page used in the report (keeps the PDF light)."""
    import fitz
    res: dict[int, tuple] = {}
    for n in sorted(set(pages)):
        src = sd / "pages" / f"p{n:03d}.jpg"
        if not src.exists():
            continue
        dst = out_dir / f"a{n:03d}.jpg"
        if not dst.exists() or dst.stat().st_mtime < src.stat().st_mtime:
            pix = fitz.Pixmap(str(src))
            if max(pix.width, pix.height) > 1100:
                pix.shrink(1)  # 1600 px → 800 px long edge: readable at half-page width
            if pix.alpha:
                pix = fitz.Pixmap(pix, 0)
            pix.save(str(dst), jpg_quality=72)
        p = fitz.Pixmap(str(dst))
        res[n] = (dst.name, p.width, p.height)
    return res


# ── HTML ─────────────────────────────────────────────────────────────────────

CSS = """
@font-face { font-family: kn; src: url(BalooTamma2.ttf); }
* { font-family: sans-serif; }
body { font-size: 10.5pt; color: #1b1f24; }
.kn { font-family: kn; }
.brandname { font-size: 20pt; font-weight: bold; color: %(navy)s; margin: 0; }
.site { font-size: 10.5pt; color: %(blue)s; font-weight: bold; margin: 0; }
.addr { font-size: 8.5pt; color: #4b5563; text-align: right; }
.title { background-color: %(navy)s; color: #ffffff; font-size: 13pt; font-weight: bold; padding: 6pt 9pt; margin: 8pt 0 0; }
.titlebar2 { background-color: %(saffron)s; height: 3pt; margin: 0; }
.who { font-size: 10.5pt; margin: 6pt 0 0; }
.who b { color: %(navy)s; }
.late { color: #ffffff; background-color: %(red)s; font-weight: bold; padding: 1pt 5pt; }
.score { margin: 8pt 0 6pt; }
.score td { vertical-align: middle; }
.big { font-size: 30pt; font-weight: bold; }
.pct { font-size: 12pt; font-weight: bold; }
table.sum { border-collapse: collapse; width: 100%%; margin: 4pt 0; }
table.sum th { background-color: %(navy)s; color: #ffffff; padding: 4pt 5pt; font-size: 9.5pt; border: 0.6pt solid %(navy)s; }
table.sum td { border: 0.6pt solid #c9d3df; padding: 3pt 5pt; text-align: center; font-size: 9.5pt; }
table.sum td.l { text-align: left; color: #374151; }
table.sum tr.tot td { background-color: %(soft_blue)s; font-weight: bold; color: %(navy)s; font-size: 10.5pt; }
.legend { font-size: 8.5pt; color: #4b5563; margin: 2pt 0 0; }
.qband { padding: 5pt 9pt; color: #ffffff; font-weight: bold; font-size: 12.5pt; }
.qbadge { background-color: #ffffff; padding: 1pt 8pt; font-size: 12.5pt; font-weight: bold; }
.sec { font-size: 10pt; font-weight: bold; color: %(navy)s; margin: 6pt 0 2pt; padding: 2pt 0 2pt 6pt; border-left: 3pt solid %(saffron)s; }
.pageimg { border: 0.8pt solid #9aa5b1; }
.cap { font-size: 8.5pt; color: #4b5563; text-align: center; font-weight: bold; }
.review { background-color: %(soft_blue)s; border-left: 4pt solid %(blue)s; padding: 6pt 9pt; margin: 4pt 0 0; }
.tag { background-color: %(saffron)s; color: #ffffff; font-weight: bold; font-size: 9pt; padding: 1pt 5pt; }
.tagrow { margin: 0 0 5pt; line-height: 1.9; }
.note { line-height: 1.5; margin: 0; }
.notehead { font-weight: bold; color: %(blue)s; }
.remark { background-color: %(soft_saffron)s; border: 1.2pt solid %(saffron)s; padding: 8pt 10pt; margin: 4pt 0 0; line-height: 1.55; }
.remarkhead { background-color: %(saffron)s; color: #ffffff; font-weight: bold; font-size: 12pt; padding: 4pt 9pt; margin: 10pt 0 0; }
.sig { margin: 10pt 0 0; font-size: 10pt; color: %(navy)s; font-weight: bold; }
.draftnote { margin: 10pt 0 0; font-size: 10pt; color: %(red)s; font-weight: bold; }
.fb { background-color: #f7f9fc; border-left: 4pt solid %(blue)s; padding: 5pt 9pt; }
.fbhead { font-size: 11.5pt; font-weight: bold; color: #ffffff; padding: 3pt 8pt; margin: 0; }
.fbl { font-size: 9.5pt; line-height: 1.45; margin: 3pt 0 0; }
.fbk { font-weight: bold; color: %(navy)s; }
.fbgreen { font-size: 9.5pt; line-height: 1.45; margin: 3pt 0 0; color: #147330; font-weight: bold; }
.fbul { font-size: 9.5pt; line-height: 1.4; margin: 0 0 0 12pt; }
.better { color: #147330; }
""" % {"navy": NAVY, "blue": BLUE, "saffron": SAFFRON, "red": RED, "soft_blue": SOFT_BLUE,
       "soft_saffron": SOFT_SAFFRON}


def _blocks(info: dict, draft: dict, final: bool, evaluator: str) -> list[str]:
    """Page 1 blocks: header, score card, marks table, overall remark (nothing per question)."""
    qs = draft.get("questions") or []
    total = draft.get("total")
    summed = sum(q["mark"] for q in qs if isinstance(q.get("mark"), (int, float)))
    if total is None:
        total = summed
    mx = info.get("maxMarks") or 0
    col, soft, label = _band(total, mx)
    pct = f"{round(100 * total / mx)}%" if mx and isinstance(total, (int, float)) else ""

    h = [
        "<table style='width:100%'><tr>"
        "<td style='width:64pt'><img src='logo.png' width='58'/></td>"
        f"<td><p class='brandname'>{BRAND}</p><p class='site'>{SITE}</p></td>"
        f"<td class='addr'>{_esc(ADDRESS)}<br/>{PHONE}</td></tr></table>",
        f"<p class='title'>ANSWER EVALUATION REPORT &nbsp;·&nbsp; {_esc(info.get('title'))}</p>",
        "<p class='titlebar2'>&nbsp;</p>",
        f"<p class='who'><b>Student:</b> {_kn(draft.get('studentName') or draft.get('student'))}"
        f" &nbsp;&nbsp; <b>Course:</b> {_esc(info.get('courseTitle') or info.get('courseId'))}"
        + (" &nbsp; <span class='late'>LATE SUBMISSION</span>" if draft.get("late") else "") + "</p>",
        f"<table class='score' style='width:100%;background-color:{soft};border:1.2pt solid {col}'><tr>"
        f"<td style='width:150pt;padding:6pt 10pt'><span class='big' style='color:{col}'>{_fmt(total)}</span>"
        f"<span style='font-size:14pt;color:#4b5563;font-weight:bold'> / {_fmt(mx)}</span></td>"
        f"<td style='padding:6pt'><span class='pct' style='color:{col}'>{pct} &nbsp;·&nbsp; {label}</span><br/>"
        "<span style='font-size:9pt;color:#4b5563'>Mains scale: 30–45% typical · 45–55% good · 55%+ very good</span></td>"
        "</tr></table>",
        "<table class='sum'><tr><th>Question</th><th>Max</th><th>Marks</th><th>Level</th><th>Main points to improve</th></tr>",
    ]
    for q in qs:
        un = q.get("status") == "unattempted"
        c, s_, lab = ("#6b7280", "#f1f3f5", "Not attempted") if un else _band(q.get("mark"), q.get("max"))
        m = "—" if un else _fmt(q.get("mark"))
        tl = q.get("tags") or []
        tags = "; ".join(tl[:2]) + (f" (+{len(tl) - 2} more)" if len(tl) > 2 else "")  # whole points only
        h.append(f"<tr><td><b>{_esc(q['label'])}</b></td><td>{_fmt(q.get('max'))}</td>"
                 f"<td style='background-color:{s_};color:{c};font-weight:bold'>{m}</td>"
                 f"<td style='color:{c};font-weight:bold'>{lab}</td><td class='l'>{_esc(tags)}</td></tr>")
    h.append(f"<tr class='tot'><td>TOTAL</td><td>{_fmt(mx)}</td><td>{_fmt(total)}</td><td>{pct}</td><td></td></tr></table>")
    if total != summed:
        h.append(f"<p class='legend'>(The questions add up to {_fmt(summed)}; the evaluator set the total.)</p>")
    h.append("<p class='legend'><b>In this report:</b> this page — your marks and the overall remark. "
             "Then your own answer pages, marked by the evaluator: a <b style='color:#c0392b'>red ring</b> round a "
             "wrong point with the correct fact beside it · <b style='color:#c0392b'>^ +</b> a point to add at that place · "
             "<b style='color:#147330'>green highlight ★</b> the point that impressed most · ✓ good point. "
             "Each question's feedback (with a better introduction and conclusion) follows its last page.</p>")
    a_blocks = ["\n".join(h)]

    h = []
    if (draft.get("remark") or "").strip():
        h.append("<p class='remarkhead'>OVERALL REMARK</p>")
        h.append(f"<div class='remark'>{_kn(draft['remark'].strip())}</div>")
    elif not final:
        h.append("<p class='remarkhead' style='background-color:#c0392b'>OVERALL REMARK — NOT WRITTEN YET</p>"
                 "<div class='remark' style='border-color:#c0392b'>Write it on the marking screen (or ask Claude) "
                 "before sending.</div>")
    if final:
        h.append(f"<p class='sig'>Evaluated by {_esc(evaluator)} · {time.strftime('%d %b %Y')} · {BRAND}</p>")
    else:
        h.append("<p class='draftnote'>DRAFT — for the evaluator to check. "
                 "Not sent to the student until the evaluator approves.</p>")
    a_blocks.append("\n".join(h))  # the overall remark sits with the score card
    return a_blocks


def feedback_block(q: dict) -> str:
    """One question's feedback, shown right after its last answer page (spec order; empty lines skipped).
    Circle / caret texts are already on the page and are not repeated here."""
    import desk_annotate
    lang = q_lang(q)
    un = q.get("status") == "unattempted"
    if un:
        c = "#6b7280"
        return (f"<p class='fbhead' style='background-color:{c}'>{_esc(q['label'])} — {_kn(_L(lang, 'not_att'))}</p>")
    c, _s, lab = _band(q.get("mark"), q.get("max"), lang)
    h = [f"<p class='fbhead' style='background-color:{c}'>{_esc(q['label'])} — {_fmt(q.get('mark'))} / "
         f"{_fmt(q.get('max'))} &nbsp;·&nbsp; {_kn(lab)}</p><div class='fb'>"]
    why = " ".join(str(q.get("markWhy") or "").split())
    if why:
        h.append(f"<p class='fbl'><span class='fbk'>{_kn(_L(lang, 'why'))}</span> {_kn(why)}</p>")
    strong = desk_annotate.strong_text(q.get("pen"))
    if strong:
        h.append(f"<p class='fbgreen'>★ {_kn(_L(lang, 'impressed'))} {_kn(strong)}</p>")
    note = (q.get("note") or "").strip()
    if note:
        h.append(f"<p class='fbl'><span class='fbk'>{_kn(_L(lang, 'note'))}</span> {_kn(note)}</p>")
    tags = [str(t) for t in q.get("tags") or [] if str(t).strip()]
    if lang == "kn":
        tags = [POINTS_KN.get(t, t) for t in tags]
    if tags:
        h.append(f"<p class='fbl'><span class='fbk'>{_kn(_L(lang, 'improve'))}</span> "
                 + " · ".join(_kn(t) for t in tags) + "</p>")
    for key, field in (("missed", "missed"), ("add", "add")):
        items = [str(t).strip() for t in q.get(field) or [] if str(t).strip()]
        if items:
            h.append(f"<p class='fbl'><span class='fbk'>{_kn(_L(lang, key))}</span></p>")
            h += [f"<p class='fbul'>• {_kn(t)}</p>" for t in items]
    for key, field in (("intro", "intro"), ("concl", "conclusion")):
        v = q.get(field)
        if not isinstance(v, dict):
            continue
        th, be = str(v.get("theirs") or "").strip(), str(v.get("better") or "").strip()
        if not th and not be:
            continue
        line = f"<span class='fbk'>{_kn(_L(lang, key))}</span> — "
        if th:
            line += f"<b>{_kn(_L(lang, 'yours'))}</b> {_kn(th)}"
        if th and be:
            line += " &nbsp;→&nbsp; "
        if be:
            line += f"<b class='better'>{_kn(_L(lang, 'better'))}</b> <span class='better'>{_kn(be)}</span>"
        h.append(f"<p class='fbl'>{line}</p>")
    h.append("</div>")
    return "\n".join(h)


# ── build ────────────────────────────────────────────────────────────────────

def build(sd: Path, info: dict, draft: dict, final: bool, evaluator: str = "") -> Path:
    import fitz
    work = sd / "report"
    work.mkdir(parents=True, exist_ok=True)
    for f in ("logo.png", "BalooTamma2.ttf"):
        src, dst = ASSETS / f, work / f
        if src.exists() and (not dst.exists() or dst.stat().st_size != src.stat().st_size):
            dst.write_bytes(src.read_bytes())
    sys_path = str(HERE)
    import sys
    if sys_path not in sys.path:
        sys.path.insert(0, sys_path)
    a_blocks = _blocks(info, draft, final, evaluator)
    import desk_annotate
    marked = desk_annotate.marked_pages(sd, draft)  # {page: one-page doc with red marks}
    name = re.sub(r"[^A-Za-z0-9]+", "_", (draft.get("studentName") or draft.get("student") or "student")).strip("_")
    title = re.sub(r"[^A-Za-z0-9]+", "_", info.get("taskId") or "task").strip("_")
    out = sd / f"{name}_{title}_evaluation{'' if final else '_DRAFT'}.pdf"

    # Own pagination: measure each block on a scratch page and start a new page
    # when it does not fit — nothing is shrunk to squeeze in.
    arch = fitz.Archive(str(work))
    a4 = fitz.paper_rect("a4")
    left, right, top, bottom, gap = 40, a4.width - 40, 52, a4.height - 46, 6
    scratch = fitz.open()
    doc = fitz.open()

    def measure(b) -> float:
        sp = scratch.new_page(width=a4.width, height=4000)
        spare, _ = sp.insert_htmlbox(fitz.Rect(left, 0, right, 4000), b, css=CSS, archive=arch)
        return 4000 - spare

    def put(page, y, b, h):
        # only a block taller than a whole page (very long notes) may shrink
        page.insert_htmlbox(fitz.Rect(left, y, right, min(bottom, y + h + 2)), b, css=CSS, archive=arch,
                            scale_low=0 if h > bottom - top else 1)

    def flow(blocks, page=None, y=top):
        for b in blocks:
            h = measure(b)
            if page is None or (y + h > bottom and y > top):
                page, y = doc.new_page(width=a4.width, height=a4.height), top
            put(page, y, b, h)
            y += h + gap
        return page, y

    flow(a_blocks)                                   # page 1 — score card + overall remark only

    # Each question's feedback goes right after its LAST answer page. A question with no
    # pages (not attempted / not mapped) follows the question before it.
    qs = draft.get("questions") or []
    after: dict[int, list[str]] = {}
    anchor = min(marked) if marked else 0
    for q in qs:
        ps = [int(p) for p in q.get("pages") or [] if isinstance(p, (int, float)) and int(p) in marked]
        if ps:
            anchor = max(ps)
        after.setdefault(anchor, []).append(feedback_block(q))
    if not marked:                                   # no page images: the blocks alone
        flow(after.get(0, []))
    for n in sorted(marked):                         # the student's pages, in order, marks drawn on them
        pg = doc.new_page(width=a4.width, height=a4.height)
        src = marked[n][0].rect
        avail_w, avail_h = right - left, bottom - top
        blocks = after.get(n, [])
        hs = [measure(b) for b in blocks]
        need = sum(hs) + gap * (len(hs) + 1) if blocks else 0
        scale = min(avail_w / src.width, avail_h / src.height)
        if blocks and src.height * scale + need > avail_h:
            # shrink the page a little (never below 78%) when that lets the feedback sit under it
            fit = (avail_h - need) / src.height
            if fit >= scale * 0.78:
                scale = fit
        iw, ih = src.width * scale, src.height * scale
        box = fitz.Rect(left + (avail_w - iw) / 2, top, left + (avail_w + iw) / 2, top + ih)
        pg.show_pdf_page(box, marked[n], 0, keep_proportion=True)
        pg.draw_rect(box, color=(0.6, 0.65, 0.69), width=0.6)
        if blocks:
            y = box.y1 + gap * 2
            page_ = pg
            if y + need - gap * 2 > bottom:          # no room under the image: a page right after it
                page_, y = None, top
            flow(blocks, page_, y)
    scratch.close()

    # Running head / foot, watermark, DRAFT stamp.
    wm = ASSETS / "logo_wm.png"
    n = len(doc)
    navy = (0.07, 0.23, 0.37)
    saffron = (0.91, 0.47, 0.12)
    for i, page in enumerate(doc):
        r = page.rect
        if wm.exists():
            s = 300
            page.insert_image(fitz.Rect((r.width - s) / 2, (r.height - s) / 2, (r.width + s) / 2, (r.height + s) / 2),
                              filename=str(wm), overlay=False)
        page.draw_rect(fitz.Rect(0, 0, r.width, 6), color=None, fill=navy)
        page.draw_rect(fitz.Rect(0, 6, r.width, 8), color=None, fill=saffron)
        page.insert_text((40, 30), SITE, fontsize=9, color=(0.07, 0.33, 0.8), fontname="hebo")
        ttl = info.get("title", "")[:70]
        page.insert_text((r.width - 40 - fitz.get_text_length(ttl, fontsize=9, fontname="hebo"), 30), ttl,
                         fontsize=9, color=navy, fontname="hebo")
        page.draw_line((40, 37), (r.width - 40, 37), color=navy, width=0.6)
        page.draw_rect(fitz.Rect(0, r.height - 30, r.width, r.height), color=None, fill=navy)
        page.insert_text((40, r.height - 12), f"{BRAND} · {ADDRESS} · {PHONE}", fontsize=8, color=(1, 1, 1))
        page.insert_text((r.width - 62, r.height - 12), f"{i + 1} / {n}", fontsize=8.5, color=(1, 1, 1),
                         fontname="hebo")
        if not final:
            stamp, fs = "DRAFT - awaiting teacher approval", 30
            cx, cy = r.width / 2, r.height / 2
            ln = fitz.get_text_length(stamp, fontsize=fs)
            page.insert_text((cx - ln / 2, cy + fs / 3), stamp, fontsize=fs, color=(0.85, 0.15, 0.15),
                             morph=(fitz.Point(cx, cy), fitz.Matrix(-35)), fill_opacity=0.2, stroke_opacity=0.2)
    doc.set_metadata({"title": f"{info.get('title', '')} — {draft.get('studentName', '')} — evaluation",
                      "author": BRAND, "creator": "AdaptIQ Mains Desk"})
    doc.save(str(out), garbage=3, deflate=True)
    doc.close()
    # an old file of the other kind would only confuse the teacher
    other = sd / f"{name}_{title}_evaluation{'_DRAFT' if final else ''}.pdf"
    if final and other.exists():
        other.unlink()
    return out
