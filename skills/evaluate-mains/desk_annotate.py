"""
desk_annotate.py — red-pen marks on the student's own answer pages.

Each question in draft.json may carry "pen": a list of marks Claude (or the
teacher) placed on the scanned pages, positions as fractions of the page image:

  {"page": 6, "kind": "tick",    "y": 0.42}                 ✓ in the margin, beside that line
  {"page": 6, "kind": "cross",   "y": 0.55}                 ✗ wrong point
  {"page": 6, "kind": "query",   "y": 0.61}                 ? doubtful / unclear
  {"page": 7, "kind": "note",    "y": 0.33, "text": "Turks? Bhakti?"}   short margin note (≤ 6 words)
  {"page": 7, "kind": "bracket", "y": 0.70, "y2": 0.92, "text": "not asked"}  red bracket over a passage
  {"page": 7, "kind": "end",     "y": 0.93, "text": "How far? Weigh against trade, astrology."}  comment under the answer

"x" (0–1) is optional on every mark: ticks/crosses/queries/notes/brackets default
to the right margin of the sheet, "end" to the left. The marks circle ("4/10") is
added automatically at the top-left of each answer's first page.

Drawn as vector strokes + a handwriting-style font that ships with Windows
(Ink Free / Segoe Print); Kannada notes use the bundled Kannada font.
"""

from __future__ import annotations

import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
ASSETS = HERE / "assets"
KINDS = {"tick", "cross", "query", "note", "bracket", "end"}
RED = (0.86, 0.08, 0.08)
_KN = re.compile(r"[\u0C80-\u0CFF]")


def _hand_font() -> str | None:
    for f in (r"C:\Windows\Fonts\Inkfree.ttf", r"C:\Windows\Fonts\segoepr.ttf",
              "/System/Library/Fonts/Supplemental/Bradley Hand Bold.ttf"):
        if Path(f).exists():
            return f
    return None


def clean_pen(marks, n_pages: int) -> list[dict]:
    """Keep only well-formed marks (drops anything malformed instead of failing)."""
    out = []
    for m in marks or []:
        if not isinstance(m, dict) or m.get("kind") not in KINDS:
            continue
        try:
            pg = int(m.get("page"))
            y = float(m.get("y"))
        except (TypeError, ValueError):
            continue
        if not (1 <= pg <= max(n_pages, 1)) or not (0 <= y <= 1):
            continue
        c = {"page": pg, "kind": m["kind"], "y": round(y, 3)}
        if m.get("x") is not None:
            try:
                x = float(m["x"])
                if 0 <= x <= 1:
                    c["x"] = round(x, 3)
            except (TypeError, ValueError):
                pass
        if m["kind"] == "bracket":
            try:
                y2 = float(m.get("y2"))
                c["y2"] = round(min(1.0, max(y + 0.03, y2)), 3)
            except (TypeError, ValueError):
                c["y2"] = round(min(1.0, y + 0.12), 3)
        if m["kind"] in ("note", "bracket", "end"):
            t = str(m.get("text") or "").strip()
            if not t and m["kind"] != "bracket":
                continue
            c["text"] = t[:160]
        out.append(c)
    return out[:40]


def _tick(page, x, y, s):
    page.draw_polyline([(x - s * 0.45, y - s * 0.05), (x - s * 0.1, y + s * 0.4), (x + s * 0.6, y - s * 0.6)],
                       color=RED, width=s * 0.16, lineCap=1, lineJoin=1)


def _cross(page, x, y, s):
    d = s * 0.42
    page.draw_line((x - d, y - d), (x + d, y + d), color=RED, width=s * 0.15, lineCap=1)
    page.draw_line((x + d, y - d), (x - d, y + d), color=RED, width=s * 0.15, lineCap=1)


def _text(page, x, y, text, size, width, hand):
    """Wrapped handwriting-style red text starting at (x, y) (y = first baseline)."""
    import fitz
    kn = bool(_KN.search(text))
    font = str(ASSETS / "BalooTamma2.ttf") if kn else hand
    if kn:  # Kannada needs shaping → htmlbox; measure first, then a white backing like English notes
        import html as _h
        pw, ph = page.rect.width, page.rect.height
        width = min(width, pw - 8)
        x = max(4, min(x, pw - width - 4))
        body = f"<span style='color:#dc1414;font-size:{size}px;font-family:kn'>{_h.escape(text)}</span>"
        css = f"@font-face {{font-family: kn; src: url({Path(font).name});}}"
        arch = fitz.Archive(str(ASSETS))
        tmp = fitz.open()
        sp = tmp.new_page(width=pw, height=ph * 2)
        spare, _ = sp.insert_htmlbox(fitz.Rect(0, 0, width, ph), body, css=css, archive=arch)
        used = ph - spare
        tmp.close()
        top = max(2, min(y - size, ph - used - 4))
        page.draw_rect(fitz.Rect(x - 3, top - 1, x + width + 3, top + used + 1), color=None, fill=(1, 1, 1),
                       fill_opacity=0.82)
        page.insert_htmlbox(fitz.Rect(x, top, x + width, top + used + 2), body, css=css, archive=arch)
        return
    words, line, lines = text.split(), "", []
    fobj = fitz.Font(fontfile=font) if font else fitz.Font("helv")
    for w in words:
        t = (line + " " + w).strip()
        if fobj.text_length(t, fontsize=size) > width and line:
            lines.append(line)
            line = w
        else:
            line = t
    if line:
        lines.append(line)
    lines = lines[:4]
    # light white backing so red ink stays readable over handwriting
    pw, ph = page.rect.width, page.rect.height
    tw = max((fobj.text_length(l, fontsize=size) for l in lines), default=0)
    x = max(4, min(x, pw - tw - 6))                       # never run off the right edge
    y = max(size + 2, min(y, ph - 6 - (len(lines) - 1) * size * 1.15))  # nor off the bottom
    back = fitz.Rect(x - 3, y - size * 0.95, x + tw + 3, y + (len(lines) - 1) * size * 1.15 + size * 0.3)
    page.draw_rect(back, color=None, fill=(1, 1, 1), fill_opacity=0.82)
    for i, ln in enumerate(lines):
        if font:
            page.insert_text((x, y + i * size * 1.15), ln, fontsize=size, color=RED, fontfile=font, fontname="hand")
        else:
            page.insert_text((x, y + i * size * 1.15), ln, fontsize=size, color=RED)


def draw_page(img: Path, marks: list[dict], score: tuple | None = None):
    """A one-page PDF (fitz.Document) of the page image with the red marks drawn on it."""
    import fitz
    pix = fitz.Pixmap(str(img))
    w, h = pix.width, pix.height
    doc = fitz.open()
    page = doc.new_page(width=w, height=h)
    page.insert_image(page.rect, filename=str(img))
    hand = _hand_font()
    s = max(18.0, w * 0.032)  # stroke size scales with the scan
    for m in marks:
        k = m["kind"]
        y = m["y"] * h
        if k in ("tick", "cross", "query"):
            x = (m.get("x") if m.get("x") is not None else 0.88) * w
            if k == "tick":
                _tick(page, x, y, s)
            elif k == "cross":
                _cross(page, x, y, s)
            else:
                if hand:
                    page.insert_text((x - s * 0.3, y + s * 0.45), "?", fontsize=s * 1.6, color=RED,
                                     fontfile=hand, fontname="hand")
                else:
                    page.insert_text((x - s * 0.3, y + s * 0.45), "?", fontsize=s * 1.4, color=RED)
        elif k == "note":
            x = (m.get("x") if m.get("x") is not None else 0.8) * w
            width = max(w * 0.26, w - x - 4)
            _text(page, min(x, w - width - 4), y, m["text"], s * 0.85, width, hand)
        elif k == "bracket":
            x = (m.get("x") if m.get("x") is not None else 0.9) * w
            y2 = m["y2"] * h
            bw = s * 0.35
            page.draw_bezier((x, y), (x + bw, y), (x, (y + y2) / 2 - bw), (x + bw, (y + y2) / 2),
                             color=RED, width=s * 0.1)
            page.draw_bezier((x + bw, (y + y2) / 2), (x, (y + y2) / 2 + bw), (x + bw, y2), (x, y2),
                             color=RED, width=s * 0.1)
            if m.get("text"):
                # written downwards beside the bracket, like the margin note in a marked copy
                tw = fitz.get_text_length(m["text"], fontsize=s * 0.85)
                px, py = x + bw + s * 0.55, (y + y2) / 2 + tw / 2
                if hand:
                    page.insert_text((px, py), m["text"], fontsize=s * 0.85, color=RED, rotate=90,
                                     fontfile=hand, fontname="hand")
                else:
                    page.insert_text((px, py), m["text"], fontsize=s * 0.6, color=RED, rotate=90)
        elif k == "end":
            x = (m.get("x") if m.get("x") is not None else 0.14) * w
            _text(page, x, y, m["text"], s * 0.9, w * 0.8, hand)
    if score:
        mark, mx, sx, sy = score
        cx, cy, rr = sx * w, sy * h, s * 1.25
        page.draw_oval(fitz.Rect(cx - rr, cy - rr * 0.95, cx + rr, cy + rr * 0.95), color=RED, width=s * 0.1)
        top, bot = f"{mark:g}" if isinstance(mark, (int, float)) else "—", f"{mx:g}"
        fs = s * 0.75
        for txt, dy in ((top, -fs * 0.1), (bot, fs * 0.95)):
            tl = fitz.get_text_length(txt, fontsize=fs)
            if hand:
                page.insert_text((cx - tl / 2, cy + dy), txt, fontsize=fs, color=RED, fontfile=hand, fontname="hand")
            else:
                page.insert_text((cx - tl / 2, cy + dy), txt, fontsize=fs, color=RED)
        page.draw_line((cx - rr * 0.55, cy + fs * 0.12), (cx + rr * 0.55, cy + fs * 0.12), color=RED, width=s * 0.07)
    return doc


def marked_pages(sd: Path, draft: dict) -> dict[int, object]:
    """{page number: one-page fitz.Document} for every answer page, marks drawn."""
    pages = sorted(int(p.stem[1:]) for p in (sd / "pages").glob("p*.jpg"))
    by_page: dict[int, list] = {}
    scores: dict[int, tuple] = {}
    for q in draft.get("questions") or []:
        pen = clean_pen(q.get("pen"), len(pages))
        for m in pen:
            by_page.setdefault(m["page"], []).append(m)
        qp = q.get("pages") or []
        if qp and (isinstance(q.get("mark"), (int, float)) or q.get("status") == "unattempted"):
            first = min(qp)
            if first not in scores:  # one circle per page — the first answer that starts there
                scores[first] = (q.get("mark"), q.get("max"), 0.1, 0.16)
    return {n: draw_page(sd / "pages" / f"p{n:03d}.jpg", by_page.get(n, []), scores.get(n)) for n in pages}


def marked_jpeg(sd: Path, draft: dict, n: int, dpi_scale: float = 0.6) -> bytes:
    """One marked page as JPEG (for the marking screen preview)."""
    import fitz
    pages = sorted(int(p.stem[1:]) for p in (sd / "pages").glob("p*.jpg"))
    marks, score = [], None
    for q in draft.get("questions") or []:
        marks += [m for m in clean_pen(q.get("pen"), len(pages)) if m["page"] == n]
        qp = q.get("pages") or []
        if qp and min(qp) == n and score is None and (
                isinstance(q.get("mark"), (int, float)) or q.get("status") == "unattempted"):
            score = (q.get("mark"), q.get("max"), 0.1, 0.16)
    doc = draw_page(sd / "pages" / f"p{n:03d}.jpg", marks, score)
    pix = doc[0].get_pixmap(matrix=fitz.Matrix(dpi_scale, dpi_scale))
    return pix.tobytes("jpeg", jpg_quality=80)
