"""
desk_report.py — the evaluation report PDF (Topper IAS branding).

    python mains_desk.py report C T S            # DRAFT, for the teacher to check
    python mains_desk.py send   C T S            # final PDF → evaluated copy → return (teacher said so)

One PDF per copy: header with the Topper IAS logo, summary table (question,
max, marks, total), then for every question the question exactly as printed
(cropped from the question paper — English + ಕನ್ನಡ, no retyping), the answer's
pages, marks, feedback points and note, and the overall remark. The DRAFT has a
"DRAFT — awaiting teacher approval" stamp on every page; the final one carries
"Evaluated by <name>, <date>" and is what the student receives.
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
BLUE = "#1155cc"
NAVY = "#123a5e"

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


# ── question crops from the question paper ───────────────────────────────────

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


# ── HTML body ────────────────────────────────────────────────────────────────

CSS = """
@font-face { font-family: kn; src: url(BalooTamma2.ttf); }
* { font-family: sans-serif; }
body { font-size: 10.5pt; color: #111; }
.kn { font-family: kn; }
h1 { font-size: 17pt; margin: 0; color: %(navy)s; }
.brand { font-size: 11pt; color: %(blue)s; margin: 0; }
.meta { font-size: 10pt; margin: 2pt 0 0; color: #333; }
.late { color: #b45309; font-weight: bold; }
table.sum { border-collapse: collapse; width: 100%%; margin: 8pt 0 4pt; }
table.sum th, table.sum td { border: 0.6pt solid #888; padding: 3pt 5pt; text-align: center; font-size: 10pt; }
table.sum th { background-color: #e8eef6; }
table.sum td.l { text-align: left; }
.tot { font-size: 14pt; font-weight: bold; color: %(navy)s; margin: 4pt 0 10pt; }
.q { margin: 12pt 0 0; }
.qh { background-color: %(navy)s; color: #fff; font-weight: bold; padding: 3pt 6pt; font-size: 11pt; }
.qimg { width: 100%%; margin: 4pt 0; }
.row { margin: 3pt 0; }
.lab { color: #555; font-weight: bold; }
.pts { margin: 3pt 0; }
.pt { color: %(blue)s; }
.note { margin: 3pt 0 0; line-height: 1.45; }
.remark { border: 0.8pt solid %(navy)s; padding: 6pt 8pt; margin: 14pt 0 0; line-height: 1.45; }
.sig { margin: 12pt 0 0; font-size: 10pt; color: #333; }
""" % {"navy": NAVY, "blue": BLUE}


def _blocks(info: dict, draft: dict, crops: dict[str, tuple], final: bool, evaluator: str) -> list[str]:
    """HTML blocks: header + summary, one per question, remark + signature."""
    qs = draft.get("questions") or []
    total = draft.get("total")
    summed = sum(q["mark"] for q in qs if isinstance(q.get("mark"), (int, float)))
    if total is None:
        total = summed
    late = " · <span class='late'>LATE SUBMISSION</span>" if draft.get("late") else ""
    h = [
        "<table style='width:100%'><tr>"
        "<td style='width:62pt'><img src='logo.png' width='56'/></td>"
        f"<td><h1>{BRAND}</h1><p class='brand'>{SITE}</p></td>"
        f"<td style='text-align:right;font-size:9pt;color:#444'>{_esc(ADDRESS)}<br/>{PHONE}</td>"
        "</tr></table>",
        f"<p style='font-size:13pt;font-weight:bold;margin:8pt 0 0'>Answer evaluation · {_esc(info.get('title'))}</p>",
        f"<p class='meta'><b>Student:</b> {_kn(draft.get('studentName') or draft.get('student'))}{late}</p>",
        f"<p class='meta'><b>Course:</b> {_esc(info.get('courseTitle') or info.get('courseId'))}</p>",
        "<table class='sum'><tr><th>Question</th><th>Max</th><th>Marks</th><th class='l'>Main feedback</th></tr>",
    ]
    for q in qs:
        m = "Not attempted" if q.get("status") == "unattempted" else _fmt(q.get("mark"))
        tags = "; ".join(q.get("tags") or [])[:90]
        h.append(f"<tr><td>{_esc(q['label'])}</td><td>{_fmt(q.get('max'))}</td><td><b>{m}</b></td>"
                 f"<td class='l'>{_esc(tags)}</td></tr>")
    h.append(f"<tr><td><b>Total</b></td><td><b>{_fmt(info.get('maxMarks'))}</b></td><td><b>{_fmt(total)}</b></td><td></td></tr></table>")
    if total != summed:
        h.append(f"<p class='meta'>(The questions add up to {_fmt(summed)}; the evaluator set the total.)</p>")
    blocks = ["\n".join(h)]
    for q in qs:
        h = ["<div class='q'>"]
        h.append(f"<div class='qh'>{_esc(q['label'])} &nbsp;·&nbsp; "
                 + ("Not attempted" if q.get("status") == "unattempted" else f"{_fmt(q.get('mark'))} / {_fmt(q.get('max'))} marks")
                 + "</div>")
        if q["label"] in crops:
            fn, w, hgt = crops[q["label"]]
            wpt = 500  # fixed size: a fixed image moves to the next page instead of shrinking
            h.append(f"<img src='{fn}' width='{wpt}' height='{round(wpt * hgt / w)}'/>")
        if q.get("pages"):
            h.append(f"<p class='row'><span class='lab'>Your answer:</span> page{'s' if len(q['pages']) > 1 else ''} "
                     f"{', '.join(str(p) for p in q['pages'])}</p>")
        if q.get("tags"):
            h.append("<p class='pts'><span class='lab'>To improve:</span> "
                     + " · ".join(f"<span class='pt'>{_esc(t)}</span>" for t in q["tags"]) + "</p>")
        if (q.get("note") or "").strip():
            h.append(f"<p class='note'><span class='lab'>Evaluator's note:</span> {_kn(q['note'].strip())}</p>")
        h.append("</div>")
        blocks.append("\n".join(h))
    h = []
    if (draft.get("remark") or "").strip():
        h.append(f"<div class='remark'><b>Overall remark</b><br/>{_kn(draft['remark'].strip())}</div>")
    if final:
        h.append(f"<p class='sig'>Evaluated by <b>{_esc(evaluator)}</b> · {time.strftime('%d %b %Y')} · {BRAND}</p>")
    else:
        h.append("<p class='sig' style='color:#b91c1c'><b>DRAFT</b> — for the evaluator to check. "
                 "Not sent to the student until the evaluator approves.</p>")
    blocks.append("\n".join(h))
    return blocks


# ── build ────────────────────────────────────────────────────────────────────

def build(sd: Path, info: dict, draft: dict, final: bool, evaluator: str = "") -> Path:
    import fitz
    work = sd / "report"
    work.mkdir(parents=True, exist_ok=True)
    for f in ("logo.png", "BalooTamma2.ttf"):
        src, dst = ASSETS / f, work / f
        if src.exists() and (not dst.exists() or dst.stat().st_size != src.stat().st_size):
            dst.write_bytes(src.read_bytes())
    crops = question_crops(sd.parent / "qp.pdf", [q["label"] for q in draft["questions"]], work)
    blocks = _blocks(info, draft, crops, final, evaluator)
    name = re.sub(r"[^A-Za-z0-9]+", "_", (draft.get("studentName") or draft.get("student") or "student")).strip("_")
    title = re.sub(r"[^A-Za-z0-9]+", "_", info.get("taskId") or "task").strip("_")
    out = sd / f"{name}_{title}_evaluation{'' if final else '_DRAFT'}.pdf"

    # Own pagination: measure each block on a scratch page and start a new page
    # when it does not fit — a question is never shrunk to squeeze in.
    arch = fitz.Archive(str(work))
    a4 = fitz.paper_rect("a4")
    left, right, top, bottom, gap = 40, a4.width - 40, 52, a4.height - 46, 6
    scratch = fitz.open()
    doc = fitz.open()
    page, y = None, top
    for b in blocks:
        sp = scratch.new_page(width=a4.width, height=4000)
        spare, _ = sp.insert_htmlbox(fitz.Rect(left, 0, right, 4000), b, css=CSS, archive=arch)
        h = 4000 - spare
        if page is None or (y + h > bottom and y > top):
            page, y = doc.new_page(width=a4.width, height=a4.height), top
        # a block taller than a whole page (very long notes) is the only thing allowed to shrink
        page.insert_htmlbox(fitz.Rect(left, y, right, min(bottom, y + h + 2)), b, css=CSS, archive=arch,
                            scale_low=0 if h > bottom - top else 1)
        y += h + gap
    scratch.close()

    # Running head / foot, watermark, DRAFT stamp.
    wm = ASSETS / "logo_wm.png"
    n = len(doc)
    for i, page in enumerate(doc):
        r = page.rect
        if wm.exists():
            s = 300
            page.insert_image(fitz.Rect((r.width - s) / 2, (r.height - s) / 2, (r.width + s) / 2, (r.height + s) / 2),
                              filename=str(wm), overlay=False)
        page.insert_text((40, 32), SITE, fontsize=9, color=(0.07, 0.33, 0.8))
        page.insert_text((r.width - 40 - fitz.get_text_length(info.get("title", "")[:70], fontsize=9), 32),
                         info.get("title", "")[:70], fontsize=9, color=(0.2, 0.2, 0.2))
        page.draw_line((40, 38), (r.width - 40, 38), color=(0.07, 0.23, 0.37), width=0.6)
        foot = f"{ADDRESS}  {PHONE}"
        page.draw_line((40, r.height - 36), (r.width - 40, r.height - 36), color=(0.07, 0.23, 0.37), width=0.6)
        page.insert_text((40, r.height - 24), foot, fontsize=8, color=(0.25, 0.25, 0.25))
        page.insert_text((r.width - 70, r.height - 24), f"{i + 1} / {n}", fontsize=8, color=(0.25, 0.25, 0.25))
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
