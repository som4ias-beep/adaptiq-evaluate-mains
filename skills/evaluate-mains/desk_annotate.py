"""
desk_annotate.py — red-pen marks on the student's own answer pages.

Layout of the evaluated copy (owner, 15 Dec 2026 — same rules as the AdaptIQ web page and
the Cloud Run AI copy): every mark sits ON the answer, nothing in a side margin.

Each question in draft.json may carry "pen": the marks Claude (or the teacher) placed on
the scanned pages. Positions are fractions 0–1 of the page image (x from the left edge,
y from the top edge):

  {"page": 6, "kind": "circle", "x": 0.30, "x2": 0.62, "y": 0.40, "y2": 0.44,
   "text": "Lingayat movement, not Bhakti"}     wrong point: red ring round the wrong words,
                                                the correct fact written just above (≤ 12 words)
                                                (x/x2 missing → the whole line at y, y2 = y + 0.03)
  {"page": 6, "kind": "caret", "x": 0.71, "y": 0.52, "text": "Article 371J"}
                                                ^ where a missing point belongs + "+ text" (≤ 12 words)
                                                (x missing → end of the line, x = 0.92)
  {"page": 7, "kind": "strong", "x": 0.10, "x2": 0.90, "y": 0.30, "y2": 0.36,
   "text": "Karnataka data links both parts"}   THE point that impressed — at most one per
                                                question: green highlight + ★ + why (≤ 12 words)
  {"page": 6, "kind": "tick", "y": 0.42, "text": "good: names Article 262"}
                                                small tick beside a good point (x optional)

Every mark carries "text" — WHY it is there (2–12 words), ticks and underlines included; the
note is written at the mark. (Old drafts without text still render.)

More examiner marks (owner, 15 Dec 2026 addendum) — all red:
  underline  x, x2, y, y2, text?   straight line under the words at y2 (y2 missing → y + 0.025), e.g. "good"
  wavy       x, x2, y, y2, text    wavy line under the words: "vague", "how?", "give data"
  strike     x, x2, y, y2, text    line through the middle of the words; text = the correct word / figure, above
  bracket    y, y2, x?, text       tall "[" at the left of a passage (x default 0.03): "not asked"
  query      x, y, text            a "?" at the spot + "source?", "which year?"
  note       x, y, text            just the short handwritten note at the spot: "Eg?", "no conclusion"
  arrow      x, y, x2, y2, text    arrow from (x, y) to (x2, y2), note near its middle: "link these"

Old kinds from earlier drafts still render: cross → circle round the whole line at y ·
end → note (x default 0.14) · comment → caret · unclear → query. Up to 30 marks per question.

Every note sits AT its mark (no footnotes): of the spots round the mark, at the normal and a
slightly smaller pen, it takes the one with the least handwriting under it (read from the scan
itself); a light white backing only when some writing is under it. The marks circle ("4/10") is added automatically
at the top-left of each answer's first page.

Drawn as vector strokes + a handwriting-style font that ships with Windows (Ink Free /
Segoe Print); Kannada text uses the bundled Kannada font.
"""

from __future__ import annotations

import html as _h
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
ASSETS = HERE / "assets"
NEW_KINDS = {"tick", "circle", "caret", "strong", "underline", "wavy", "strike", "bracket", "query", "note",
             "arrow"}
OLD_KINDS = {"cross", "end"}
ALIASES = {"comment": "caret", "unclear": "query"}   # names used by the other renderers
KINDS = NEW_KINDS | OLD_KINDS
BOX_KINDS = {"circle", "strong", "underline", "wavy", "strike"}   # x..x2 (or the whole line), y..y2
TEXT_KINDS = KINDS - {"cross"}          # every mark says WHY it is there (owner, 15 Dec)
NEEDS_TEXT = {"caret", "note", "end"}
MAX_MARKS = 30                      # per question
RED = (0.86, 0.08, 0.08)
RED_HEX = "#dc1414"
GREEN = (0.18, 0.62, 0.31)          # #2e9e4f
GREEN_TEXT = (0.08, 0.45, 0.18)
GREEN_HEX = "#147330"
_KN = re.compile(r"[\u0C80-\u0CFF]")


def _hand_font() -> str | None:
    for f in (r"C:\Windows\Fonts\Inkfree.ttf", r"C:\Windows\Fonts\segoepr.ttf",
              "/System/Library/Fonts/Supplemental/Bradley Hand Bold.ttf"):
        if Path(f).exists():
            return f
    return None


def _frac(v) -> float | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if 0 <= f <= 1 else None


def clean_pen(marks, n_pages: int) -> list[dict]:
    """Keep only well-formed marks (drops anything malformed instead of failing).
    Extra "strong" marks are kept here so the check can flag them; only the first is drawn."""
    out = []
    for m in marks or []:
        if not isinstance(m, dict):
            continue
        kind = ALIASES.get(m.get("kind"), m.get("kind"))
        if kind not in KINDS:
            continue
        try:
            pg = int(m.get("page"))
        except (TypeError, ValueError):
            continue
        y = _frac(m.get("y"))
        if y is None or not (1 <= pg <= max(n_pages, 1)):
            continue
        c = {"page": pg, "kind": kind, "y": round(y, 3)}
        x = _frac(m.get("x"))
        if x is not None:
            c["x"] = round(x, 3)
        if kind in BOX_KINDS:
            x2 = _frac(m.get("x2"))
            if x is not None and x2 is not None:
                lo, hi = sorted((x, x2))
                if hi - lo >= 0.01:
                    c["x"], c["x2"] = round(lo, 3), round(hi, 3)
                else:
                    c.pop("x", None)
            else:
                c.pop("x", None)       # a box needs both edges; otherwise the whole line
            y2 = _frac(m.get("y2"))
            dflt = 0.025 if kind == "underline" else 0.03
            c["y2"] = round(min(1.0, y + dflt) if y2 is None or y2 <= y else min(1.0, y2), 3)
        if kind == "bracket":
            y2 = _frac(m.get("y2"))
            c["y2"] = round(min(1.0, y + 0.12) if y2 is None else min(1.0, max(y + 0.03, y2)), 3)
        if kind == "arrow":
            x2, y2 = _frac(m.get("x2")), _frac(m.get("y2"))
            if x is None or x2 is None or y2 is None or (abs(x2 - x) < 0.01 and abs(y2 - y) < 0.01):
                continue
            c["x2"], c["y2"] = round(x2, 3), round(y2, 3)
        if kind in TEXT_KINDS:
            t = " ".join(str(m.get("text") or "").split())
            if not t and kind in NEEDS_TEXT:
                continue
            if t:
                c["text"] = t[:160]
        out.append(c)
    return out[:MAX_MARKS]


def strong_text(pen) -> str:
    """The why-text of the question's (first) strong mark, '' if none."""
    for m in pen or []:
        if isinstance(m, dict) and m.get("kind") == "strong":
            return str(m.get("text") or "").strip()
    return ""


# ── drawing helpers (all sizes in image pixels; u = pixels per A4 point) ──────

def _tick(page, x, y, s, color=RED):
    page.draw_polyline([(x - s * 0.45, y - s * 0.05), (x - s * 0.1, y + s * 0.4), (x + s * 0.6, y - s * 0.6)],
                       color=color, width=s * 0.16, lineCap=1, lineJoin=1)


def _star(page, cx, cy, r, color=GREEN_TEXT):
    import math
    import fitz
    pts = []
    for i in range(10):
        a = -math.pi / 2 + i * math.pi / 5
        rr = r if i % 2 == 0 else r * 0.45
        pts.append(fitz.Point(cx + rr * math.cos(a), cy + rr * math.sin(a)))
    pts.append(pts[0])
    page.draw_polyline(pts, color=color, fill=color, width=0.5)


def _caret(page, x, y, size, width):
    page.draw_polyline([(x - size * 0.45, y), (x, y - size * 0.75), (x + size * 0.45, y)],
                       color=RED, width=width, lineCap=1, lineJoin=1)


class _Label:
    """A measured piece of pen text (Latin: wrapped lines in the hand font; Kannada: htmlbox)."""

    def __init__(self, text: str, size: float, maxw: float, hand: str | None, color, hexcol: str, star: bool = False):
        import fitz
        self.text, self.size, self.color, self.hex, self.star = text, size, color, hexcol, star
        self.kn = bool(_KN.search(text))
        self.lead = size * 1.35 if star else 0.0          # room for the ★
        maxw = max(size * 4, maxw - self.lead)
        if self.kn:
            self.font = str(ASSETS / "BalooTamma2.ttf")
            est = fitz.Font(fontfile=self.font).text_length(text, fontsize=size) * 1.04 + size * 0.6
            self.tw = min(maxw, est)
            self.body = (f"<span style='color:{hexcol};font-size:{size:.1f}px;font-family:kn;line-height:1.15'>"
                         f"{_h.escape(text)}</span>")
            tmp = fitz.open()
            sp = tmp.new_page(width=self.tw + 10, height=size * 40)
            spare, _ = sp.insert_htmlbox(fitz.Rect(0, 0, self.tw + 2, size * 40), self.body, css=self._css(),
                                         archive=fitz.Archive(str(ASSETS)))
            tmp.close()
            self.th = size * 40 - spare
            self.lines = []
        else:
            self.font = hand
            fobj = fitz.Font(fontfile=hand) if hand else fitz.Font("helv")
            self.fobj = fobj
            lines, line = [], ""
            for w in text.split():
                t = (line + " " + w).strip()
                if fobj.text_length(t, fontsize=size) > maxw and line:
                    lines.append(line)
                    line = w
                else:
                    line = t
            if line:
                lines.append(line)
            self.lines = lines[:5]
            self.tw = max((fobj.text_length(l, fontsize=size) for l in self.lines), default=0)
            self.th = len(self.lines) * size * 1.18
        self.w = self.tw + self.lead + 6
        self.h = self.th + 4

    @staticmethod
    def _css() -> str:
        return "@font-face {font-family: kn; src: url(BalooTamma2.ttf);}"

    def draw(self, page, x0, y0, backing: float = 0.82):
        """Draw so the top-left corner is (x0, y0); a white backing only when backing > 0."""
        import fitz
        if backing > 0:
            page.draw_rect(fitz.Rect(x0, y0, x0 + self.w, y0 + self.h), color=None, fill=(1, 1, 1),
                           fill_opacity=backing)
        tx = x0 + 3 + self.lead
        if self.star:
            _star(page, x0 + 3 + self.size * 0.45, y0 + 2 + self.size * 0.6, self.size * 0.45)
        if self.kn:
            page.insert_htmlbox(fitz.Rect(tx, y0 + 1, tx + self.tw + 2, y0 + self.h + 2), self.body, css=self._css(),
                                archive=fitz.Archive(str(ASSETS)))
            return
        for i, ln in enumerate(self.lines):
            base = y0 + 2 + self.size * 0.92 + i * self.size * 1.18
            if self.font:
                page.insert_text((tx, base), ln, fontsize=self.size, color=self.color, fontfile=self.font,
                                 fontname="hand")
            else:
                page.insert_text((tx, base), ln, fontsize=self.size, color=self.color)


class _Ink:
    """How much handwriting lies under a box — read from the student's own scan, so a label goes
    where the paper is blank (between lines, after a line's end). Same rule as the AdaptIQ AI copy
    (mains_redpen/render.py): dark = clearly darker than this scan's paper (median grey − 70)."""

    def __init__(self, img: Path):
        import fitz
        pm = fitz.Pixmap(str(img))
        if pm.alpha:
            pm = fitz.Pixmap(pm, 0)
        if pm.n != 1:
            pm = fitz.Pixmap(fitz.csGRAY, pm)
        full_w = pm.width
        if full_w > 700:
            pm.shrink(1 if full_w <= 1400 else 2)        # half / quarter size is plenty to see ink
        self.k = pm.width / full_w                       # sample pixels per image pixel
        self.w, self.h, self.buf = pm.width, pm.height, pm.samples
        hist = [0] * 256
        for v in self.buf[::7]:
            hist[v] += 1
        half, acc, paper = sum(hist) / 2, 0, 255
        for v in range(255, -1, -1):
            acc += hist[v]
            if acc >= half:
                paper = v
                break
        self.cut = max(60, paper - 70)

    def dark(self, r, halo: float = 2.0) -> float:
        """Share of the box's WIDTH that has any writing in it (a small halo above and below).
        Handwriting darkens only a few percent of a box's pixels, but it runs across most of its
        columns — so a blank gap scores ~0 and any line of writing scores high."""
        hp = max(1, int(round(halo * self.k)))
        x0 = max(0, int(r.x0 * self.k)); x1 = min(self.w, int(r.x1 * self.k) + 1)
        y0 = max(0, int(r.y0 * self.k) - hp); y1 = min(self.h, int(r.y1 * self.k) + 1 + hp)
        if x1 <= x0 or y1 <= y0:
            return 1.0
        cut, w, buf = self.cut, self.w, self.buf
        hit = 0
        for xx in range(x0, x1):
            for yy in range(y0, y1):
                if buf[yy * w + xx] < cut:
                    hit += 1
                    break
        return hit / (x1 - x0)


def _hits(r, rects) -> bool:
    return any(r.intersects(o) for o in rects)


def draw_page(img: Path, marks: list[dict], score: tuple | None = None):
    """A one-page PDF (fitz.Document) of the page image with the pen marks drawn on it.
    Every note is drawn at its own mark."""
    import fitz
    pix = fitz.Pixmap(str(img))
    w, h = pix.width, pix.height
    hand = _hand_font()
    u = w / 515.0                       # image pixels per point once the page is fitted into A4
    s = max(18.0, w * 0.032)            # size of the symbols (tick, ?, marks circle)
    fs = 8.8 * u                        # pen text ≈ 8–9 pt on the printed copy
    gap = 2.5 * u
    pad = 4 * u                         # the ring sits ~4 px outside the words

    # 1. geometry of every mark ("obst" = what no note may cover; "anchor" = what its note sits by)
    items = []
    lw_ = 1.2 * u                       # pen stroke
    for m in marks:
        k, y = m["kind"], m["y"] * h
        it = {"m": m, "kind": k}
        if k in BOX_KINDS or k == "cross":
            if k == "cross" or m.get("x") is None:
                x0, x1 = 0.05 * w, 0.95 * w
            else:
                x0, x1 = m["x"] * w, m["x2"] * w
            if k == "cross":
                y0, y1 = y - 0.015 * h, y + 0.015 * h
                it["kind"] = "circle"
            else:
                y0, y1 = y, m["y2"] * h
            box = fitz.Rect(x0, y0, x1, y1)
            if it["kind"] in ("circle", "strong"):
                ob = fitz.Rect(box.x0 - pad, box.y0 - pad, box.x1 + pad, box.y1 + pad)
            else:                                       # the words + the line under / through them
                ob = fitz.Rect(box.x0, box.y0, box.x1, box.y1 + 3 * u)
            it.update(box=box, obst=[ob], anchor=ob)
        elif k in ("caret", "note", "end"):
            dx = {"caret": 0.92, "note": 0.88, "end": 0.14}[k]
            x = (m.get("x") if m.get("x") is not None else dx) * w
            x = min(max(x, fs), w - fs)
            if k == "caret":
                box = fitz.Rect(x - fs * 0.5, y - fs * 0.8, x + fs * 0.5, y + 1)
                it.update(box=box, obst=[box], anchor=box, pt=(x, y))
            else:                                       # a bare note: written at the spot itself
                it.update(kind="note", box=fitz.Rect(x, y, x, y), obst=[], anchor=fitz.Rect(x, y - 1, x + 1, y),
                          pt=(x, y))
        elif k == "query":
            x = (m.get("x") if m.get("x") is not None else 0.88) * w
            box = fitz.Rect(x - s * 0.4, y - s * 0.7, x + s * 0.5, y + s * 0.5)
            it.update(box=box, obst=[box], anchor=box, pt=(x, y))
        elif k == "tick":
            x = (m.get("x") if m.get("x") is not None else 0.88) * w
            box = fitz.Rect(x - s * 0.4, y - s * 0.5, x + s * 0.5, y + s * 0.4)
            it.update(box=box, obst=[box], anchor=box, pt=(x, y))
        elif k == "bracket":
            x = (m.get("x") if m.get("x") is not None else 0.03) * w
            bw = fs * 0.55
            box = fitz.Rect(x, y, x + bw, m["y2"] * h)
            it.update(box=box, obst=[box], anchor=box)
        elif k == "arrow":
            x0, y0, x1, y1 = m["x"] * w, y, m["x2"] * w, m["y2"] * h
            hs = fs * 0.9
            obs = []
            for t in (0.0, 0.2, 0.4, 0.6, 0.8, 1.0):       # the shaft as a chain of small boxes
                px, py = x0 + (x1 - x0) * t, y0 + (y1 - y0) * t
                obs.append(fitz.Rect(px - hs / 2, py - hs / 2, px + hs / 2, py + hs / 2))
            mx_, my_ = (x0 + x1) / 2, (y0 + y1) / 2
            it.update(box=fitz.Rect(min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)), obst=obs,
                      anchor=fitz.Rect(mx_ - hs / 2, my_ - hs / 2, mx_ + hs / 2, my_ + hs / 2),
                      line=(x0, y0, x1, y1))
        else:
            continue
        items.append(it)

    obstacles = [o for it in items for o in it["obst"]]
    score_rect = None
    if score:
        _, _, sx, sy = score
        rr = s * 1.25
        score_rect = fitz.Rect(sx * w - rr, sy * h - rr, sx * w + rr, sy * h + rr)
        obstacles.append(score_rect)

    # 2. every note sits AT its mark (owner, 15 Dec 2026 — no footnotes); same rule as
    #    _Labels.put in mains_redpen/render.py: 6 spots near the mark at the normal and a 1.5 pt
    #    smaller pen; score = share of the spot's width with writing in it + 0.006 × spot index
    #    (+ 0.01 for the small pen); the lowest free spot wins whatever its score; a white
    #    backing only when there is writing under it. Crowded by other notes → step down.
    ink = _Ink(img)
    taken: list = list(obstacles)       # every mark (and the marks circle) is registered first
    order = sorted(range(len(items)), key=lambda i: {"strong": 0, "circle": 1, "strike": 2, "caret": 3}.get(
        items[i]["kind"], 5))
    inside = lambda r: r.x0 >= 1 and r.y0 >= 1 and r.x1 <= w - 1 and r.y1 <= h - 1
    for i in order:
        it = items[i]
        txt = it["m"].get("text")
        if not txt:
            continue
        green = it["kind"] == "strong"
        text = ("+ " + txt) if it["kind"] == "caret" else txt
        mk = lambda size, mw: _Label(text, size, mw, hand, GREEN_TEXT if green else RED,
                                     GREEN_HEX if green else RED_HEX, star=green)

        def sized(size):
            lab = mk(size, w - 12)                         # its real one-line width from the font
            if len(lab.lines) > 1 or lab.h > 3 * size * 1.3 or lab.w > w * 0.62:   # long: two lines at most
                lab = mk(size, min(w - 12, max(lab.w / 2 + 14 * u, 120 * u)))
            return lab

        anchor = it["anchor"]
        mid = (anchor.y0 + anchor.y1) / 2
        tries = []
        for size in (fs, fs - 1.5 * u):
            lab = sized(size)
            lw, lh = lab.w, lab.h
            cl = lambda x: min(max(2.0, x), w - lw - 2)
            cands = []
            if it["kind"] == "note":                       # a bare note: first try the spot itself
                cands.append((cl(anchor.x0 - lw / 2), mid - lh / 2))
            elif it["kind"] == "strike":                   # the correct word goes above the struck one
                cands.append((cl(anchor.x0), anchor.y0 - lh - u))
            cands += [
                (anchor.x1 + 4 * u, mid - lh / 2),         # after the marked words, same line
                (cl(anchor.x0), anchor.y0 - lh - u),       # in the gap above
                (cl(anchor.x0), anchor.y1 + u),            # in the gap below
                (cl(anchor.x1 - lw), anchor.y0 - lh - u),  # right-aligned above / below
                (cl(anchor.x1 - lw), anchor.y1 + u),
                (anchor.x0 - lw - 4 * u, mid - lh / 2),    # before the marked words
            ]
            for k, (x0, y0) in enumerate(cands):
                r = fitz.Rect(x0, y0, x0 + lw, y0 + lh)
                if not inside(r) or _hits(r, taken):
                    continue
                sc = ink.dark(r, 2 * u) + k * 0.006 + (0.01 if size < fs else 0)
                tries.append((sc, r, lab))
        if not tries:
            # crowded by other notes: step down from the mark, half a note's height at a time
            lab = mk(fs - 1.5 * u, min(w - 12, max(sized(fs - 1.5 * u).w / 2 + 14 * u, 120 * u)))
            x0 = min(max(2.0, anchor.x0), w - lab.w - 2)
            r = fitz.Rect(x0, anchor.y1 + u, x0 + lab.w, anchor.y1 + u + lab.h)
            for _ in range(12):
                if not _hits(r, taken) and r.y1 <= h - 1:
                    break
                r = fitz.Rect(r.x0, r.y0 + lab.h / 2, r.x1, r.y1 + lab.h / 2)
            if r.y1 > h - 1:                               # never off the page
                r = fitz.Rect(r.x0, h - 1 - lab.h, r.x1, h - 1)
            tries.append((1.0, r, lab))
        sc, r, lab = min(tries, key=lambda t: t[0])
        taken.append(r)
        it["label"], it["spot"], it["backing"] = lab, r, (0.78 if sc > 0.012 else 0.0)

    doc = fitz.open()
    page = doc.new_page(width=w, height=h)
    page.insert_image(page.rect, filename=str(img))

    # 4. marks
    for it in items:
        k, m, box = it["kind"], it["m"], it["box"]
        if k == "strong":
            page.draw_rect(box, color=None, fill=GREEN, fill_opacity=0.3)
            _star(page, max(fs * 0.6, box.x0 - fs * 0.75), (box.y0 + box.y1) / 2, fs * 0.55)
        elif k == "circle":
            page.draw_oval(it["obst"][0], color=RED, width=lw_)
        elif k == "underline":
            page.draw_line((box.x0, box.y1), (box.x1, box.y1), color=RED, width=lw_, lineCap=1)
        elif k == "wavy":
            amp, step = 1.6 * u, 4.5 * u
            pts, xx, up = [], box.x0, True
            while xx <= box.x1:
                pts.append((xx, box.y1 + (-amp if up else amp)))
                xx += step
                up = not up
            if len(pts) >= 2:
                page.draw_polyline(pts, color=RED, width=lw_ * 0.9, lineJoin=1, lineCap=1)
        elif k == "strike":
            ym = (box.y0 + box.y1) / 2
            page.draw_line((box.x0, ym), (box.x1, ym), color=RED, width=lw_ * 1.2, lineCap=1)
        elif k == "caret":
            x, y = it["pt"]
            _caret(page, x, y, fs * 1.1, lw_)
        elif k == "query":
            x, y = it["pt"]
            if hand:
                page.insert_text((x - s * 0.3, y + s * 0.45), "?", fontsize=s * 1.4, color=RED,
                                 fontfile=hand, fontname="hand")
            else:
                page.insert_text((x - s * 0.3, y + s * 0.45), "?", fontsize=s * 1.2, color=RED)
        elif k == "tick":
            x, y = it["pt"]
            _tick(page, x, y, s * 0.8)
        elif k == "bracket":                           # a tall "[" at the left of the passage
            page.draw_polyline([(box.x1, box.y0), (box.x0, box.y0), (box.x0, box.y1), (box.x1, box.y1)],
                               color=RED, width=lw_ * 1.2, lineJoin=1, lineCap=1)
        elif k == "arrow":
            import math
            x0, y0, x1, y1 = it["line"]
            page.draw_line((x0, y0), (x1, y1), color=RED, width=lw_, lineCap=1)
            a = math.atan2(y1 - y0, x1 - x0)
            hl = fs * 0.8
            for da in (2.6, -2.6):
                page.draw_line((x1, y1), (x1 + hl * math.cos(a + da), y1 + hl * math.sin(a + da)),
                               color=RED, width=lw_, lineCap=1)

    # 5. the notes, at their marks
    for it in items:
        if it.get("spot") is not None:
            it["label"].draw(page, it["spot"].x0, it["spot"].y0, it["backing"])

    # 6. the marks circle of the answer
    if score:
        mark, mx, sx, sy = score
        cx, cy, rr = sx * w, sy * h, s * 1.25
        page.draw_oval(fitz.Rect(cx - rr, cy - rr * 0.95, cx + rr, cy + rr * 0.95), color=RED, width=s * 0.1)
        top, bot = f"{mark:g}" if isinstance(mark, (int, float)) else "—", f"{mx:g}" if isinstance(mx, (int, float)) else ""
        f2 = s * 0.75
        for txt, dy in ((top, -f2 * 0.1), (bot, f2 * 0.95)):
            tl = fitz.get_text_length(txt, fontsize=f2)
            if hand:
                page.insert_text((cx - tl / 2, cy + dy), txt, fontsize=f2, color=RED, fontfile=hand, fontname="hand")
            else:
                page.insert_text((cx - tl / 2, cy + dy), txt, fontsize=f2, color=RED)
        page.draw_line((cx - rr * 0.55, cy + f2 * 0.12), (cx + rr * 0.55, cy + f2 * 0.12), color=RED, width=s * 0.07)
    return doc


def _page_marks(draft: dict, n_pages: int) -> tuple[dict[int, list], dict[int, tuple]]:
    """Marks by page (only the first strong mark of each question) + one marks circle per page."""
    by_page: dict[int, list] = {}
    scores: dict[int, tuple] = {}
    for q in draft.get("questions") or []:
        seen_strong = False
        for m in clean_pen(q.get("pen"), n_pages):
            if m["kind"] == "strong":
                if seen_strong:
                    continue
                seen_strong = True
            by_page.setdefault(m["page"], []).append(m)
        qp = q.get("pages") or []
        if qp and (isinstance(q.get("mark"), (int, float)) or q.get("status") == "unattempted"):
            first = min(qp)
            if first not in scores:  # one circle per page — the first answer that starts there
                scores[first] = (q.get("mark"), q.get("max"), 0.1, 0.16)
    return by_page, scores


def marked_pages(sd: Path, draft: dict) -> dict[int, object]:
    """{page number: one-page fitz.Document} for every answer page, marks drawn."""
    pages = sorted(int(p.stem[1:]) for p in (sd / "pages").glob("p*.jpg"))
    by_page, scores = _page_marks(draft, len(pages))
    return {n: draw_page(sd / "pages" / f"p{n:03d}.jpg", by_page.get(n, []), scores.get(n)) for n in pages}


def marked_jpeg(sd: Path, draft: dict, n: int, dpi_scale: float = 0.6) -> bytes:
    """One marked page as JPEG (for the marking screen preview)."""
    import fitz
    pages = sorted(int(p.stem[1:]) for p in (sd / "pages").glob("p*.jpg"))
    by_page, scores = _page_marks(draft, len(pages))
    doc = draw_page(sd / "pages" / f"p{n:03d}.jpg", by_page.get(n, []), scores.get(n))
    pix = doc[0].get_pixmap(matrix=fitz.Matrix(dpi_scale, dpi_scale))
    return pix.tobytes("jpeg", jpg_quality=80)
