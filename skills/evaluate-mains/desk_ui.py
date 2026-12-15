"""
desk_ui.py — the Mains Desk marking screen (local web page).

    python mains_desk.py ui            # opens http://127.0.0.1:<port>/?t=<token>

A small server on THIS PC only (127.0.0.1, random token in the link). It shows
the teacher's queue, the answer pages and a card per question; every change is
written to the same draft.json the chat uses, so Claude (in the chat or from the
"Draft with Claude" buttons) and the page always share one draft.

Phase 2 — "Draft with Claude": runs Claude Code headless (`claude -p`, the
teacher's own subscription). Claude edits a scratch copy (ai_work.json); when it
finishes the server copies ONLY the questions it was asked to draft into
draft.json, and never touches a question the teacher has approved. Saving and
returning stay with the teacher (buttons here, same worker routes as the CLI).
"""

from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import subprocess
import threading
import time
import uuid
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import mains_desk as md
import desk_annotate

HERE = Path(__file__).resolve().parent
HTML = HERE / "desk_ui.html"
SKILL = HERE / "SKILL.md"
TOKEN = secrets.token_urlsafe(24)
ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,80}$")
STATUSES = {"todo", "drafted", "approved", "unattempted"}

_jobs: dict[str, dict] = {}      # job id -> {state, log, key, ...}
_busy: dict[str, str] = {}       # "c/t/s" -> job id (one Claude job per copy)
_lock = threading.Lock()


# ── helpers ──────────────────────────────────────────────────────────────────

def _ids(q: dict, *names: str) -> list[str]:
    vals = []
    for n in names:
        v = str(q.get(n, ""))
        if not ID_RE.match(v):
            raise md.DeskError(f"Bad {n}")
        vals.append(v)
    return vals


def _student_dir(c: str, t: str, s: str) -> Path:
    return md._task_dir(c, t) / s


def _copy_state(c: str, t: str, s: str) -> dict:
    td = md._task_dir(c, t)
    info = md._read_json(td / "task.json")
    sd = td / s
    dp = sd / "draft.json"
    draft = md._read_json(dp)
    if not info or not draft:
        raise md.DeskError("This copy is not on this PC yet — open it from the queue.")
    if not draft.get("viewedAt"):  # the bulk screen's Approve needs the copy opened here first
        draft["viewedAt"] = time.strftime("%Y-%m-%d %H:%M")
        md._write_json(dp, draft)
    pages = sorted(p.name for p in (sd / "pages").glob("p*.jpg")) if (sd / "pages").exists() else []
    problems, p = md.validate_draft(draft, info, require_all=False)
    key = f"{c}/{t}/{s}"
    return {
        "task": info, "draft": draft, "mtime": dp.stat().st_mtime,
        "pages": pages, "hasPdf": (sd / "answer.pdf").exists(),
        "hasQp": (td / "qp.pdf").exists(), "hasModel": (td / "model.pdf").exists(),
        "problems": problems, "total": p["total"], "sum": p["_sum"],
        "aiJob": _busy.get(key), "claude": bool(_claude_exe()),
    }


def _ic(v) -> dict | None:
    """An intro / conclusion pair {theirs, better} (the answer copy layout, 15 Dec 2026)."""
    if not isinstance(v, dict):
        return None
    out = {k: str(v.get(k) or "").strip()[:600] for k in ("theirs", "better")}
    return out if any(out.values()) else None


def _strs(v, n: int = 8) -> list[str]:
    return [str(x).strip()[:300] for x in (v or []) if str(x).strip()][:n] if isinstance(v, list) else []


def _clean_draft(incoming: dict, current: dict, info: dict) -> dict:
    """Takes the editable parts from the page; everything else stays as on disk."""
    qs_in = incoming.get("questions")
    if not isinstance(qs_in, list) or len(qs_in) != len(current.get("questions") or []):
        raise md.DeskError("Draft does not match the paper (question count).")
    out_qs = []
    for cur, q in zip(current["questions"], qs_in):
        m = q.get("mark")
        if m is not None:
            try:
                m = float(m)
                m = int(m) if m == int(m) else m
            except (TypeError, ValueError):
                m = None
        pages = [int(x) for x in (q.get("pages") or []) if str(x).isdigit()][:60]
        st = q.get("status") if q.get("status") in STATUSES else cur.get("status", "todo")
        out_qs.append({**cur, "mark": m, "tags": [str(x) for x in (q.get("tags") or [])][:15],
                       "note": str(q.get("note") or "")[:1000], "status": st, "pages": pages,
                       "pen": desk_annotate.clean_pen(q.get("pen") if "pen" in q else cur.get("pen"), 999),
                       **{f: _ic(q[f]) if f in q else cur.get(f) for f in ("intro", "conclusion")},
                       "markWhy": " ".join(str(q.get("markWhy") if "markWhy" in q else cur.get("markWhy") or "").split())[:300]})
    total = incoming.get("total")
    if total in ("", None):
        total = None
    else:
        try:
            total = float(total)
            total = int(total) if total == int(total) else total
        except (TypeError, ValueError):
            total = None
    return {**current, "questions": out_qs, "remark": str(incoming.get("remark") or "")[:4000],
            "total": total}


# ── Claude Code headless (Phase 2) ───────────────────────────────────────────

def _claude_exe() -> str | None:
    for name in ("claude", "claude.exe", "claude.cmd"):
        p = shutil.which(name)
        if p:
            return p
    p = Path.home() / ".local" / "bin" / ("claude.exe" if os.name == "nt" else "claude")
    return str(p) if p.exists() else None


def _completes(draft: dict, labels: list[str]) -> bool:
    """True when, after drafting `labels`, every question has a decision and no remark exists yet."""
    if str(draft.get("remark") or "").strip():
        return False
    rest = [q for q in draft.get("questions") or [] if q["label"] not in labels]
    return all(q.get("status") in ("drafted", "approved", "unattempted") for q in rest)


def _ai_prompt(info: dict, draft: dict, sd: Path, labels: list[str], extra: str = "") -> str:
    td = sd.parent
    pages = sorted((sd / "pages").glob("p*.jpg"))
    page_line = (f"Page images: {sd / 'pages'} (p001.jpg … p{len(pages):03d}.jpg)." if pages
                 else f"No page images — read {sd / 'answer.pdf'} with the Read tool, 10–20 pages at a time.")
    which = ", ".join(labels)
    ocr = md._read_json(sd / "ocr.json", {}) or {}
    text_pages = sorted(int(k) for k, v in ocr.items() if k.isdigit() and v.get("textOk"))
    if text_pages:
        page_line += (f" Clean English OCR text exists for pages {text_pages} (pNNN.txt next to the image): "
                      "you may read the .txt for those pages, opening the image if the text looks wrong. "
                      "Read every other page from its image. Never use OCR text for Kannada.")
    return f"""You are drafting marks for a KPSC Mains answer copy. A teacher reviews everything you write.

First read the marking rules: the sections "Hard rules", "Reading a copy" and "Marking guide (UPSC / KPSC Mains standard)" in {SKILL} —
including "How KPSC Mains evaluators mark (mentors' rules)": apply all 9 rules and keep every mark within the caps of rules 3–5.
Question paper: {td / 'qp.pdf'}{' · Model answer (a guide, not the only right answer): ' + str(td / 'model.pdf') if (td / 'model.pdf').exists() else ''}
Task details (questions, max marks, feedbackPoints): {td / 'task.json'}
{_guide_lines(td)}
{page_line}
Student: {draft.get('studentName') or draft.get('student')}{' (LATE submission — do not change marks for that)' if draft.get('late') else ''}

MARK STRICTLY ON QUALITY (owner, 15 Dec 2026): the mark is earned only by what is written, relevant and correct. Count how many of the question's must-have points the answer really covers (from the marking key when there is one) and let that coverage set the mark; a point merely named without explanation earns part credit only. When torn between two marks, give the lower. Never add marks for length, neat handwriting, effort, or for writing a lot that is not asked. A wrong core fact, a missed part of the question, no example or data, or a one-sided answer must each cost marks. Two answers of different quality never get the same mark.

Draft ONLY these questions: {which}.
Write your work by editing ONE file: {sd / 'ai_work.json'} (same format as a draft.json). For each of those questions set
"pages" (page numbers that hold the answer — usually filled already; correct them if wrong), "mark" (whole or half, never above "max"),
"markWhy" (ONE line on how the mark was reached, in the student's language, e.g. "3 of 5 key points; no data; no conclusion"), "tags" (1–4 points copied EXACTLY
from feedbackPoints in task.json), "note" (1–3 specific sentences in the language the student wrote in),
"checks" ({{"demand": "met"|"partly"|"missed", "examples": true|false, "balance": "ok"|"one-sided"}} — the mentors' rules 3–5; the mark must
respect their caps: demand missed → at most 30% of max, no examples → at most half + 0.5, one-sided where both sides are needed → at most half)
and "status": "drafted".
Also add "pen": marks on the student's own pages, like an examiner marking the copy by hand — every mark sits ON the
answer, nothing in a side margin (positions are fractions 0–1 of the page image: x from the left edge, y from the top edge;
for a box, x..x2 and y..y2 enclose the words; look at the image to place each one):
  {{"page": N, "kind": "strong", "x": 0.10, "x2": 0.90, "y": 0.30, "y2": 0.36, "text": "why it impresses, ≤ 12 words"}}
      EXACTLY ONE per attempted answer: the single point that created the best impression (green highlight). Only if
      nothing impresses, leave it out and say so in the note.
  {{"page": N, "kind": "circle", "x": 0.30, "x2": 0.62, "y": 0.40, "y2": 0.44, "text": "the correct fact, ≤ 12 words"}}
      a red ring round WRONG words, with the correction written beside them (x/x2 left out = the whole line at y)
  {{"page": N, "kind": "caret", "x": 0.71, "y": 0.52, "text": "what to add, ≤ 12 words"}}
      ^ at the place in the answer where a missing point belongs (y = bottom of that line; x left out = end of the line)
  {{"page": N, "kind": "tick", "y": 0.42, "text": "good: names Article 262"}}  beside a correct, relevant point (1–4 per answer)
  More examiner marks (all red; notes at most 6 words):
  {{"page": N, "kind": "underline", "x": 0.2, "x2": 0.6, "y": 0.40, "y2": 0.43, "text": "key term"}}  under good words / key terms
  {{"page": N, "kind": "wavy", "x": 0.2, "x2": 0.6, "y": 0.40, "y2": 0.43, "text": "vague"}}  under vague / unsupported words ("how?", "give data")
  {{"page": N, "kind": "strike", "x": 0.3, "x2": 0.4, "y": 0.40, "y2": 0.43, "text": "1956"}}  through a wrong word / figure; text = the correct one
  {{"page": N, "kind": "bracket", "y": 0.60, "y2": 0.75, "text": "not asked"}}  a "[" at the left of an irrelevant / padded passage
  {{"page": N, "kind": "query", "x": 0.7, "y": 0.50, "text": "source?"}}  a "?" with the doubt ("which year?")
  {{"page": N, "kind": "note", "x": 0.6, "y": 0.90, "text": "no conclusion"}}  a short note at the spot ("Eg?", "Data?", "Art.?", "good intro", "add way forward")
  {{"page": N, "kind": "arrow", "x": 0.3, "y": 0.40, "x2": 0.5, "y2": 0.60, "text": "link these"}}  joins two points that belong together
EVERY mark carries "text": WHY it is there, 2–12 words, never empty — ticks and underlines too — so the student understands it.
Mark like a real examiner with a red pen: read the answer line by line and mark as much as you can — AT LEAST 6 marks on EVERY attempted answer, however short (owner, 15 Dec 2026); aim for 10–15 on a 10-mark answer and 15–25 on a 15- or 20-mark answer (up to 30); every wrong fact, vague line, missing point, unsupported claim and good point gets its own mark; always one note on the introduction and one on the conclusion.
Spread them over every page of the answer. Do not use the old kinds (cross, end). Only use the pages of that answer; do not mark printed text.
The marks circle is added automatically.
Per attempted question also write:
  "intro": {{"theirs": "one line on what the student's introduction did", "better": "a model 2–3 line introduction for THIS question"}}
  "conclusion": {{"theirs": "one line on what the student's conclusion did", "better": "a model 2–3 line conclusion for THIS question"}}
  (no introduction / conclusion written → say so in "theirs"), and optionally "missed": [main points missing from the answer]
  and "add": [additions for the WHOLE answer that have no place on the page — never repeat a caret here].
Everything you write for an answer (note, pen texts, intro, conclusion, missed, add) is in the language the student wrote in
(a Kannada answer → Kannada); set "lang": "kn" or "en" for each question.
If the student did not attempt it: "mark": null, "status": "unattempted". If part is unreadable, say so in the note and mark only what you can read.
{'Also write "remark" (2–4 sentences for the whole copy, using every question in the file: main strength + the one or two things that would raise the score most).' if _completes(draft, labels) else 'Do not change "remark".'}
Do not change any other question, do not edit any other file, do not run commands, do not save or return anything.
When done, reply with one short line per question: label, mark / max.{(chr(10) + chr(10) + extra) if extra else ""}"""


def _guide_lines(td: Path) -> str:
    lines = []
    if (td / "key.json").exists():
        lines.append(f"Marking key from the Topper IAS KPSC notes: {td / 'key.json'} — read the entry for each question you draft "
                     "and follow the section \"Marking key and teacher corrections\" in the skill file.")
    if (td / "key_kn.json").exists():
        lines.append(f"The same key in Kannada: {td / 'key_kn.json'} — for an answer written in Kannada, take the Kannada words "
                     "of the note, missed points and what to add from it; do not translate the English key yourself.")
    if (td / "calib.json").exists():
        lines.append(f"Teacher corrections on earlier copies of this task: {td / 'calib.json'} — learn how strict the teachers are; never copy another student's marks.")
    return chr(10).join(lines)


def _merge_ai(c: str, t: str, s: str, labels: list[str], whole: bool) -> list[str]:
    sd = _student_dir(c, t, s)
    work = md._read_json(sd / "ai_work.json") or {}
    dp = sd / "draft.json"
    live = md._read_json(dp)
    info = md._read_json(md._task_dir(c, t) / "task.json")
    wq = {q.get("label"): q for q in (work.get("questions") or [])}
    changed = []
    for q in live["questions"]:
        if q["label"] not in labels or q.get("status") == "approved":
            continue
        n = wq.get(q["label"])
        if not n or (n.get("mark") is None and n.get("status") != "unattempted" and not n.get("note")):
            continue
        cand = {**q, "mark": n.get("mark"), "tags": list(n.get("tags") or []), "note": str(n.get("note") or ""),
                "pages": [int(x) for x in (n.get("pages") or []) if isinstance(x, (int, float))],
                "pen": desk_annotate.clean_pen(n.get("pen"), 999),
                "status": "unattempted" if n.get("status") == "unattempted" else "drafted",
                **({"checks": n["checks"]} if isinstance(n.get("checks"), dict) else {}),
                "intro": _ic(n.get("intro")), "conclusion": _ic(n.get("conclusion")),
                "markWhy": " ".join(str(n.get("markWhy") or "").split())[:300],
                "missed": _strs(n.get("missed")), "add": _strs(n.get("add")),
                **({"lang": n["lang"]} if n.get("lang") in ("en", "kn") else {}),
                "ai": True,
                "aiDraft": {"mark": n.get("mark"), "tags": list(n.get("tags") or []), "note": str(n.get("note") or "")}}
        q.update(cand)
        changed.append(q["label"])
    if str(work.get("remark") or "").strip() and not str(live.get("remark") or "").strip():
        live["remark"] = str(work["remark"]).strip()
    md._write_json(dp, live)
    probs, _ = md.validate_draft(live, info, require_all=False)
    return changed if not probs else changed + [f"(check: {p})" for p in probs]


def _run_ai(job_id: str, c: str, t: str, s: str, labels: list[str], whole: bool, extra: str = "") -> None:
    job = _jobs[job_id]
    key = f"{c}/{t}/{s}"
    sd = _student_dir(c, t, s)
    try:
        info = md._read_json(md._task_dir(c, t) / "task.json")
        draft = md._read_json(sd / "draft.json")
        md._write_json(sd / "ai_work.json", draft)
        exe = _claude_exe()
        cmd = [exe, "-p", _ai_prompt(info, draft, sd, labels, extra),
               "--permission-mode", "acceptEdits",
               "--allowedTools", "Read", "Edit",
               "--disallowedTools", "Bash", "Write", "WebFetch", "WebSearch", "Task", "NotebookEdit",
               "--add-dir", str(sd.parent), "--add-dir", str(HERE),
               "--output-format", "text"]
        job["state"] = "running"
        p = subprocess.run(cmd, cwd=str(sd), capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=1800,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        job["log"] = (p.stdout or "").strip()[-3000:] + (("\n" + p.stderr.strip()[-1500:]) if p.returncode else "")
        if p.returncode != 0:
            job["state"] = "error"
            low = job["log"].lower()
            job["error"] = ("Claude usage limit reached — try later." if "limit" in low
                            else "Not signed in to Claude Code — open Claude Code once and sign in." if "login" in low or "auth" in low
                            else "Claude stopped with an error (see details).")
            return
        job["changed"] = _merge_ai(c, t, s, labels, whole)
        try:  # the teacher checks Claude's work in the DRAFT report PDF
            md.build_report(c, t, s, final=False)
            job["report"] = True
        except Exception as e:  # noqa: BLE001
            job["reportError"] = str(e)
        job["state"] = "done"
    except subprocess.TimeoutExpired:
        job.update(state="error", error="Claude took longer than 30 minutes and was stopped.")
    except Exception as e:  # noqa: BLE001
        job.update(state="error", error=str(e))
    finally:
        with _lock:
            _busy.pop(key, None)
        job["finished"] = time.time()


# ── Bulk evaluate (v1.6.0) ───────────────────────────────────────────────────
# Pick many copies → each is taken, downloaded and drafted by Claude (the same
# headless run as "Draft with Claude"), N at a time → automatic checks, up to
# MAX_RETRIES re-drafts of the questions that failed → "drafted" or "flagged".
# The teacher opens each copy, then approves it; only fully approved copies
# with an overall remark can be sent (send_copy enforces that again).
# Every state change is copied to the server (/mains/draft) so the admin and the
# web tab see progress; that copy is best effort and never blocks marking.

BULK_MAX_CONC = 3
MAX_RETRIES = 2
LIVE_STATES = ("queued", "opening", "drafting", "retrying", "sending", "error", "paused")
_bulk: dict[str, dict] = {}       # "c/t" -> {"rows": {s: row}, "pending": [s], "running": int, "conc": int}
_sync_state: dict[str, str] = {}  # "c/t" -> "" (ok) | why the server copy is unavailable


def _bulk_checks(draft: dict, info: dict) -> tuple[list[str], list[str]]:
    """(problems, labels worth re-drafting). A missing overall remark is a problem
    for the teacher, not a reason to re-run Claude."""
    problems, _ = md.validate_draft(draft, info, require_all=True)
    qs_ = draft.get("questions") or []
    by_label = {q["label"]: q for q in qs_}
    retry: list[str] = []
    for q in qs_:
        st, lab = q.get("status"), q["label"]
        if st in ("approved", "unattempted"):
            continue
        if st == "todo" or q.get("mark") is None:
            retry.append(lab)
            continue
        if not str(q.get("note") or "").strip():
            problems.append(f"{lab}: no feedback note.")
            retry.append(lab)
        if not [x for x in (q.get("tags") or []) if str(x).strip()]:
            problems.append(f"{lab}: no feedback point ticked.")
            retry.append(lab)
    for p in problems:  # mark range / half marks / unknown feedback points
        q = by_label.get(p.split(":", 1)[0])
        if q and q.get("status") not in ("approved", "unattempted"):
            retry.append(q["label"])
    if not str(draft.get("remark") or "").strip():
        problems.append("No overall remark yet (write it before sending).")
    return list(dict.fromkeys(problems)), list(dict.fromkeys(retry))


def _draft_state(draft: dict, info: dict) -> tuple[str, list[str]]:
    if draft.get("state") == "returned":
        return "returned", []
    problems, retry = _bulk_checks(draft, info)
    if not md.not_approved(draft):
        return "approved", problems
    if any(q.get("status") == "todo" for q in draft.get("questions") or []):
        return "drafting", problems
    return ("flagged" if retry else "drafted"), problems


def _sync(c: str, t: str, s: str, state: str | None = None) -> None:
    """Copy the local draft to the server (best effort)."""
    try:
        info, draft, _ = md._load(c, t, s)
        st, problems = _draft_state(draft, info)
        payload = {
            "courseId": c, "taskId": t, "student": s, "action": "save", "engine": "plugin",
            "state": state or st, "problems": problems[:20],
            "draft": {"questions": [{**{k: q.get(k) for k in ("label", "mark", "tags", "note", "status", "pages")},
                                     "ai": q.get("aiDraft")}
                                    for q in draft.get("questions") or []],
                      "remark": draft.get("remark") or "", "total": draft.get("total")},
        }
        md._worker_json("/mains/draft", payload)
        _sync_state[f"{c}/{t}"] = ""
    except Exception as e:  # noqa: BLE001 — the server copy must never stop marking
        msg = str(e)
        _sync_state[f"{c}/{t}"] = ("The server copy of drafts is not switched on yet (drafts stay on this PC)."
                                   if "not found" in msg.lower() or "404" in msg
                                   else f"Server copy failed: {msg[:160]}")


def _sync_bg(c: str, t: str, s: str, state: str | None = None) -> None:
    threading.Thread(target=_sync, args=(c, t, s, state), daemon=True).start()


def _ai_once(c: str, t: str, s: str, labels: list[str], extra: str = "") -> dict:
    key = f"{c}/{t}/{s}"
    with _lock:
        if key in _busy:
            raise md.DeskError("Claude is already drafting this copy (marking screen).")
        jid = uuid.uuid4().hex[:12]
        _jobs[jid] = {"id": jid, "state": "starting", "labels": labels, "key": key, "started": time.time(), "bulk": True}
        _busy[key] = jid
    _run_ai(jid, c, t, s, labels, False, extra)
    return _jobs[jid]


def _bulk_one(bk: str, c: str, t: str, s: str) -> None:
    B = _bulk[bk]
    row = B["rows"][s]
    row.update(state="opening", error=None, problems=[], retries=0, started=time.time())
    try:
        info = B["info"]  # task files are refreshed once per Start, never by two threads at once
        got = md._fetch_one(c, t, s, B["me"], info, claim=True)
        row["name"] = got.get("name") or row.get("name")
        _, draft, _ = md._load(c, t, s)
        labels = [q["label"] for q in draft["questions"] if q.get("status") == "todo"]
        if labels:
            row["state"] = "drafting"
            _sync(c, t, s, "drafting")
            job = _ai_once(c, t, s, labels)
            if job.get("state") == "error":
                raise md.DeskError(job.get("error") or "Claude stopped with an error.")
        for attempt in range(1, MAX_RETRIES + 1):
            info, draft, _ = md._load(c, t, s)
            problems, retry = _bulk_checks(draft, info)
            if not retry:
                break
            row.update(state="retrying", retries=attempt, problems=problems)
            hint = ("An earlier draft of these questions failed the automatic checks:\n- "
                    + "\n- ".join(p for p in problems if p.split(":", 1)[0] in retry)
                    + "\nFix exactly these points: a mark (whole or half, 0 to max) unless the question was not "
                      "attempted, 1–4 feedback points copied exactly from feedbackPoints, a specific note, and \"checks\" "
                      "{demand, examples, balance} with the mark within the caps of the mentors' rules 3–5.")
            job = _ai_once(c, t, s, retry, hint)
            if job.get("state") == "error":
                raise md.DeskError(job.get("error") or "Claude stopped with an error.")
        info, draft, _ = md._load(c, t, s)
        st, problems = _draft_state(draft, info)
        row.update(state=st, problems=problems)
        _sync(c, t, s)
    except Exception as e:  # noqa: BLE001
        msg = str(e)
        row.update(state="error", error=msg)
        if "usage limit" in msg.lower():  # stop the queue; the rest waits for the teacher
            with _lock:
                for p in B["pending"]:
                    B["rows"][p].update(state="paused", error="Claude usage limit reached — press Draft again later.")
                B["pending"].clear()
    finally:
        row["finished"] = time.time()
        with _lock:
            B["running"] -= 1
        _bulk_pump(bk)


def _bulk_pump(bk: str) -> None:
    B = _bulk[bk]
    c, t = bk.split("/")
    while True:
        with _lock:
            if not B["pending"] or B["running"] >= B["conc"]:
                return
            s = B["pending"].pop(0)
            B["running"] += 1
        threading.Thread(target=_bulk_one, args=(bk, c, t, s), daemon=True).start()


def _bulk_status(c: str, t: str) -> dict:
    bk = f"{c}/{t}"
    B = _bulk.get(bk) or {"rows": {}, "pending": [], "running": 0, "conc": 0}
    td = md._task_dir(c, t)
    info = md._read_json(td / "task.json")
    rows: dict[str, dict] = {}
    for sd in (td.iterdir() if td.exists() else []):
        d = md._read_json(sd / "draft.json") if sd.is_dir() else None
        if not d or not info:
            continue
        st, problems = _draft_state(d, info)
        if d.get("state") == "released":
            st = "released"
        qs_ = d.get("questions") or []
        p = md.validate_draft(d, info, require_all=False)[1]
        rows[sd.name] = {"student": sd.name, "name": d.get("studentName") or sd.name, "state": st,
                         "problems": problems, "total": p["total"], "sum": p["_sum"], "maxMarks": info.get("maxMarks"),
                         "questions": len(qs_), "decided": len(qs_) - len(md.not_approved(d)),
                         "viewed": bool(d.get("viewedAt")), "remark": bool(str(d.get("remark") or "").strip()),
                         "late": bool(d.get("late"))}
    for s, r in list(B["rows"].items()):
        if r.get("state") in LIVE_STATES or s not in rows:
            base = rows.get(s, {"student": s, "name": r.get("name") or s, "problems": [], "questions": 0, "decided": 0})
            rows[s] = {**base, "state": r.get("state"), "error": r.get("error"), "retries": r.get("retries", 0),
                       "problems": r.get("problems") or base.get("problems") or []}
    return {"rows": list(rows.values()), "running": B["running"], "pending": len(B["pending"]),
            "conc": B["conc"] or 2, "maxConc": BULK_MAX_CONC, "claude": bool(_claude_exe()),
            "sync": _sync_state.get(bk)}


def _bulk_send(bk: str, c: str, t: str, students: list[str]) -> None:
    B = _bulk[bk]
    for s in students:
        row = B["rows"].setdefault(s, {"student": s})
        row.update(state="sending", error=None)
        try:
            md.send_copy(c, t, s)
            row["state"] = "returned"
            _sync(c, t, s, "returned")
        except Exception as e:  # noqa: BLE001
            row.update(state="error", error=str(e))


def _bulk_get(c: str, t: str) -> dict:
    bk = f"{c}/{t}"
    with _lock:
        if bk not in _bulk:
            _bulk[bk] = {"rows": {}, "pending": [], "running": 0, "conc": 2, "me": None}
        return _bulk[bk]


# ── HTTP ─────────────────────────────────────────────────────────────────────

class H(BaseHTTPRequestHandler):
    server_version = "MainsDesk/1"

    def log_message(self, *a):  # quiet
        pass

    # -- plumbing
    def _send(self, code: int, body: bytes, ctype: str, extra: dict | None = None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, code=200):
        self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    def _ok_origin(self) -> bool:
        host = (self.headers.get("Host") or "").split(":")[0]
        if host not in ("127.0.0.1", "localhost"):
            return False
        q = parse_qs(urlparse(self.path).query)
        tok = self.headers.get("X-Desk-Token") or (q.get("t") or [""])[0]
        return secrets.compare_digest(tok, TOKEN)

    def _body(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        if n > 2_000_000:
            raise md.DeskError("Request too large")
        return json.loads(self.rfile.read(n) or b"{}")

    def _file(self, path: Path, ctype: str):
        if not path.exists():
            return self._json({"error": "File not found"}, 404)
        self._send(200, path.read_bytes(), ctype)

    # -- routes
    def do_GET(self):
        u = urlparse(self.path)
        if u.path == "/":
            host = (self.headers.get("Host") or "").split(":")[0]
            if host not in ("127.0.0.1", "localhost"):
                return self._send(403, b"Forbidden", "text/plain")
            return self._send(200, HTML.read_bytes(), "text/html; charset=utf-8",
                              {"Content-Security-Policy": "default-src 'self'; img-src 'self' data:; "
                               "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
                               "font-src https://fonts.gstatic.com; script-src 'self' 'unsafe-inline'; "
                               "frame-src 'self'; object-src 'self'"})
        if not self._ok_origin():
            return self._json({"error": "Forbidden"}, 403)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        try:
            if u.path == "/api/me":
                me = md._me()
                return self._json({**me, "deskFolder": str(md.DESK), "claude": bool(_claude_exe())})
            if u.path == "/api/courses":
                me = md._me()
                return self._json([{"courseId": c["_id"], "title": c.get("title", "")}
                                   for c in md._evaluable_courses(me)])
            if u.path == "/api/tasks":
                (c,) = _ids(q, "course")
                me = md._me()
                rows = []
                for t in md._tasks(c, me):
                    try:
                        subs = md.fs_list(md._sub_path(c, t["_id"]))
                    except md.DeskError:
                        subs = []
                    st = {"submitted": 0, "claimed": 0, "mine": 0, "returned": 0}
                    for s in subs:
                        k = s.get("status", "submitted")
                        st[k] = st.get(k, 0) + 1
                        if k == "claimed" and s.get("evaluatorId") == me["uid"]:
                            st["mine"] += 1
                    rows.append({"taskId": t["_id"], "title": t.get("title", ""), "kind": t.get("kind", ""),
                                 "opensAt": t.get("opensAt"), "questions": len(t.get("questions") or []),
                                 "maxMarks": t.get("maxMarks"), "uploaded": len(subs),
                                 "waiting": st["submitted"], "mine": st["mine"],
                                 "others": st["claimed"] - st["mine"], "returned": st["returned"]})
                rows.sort(key=lambda r: r["opensAt"] or "", reverse=True)
                return self._json(rows)
            if u.path == "/api/queue":
                c, t = _ids(q, "course", "task")
                return self._json(md._queue(c, t, md._me(), True))
            if u.path == "/api/copy":
                c, t, s = _ids(q, "course", "task", "student")
                return self._json(_copy_state(c, t, s))
            if u.path == "/api/mtime":
                c, t, s = _ids(q, "course", "task", "student")
                dp = _student_dir(c, t, s) / "draft.json"
                return self._json({"mtime": dp.stat().st_mtime if dp.exists() else 0,
                                   "aiJob": _busy.get(f"{c}/{t}/{s}")})
            if u.path == "/api/page":
                c, t, s = _ids(q, "course", "task", "student")
                n = int(q.get("n", "1"))
                return self._file(_student_dir(c, t, s) / "pages" / f"p{n:03d}.jpg", "image/jpeg")
            if u.path == "/api/pdf":
                c, t = _ids(q, "course", "task")
                which = q.get("which")
                td = md._task_dir(c, t)
                if which in ("qp", "model"):
                    return self._file(td / f"{which}.pdf", "application/pdf")
                if which == "answer":
                    (s,) = _ids(q, "student")
                    return self._file(td / s / "answer.pdf", "application/pdf")
                return self._json({"error": "Bad file"}, 400)
            if u.path == "/api/asset":
                name = q.get("name", "")
                if name not in ("logo.png",):
                    return self._json({"error": "Not found"}, 404)
                return self._file(HERE / "assets" / name, "image/png")
            if u.path == "/api/reportpdf":
                c, t, s = _ids(q, "course", "task", "student")
                sd = _student_dir(c, t, s)
                kind = "_evaluation.pdf" if q.get("final") == "1" else "_evaluation_DRAFT.pdf"
                hits = sorted(sd.glob("*" + kind), key=lambda f: f.stat().st_mtime, reverse=True)
                if not hits:
                    return self._json({"error": "No report yet — press Preview report."}, 404)
                return self._file(hits[0], "application/pdf")
            if u.path == "/api/markedpage":
                c, t, s = _ids(q, "course", "task", "student")
                n = int(q.get("n", "1"))
                draft = md._read_json(_student_dir(c, t, s) / "draft.json") or {}
                return self._send(200, desk_annotate.marked_jpeg(_student_dir(c, t, s), draft, n), "image/jpeg")
            if u.path == "/api/job":
                job = _jobs.get(q.get("id", ""))
                return self._json(job or {"state": "unknown"})
            if u.path == "/api/bulk/status":
                c, t = _ids(q, "course", "task")
                return self._json(_bulk_status(c, t))
            if u.path == "/api/drafts":
                rows = []
                for dp, d in md._local_drafts():
                    qs = d.get("questions") or []
                    rows.append({"course": d.get("courseId"), "task": d.get("taskId"), "student": d.get("student"),
                                 "name": d.get("studentName"), "state": d.get("state"),
                                 "done": sum(1 for x in qs if x.get("status") in ("drafted", "approved", "unattempted")),
                                 "approved": sum(1 for x in qs if x.get("status") in ("approved", "unattempted")),
                                 "questions": len(qs)})
                return self._json(rows)
            return self._json({"error": "Not found"}, 404)
        except md.DeskError as e:
            return self._json({"error": str(e)}, 400)
        except Exception as e:  # noqa: BLE001
            return self._json({"error": f"{type(e).__name__}: {e}"}, 500)

    def do_POST(self):
        if not self._ok_origin():
            return self._json({"error": "Forbidden"}, 403)
        u = urlparse(self.path)
        try:
            b = self._body()
            if u.path == "/api/open":
                c, t, s = _ids(b, "course", "task", "student")
                me = md._me()
                info = md._ensure_task_files(c, t)
                md._fetch_one(c, t, s, me, info, claim=True)
                return self._json(_copy_state(c, t, s))
            if u.path == "/api/draft":
                c, t, s = _ids(b, "course", "task", "student")
                dp = _student_dir(c, t, s) / "draft.json"
                cur = md._read_json(dp)
                info = md._read_json(md._task_dir(c, t) / "task.json")
                if not cur or not info:
                    raise md.DeskError("This copy is not on this PC.")
                if b.get("baseMtime") and abs(dp.stat().st_mtime - float(b["baseMtime"])) > 1e-6:
                    return self._json({"error": "The draft changed on disk (Claude or another window). "
                                                "Reload to see it.", "conflict": True}, 409)
                new = _clean_draft(b.get("draft") or {}, cur, info)
                md._write_json(dp, new)
                _sync_bg(c, t, s)
                probs, p = md.validate_draft(new, info, require_all=False)
                return self._json({"ok": True, "mtime": dp.stat().st_mtime, "problems": probs,
                                   "total": p["total"], "sum": p["_sum"]})
            if u.path == "/api/report":
                c, t, s = _ids(b, "course", "task", "student")
                pdf, probs = md.build_report(c, t, s, final=False)
                _, draft, _ = md._load(c, t, s)
                return self._json({"ok": True, "problems": probs, "notApproved": md.not_approved(draft)})
            if u.path == "/api/send" or (u.path == "/api/save" and b.get("return")):
                c, t, s = _ids(b, "course", "task", "student")
                res = md.send_copy(c, t, s)
                _sync_bg(c, t, s, "returned")
                return self._json(res)
            if u.path == "/api/bulk/start":
                c, t = _ids(b, "course", "task")
                if not _claude_exe():
                    raise md.DeskError("Claude Code was not found on this PC.")
                students = [str(x) for x in (b.get("students") or [])][:200]
                if not students or not all(ID_RE.match(x) for x in students):
                    raise md.DeskError("Pick at least one copy.")
                B = _bulk_get(c, t)
                if B.get("me") is None:
                    B["me"] = md._me()
                if not B["running"]:  # nothing in flight → safe to refresh paper, key and corrections
                    B["info"] = md._ensure_task_files(c, t)
                elif not B.get("info"):
                    raise md.DeskError("Still starting — try again in a moment.")
                try:
                    B["conc"] = max(1, min(BULK_MAX_CONC, int(b.get("conc") or B["conc"] or 2)))
                except (TypeError, ValueError):
                    B["conc"] = 2
                added = 0
                with _lock:
                    for x in students:
                        r = B["rows"].get(x)
                        if (r and r.get("state") in ("queued", "opening", "drafting", "retrying", "sending")) or f"{c}/{t}/{x}" in _busy:
                            continue
                        B["rows"][x] = {"student": x, "state": "queued", "name": (r or {}).get("name")}
                        B["pending"].append(x)
                        added += 1
                _bulk_pump(f"{c}/{t}")
                return self._json({"ok": True, "added": added, **_bulk_status(c, t)})
            if u.path == "/api/bulk/stop":
                c, t = _ids(b, "course", "task")
                B = _bulk_get(c, t)
                with _lock:
                    for x in B["pending"]:
                        B["rows"][x].update(state="paused", error="Stopped before drafting.")
                    n = len(B["pending"])
                    B["pending"].clear()
                return self._json({"ok": True, "stopped": n})
            if u.path == "/api/bulk/approve":
                c, t, s = _ids(b, "course", "task", "student")
                if f"{c}/{t}/{s}" in _busy:
                    raise md.DeskError("Claude is still drafting this copy.")
                info, draft, dp = md._load(c, t, s)
                if not draft.get("viewedAt"):
                    raise md.DeskError("Open the copy and check Claude's marks before approving it.")
                if any(q.get("status") == "todo" for q in draft["questions"]):
                    raise md.DeskError("Some questions are not drafted yet — open the copy and finish them.")
                problems, retry = _bulk_checks(draft, info)
                if retry:
                    raise md.DeskError("Fix these in the copy first:\n- " + "\n- ".join(
                        x for x in problems if not x.startswith("No overall remark")))
                for qq in draft["questions"]:
                    if qq.get("status") == "drafted":
                        qq["status"] = "approved"
                md._write_json(dp, draft)
                _sync_bg(c, t, s, "approved")
                return self._json({"ok": True, "remark": bool(str(draft.get("remark") or "").strip())})
            if u.path == "/api/bulk/send":
                c, t = _ids(b, "course", "task")
                students = [str(x) for x in (b.get("students") or [])][:200]
                if not students or not all(ID_RE.match(x) for x in students):
                    raise md.DeskError("Pick at least one approved copy.")
                ready = []
                for x in students:
                    _info, d, _ = md._load(c, t, x)
                    if md.not_approved(d) or not str(d.get("remark") or "").strip():
                        raise md.DeskError(f"{d.get('studentName') or x}: not every question is approved, or the "
                                           "overall remark is missing. Nothing was sent.")
                    ready.append(x)
                B = _bulk_get(c, t)
                threading.Thread(target=_bulk_send, args=(f"{c}/{t}", c, t, ready), daemon=True).start()
                return self._json({"ok": True, "sending": len(ready)})
            if u.path == "/api/save":
                c, t, s = _ids(b, "course", "task", "student")
                info, draft, dp = md._load(c, t, s)
                probs, p = md.validate_draft(draft, info, require_all=True)
                if probs:
                    return self._json({"error": "Not saved — fix these first:", "problems": probs}, 400)
                p.pop("_sum")
                p["return"] = bool(b.get("return"))
                md._worker_json("/mains/evaluate", p)
                draft["state"] = "returned" if p["return"] else "saved"
                draft["savedAt"] = time.strftime("%Y-%m-%d %H:%M")
                md._write_json(dp, draft)
                return self._json({"ok": True, "returned": p["return"], "total": p["total"],
                                   "maxMarks": info["maxMarks"]})
            if u.path == "/api/release":
                c, t, s = _ids(b, "course", "task", "student")
                md._worker_json("/mains/claim", {"courseId": c, "taskId": t, "student": s, "release": True})
                dp = _student_dir(c, t, s) / "draft.json"
                d = md._read_json(dp)
                if d:
                    d["state"] = "released"
                    md._write_json(dp, d)
                return self._json({"ok": True})
            if u.path == "/api/ai":
                c, t, s = _ids(b, "course", "task", "student")
                if not _claude_exe():
                    raise md.DeskError("Claude Code was not found on this PC. Draft from the chat instead.")
                info, draft, _ = md._load(c, t, s)
                all_labels = [x["label"] for x in draft["questions"]]
                if b.get("label"):
                    if b["label"] not in all_labels:
                        raise md.DeskError("Unknown question")
                    labels = [b["label"]]
                else:
                    labels = [x["label"] for x in draft["questions"] if x.get("status") != "approved"]
                if not labels:
                    raise md.DeskError("Every question is already approved.")
                key = f"{c}/{t}/{s}"
                with _lock:
                    if key in _busy:
                        raise md.DeskError("Claude is already drafting this copy.")
                    jid = uuid.uuid4().hex[:12]
                    _jobs[jid] = {"id": jid, "state": "starting", "labels": labels, "key": key,
                                  "started": time.time()}
                    _busy[key] = jid
                whole = not b.get("label")
                threading.Thread(target=_run_ai, args=(jid, c, t, s, labels, whole), daemon=True).start()
                return self._json(_jobs[jid])
            return self._json({"error": "Not found"}, 404)
        except md.DeskError as e:
            return self._json({"error": str(e)}, 400)
        except Exception as e:  # noqa: BLE001
            return self._json({"error": f"{type(e).__name__}: {e}"}, 500)


def serve(port: int = 0, open_browser: bool = True) -> None:
    md._id_token()  # fail early if not signed in
    httpd = ThreadingHTTPServer(("127.0.0.1", port), H)
    url = f"http://127.0.0.1:{httpd.server_address[1]}/?t={TOKEN}"
    print(json.dumps({"ok": True, "url": url,
                      "message": "Marking screen is running. Keep this window open; press Ctrl+C to stop."}),
          flush=True)
    if open_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
