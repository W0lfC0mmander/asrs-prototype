# Contributing to ASRS

Thanks for helping with the Attendance Signature Recognition System (ASRS), a CEN 4010 course project.
Read the [README](README.md) first for what the system does and how its components fit together.

## Set up

1. Use Python 3.13.
2. Install the system programs `tesseract-ocr` (reads printed names) and `poppler-utils` (opens PDFs).
3. Install the Python packages: `pip install -r requirements.txt`
4. Run the web app with `python -m asrs.app` and open http://127.0.0.1:5000, or run `python demo.py` for an
   end-to-end synthetic example.

## Run the tests

    python -m unittest discover -s tests -v

All tests must pass before you open a pull request. Add a test for every behavior you change or add. Tests use
synthetic signatures only.

## Rules that must not break

These controls are the core of the design (see the README and the Solution Design Report):

- **The matcher only returns a score.** `matcher.py` never sets a status.
- **The system never marks anyone Absent.** `policy.classify` can only return `AUTO_PRESENT` or `NEEDS_REVIEW`, and
  `attendance.write_status` rejects any automatic write other than `PRESENT_VERIFIED`.
- **Only the record store writes a status**, and it writes the audit entry in the same transaction.
- **The audit log is append-only.** Do not add code that updates or deletes audit rows.
- **A person can override any record.** Keep the previous status in the audit payload.

A change that touches `policy.py`, `attendance.py` or `audit.py` needs a line-by-line review and a test showing the
rules above still hold.

## Privacy

Real student sheets and signatures are education records (FERPA). Never commit them. `.gitignore` excludes PDFs,
images, databases and the `data/` folder; do not work around it. Use synthetic data (`asrs/synthetic.py`) for
tests and examples.

## Submit a change

1. Open an issue describing the bug or idea, or comment on an existing one.
2. Create a branch from `main`, make your change, and run the tests.
3. Write a clear commit message that says what changed and why.
4. Open a pull request that describes the change and links the issue.

## Reporting bugs

Include the steps to reproduce, what you expected, what happened, and your Python version. Do not attach real
student sheets; describe the layout or use a synthetic sheet instead.
