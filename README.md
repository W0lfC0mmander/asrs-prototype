# ASRS prototype (CEN 4010)

A working prototype of the Decision Intelligence pipeline described in the ASRS Solution Design Report.
Python 3.13 + OpenCV/NumPy/SciPy + SQLite + Flask. Built and tested on synthetic signatures, and evaluated locally on real sheets that are not included.

Repository: https://github.com/W0lfC0mmander/asrs-prototype

## Purpose
ASRS (Attendance Signature Recognition System) helps an instructor or TA take attendance from a paper sign-in sheet.
It reads a scanned or photographed sheet, compares each signature with that student's stored reference signature,
and marks a student present automatically only when the match is strong. Every other row goes to a person for a
decision. The system never marks anyone absent on its own, and every decision is written to an append-only audit log.
The project came from a real problem: a student who signed the sheet was marked absent after a manual check.

## Architecture summary
ASRS follows the Decision Intelligence pipeline: gather evidence, score a candidate match, apply a policy, and route
anything uncertain to an accountable human. The matcher only returns a score, the policy engine turns the score into
"auto-present" or "needs review", and the record store is the only code that writes an attendance status. See the
component map and "How the key controls are enforced" below, and the Solution Design Report for the full design and test evidence.

## Prerequisites
Python 3.13, plus the `tesseract-ocr` and `poppler-utils` programs (see the setup steps below).

## Web app (recommended)
    pip install -r requirements.txt     # also needs the tesseract-ocr and poppler-utils programs
    python -m asrs.app                  # then open http://127.0.0.1:5000
1. **New class** - upload the first-week sheet; the program builds the roster and each student's reference signature.
2. **Upload a sheet** - drag in a photo/PDF, pick the date, and watch the progress bar (about 15 s per page).
3. **Results** - verified-present rows, rows needing review, and roster students not found on the sheet.
4. **Review** - side-by-side signatures; **P** = present, **A** = absent, the next flagged row opens automatically.
5. **Export** a session as a Canvas gradebook CSV, an Excel file, or a plain CSV (the Canvas file leaves unreviewed students blank, never zero), or browse the **Audit log**.
Runs on 127.0.0.1 only. The database and uploaded sheets live in `./data` (git-ignored). "Signed in as" is a dropdown,
not a login. Pass a different folder with `ASRS_DATA=/path python -m asrs.app`.

## Configuration
| Setting | What it does | Default |
|---|---|---|
| `ASRS_DATA` | Folder for the database and uploaded sheets | `./data` (git-ignored) |
| `ASRS_DB` | Path of the database file | `<ASRS_DATA>/asrs.db` |
| Match threshold | Score a signature needs to be auto-marked present; set per class when the class is created | 0.77 (calibrated on real sheets) |

## Command-line scripts
    python demo.py                      # end-to-end synthetic demo; writes to demo_out/
    python -m unittest discover -s tests -v
    python evaluate.py                  # score separability (FR-4 / NFR-8 baseline)
    ASRS_DB=demo_out/asrs.db python -m asrs.app   # Review UI at http://localhost:5000

## Sample and authorized data
- **Use synthetic data to try the system.** `python demo.py` builds a synthetic sheet and runs it end to end, and
  `asrs/synthetic.py` generates sheets for tests. No real student data is needed.
- **Real sheets are education records (FERPA).** Only use real sign-in sheets with the instructor's approval, keep them on
  your own computer, and never commit them. `.gitignore` excludes PDFs, images, databases and the `data/` folder.
- **Reference signatures** come from an authorized first-week sheet, uploaded by an instructor or TA when a class is created.

## Component map
| Report component | Module |
|---|---|
| Context + Rules Integration (intake, segmentation, reference lookup) | `intake.py`, `pipeline.py`, `reference_store.py` |
| GenAI Option Framing Service (similarity score only) | `matcher.py` |
| Policy Engine (only place a score becomes a decision) | `policy.py` |
| Decision Review Workbench + Review UI | `workbench.py`, `app.py` |
| Attendance Record Store (only writer of statuses) | `attendance.py` |
| Audit Log Service (append-only via DB triggers) | `audit.py`, `db.py` |
| Export / Integration Adapter | `export.py` |

## How the key controls are enforced
- **NFR-6 no auto-absent:** `policy.classify` can only return AUTO_PRESENT or NEEDS_REVIEW, and
  `attendance.write_status` independently rejects any AUTO write other than PRESENT_VERIFIED.
- **NFR-3 traceability:** `write_status` writes the audit entry in the same transaction as the status.
  Reviewer decisions also close the queue item in that transaction.
- **NFR-7:** `workbench.override_attendance` lets staff override any record, including auto ones;
  the previous status is kept in the audit payload.
- **FR-12:** enrollment and threshold changes require instructor/TA; denied attempts are logged.

## Results on real sign-in sheets (6 class sheets, reference = first-week sheet)
Run: `python evaluate_real.py --reference week1.pdf --tests week2.pdf ...` (pass your own PDFs; they are never committed).
Calibrated on the first two later sheets, scored on the last three (73 enrolled references, 177 held-out genuine pairs):

| Measure | Result |
|---|---|
| Table found / layout read | 18 of 22 pages (the other 4 are free-form overflow pages) |
| Genuine-vs-impostor separation (AUC) | 0.62 (synthetic data: ~0.99) |
| Identify the right student among 73 (top-1 / top-5) | 21% / 31% (chance: 1.4%) |
| At the calibrated threshold (0.77): false-accept / auto-marked genuine | 1.4% / 19% |

**Conclusion:** the pipeline, policy engine, review queue and audit trail work on real sheets, and the system
never auto-marks absent. But the classical matcher is too weak to save much reviewer time on real handwriting
(students also change style week to week). Replacing `matcher.py` with a learned verifier is the main next step.
No hand-labelled ground truth exists: later signatures are assumed genuine for the row's student.

## Known limitations (not yet built)
- `pipeline.py` (synthetic sheets) still identifies students by roster order. Real photographed sheets use
  `photoscan.py` + `identity.py` (OCR of names/Z-Numbers), exercised by `evaluate_real.py` and `run_real_sheet.py`.
- Free-form overflow pages (students writing their own names outside the table) are skipped, not guessed at.
- Matcher is a classical baseline. Threshold 0.55 comes from synthetic data and **must be re-derived on real
  consented signatures** before any real use (NFR-8).
- NFR-1/NFR-2 not met: no encryption at rest/TLS, and "login" is a user-id lookup with no passwords.
- NFR-5 (50 students < 5 min) not yet measured. Reading a real sheet page takes ~5 s for table detection plus ~10 s of OCR.

## AI-assistance record
Claude generated the scaffold, matcher, synthetic fixtures, and tests. The author reviewed the control code
(`policy.py`, `attendance.py`, `audit.py`) line by line. The 0.55 threshold came from `evaluate.py` on synthetic data and
must not be used on real sheets; the default of 0.77 was calibrated on real sheets.

### Exporting to Canvas
Create a points assignment in Canvas named like the CSV header (e.g. `Attendance 2026-09-29`), then
Gradebook > Import and choose `canvas_import_<class>_<date>.csv`. Present = 1, Absent = 0; students still
waiting for review are left blank so Canvas makes no change. The Z-Number goes in the `SIS User ID` column;
if your school uses it as the SIS Login ID instead, move it before importing. Check Canvas's import preview.
