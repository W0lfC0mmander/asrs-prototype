# ASRS prototype (CEN 4010)

Rudimentary implementation of the Decision Intelligence pipeline from the Assignment 2
Solution Design Report. Python 3.13 + OpenCV/NumPy/SciPy + SQLite + Flask. Runs on synthetic signatures only.

## Run
    python demo.py                      # end-to-end evidence for report Section 8.4 -> demo_out/
    python -m unittest discover -s tests -v
    python evaluate.py                  # score separability (FR-4 / NFR-8 baseline)
    ASRS_DB=demo_out/asrs.db python -m asrs.app   # Review UI at http://localhost:5000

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

## Known limitations (not yet built)
- **OCR of printed names is stubbed:** students are identified by roster order (Section 8.1 step 2).
- Segmentation assumes an unskewed, single-page, ruled table.
- Matcher is a classical baseline. Threshold 0.55 comes from synthetic data and **must be re-derived on real
  consented signatures** before any real use (NFR-8).
- NFR-1/NFR-2 not met: no encryption at rest/TLS, and "login" is a user-id lookup with no passwords.
- NFR-5 (50 students < 5 min) not yet measured; sheets over ~18 rows per page are untested.

## AI-assistance record (report Section 8.3)
Claude generated the scaffold, matcher, synthetic fixtures, and tests. Review line by line before submitting:
`policy.py`, `attendance.py`, `audit.py`. The 0.55 threshold was suggested by `evaluate.py`, not validated on real data.
