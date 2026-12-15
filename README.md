# AdaptIQ Mains Evaluator (Claude Code plugin)

Helps **evaluators of the AdaptIQ KPSC Mains course** mark students' handwritten
answer copies. Claude reads the scanned pages and drafts marks, feedback points and
a remark for each question. **You decide.** Nothing reaches a student until you
say "return".

- Uses **your own Claude subscription** (Pro / Max). No extra charge from AdaptIQ.
- You see only the copies of courses where the admin has added you as an evaluator.
  The same lock as the app: a copy you take cannot be marked by another teacher.
- Answer copies are downloaded to `AdaptIQ_Desk` in your home folder and stay on your PC.

## One-time setup (Windows, about 10 minutes)

1. **Claude Code**: install it from https://claude.com/claude-code and sign in with
   your Claude account.
2. **Python 3.9 or newer**: https://www.python.org/downloads/ (tick *Add python.exe to PATH*).
3. **PyMuPDF** (turns the PDF pages into images). In a terminal:
   ```
   pip install pymupdf
   ```
   *(Optional)* **Tesseract OCR** — finds which pages belong to which question on scans with
   extra or missing pages, and lets Claude read typed/neat English pages as text:
   ```
   winget install UB-Mannheim.TesseractOCR
   ```
   Handwritten and Kannada pages are always read by Claude from the image.
4. **Install this plugin**: open Claude Code and type these two lines:
   ```
   /plugin marketplace add som4ias-beep/adaptiq-evaluate-mains
   /plugin install evaluate-mains@adaptiq
   ```
   Restart Claude Code after installing.
5. **Sign in to AdaptIQ** (once). Type `/evaluate-mains` in Claude Code. It will show
   you the exact `login` command; run it in a **normal terminal window** (it asks for
   your AdaptIQ password privately; never type the password into the Claude chat).
   Your AdaptIQ account must have the **teacher** role and be added as an evaluator
   by the admin.
   If you sign in to AdaptIQ with Google only, ask the admin to set a password first.

## Daily use

Open Claude Code and type `/evaluate-mains` (or just say *"mark my Mains copies"*).
Claude shows your courses, tests and the copies waiting, then asks how you want to mark:

1. **Whole copy**: one student, all questions, one review
2. **Question by question**: one student, review after each question
3. **Same question for all**: Q1 for every student in a batch, then Q2 … (most consistent)

Say *"ok"* to accept a draft, or give changes (*"Q3 = 6"*, *"add Article 243 in Q2"*).
Say *"return"* only when you want the student to receive the evaluated copy.

## Marking screen (new in 1.1)

Type `/evaluate-mains ui` (or say *"open the marking screen"*). A page opens in your browser
(it runs on your PC only):

- your courses, tests and the copies waiting, with **LATE** and who holds each copy
- the answer pages with thumbnails; each question shows which pages hold its answer
- a card per question: marks (half marks, never above the maximum), feedback points, note,
  **Approve**, **Not attempted**
- **✦ Draft with Claude** on one question, or **Draft all**: Claude fills the draft on your own
  subscription; questions you have approved are never changed
- **Save marks** (stays with you) or **Save & return to student** (asks first)

Keep the terminal window open while you use the page; close it (Ctrl+C) when you finish.

## Bulk evaluate (new in 1.6)

On a test's list of copies press **⚡ Bulk evaluate…**:

- tick copies (or **Next 10 waiting**), choose how many Claude drafts at a time (1–3) and press
  **⚡ Draft with Claude**. The copies are taken by you and drafted on your own Claude plan
- every draft is checked automatically: marks within the maximum (whole or half), a feedback
  point and a note for every question, total = sum. A question that fails is drafted again, at
  most twice; after that the copy shows **Flagged — needs you** with the reasons
- **Open** each copy, check Claude's marks (fix anything), then **✓ Approve** on the list
  (Approve stays off until you have opened the copy)
- **Send approved copies** sends every approved copy that has an overall remark

If your Claude usage limit is reached, the rest of the queue pauses; press **Draft again** later.
The admin can see the drafts' progress on the server. Students never see drafts.

## Evaluation report PDF (new in 1.3)

After Claude drafts a copy, a **DRAFT report PDF** (Topper IAS branding) is made for the teacher:
a colour score card (total, %, level), a colour-coded marks table, then for every question: the
question exactly as printed (English + ಕನ್ನಡ), the evaluator's review (points to improve + note)
and **the student's own answer pages**; finally the **overall remark** — with a
"DRAFT — awaiting teacher approval" stamp. Sending is locked until every question is approved
and the overall remark is written. Open it with
**📄 Preview report** on the marking screen (or Claude gives you the file in chat).

**Nothing goes to the student until you approve.** Approve every question, check the report, then
press **✓ Approve & send to student** (or say *"send"* in chat). The student then receives the final
report as their evaluated copy, with the marks, notes and a notification.

## Marking key from the Topper IAS notes (new in 1.5)

For papers that have one, the desk downloads a **marking key** built from the Topper IAS KPSC notes:
for each question, what it asks, the points an answer must cover, checked facts (with the notes
chapter), Karnataka examples, common mistakes and what a 30% / 45% / 60% answer contains. Claude
marks against it: a fact that contradicts the notes gets a red cross, and a correct point that is
not in the key still earns credit. Only evaluators can download the key. Students never see it.

**Claude learns from your changes.** When you send a copy, the marks and notes you changed from
Claude's draft are kept (without the student's name). The next drafts for that paper follow the
way the teachers marked.

The red-pen marks (ticks, crosses, margin notes) that Claude puts on the student's pages are also new in 1.5.

## Mentors' marking rules (new in 1.6.4)

Claude now marks with the 9 rules taught by experienced KPSC Mains mentors, the same rules the
AdaptIQ AI evaluation uses: read the question vertically and horizontally, the A–B / A–B–C models,
the introduction sets the band, only linked points earn marks, what loses and gains marks, and KPSC
leniency. For each answer Claude records three checks (did it answer the demand, does it give
examples, is it balanced when the directive needs both sides), and the desk refuses a Claude
draft whose mark is above the cap they set:

| Check | Highest mark |
|---|---|
| Missed the demand of the question | 30% of the maximum |
| No example, data, Article / Act / committee / case or scheme | half the maximum + 0.5 |
| One-sided where the directive needs both sides | half the maximum |

The caps hold back Claude's drafts only. Once you approve a question, its mark is your decision.
Two new feedback points: "Link each point to the question" and "Give the other side / both views".

## Answer copy layout (new in 1.6.5)

The evaluated copy the student receives now follows the layout the owner approved on 15 Dec 2026 —
the same as the AdaptIQ web page and the AI-evaluated copies:

- **Page 1 is the score card only**: total, level, the marks table and the overall remark.
- **Then the student's own pages, with every mark ON the answer** — nothing in a side margin:
  a **red ring** round a wrong point with the correct fact written beside it, a **red ^** where a
  missing point belongs with what to add, a **green highlight ★** on the ONE point that impressed
  most (one per question, with why), and small ticks. Every note sits right at its mark, on the
  blankest spot beside or between the lines; where writing is under it, a light white backing keeps
  both readable.
- **Right after each question's last page, its feedback**: what impressed, the note, points to
  improve, missed points, what to add, and a **better introduction and conclusion** next to one line
  on what the student wrote. It sits under the page when it fits, else on a page inserted right after
  it. A Kannada answer gets Kannada labels (ಮೆಚ್ಚುಗೆ ಪಡೆದ ಅಂಶ, ಪೀಠಿಕೆ, ಉಪಸಂಹಾರ, ನಿಮ್ಮದು, ಉತ್ತಮ).

Claude now drafts these for every answer (`intro` / `conclusion`, one `strong` mark, `circle` and
`caret` marks); `check` flags a Claude-drafted question without them or with more than one strong
mark. The marking screen has the new pens (**◯ Wrong**, **^ Add**, **★ Strong** — type the text,
then click; ◯ and ★ take two clicks for the corners) and Introduction / Conclusion boxes under the
note. Older drafts with crosses, margin notes and end comments still print: a cross becomes a ring
round the line, notes and end comments become ^ texts.

**More examiner marks (new in 1.6.6):** underline (good words), wavy line ("vague", "how?"), strike-through
with the correct word above, a "[" bracket for a passage that was not asked, "?" with a doubt ("source?"),
short notes at the spot ("Eg?", "no conclusion") and arrows that link two points — 8–12 marks on a 10-mark
answer, 12–18 on a 15 / 20-mark answer (at most 30). The marking screen has a tool for each.
Every mark — ticks and underlines too — carries a short reason (2–12 words) written at the mark, so the
student knows why it is there; the marking screen asks for it and `check` flags a Claude mark without one.
Marks follow the answer's quality strictly (the AdaptIQ AI's rule), and each question's feedback opens with
**Why this mark** — one line on how the mark was reached (`markWhy`, editable on the marking screen).

## Updates

Updates arrive automatically. To get one at once, type `/plugin marketplace update adaptiq`.

## Privacy

- Never share the marking key (`key.json`) or `AdaptIQ_Desk\.session.json` (your sign-in).
- Don't copy students' answers anywhere else. Run `clean --returned` (Claude offers it)
  to delete the files of copies you have returned.
