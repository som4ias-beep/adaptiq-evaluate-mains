#!/usr/bin/env python3
"""
mains_desk.py — Mains Desk Evaluator helper (KPSC Mains course answer copies).

The teacher marks answer copies on their own PC with Claude Code, using THEIR
OWN Claude subscription. This script never calls Claude or any AI API. It only:

  * signs the teacher in to AdaptIQ (their own account, email + password),
  * lists the copies they may evaluate (Firestore, under the live rules),
  * downloads a copy + the question paper through the payments worker
    (/mains/file — the private R2 bucket is never public),
  * claims / releases a copy (/mains/claim — same lock the app uses),
  * saves marks + per-question feedback + remark (/mains/evaluate — the worker
    still checks the claim lock and every question's maximum),
  * optionally uploads a marked PDF (/mains/upload, what=evaluated).

Claude Code (the evaluate-mains skill) reads the page images and writes
draft.json; the teacher approves; this script sends it.

Local data (answer copies are private): ~/AdaptIQ_Desk/
  .session.json                     sign-in (refresh token) — never share it
  prefs.json                        remembered marking mode
  <courseId>/<taskId>/task.json     questions, max marks, feedback points
  <courseId>/<taskId>/qp.pdf        question paper
  <courseId>/<taskId>/<student>/answer.pdf, pages/p001.jpg …, draft.json

Commands (run with -h for details):
  login --email E      whoami      courses      tasks C      queue C T [--all]
  fetch C T S          batch C T --count N      check C T S
  snap C T S          save C T S [--return]    report C T S     send C T S
  release C T S    release-unfinished
  upload-evaluated C T S FILE.pdf   drafts   clean [--returned]
  pref [mode whole|byq|sameq]       install   ui   selftest

Needs Python 3.9+. PyMuPDF (pip install pymupdf) renders the pages to images;
without it Claude reads answer.pdf directly.
"""

from __future__ import annotations

import argparse
import getpass
import json
import os
import shutil
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

# ── Project constants (public values — the same ones the web app ships) ──────
FIREBASE_WEB_API_KEY = "AIzaSyBAgHN95XnBquFE_Zai3emj51_krTpWWBE"
PROJECT_ID = "adaptiq-d81f1"
WORKER_URL = os.environ.get(
    "ADAPTIQ_WORKER_URL", "https://rapid-limit-84b4adaptiq-payments.som4ias.workers.dev"
).rstrip("/")
FS_BASE = f"https://firestore.googleapis.com/v1/projects/{PROJECT_ID}/databases/(default)/documents"

# Same list as kDefaultMainsFeedbackPoints (lib/models/course_models.dart).
DEFAULT_FEEDBACK_POINTS = [
    "Add more points / dimensions",
    "Give examples / case studies",
    "Add data / facts / reports",
    "Better introduction",
    "Better conclusion / way forward",
    "Use a diagram / flowchart / map",
    "Quote articles / acts / committees",
    "Stay within the word limit",
    "Answer what the question asks",
    "Improve structure / sub-headings",
    # added 14 Dec 2026 with the KPSC Mains mentors' rules (same as the worker)
    "Link each point to the question",
    "Give the other side / both views",
]

MODES = {
    "whole": "Whole copy — one student, all questions together, one review",
    "byq": "Question by question — one student, review after each question",
    "sameq": "Same question for all — Q1 for every student in the batch, then Q2 …",
}
LONG_COPY_PAGES = 15  # above this, suggest byq (only a suggestion)

DESK = Path(os.environ.get("ADAPTIQ_DESK_DIR", Path.home() / "AdaptIQ_Desk"))
SESSION = DESK / ".session.json"
PREFS = DESK / "prefs.json"


class DeskError(Exception):
    pass


# ── Small helpers ────────────────────────────────────────────────────────────

def out(obj) -> None:
    """Machine-readable result for Claude (one JSON document on stdout)."""
    print(json.dumps(obj, ensure_ascii=False, indent=2))


def _read_json(p: Path, default=None):
    for attempt in range(8):
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return default
        except PermissionError:  # Windows: a writer is replacing the file this instant
            time.sleep(0.05 * (attempt + 1))
    return json.loads(p.read_text(encoding="utf-8"))


def _write_json(p: Path, obj) -> None:
    """Atomic write. The bulk screen writes from several threads while the page
    reads, so each write gets its own temp file and the replace is retried while
    Windows reports the target as open by a reader."""
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f"{p.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
    for attempt in range(10):
        try:
            os.replace(tmp, p)
            return
        except PermissionError:
            time.sleep(0.05 * (attempt + 1))
    os.replace(tmp, p)


def _http(method: str, url: str, *, body: bytes | None = None, headers: dict | None = None,
          timeout: int = 120) -> tuple[int, bytes, dict]:
    req = urllib.request.Request(url, data=body, method=method, headers=headers or {})
    req.add_header("User-Agent", "adaptiq-mains-desk/1")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read(), dict(r.headers)
    except urllib.error.HTTPError as e:
        return e.code, e.read(), dict(e.headers or {})


def _err_text(raw: bytes, code: int) -> str:
    try:
        j = json.loads(raw.decode("utf-8"))
        if isinstance(j, dict):
            if isinstance(j.get("error"), str):
                return j["error"]
            if isinstance(j.get("error"), dict):
                return j["error"].get("message") or str(j["error"])
        if isinstance(j, list) and j and isinstance(j[0], dict) and "error" in j[0]:
            return j[0]["error"].get("message", str(j[0]["error"]))
    except Exception:
        pass
    return f"Server error ({code})"


# ── Sign-in (Firebase Auth REST, the teacher's own account) ──────────────────

def cmd_login(a) -> None:
    email = a.email.strip()
    pw = os.environ.get("ADAPTIQ_DESK_PASSWORD")
    if not pw:
        if not sys.stdin.isatty():
            raise DeskError(
                "Run the login yourself in a normal terminal window (it asks for your password "
                "without showing it):\n  python mains_desk.py login --email " + email)
        pw = getpass.getpass("AdaptIQ password: ")
    code, raw, _ = _http(
        "POST",
        f"https://identitytoolkit.googleapis.com/v1/accounts:signInWithPassword?key={FIREBASE_WEB_API_KEY}",
        body=json.dumps({"email": email, "password": pw, "returnSecureToken": True}).encode(),
        headers={"Content-Type": "application/json"},
    )
    if code != 200:
        msg = _err_text(raw, code)
        if "INVALID_LOGIN_CREDENTIALS" in msg or "INVALID_PASSWORD" in msg or "EMAIL_NOT_FOUND" in msg:
            msg = ("Wrong email or password. If you sign in to AdaptIQ with Google, this account "
                   "has no password yet — ask the admin.")
        raise DeskError(msg)
    j = json.loads(raw)
    _write_json(SESSION, {
        "email": email, "uid": j["localId"], "refreshToken": j["refreshToken"],
        "idToken": j["idToken"], "expiresAt": time.time() + int(j.get("expiresIn", 3600)) - 120,
    })
    me = _me()
    out({"ok": True, "signedInAs": me["name"] or email, "uid": me["uid"], "role": me["role"],
         "deskFolder": str(DESK)})


def _id_token() -> tuple[str, str]:
    s = _read_json(SESSION)
    if not s:
        raise DeskError("Not signed in. Run in a terminal: python mains_desk.py login --email you@example.com")
    if time.time() < s.get("expiresAt", 0):
        return s["idToken"], s["uid"]
    code, raw, _ = _http(
        "POST", f"https://securetoken.googleapis.com/v1/token?key={FIREBASE_WEB_API_KEY}",
        body=urllib.parse.urlencode({"grant_type": "refresh_token",
                                     "refresh_token": s["refreshToken"]}).encode(),
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    if code != 200:
        raise DeskError("Your sign-in has expired. Run login again in a terminal.")
    j = json.loads(raw)
    s.update(idToken=j["id_token"], refreshToken=j["refresh_token"],
             expiresAt=time.time() + int(j.get("expires_in", 3600)) - 120)
    _write_json(SESSION, s)
    return s["idToken"], s["uid"]


# ── Firestore REST (reads only — every write goes through the worker) ────────

def _dec(v):
    if not isinstance(v, dict):
        return v
    if "nullValue" in v:
        return None
    if "booleanValue" in v:
        return v["booleanValue"]
    if "integerValue" in v:
        return int(v["integerValue"])
    if "doubleValue" in v:
        return float(v["doubleValue"])
    if "stringValue" in v:
        return v["stringValue"]
    if "timestampValue" in v:
        return v["timestampValue"]
    if "arrayValue" in v:
        return [_dec(x) for x in v["arrayValue"].get("values", [])]
    if "mapValue" in v:
        return {k: _dec(x) for k, x in v["mapValue"].get("fields", {}).items()}
    if "referenceValue" in v:
        return v["referenceValue"]
    return None


def _doc(d: dict) -> dict:
    data = {k: _dec(x) for k, x in d.get("fields", {}).items()}
    data["_id"] = d["name"].rsplit("/", 1)[-1]
    return data


def fs_get(path: str) -> dict | None:
    tok, _ = _id_token()
    code, raw, _ = _http("GET", f"{FS_BASE}/{path}", headers={"Authorization": f"Bearer {tok}"})
    if code == 404:
        return None
    if code != 200:
        raise DeskError(f"Could not read {path}: {_err_text(raw, code)}")
    return _doc(json.loads(raw))


def fs_list(path: str) -> list[dict]:
    tok, _ = _id_token()
    docs, page = [], None
    while True:
        q = {"pageSize": "300"}
        if page:
            q["pageToken"] = page
        code, raw, _ = _http("GET", f"{FS_BASE}/{path}?{urllib.parse.urlencode(q)}",
                             headers={"Authorization": f"Bearer {tok}"})
        if code != 200:
            raise DeskError(f"Could not list {path}: {_err_text(raw, code)}")
        j = json.loads(raw)
        docs += [_doc(d) for d in j.get("documents", [])]
        page = j.get("nextPageToken")
        if not page:
            return docs


def fs_query(parent: str, collection: str, field: str, op: str, value) -> list[dict]:
    tok, _ = _id_token()
    enc = {"stringValue": value} if isinstance(value, str) else {"booleanValue": value}
    body = {"structuredQuery": {"from": [{"collectionId": collection}],
                                "where": {"fieldFilter": {"field": {"fieldPath": field},
                                                          "op": op, "value": enc}}}}
    url = f"{FS_BASE}/{parent}:runQuery" if parent else f"{FS_BASE}:runQuery"
    code, raw, _ = _http("POST", url, body=json.dumps(body).encode(),
                         headers={"Authorization": f"Bearer {tok}", "Content-Type": "application/json"})
    if code != 200:
        raise DeskError(f"Query on {collection} failed: {_err_text(raw, code)}")
    return [_doc(r["document"]) for r in json.loads(raw) if "document" in r]


def _me() -> dict:
    _, uid = _id_token()
    u = fs_get(f"users/{uid}") or {}
    return {"uid": uid, "name": u.get("name") or "", "role": u.get("role") or ""}


def _sub_path(c: str, t: str, s: str | None = None) -> str:
    p = f"store_courses/{c}/mains_tasks/{t}/mains_submissions"
    return f"{p}/{s}" if s else p


# ── Worker calls ─────────────────────────────────────────────────────────────

def _worker_json(path: str, payload: dict) -> dict:
    tok, _ = _id_token()
    code, raw, _ = _http("POST", WORKER_URL + path, body=json.dumps(payload).encode(),
                         headers={"Authorization": f"Bearer {tok}", "Content-Type": "application/json"},
                         timeout=180)
    if code != 200:
        raise DeskError(_err_text(raw, code))
    return json.loads(raw) if raw else {}


def _worker_pdf(c: str, t: str, what: str, student: str | None = None) -> bytes:
    raw = _worker_file(c, t, what, student)
    if not raw.startswith(b"%PDF"):
        raise DeskError("The server did not send a PDF.")
    return raw


def _worker_file(c: str, t: str, what: str, student: str | None = None) -> bytes:
    tok, _ = _id_token()
    payload = {"courseId": c, "taskId": t, "what": what}
    if student:
        payload["student"] = student
    code, raw, _ = _http("POST", WORKER_URL + "/mains/file", body=json.dumps(payload).encode(),
                         headers={"Authorization": f"Bearer {tok}", "Content-Type": "application/json"},
                         timeout=300)
    if code != 200:
        raise DeskError(_err_text(raw, code))
    return raw


# ── Course / task / queue discovery ──────────────────────────────────────────

def _evaluable_courses(me: dict) -> list[dict]:
    courses = fs_query("", "store_courses", "status", "EQUAL", "published")
    sa = me["role"] == "superAdmin"
    res = []
    for c in courses:
        if sa or me["uid"] in (c.get("evaluators") or []):
            res.append(c)
            continue
        try:  # per-task evaluator only
            if fs_query(f"store_courses/{c['_id']}", "mains_tasks", "evaluators", "ARRAY_CONTAINS", me["uid"]):
                res.append(c)
        except DeskError:
            pass
    return res


def _tasks(c: str, me: dict) -> list[dict]:
    try:
        ts = fs_list(f"store_courses/{c}/mains_tasks")
    except DeskError:
        ts = fs_query(f"store_courses/{c}", "mains_tasks", "evaluators", "ARRAY_CONTAINS", me["uid"])
    ts = [t for t in ts if not t.get("archived")]
    ts.sort(key=lambda t: t.get("opensAt") or "")
    return ts


def cmd_whoami(a) -> None:
    me = _me()
    out({**me, "deskFolder": str(DESK), "worker": WORKER_URL})


def cmd_courses(a) -> None:
    me = _me()
    cs = _evaluable_courses(me)
    out([{"courseId": c["_id"], "title": c.get("title", ""),
          "evaluators": len(c.get("evaluators") or [])} for c in cs]
        or {"message": "You are not an evaluator on any published course. Ask the admin to add you."})


def cmd_tasks(a) -> None:
    me = _me()
    rows = []
    for t in _tasks(a.course, me):
        try:
            subs = fs_list(_sub_path(a.course, t["_id"]))
        except DeskError:
            subs = []
        st = {"submitted": 0, "claimed": 0, "claimedByMe": 0, "returned": 0}
        for s in subs:
            k = s.get("status", "submitted")
            st[k] = st.get(k, 0) + 1
            if k == "claimed" and s.get("evaluatorId") == me["uid"]:
                st["claimedByMe"] += 1
        rows.append({"taskId": t["_id"], "title": t.get("title", ""), "kind": t.get("kind", ""),
                     "questions": len(t.get("questions") or []), "maxMarks": t.get("maxMarks"),
                     "toMark": st["submitted"], "claimedByMe": st["claimedByMe"],
                     "claimedByOthers": st["claimed"] - st["claimedByMe"], "returned": st["returned"]})
    out(rows)


def _queue(c: str, t: str, me: dict, include_all: bool) -> list[dict]:
    subs = fs_list(_sub_path(c, t))
    subs.sort(key=lambda s: s.get("submittedAt") or "")
    rows = []
    for s in subs:
        status = s.get("status", "submitted")
        mine = s.get("evaluatorId") == me["uid"]
        if not include_all and not (status == "submitted" or (status == "claimed" and mine)):
            continue
        local = DESK / c / t / s["_id"] / "draft.json"
        d = _read_json(local)
        rows.append({
            "student": s["_id"], "name": s.get("studentName", ""), "status": status,
            "lockedBy": None if (status != "claimed" or mine) else s.get("evaluatorName") or "another teacher",
            "pages": s.get("answerPages", 0), "late": bool(s.get("late")),
            "submittedAt": s.get("submittedAt"),
            "localDraft": (d or {}).get("state") if d else None,
        })
    return rows


def cmd_queue(a) -> None:
    out(_queue(a.course, a.task, _me(), a.all))


# ── Fetch (claim + download + page images + draft skeleton) ──────────────────

def _task_dir(c: str, t: str) -> Path:
    return DESK / c / t


def _ensure_task_files(c: str, t: str) -> dict:
    td = _task_dir(c, t)
    task = fs_get(f"store_courses/{c}/mains_tasks/{t}")
    if not task:
        raise DeskError("Task not found (or you are not an evaluator for it).")
    course = fs_get(f"store_courses/{c}") or {}
    info = {
        "courseId": c, "courseTitle": course.get("title", ""), "taskId": t,
        "title": task.get("title", ""), "kind": task.get("kind", ""),
        "instructions": task.get("instructions", ""),
        "questions": [{"label": q.get("label") or f"Q{i + 1}", "maxMarks": q.get("maxMarks") or 0}
                      for i, q in enumerate(task.get("questions") or [])],
        "maxMarks": task.get("maxMarks") or 0,
        "feedbackPoints": course.get("feedbackPoints") or DEFAULT_FEEDBACK_POINTS,
    }
    if not info["questions"]:
        raise DeskError("This task has no question slots yet — the admin must set them in the course editor.")
    _write_json(td / "task.json", info)
    qp = td / "qp.pdf"
    if not qp.exists():
        try:
            qp.write_bytes(_worker_pdf(c, t, "qp"))
        except DeskError as e:
            info["qpWarning"] = f"Question paper not downloaded: {e}"
    if task.get("modelKey") and not (td / "model.pdf").exists():
        try:
            (td / "model.pdf").write_bytes(_worker_pdf(c, t, "model"))
        except DeskError:
            pass
    _refresh_key(c, t, task)
    _refresh_calib(c, t)
    return info


# ── Marking key (from the course notes) + teacher corrections ───────────────
# key.json   — per question: must-have / good-to-have points, facts with the
#              notes chapter they come from, common mistakes, mark bands.
#              Admin uploads it; only evaluators can download it.
# calib.json — earlier copies of this task where a teacher changed Claude's
#              draft before sending: Claude's mark/note next to the teacher's.

def _refresh_key(c: str, t: str, task: dict) -> None:
    td = _task_dir(c, t)
    kp, stamp_p = td / "key.json", td / ".key_src"
    src = task.get("markingKey")
    if not src:
        return
    if kp.exists() and stamp_p.exists() and stamp_p.read_text(encoding="utf-8") == src:
        return
    try:
        data = json.loads(_worker_file(c, t, "key").decode("utf-8"))
        _write_json(kp, data)
        stamp_p.write_text(src, encoding="utf-8")
    except (DeskError, ValueError, UnicodeDecodeError):
        pass  # drafting still works without a key
    # Kannada key (owner, 4 Dec 2026): the same key in Kannada, made once per paper, so a
    # Kannada answer's feedback uses our notes' Kannada words instead of a fresh translation.
    kn, kn_stamp = td / "key_kn.json", td / ".key_kn_src"
    src_kn = task.get("markingKeyKn")
    if src_kn and not (kn.exists() and kn_stamp.exists() and kn_stamp.read_text(encoding="utf-8") == src_kn):
        try:
            _write_json(kn, json.loads(_worker_file(c, t, "keyKn").decode("utf-8")))
            kn_stamp.write_text(src_kn, encoding="utf-8")
        except (DeskError, ValueError, UnicodeDecodeError):
            pass


def _refresh_calib(c: str, t: str) -> None:
    cp = _task_dir(c, t) / "calib.json"
    try:
        items = _worker_json("/mains/calib", {"courseId": c, "taskId": t, "action": "list"}).get("items") or []
    except (DeskError, ValueError):
        return
    # Only questions where a teacher CHANGED Claude's mark teach anything. Approved copies
    # used to be listed with their absolute marks under "Follow the teachers", and Claude
    # copied the previous student's marks onto the next copies (4 Dec 2026). So: no
    # unchanged rows, no absolute marks — only how much and why the teacher moved a mark.
    by: dict[str, list] = {}
    for it in items:
        a, f = it.get("ai") or {}, it.get("final") or {}
        if not _num_ok(a.get("mark")) or not _num_ok(f.get("mark")) or f.get("mark") == a.get("mark"):
            continue
        by.setdefault(it.get("label", "?"), []).append(
            {"max": it.get("max"), "change": round(f.get("mark") - a.get("mark"), 1),
             "teacherNote": f.get("note", ""), "teacherTags": f.get("tags") or []})
    summary = {}
    for label, rows in by.items():
        summary[label] = {"changedCopies": len(rows),
                          "averageChange": round(sum(r["change"] for r in rows) / len(rows), 2),
                          "examples": rows[:8]}
    if summary:
        _write_json(cp, {"note": "Questions where teachers changed Claude's mark on earlier copies of this task: "
                                 "change < 0 = teachers gave less (Claude too lenient), > 0 = more. Learn how strict "
                                 "the teachers are and what they reward. These are OTHER students' copies: never copy "
                                 "anyone's marks; mark this copy on its own content.",
                         "byQuestion": summary})
    elif cp.exists():
        cp.unlink()


def _guides(c: str, t: str) -> dict:
    td = _task_dir(c, t)
    return {"markingKey": str(td / "key.json") if (td / "key.json").exists() else None,
            "markingKeyKannada": str(td / "key_kn.json") if (td / "key_kn.json").exists() else None,
            "teacherCorrections": str(td / "calib.json") if (td / "calib.json").exists() else None}


def snap_ai(draft: dict, force: bool = False) -> list[str]:
    """Keeps Claude's own draft of each question (aiDraft) so the teacher's
    later changes can be recorded when the copy is sent."""
    done = []
    for q in draft.get("questions") or []:
        if q.get("status") not in ("drafted", "unattempted"):
            continue
        if q.get("aiDraft") and not force:
            continue
        q["aiDraft"] = {"mark": q.get("mark"), "tags": list(q.get("tags") or []), "note": q.get("note") or ""}
        done.append(q["label"])
    return done


def record_calib(c: str, t: str, s: str, draft: dict) -> int:
    items = []
    for q in draft.get("questions") or []:
        a = q.get("aiDraft")
        if not isinstance(a, dict):
            continue
        items.append({"label": q["label"], "max": q.get("max"), "ai": a,
                      "final": {"mark": q.get("mark"), "tags": list(q.get("tags") or []), "note": q.get("note") or ""}})
    if not items:
        return 0
    try:
        _worker_json("/mains/calib", {"courseId": c, "taskId": t, "action": "add", "student": s, "items": items})
        return len(items)
    except DeskError:
        return 0


def _render_pages(pdf: Path, dest: Path) -> list[str]:
    try:
        import fitz  # PyMuPDF
    except ImportError:
        return []
    dest.mkdir(parents=True, exist_ok=True)
    files = []
    with fitz.open(pdf) as doc:
        for i, page in enumerate(doc):
            f = dest / f"p{i + 1:03d}.jpg"
            if not f.exists():
                long_edge = max(page.rect.width, page.rect.height) or 1
                zoom = 1600 / long_edge
                pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom))
                pix.save(str(f), jpg_quality=85)
            files.append(str(f))
    return files


# ── Tesseract (optional, free): page mapping + text for clear English pages ──
# Handwriting usually scores far below the gate, so those pages (and every
# Kannada page) stay images for Claude. Only a page at OCR_TEXT_MIN confidence
# or more is offered to Claude as text. Printed question headers read well,
# which is what the automatic page mapping relies on.

OCR_TEXT_MIN = 80.0
import re as _re


def _tesseract() -> str | None:
    p = shutil.which("tesseract")
    if p:
        return p
    for c in (r"C:\Program Files\Tesseract-OCR\tesseract.exe", r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe"):
        if Path(c).exists():
            return c
    return None


def _ocr_page(exe: str, img: Path) -> tuple[str, float]:
    import subprocess
    r = subprocess.run([exe, str(img), "-", "-l", "eng", "--psm", "6", "tsv"], capture_output=True,
                       text=True, encoding="utf-8", errors="replace", timeout=120,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    words, confs, lines, last = [], [], [], None
    for row in r.stdout.splitlines()[1:]:
        f = row.split("\t")
        if len(f) < 12 or not f[11].strip():
            continue
        try:
            conf = float(f[10])
        except ValueError:
            continue
        if conf < 0:
            continue
        key = (f[2], f[3], f[4])  # block, paragraph, line
        if key != last:
            lines.append([])
            last = key
        lines[-1].append(f[11])
        confs.append(conf)
    text = "\n".join(" ".join(l) for l in lines)
    return text, (sum(confs) / len(confs) if confs else 0.0)


def _ocr_copy(sd: Path, pages: list[str]) -> dict:
    """pages/pNNN.txt + ocr.json {page: {conf, textOk}}. Cached; silent if Tesseract is missing."""
    exe = _tesseract()
    if not exe or not pages:
        return {}
    meta_p = sd / "ocr.json"
    meta = _read_json(meta_p, {}) or {}
    if meta.get("_skipped"):
        return meta
    # Sample two answer pages first: a handwritten or Kannada copy scores far
    # below the gate, and OCR-ing all of it (~8 s a page) would gain nothing.
    if not any(k.isdigit() for k in meta) and len(pages) >= 6:
        sample = [pages[len(pages) // 3], pages[(2 * len(pages)) // 3]]
        best = 0.0
        for img in sample:
            try:
                text, conf = _ocr_page(exe, Path(img))
            except Exception:  # noqa: BLE001
                continue
            n = int(Path(img).stem[1:])
            Path(img).with_suffix(".txt").write_text(text, encoding="utf-8")
            meta[str(n)] = {"conf": round(conf, 1), "textOk": conf >= OCR_TEXT_MIN}
            best = max(best, conf)
        if best < OCR_TEXT_MIN - 10:
            meta["_skipped"] = "handwritten or not English — every page is read from its image"
            _write_json(meta_p, meta)
            return meta
    for img in pages:
        n = int(Path(img).stem[1:])
        txt_p = Path(img).with_suffix(".txt")
        if str(n) in meta and txt_p.exists():
            continue
        try:
            text, conf = _ocr_page(exe, Path(img))
        except Exception:  # noqa: BLE001
            continue
        txt_p.write_text(text, encoding="utf-8")
        meta[str(n)] = {"conf": round(conf, 1), "textOk": conf >= OCR_TEXT_MIN}
    _write_json(meta_p, meta)
    return meta


def _ocr_head(exe: str, img: Path) -> str:
    """Text of the top quarter of a page — where the printed question number sits."""
    try:
        import fitz
        import tempfile
        with fitz.open(img) as d:
            r = d[0].rect
            pix = d[0].get_pixmap(clip=fitz.Rect(0, 0, r.width, r.height * 0.25))
        with tempfile.TemporaryDirectory() as td:
            f = Path(td) / "head.png"
            pix.save(str(f))
            return _ocr_page(exe, f)[0]
    except Exception:  # noqa: BLE001
        return ""


import difflib as _difflib


def _norm(s: str) -> str:
    return _re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


def _qp_wording(qp: Path, labels: list[str]) -> dict[str, str]:
    """First ~60 characters of each question's English wording, from the question paper."""
    try:
        import fitz
    except ImportError:
        return {}
    nums = {str(int(_re.sub(r"\D", "", l) or 0)): l for l in labels if _re.sub(r"\D", "", l)}
    out: dict[str, str] = {}
    with fitz.open(qp) as doc:
        for page in doc:
            text = page.get_text()
            if not _re.search(r"\(\s*\d+(\.\d+)?\s*marks?\s*\)", text, _re.I):
                continue
            lines = [x.strip() for x in text.splitlines() if x.strip()]
            for i, line in enumerate(lines[:14]):
                m = _re.match(r"^(\d{1,2})\s*\.\s*(.*)$", line)
                if m and nums.get(m.group(1)) and nums[m.group(1)] not in out:
                    rest = m.group(2) or (lines[i + 1] if i + 1 < len(lines) else "")
                    w = _norm(rest)[:60]
                    if len(w) >= 15:
                        out[nums[m.group(1)]] = w
                    break
    return out


def _qp_starts(qp: Path, labels: list[str]) -> dict[int, str]:
    """Page (1-based) of the question paper where each question starts, from its text layer."""
    try:
        import fitz
    except ImportError:
        return {}
    nums = {str(int(_re.sub(r"\D", "", l) or 0)): l for l in labels if _re.sub(r"\D", "", l)}
    starts = {}
    with fitz.open(qp) as doc:
        for i, page in enumerate(doc):
            text = page.get_text()
            if not _re.search(r"\(\s*\d+(\.\d+)?\s*marks?\s*\)", text, _re.I):
                continue  # only question pages carry "(10 marks)" — skips cover / instructions
            for line in text.splitlines()[:12]:
                m = _re.match(r"^\s*(\d{1,2})\s*\.\s*$|^\s*(\d{1,2})\s*\.\s+\S", line)
                if m:
                    lab = nums.get(m.group(1) or m.group(2))
                    if lab and lab not in starts.values():
                        starts[i + 1] = lab
                    break
    return starts


def _auto_map(td: Path, sd: Path, draft: dict, n_pages: int) -> list[str]:
    """Fills empty questions[i].pages. Same page count as the booklet → booklet layout;
    otherwise printed question numbers found by Tesseract on the scanned pages."""
    labels = [q["label"] for q in draft["questions"]]
    starts: dict[int, str] = {}
    qp = td / "qp.pdf"
    qp_pages = 0
    if qp.exists():
        try:
            import fitz
            with fitz.open(qp) as d:
                qp_pages = len(d)
        except Exception:  # noqa: BLE001
            qp_pages = 0
    if qp_pages and qp_pages == n_pages:
        starts = _qp_starts(qp, labels)
    if not starts:
        nums = {str(int(_re.sub(r"\D", "", l) or 0)): l for l in labels if _re.sub(r"\D", "", l)}
        wording = _qp_wording(qp, labels) if qp.exists() else {}
        exe = _tesseract()
        found: dict[str, tuple[float, int]] = {}  # label -> (score, page): best page per question
        for n in range(1, n_pages + 1):
            tp = sd / "pages" / f"p{n:03d}.txt"
            hp = sd / "pages" / f"p{n:03d}.head.txt"
            if tp.exists():
                src = tp.read_text(encoding="utf-8")
            elif hp.exists():
                src = hp.read_text(encoding="utf-8")
            elif exe:
                src = _ocr_head(exe, sd / "pages" / f"p{n:03d}.jpg")
                hp.write_text(src, encoding="utf-8")
            else:
                continue
            head = [x for x in src.splitlines() if x.strip()][:6]
            # 1) the printed question wording (reads well even on photos)
            blob = _norm(" ".join(head))
            best_lab, best = None, 0.0
            for lab, w in wording.items():
                sc = _difflib.SequenceMatcher(None, blob[: len(w) + 40], w).find_longest_match(
                    0, min(len(blob), len(w) + 40), 0, len(w)).size / max(len(w), 1)
                if sc > best:
                    best_lab, best = lab, sc
            if best_lab and best >= 0.45:
                if best > found.get(best_lab, (0, 0))[0]:
                    found[best_lab] = (best, n)
                continue
            # 2) else the printed number at the top ("2." / "2)")
            for line in head[:3]:
                m = _re.match(r"^\W{0,3}(\d{1,2})\s*[.)]\s", line)
                if m and nums.get(m.group(1)) and nums[m.group(1)] not in found:
                    found[nums[m.group(1)]] = (0.3, n)
                    break
        # one start page per question, and starts must follow the question order
        cand = sorted(((pg, lab) for lab, (_, pg) in found.items()), key=lambda x: x[0])
        last_idx = -1
        for pg, lab in cand:
            idx = labels.index(lab)
            if idx > last_idx and pg not in starts:
                starts[pg] = lab
                last_idx = idx
    if not starts:
        return []
    order = sorted(starts.items())
    filled = []
    for k, (pg, lab) in enumerate(order):
        end = (order[k + 1][0] - 1) if k + 1 < len(order) else n_pages
        q = next(q for q in draft["questions"] if q["label"] == lab)
        if not q.get("pages"):
            q["pages"] = list(range(pg, end + 1))
            filled.append(lab)
    return filled


def _fetch_one(c: str, t: str, s: str, me: dict, info: dict, claim: bool = True) -> dict:
    sub = fs_get(_sub_path(c, t, s))
    if not sub or not sub.get("answerKey"):
        raise DeskError("This student has not submitted.")
    status = sub.get("status", "submitted")
    if status == "claimed" and sub.get("evaluatorId") not in (None, me["uid"]) and me["role"] != "superAdmin":
        raise DeskError(f"{sub.get('evaluatorName') or 'Another teacher'} is already evaluating this copy.")
    if claim and not (status == "claimed" and sub.get("evaluatorId") == me["uid"]):
        _worker_json("/mains/claim", {"courseId": c, "taskId": t, "student": s})
    sd = _task_dir(c, t) / s
    sd.mkdir(parents=True, exist_ok=True)
    ans = sd / "answer.pdf"
    if not ans.exists():
        ans.write_bytes(_worker_pdf(c, t, "answer", s))
    pages = _render_pages(ans, sd / "pages")
    draft_p = sd / "draft.json"
    draft = _read_json(draft_p)
    if not draft:
        draft = {
            "courseId": c, "taskId": t, "student": s, "studentName": sub.get("studentName", ""),
            "late": bool(sub.get("late")), "state": "claimed",
            "questions": [{"label": q["label"], "max": q["maxMarks"], "pages": [], "mark": None,
                           "tags": [], "note": "", "status": "todo"} for q in info["questions"]],
            "remark": "", "total": None,
        }
        # A copy that was already marked (re-evaluation) starts from its saved marks.
        prev = sub.get("perQ") or []
        fb = sub.get("perQFeedback") or []
        for i, q in enumerate(draft["questions"]):
            if i < len(prev) and prev[i] is not None:
                q["mark"] = prev[i]
                q["status"] = "drafted"
            if i < len(fb) and isinstance(fb[i], dict):
                q["tags"] = list(fb[i].get("tags") or [])
                q["note"] = fb[i].get("note") or ""
        if sub.get("teacherRemark"):
            draft["remark"] = sub["teacherRemark"]
        _write_json(draft_p, draft)
    n = len(pages) or sub.get("answerPages", 0)
    ocr = _ocr_copy(sd, pages)
    if pages:
        mapped = _auto_map(_task_dir(c, t), sd, draft, len(pages))
        if mapped:
            _write_json(draft_p, draft)
    text_pages = sorted(int(k) for k, v in ocr.items() if k.isdigit() and isinstance(v, dict) and v.get("textOk"))
    return {
        "student": s, "name": sub.get("studentName", ""), "late": bool(sub.get("late")),
        "pages": n, "pageImages": pages, "answerPdf": str(ans), "draft": str(draft_p),
        "suggestByq": n > LONG_COPY_PAGES,
        "ocr": ({"textPages": text_pages,
                 "note": "Read pNNN.txt instead of the image ONLY for these pages; every other page "
                         "(handwriting, Kannada) is read from its image."} if ocr else None),
        "pagesNote": None if pages else "PyMuPDF not installed — read answer.pdf directly (pip install pymupdf for page images).",
    }


def cmd_fetch(a) -> None:
    me = _me()
    info = _ensure_task_files(a.course, a.task)
    one = _fetch_one(a.course, a.task, a.student, me, info, claim=not a.no_claim)
    td = _task_dir(a.course, a.task)
    out({"task": {k: info[k] for k in ("title", "kind", "questions", "maxMarks", "feedbackPoints")},
         "questionPaper": str(td / "qp.pdf") if (td / "qp.pdf").exists() else None,
         "modelAnswer": str(td / "model.pdf") if (td / "model.pdf").exists() else None,
         **_guides(a.course, a.task),
         "warning": info.get("qpWarning"), **one})


def cmd_batch(a) -> None:
    me = _me()
    info = _ensure_task_files(a.course, a.task)
    rows = [r for r in _queue(a.course, a.task, me, False) if not r["lockedBy"]]
    # Copies already claimed by me come first (resume), then the oldest uploads.
    rows.sort(key=lambda r: (r["status"] != "claimed", r["submittedAt"] or ""))
    got, errors = [], []
    for r in rows[: a.count]:
        try:
            got.append(_fetch_one(a.course, a.task, r["student"], me, info))
        except DeskError as e:
            errors.append({"student": r["student"], "name": r["name"], "error": str(e)})
    td = _task_dir(a.course, a.task)
    out({"task": {k: info[k] for k in ("title", "kind", "questions", "maxMarks", "feedbackPoints")},
         "questionPaper": str(td / "qp.pdf") if (td / "qp.pdf").exists() else None,
         "modelAnswer": str(td / "model.pdf") if (td / "model.pdf").exists() else None,
         **_guides(a.course, a.task),
         "copies": got, "errors": errors})


# ── Draft check / save ───────────────────────────────────────────────────────

def _num_ok(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def _half_down(x: float) -> float:
    return int(x * 2) / 2


def check_cap(checks: dict, mx: float) -> dict | None:
    """The highest mark the mentors' rules allow for an answer worth `mx` (KPSC), and why.
    Same caps as the AdaptIQ server (rules 3-5 in the skill's marking guide)."""
    caps = []
    if checks.get("demand") == "missed":
        caps.append({"why": "missed the demand of the question", "cap": _half_down(mx * 0.3)})
    if checks.get("examples") is False:
        caps.append({"why": "no examples or data", "cap": min(mx, _half_down(mx * 0.5) + 0.5)})
    if checks.get("balance") == "one-sided":
        caps.append({"why": "one-sided where both sides are needed", "cap": _half_down(mx * 0.5)})
    return min(caps, key=lambda c: c["cap"]) if caps else None


def checks_problems(label: str, q: dict, mx: float) -> list[str]:
    """Problems with a Claude-drafted question's `checks` and the cap they set. A question the
    teacher approved is the teacher's decision and is not capped."""
    if q.get("status") != "drafted" or not _num_ok(q.get("mark")):
        return []
    c = q.get("checks")
    if not isinstance(c, dict):
        return [f"{label}: add \"checks\" {{demand, examples, balance}} (mentors' rules 3-5)."]
    bad = []
    if c.get("demand") not in ("met", "partly", "missed"):
        bad.append('demand must be "met", "partly" or "missed"')
    if not isinstance(c.get("examples"), bool):
        bad.append("examples must be true or false")
    if c.get("balance") not in ("ok", "one-sided"):
        bad.append('balance must be "ok" or "one-sided"')
    if bad:
        return [f"{label}: checks — " + "; ".join(bad) + "."]
    cap = check_cap(c, mx)
    if cap and q["mark"] > cap["cap"]:
        return [f"{label}: mark {q['mark']:g} is above the cap {cap['cap']:g} ({cap['why']}) — lower the mark, "
                "or correct the checks if they are wrong."]
    return []


def layout_problems(label: str, q: dict) -> list[str]:
    """The answer copy layout (15 Dec 2026) for a Claude-drafted, attempted question: a better
    introduction and conclusion, and at most one strong mark. Teacher-approved questions are
    the teacher's decision and are not flagged."""
    if q.get("status") != "drafted" or not _num_ok(q.get("mark")):
        return []
    out = []
    for f in ("intro", "conclusion"):
        v = q.get(f)
        if not isinstance(v, dict) or not str(v.get("better") or "").strip() or not str(v.get("theirs") or "").strip():
            out.append(f'{label}: add "{f}" {{"theirs": one line on what the student\'s {f} did, '
                       f'"better": a model 2-3 line {f} for this question}}.')
    if not str(q.get("markWhy") or "").strip():
        out.append(f'{label}: add "markWhy" — one line on how the mark was reached (e.g. "3 of 5 key points; no data").')
    strong = [m for m in q.get("pen") or [] if isinstance(m, dict) and m.get("kind") == "strong"]
    if len(strong) > 1:
        out.append(f"{label}: {len(strong)} strong marks — keep only the ONE point that impressed most.")
    n_marks = len([m for m in q.get("pen") or [] if isinstance(m, dict)])
    if n_marks < 6:
        out.append(f"{label}: only {n_marks} red-pen mark(s) — at least 6 on every attempted answer "
                   "(aim 10-15 on 10 marks, 15-25 on 15/20 marks, max 30).")
    bare = [m for m in q.get("pen") or [] if isinstance(m, dict) and m.get("kind") != "cross"
            and not str(m.get("text") or "").strip()]
    if bare:
        kinds = ", ".join(sorted({str(m.get("kind")) for m in bare}))
        out.append(f"{label}: {len(bare)} mark(s) without a reason ({kinds}) — every mark needs a 2-12 word "
                   "\"text\" saying why it is there.")
    return out


def validate_draft(draft: dict, info: dict, require_all: bool = True) -> tuple[list[str], dict]:
    """Returns (problems, payload). Same limits the worker enforces, plus ours."""
    problems = []
    qs = draft.get("questions") or []
    slots = info["questions"]
    if len(qs) != len(slots):
        problems.append(f"Draft has {len(qs)} questions, the paper has {len(slots)}.")
    points = set(info.get("feedbackPoints") or DEFAULT_FEEDBACK_POINTS)
    perq, fb = [], []
    for i, slot in enumerate(slots):
        q = qs[i] if i < len(qs) else {}
        m = q.get("mark")
        label = slot["label"]
        if m is None:
            if require_all and q.get("status") != "unattempted":
                problems.append(f"{label}: no mark yet (use status \"unattempted\" with mark null if the student skipped it).")
        elif not _num_ok(m) or m < 0 or m > slot["maxMarks"]:
            problems.append(f"{label}: mark {m} must be between 0 and {slot['maxMarks']}.")
        elif round(m * 2) != m * 2:
            problems.append(f"{label}: use whole or half marks (got {m}).")
        else:
            problems += checks_problems(label, q, slot["maxMarks"])
            problems += layout_problems(label, q)
        perq.append(m if _num_ok(m) else None)
        tags = [t for t in (q.get("tags") or []) if str(t).strip()]
        bad = [t for t in tags if t not in points]
        if bad:
            problems.append(f"{label}: these feedback points are not in the course list: {bad}")
        if len(tags) > 15:
            problems.append(f"{label}: at most 15 feedback points.")
        note = str(q.get("note") or "").strip()
        if len(note) > 1000:
            problems.append(f"{label}: note is longer than 1000 characters.")
        fb.append({"tags": tags, "note": note})
    total = draft.get("total")
    summed = sum(x for x in perq if x is not None)
    if total is None:
        total = summed
    if not _num_ok(total) or total < 0:
        problems.append("Total must be a number.")
    elif info["maxMarks"] and total > info["maxMarks"]:
        problems.append(f"Total {total} is more than the paper total {info['maxMarks']}.")
    remark = str(draft.get("remark") or "").strip()
    if len(remark) > 4000:
        problems.append("Remark is longer than 4000 characters.")
    payload = {"courseId": draft.get("courseId"), "taskId": draft.get("taskId"),
               "student": draft.get("student"), "perQ": perq, "total": total,
               "remark": remark, "perQFeedback": fb}
    return problems, {**payload, "_sum": summed}


def _load(c: str, t: str, s: str) -> tuple[dict, dict, Path]:
    td = _task_dir(c, t)
    info = _read_json(td / "task.json")
    dp = td / s / "draft.json"
    draft = _read_json(dp)
    if not info or not draft:
        raise DeskError("No local copy — run fetch first.")
    return info, draft, dp


def cmd_check(a) -> None:
    info, draft, _ = _load(a.course, a.task, a.student)
    problems, p = validate_draft(draft, info, require_all=not a.partial)
    lines = [f"{draft.get('studentName') or a.student} — {info['title']}"
             + ("  [LATE SUBMISSION]" if draft.get("late") else "")]
    for i, slot in enumerate(info["questions"]):
        q = (draft.get("questions") or [{}] * 999)[i] if i < len(draft.get("questions") or []) else {}
        m = q.get("mark")
        ms = "—" if m is None else (f"{m:g}")
        lines.append(f"  {slot['label']:<8} {ms:>5} / {slot['maxMarks']:<5g} {q.get('status', 'todo'):<12}"
                     f" {'; '.join(q.get('tags') or [])}")
        if q.get("note"):
            lines.append(f"           note: {q['note']}")
    lines.append(f"  TOTAL    {p['total']:g} / {info['maxMarks']:g}"
                 + ("" if p["total"] == p["_sum"] else f"   (sum of questions = {p['_sum']:g})"))
    if p["remark"]:
        lines.append(f"  Remark: {p['remark']}")
    print("\n".join(lines))
    print("\nOK — ready to save." if not problems else "\nPROBLEMS:\n- " + "\n- ".join(problems))


def not_approved(draft: dict) -> list[str]:
    """Questions the teacher has not approved yet (unattempted counts as decided)."""
    return [q["label"] for q in draft.get("questions") or []
            if q.get("status") not in ("approved", "unattempted")]


def build_report(c: str, t: str, s: str, final: bool) -> tuple[Path, list[str]]:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import desk_report
    info, draft, _ = _load(c, t, s)
    problems, _p = validate_draft(draft, info, require_all=False)
    me = _me() if final else {"name": ""}
    return desk_report.build(_task_dir(c, t) / s, info, draft, final=final, evaluator=me.get("name") or ""), problems


def send_copy(c: str, t: str, s: str) -> dict:
    """The ONLY way a copy goes back to the student: every question approved →
    final report PDF → uploaded as the evaluated copy → marks saved + returned."""
    info, draft, dp = _load(c, t, s)
    pending = not_approved(draft)
    if pending:
        raise DeskError("Not sent — the teacher has not approved: " + ", ".join(pending)
                        + ". Approve each question (or mark it not attempted) first.")
    if not str(draft.get("remark") or "").strip():
        raise DeskError("Not sent — write the overall remark for the student first.")
    problems, p = validate_draft(draft, info, require_all=True)
    if problems:
        raise DeskError("Not sent:\n- " + "\n- ".join(problems))
    pdf, _ = build_report(c, t, s, final=True)
    data = pdf.read_bytes()
    tok, _uid = _id_token()
    q = urllib.parse.urlencode({"courseId": c, "taskId": t, "what": "evaluated", "student": s,
                                "filename": pdf.name[:120]})
    code, raw, _ = _http("POST", f"{WORKER_URL}/mains/upload?{q}", body=data,
                         headers={"Authorization": f"Bearer {tok}", "Content-Type": "application/pdf"}, timeout=300)
    if code != 200:
        raise DeskError("Report PDF not uploaded: " + _err_text(raw, code))
    p.pop("_sum")
    p["return"] = True
    _worker_json("/mains/evaluate", p)
    draft["state"] = "returned"
    draft["savedAt"] = time.strftime("%Y-%m-%d %H:%M")
    draft["reportPdf"] = str(pdf)
    _write_json(dp, draft)
    learned = record_calib(c, t, s, draft)  # best effort — never blocks a send
    return {"ok": True, "student": draft.get("studentName"), "total": p["total"], "maxMarks": info["maxMarks"],
            "returned": True, "reportPdf": str(pdf), "teacherCorrectionsRecorded": learned,
            "message": "Sent — the student gets the evaluation PDF, marks and notes, and a notification."}


def cmd_report(a) -> None:
    pdf, problems = build_report(a.course, a.task, a.student, final=False)
    _, draft, _ = _load(a.course, a.task, a.student)
    out({"ok": True, "draftPdf": str(pdf), "notApprovedYet": not_approved(draft), "problems": problems,
         "message": "DRAFT report ready for the teacher to check. Nothing has been sent."})


def cmd_send(a) -> None:
    out(send_copy(a.course, a.task, a.student))


def cmd_save(a) -> None:
    if a.return_:  # returning always goes through the approval + report PDF path
        return out(send_copy(a.course, a.task, a.student))
    info, draft, dp = _load(a.course, a.task, a.student)
    problems, p = validate_draft(draft, info, require_all=True)
    if problems:
        raise DeskError("Not saved:\n- " + "\n- ".join(problems))
    p.pop("_sum")
    p["return"] = False
    _worker_json("/mains/evaluate", p)
    draft["state"] = "returned" if a.return_ else "saved"
    draft["savedAt"] = time.strftime("%Y-%m-%d %H:%M")
    _write_json(dp, draft)
    out({"ok": True, "student": draft.get("studentName"), "total": p["total"],
         "maxMarks": info["maxMarks"],
         "returned": bool(a.return_),
         "message": ("Returned — the student gets a notification." if a.return_
                     else "Saved. The copy stays claimed by you; return it later with --return or in the app.")})


def cmd_snap(a) -> None:
    _, draft, dp = _load(a.course, a.task, a.student)
    done = snap_ai(draft, force=a.force)
    _write_json(dp, draft)
    out({"ok": True, "kept": done,
         "message": "Claude's draft kept for these questions; the teacher's changes are recorded when the copy is sent."})


def cmd_release(a) -> None:
    _worker_json("/mains/claim", {"courseId": a.course, "taskId": a.task, "student": a.student, "release": True})
    dp = _task_dir(a.course, a.task) / a.student / "draft.json"
    d = _read_json(dp)
    if d:
        d["state"] = "released"
        _write_json(dp, d)
    out({"ok": True, "message": "Copy given back — another evaluator can take it now."})


def _local_drafts() -> list[tuple[Path, dict]]:
    res = []
    if DESK.exists():
        for dp in DESK.glob("*/*/*/draft.json"):
            d = _read_json(dp)
            if d:
                res.append((dp, d))
    return res


def cmd_release_unfinished(a) -> None:
    done, errs = [], []
    for dp, d in _local_drafts():
        if d.get("state") != "claimed":
            continue
        try:
            _worker_json("/mains/claim", {"courseId": d["courseId"], "taskId": d["taskId"],
                                          "student": d["student"], "release": True})
            d["state"] = "released"
            _write_json(dp, d)
            done.append(d.get("studentName") or d["student"])
        except DeskError as e:
            errs.append({"student": d.get("studentName") or d["student"], "error": str(e)})
    out({"released": done, "errors": errs,
         "note": "Your drafted marks stay on this PC; fetch the copy again to continue."})


def cmd_drafts(a) -> None:
    rows = []
    for dp, d in _local_drafts():
        qs = d.get("questions") or []
        rows.append({"course": d.get("courseId"), "task": d.get("taskId"), "student": d.get("student"),
                     "name": d.get("studentName"), "state": d.get("state"),
                     "questionsDone": sum(1 for q in qs if q.get("status") in ("drafted", "approved", "unattempted")),
                     "questions": len(qs)})
    out(rows)


def cmd_upload_evaluated(a) -> None:
    f = Path(a.file)
    data = f.read_bytes()
    if not data.startswith(b"%PDF"):
        raise DeskError("Only a PDF can be uploaded.")
    if len(data) > 30 * 1024 * 1024:
        raise DeskError("The PDF is larger than 30 MB.")
    tok, _ = _id_token()
    q = urllib.parse.urlencode({"courseId": a.course, "taskId": a.task, "what": "evaluated",
                                "student": a.student, "filename": f.name[:120]})
    code, raw, _ = _http("POST", f"{WORKER_URL}/mains/upload?{q}", body=data,
                         headers={"Authorization": f"Bearer {tok}", "Content-Type": "application/pdf"},
                         timeout=300)
    if code != 200:
        raise DeskError(_err_text(raw, code))
    out({"ok": True, "message": "Evaluated copy uploaded."})


def cmd_clean(a) -> None:
    removed = []
    for dp, d in _local_drafts():
        if d.get("state") in ("returned",) or (not a.returned and d.get("state") in ("released",)):
            shutil.rmtree(dp.parent, ignore_errors=True)
            removed.append(d.get("studentName") or d.get("student"))
    out({"removed": removed})


def cmd_pref(a) -> None:
    p = _read_json(PREFS, {}) or {}
    if a.key:
        if a.key != "mode" or a.value not in MODES:
            raise DeskError("Use: pref mode whole|byq|sameq")
        p["mode"] = a.value
        _write_json(PREFS, p)
    out({"mode": p.get("mode"), "modes": MODES})


def cmd_install(a) -> None:
    here = Path(__file__).resolve().parent
    dest = Path.home() / ".claude" / "skills" / "evaluate-mains"
    dest.mkdir(parents=True, exist_ok=True)
    shutil.copy2(here / "SKILL.md", dest / "SKILL.md")
    shutil.copy2(here / "mains_desk.py", dest / "mains_desk.py")
    try:
        import fitz  # noqa: F401
        fitz_ok = True
    except ImportError:
        fitz_ok = False
    out({"installed": str(dest), "pymupdf": fitz_ok,
         "next": ["pip install pymupdf" if not fitz_ok else "PyMuPDF found",
                  f'python "{dest / "mains_desk.py"}" login --email you@example.com   (in a normal terminal)',
                  "Open Claude Code anywhere and type /evaluate-mains"]})


def cmd_ui(a) -> None:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import desk_ui
    desk_ui.serve(port=a.port, open_browser=not a.no_browser)


# ── Self test (offline) ──────────────────────────────────────────────────────

def cmd_selftest(a) -> None:
    v = {"mapValue": {"fields": {"a": {"integerValue": "3"}, "b": {"arrayValue": {"values": [
        {"stringValue": "x"}, {"nullValue": None}, {"doubleValue": 2.5}]}}, "c": {"booleanValue": True}}}}
    assert _dec(v) == {"a": 3, "b": ["x", None, 2.5], "c": True}
    info = {"title": "T", "maxMarks": 30, "feedbackPoints": DEFAULT_FEEDBACK_POINTS,
            "questions": [{"label": "Q1", "maxMarks": 10}, {"label": "Q2", "maxMarks": 20}]}
    good = {"courseId": "c", "taskId": "t", "student": "s", "remark": "ok", "total": None,
            "questions": [{"mark": 6, "tags": ["Better introduction"], "note": "n", "status": "approved"},
                          {"mark": 11.5, "tags": [], "note": "", "status": "approved"}]}
    pr, p = validate_draft(good, info)
    assert not pr and p["total"] == 17.5 and p["perQ"] == [6, 11.5], (pr, p)
    assert p["perQFeedback"][0] == {"tags": ["Better introduction"], "note": "n"}
    bad = json.loads(json.dumps(good))
    bad["questions"][0]["mark"] = 11
    bad["questions"][1]["mark"] = 3.3
    bad["questions"][1]["tags"] = ["Write neatly"]
    pr, _ = validate_draft(bad, info)
    assert any("between 0 and 10" in x for x in pr) and any("half marks" in x for x in pr) \
        and any("not in the course list" in x for x in pr), pr
    skip = json.loads(json.dumps(good))
    skip["questions"][1].update(mark=None, status="unattempted")
    pr, p = validate_draft(skip, info)
    assert not pr and p["perQ"] == [6, None] and p["total"] == 6, (pr, p)
    todo = json.loads(json.dumps(good))
    todo["questions"][1].update(mark=None, status="todo")
    assert validate_draft(todo, info)[0] and not validate_draft(todo, info, require_all=False)[0]
    lay = json.loads(json.dumps(good))
    lay["questions"][0].update(status="drafted", checks={"demand": "met", "examples": True, "balance": "ok"},
                               pen=[{"page": 1, "kind": "strong", "y": 0.2}, {"page": 1, "kind": "strong", "y": 0.4}])
    pr, _ = validate_draft(lay, info)
    assert any('add "intro"' in x for x in pr) and any('add "conclusion"' in x for x in pr) \
        and any("strong marks" in x for x in pr), pr
    assert any('add "markWhy"' in x for x in pr), pr
    lay["questions"][0].update(intro={"theirs": "a", "better": "b"}, conclusion={"theirs": "c", "better": "d"}, markWhy="m",
                               pen=[{"page": 1, "kind": "strong", "y": 0.2, "text": "why"}])
    assert any("only 1 red-pen mark" in x for x in validate_draft(lay, info)[0])
    lay["questions"][0]["pen"] += [{"page": 1, "kind": "tick", "y": 0.3 + i / 20, "text": "good"} for i in range(5)]
    assert not validate_draft(lay, info)[0], validate_draft(lay, info)[0]
    lay["questions"][0]["pen"].append({"page": 1, "kind": "tick", "y": 0.3})
    assert any("without a reason" in x for x in validate_draft(lay, info)[0])
    lay["questions"][0]["pen"].pop()
    lay["questions"][0].update(status="approved", intro=None, pen=[{"kind": "strong"}, {"kind": "strong"}])
    assert not validate_draft(lay, info)[0]     # the teacher's decision is not flagged
    over = json.loads(json.dumps(good))
    over["total"] = 31
    assert any("more than the paper total" in x for x in validate_draft(over, info)[0])
    assert not_approved({"questions": [{"label": "Q1", "status": "approved"}, {"label": "Q2", "status": "drafted"},
                                       {"label": "Q3", "status": "unattempted"}]}) == ["Q2"]
    d = {"questions": [{"label": "Q1", "max": 10, "mark": 6, "tags": ["t"], "note": "ai", "status": "drafted"},
                       {"label": "Q2", "max": 10, "mark": None, "tags": [], "note": "", "status": "todo"}]}
    assert snap_ai(d) == ["Q1"] and snap_ai(d) == []
    d["questions"][0].update(mark=4, note="teacher")
    assert d["questions"][0]["aiDraft"] == {"mark": 6, "tags": ["t"], "note": "ai"}
    print("selftest OK")


# ── CLI ──────────────────────────────────────────────────────────────────────

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="mains_desk.py", description="Mains Desk Evaluator helper (no AI calls).")
    sp = ap.add_subparsers(dest="cmd", required=True)

    def add(name, fn, *args, help=""):
        p = sp.add_parser(name, help=help)
        for a_ in args:
            p.add_argument(a_)
        p.set_defaults(fn=fn)
        return p

    p = add("login", cmd_login, help="sign in with your AdaptIQ email + password")
    p.add_argument("--email", required=True)
    add("whoami", cmd_whoami, help="who is signed in")
    add("courses", cmd_courses, help="courses you evaluate")
    add("tasks", cmd_tasks, "course", help="assignments/tests in a course with copy counts")
    p = add("queue", cmd_queue, "course", "task", help="copies to mark (oldest first)")
    p.add_argument("--all", action="store_true", help="also show returned / locked copies")
    p = add("fetch", cmd_fetch, "course", "task", "student", help="claim + download one copy")
    p.add_argument("--no-claim", action="store_true", help="download only (superAdmin preview)")
    p = add("batch", cmd_batch, "course", "task", help="claim + download the next N copies (same-question mode)")
    p.add_argument("--count", type=int, default=10)
    p = add("check", cmd_check, "course", "task", "student", help="show the draft as a table and validate it")
    p.add_argument("--partial", action="store_true", help="do not complain about questions not marked yet")
    p = add("save", cmd_save, "course", "task", "student", help="send marks + feedback")
    p.add_argument("--return", dest="return_", action="store_true",
                   help="also return the copy to the student (only after the teacher says so)")
    add("report", cmd_report, "course", "task", "student",
        help="DRAFT evaluation report PDF for the teacher to check (sends nothing)")
    add("send", cmd_send, "course", "task", "student",
        help="every question approved → final report PDF → evaluated copy → return (teacher said so)")
    p = add("snap", cmd_snap, "course", "task", "student",
            help="keep Claude's draft (run right after drafting, before the teacher edits)")
    p.add_argument("--force", action="store_true", help="overwrite an earlier kept draft")
    add("release", cmd_release, "course", "task", "student", help="give a claimed copy back")
    add("release-unfinished", cmd_release_unfinished, help="give back every copy claimed here and not saved")
    add("upload-evaluated", cmd_upload_evaluated, "course", "task", "student", "file",
        help="upload a marked PDF as the evaluated copy")
    add("drafts", cmd_drafts, help="local drafts and their state (resume)")
    p = add("clean", cmd_clean, help="delete local files of returned (and released) copies")
    p.add_argument("--returned", action="store_true", help="only returned copies")
    p = add("pref", cmd_pref, help="show or set the remembered marking mode")
    p.add_argument("key", nargs="?")
    p.add_argument("value", nargs="?")
    add("install", cmd_install, help="copy the skill into ~/.claude/skills/evaluate-mains")
    p = add("ui", cmd_ui, help="open the marking screen in the browser (this PC only)")
    p.add_argument("--port", type=int, default=0)
    p.add_argument("--no-browser", action="store_true")
    add("selftest", cmd_selftest, help="offline checks")

    a = ap.parse_args(argv)
    try:
        for stream in (sys.stdout, sys.stderr):
            if hasattr(stream, "reconfigure"):
                stream.reconfigure(encoding="utf-8")
        a.fn(a)
        return 0
    except DeskError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
