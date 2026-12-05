"""Local web UI for ASRS. Run:  python -m asrs.app   then open http://127.0.0.1:5000

Single-user, localhost-only prototype: "Signed in as" is a dropdown, not a login (see README).
Student data stays in ./data (database + uploaded sheets), which is git-ignored.
"""
import os
import re
import tempfile
import uuid
from datetime import date as _date

from flask import (Flask, Response, abort, flash, g, jsonify, make_response, redirect, render_template,
                   request, send_file, url_for)
from werkzeug.utils import secure_filename

from . import audit, auth, db, export, jobs, policy, queries, reference_store, service, workbench
from .constants import *

DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")


def create_app(db_path=None, data_dir=None, sync_jobs=False):
    app = Flask(__name__)
    data_dir = data_dir or os.environ.get("ASRS_DATA", "data")
    uploads = os.path.join(data_dir, "uploads")
    os.makedirs(uploads, exist_ok=True)
    path = db_path or os.environ.get("ASRS_DB") or os.path.join(data_dir, "asrs.db")
    app.secret_key = os.urandom(16)
    app.config["MAX_CONTENT_LENGTH"] = 120 * 1024 * 1024

    c0 = db.connect(path)                                       # first run: create default staff accounts
    if c0.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0:
        with c0:
            c0.executemany("INSERT INTO users VALUES(?,?,?)",
                           [("instructor", "Instructor", "instructor"), ("ta", "Teaching assistant", "ta")])
    c0.close()

    # ---- helpers ---------------------------------------------------------------------------
    def conn():
        if "db" not in g:
            g.db = db.connect(path)
        return g.db

    @app.teardown_appcontext
    def _close(_exc):
        c = g.pop("db", None)
        if c is not None:
            c.close()

    def staff_users():
        return conn().execute("SELECT * FROM users WHERE role IN ('instructor','ta') ORDER BY role, name").fetchall()

    def me():
        uid = request.cookies.get("asrs_user")
        try:
            return auth.get_actor(conn(), uid)
        except PermissionError:
            row = staff_users()
            return auth.get_actor(conn(), row[0]["user_id"]) if row else None

    @app.context_processor
    def inject():
        actor = me()
        return {"me": actor, "staff": staff_users(), "bands": workbench.CLOSE_CALL_MARGIN}

    def save_upload(field="sheet"):
        f = request.files.get(field)
        if not f or not f.filename:
            raise service.UploadError("Choose a file to upload.")
        p = os.path.join(uploads, f"{uuid.uuid4().hex[:8]}_{secure_filename(f.filename) or 'sheet'}")
        f.save(p)
        return p

    def enroll_summary(r):
        bits = [f"Found {r['students']} student{'' if r['students'] == 1 else 's'} on the roster and saved "
                f"{r['references']} reference signature{'' if r['references'] == 1 else 's'}."]
        if r["no_signature"]:
            bits.append(f"{r['no_signature']} student{'' if r['no_signature'] == 1 else 's'} on the sheet had not signed, "
                        "so there is no reference for them yet.")
        if r["unreadable"]:
            bits.append(f"{r['unreadable']} signature{'' if r['unreadable'] == 1 else 's'} could not be tied to a printed name.")
        if r["pages_skipped"]:
            bits.append(f"Page{'s' if len(r['pages_skipped']) > 1 else ''} {', '.join(map(str, r['pages_skipped']))} "
                        "had no ruled table and w" + ("ere" if len(r["pages_skipped"]) > 1 else "as") + " skipped.")
        return " ".join(bits)

    def start_job(fn, title, done_url, summarize=None):
        jid = jobs.submit(fn, sync=sync_jobs, title=title, on_done_url=lambda _r: done_url, summarize=summarize)
        return redirect(url_for("job_page", jid=jid))

    def back(default):
        return redirect(request.referrer or default)

    @app.errorhandler(413)
    def too_big(_e):
        flash("That file is too large (limit 120 MB).", "bad")
        return redirect(request.referrer or "/")

    # ---- dashboard + classes -----------------------------------------------------------------
    @app.get("/")
    def home():
        return render_template("home.html", classes=queries.classes(conn()))

    @app.route("/classes/new", methods=["GET", "POST"])
    def class_new():
        if request.method == "GET":
            return render_template("class_new.html")
        actor, sid = me(), request.form.get("name", "").strip()
        try:
            thr = float(request.form.get("threshold", "0.77"))
            if not 0 <= thr <= 1:
                raise ValueError
        except ValueError:
            flash("The match threshold must be a number between 0 and 1.", "bad")
            return redirect(url_for("class_new"))
        try:
            service.create_section(conn(), actor, sid, thr)
            sheet = save_upload("sheet") if request.files.get("sheet") and request.files["sheet"].filename else None
        except (service.UploadError, PermissionError) as e:
            flash(str(e), "bad")
            return redirect(url_for("class_new"))
        if not sheet:
            flash(f"Class “{sid}” created. Add a first-week sheet to enroll reference signatures.", "ok")
            return redirect(url_for("class_page", sid=sid))

        def work(progress):
            c = db.connect(path)
            try:
                return service.enroll_from_sheet(c, actor, sid, sheet, progress)
            finally:
                c.close()
        return start_job(work, f"Setting up {sid}", url_for("class_page", sid=sid), enroll_summary)

    @app.get("/classes/<sid>")
    def class_page(sid):
        try:
            thr, _ = policy.get_config(conn(), sid)
        except KeyError:
            abort(404)
        info = next(c for c in queries.classes(conn()) if c["id"] == sid)
        return render_template("class.html", sid=sid, info=info, sessions=queries.sessions(conn(), sid),
                               roster=queries.roster(conn(), sid), today=_date.today().isoformat())

    @app.post("/classes/<sid>/references")
    def class_references(sid):
        actor = me()
        try:
            sheet = save_upload("sheet")
        except service.UploadError as e:
            flash(str(e), "bad"); return back(url_for("class_page", sid=sid))

        def work(progress):
            c = db.connect(path)
            try:
                return service.enroll_from_sheet(c, actor, sid, sheet, progress)
            finally:
                c.close()
        return start_job(work, f"Adding reference signatures to {sid}", url_for("class_page", sid=sid), enroll_summary)

    @app.post("/classes/<sid>/threshold")
    def class_threshold(sid):
        try:
            thr = float(request.form["threshold"])
            if not 0 <= thr <= 1:
                raise ValueError
            policy.set_config(conn(), me(), sid, thr, policy.get_config(conn(), sid)[1])
            flash(f"Match threshold set to {thr:.2f}. Applies to sheets uploaded from now on.", "ok")
        except ValueError:
            flash("The match threshold must be a number between 0 and 1.", "bad")
        except PermissionError as e:
            flash(str(e), "bad")
        return redirect(url_for("class_page", sid=sid))

    @app.post("/classes/<sid>/upload")
    def class_upload(sid):
        actor, d = me(), request.form.get("session_date", "")
        if not DATE_RE.fullmatch(d):
            flash("Pick the class date for this sheet.", "bad"); return redirect(url_for("class_page", sid=sid))
        try:
            sheet = save_upload("sheet")
        except service.UploadError as e:
            flash(str(e), "bad"); return redirect(url_for("class_page", sid=sid))

        def work(progress):
            c = db.connect(path)
            try:
                return service.process_sheet(c, actor, sid, d, sheet, progress)
            finally:
                c.close()
        return start_job(work, f"Reading the {d} sheet for {sid}", url_for("session_page", sid=sid, date=d))

    # ---- background job pages ------------------------------------------------------------------
    @app.get("/jobs/<jid>")
    def job_page(jid):
        job = jobs.get(jid) or abort(404)
        return render_template("job.html", job=job)

    @app.get("/jobs/<jid>.json")
    def job_json(jid):
        job = jobs.get(jid) or abort(404)
        return jsonify({k: job[k] for k in ("status", "progress", "message", "error", "url", "summary")})

    # ---- one class session: results ------------------------------------------------------------
    @app.get("/classes/<sid>/sessions/<date>")
    def session_page(sid, date):
        if not DATE_RE.fullmatch(date):
            abort(404)
        try:
            thr, _ = policy.get_config(conn(), sid)
        except KeyError:
            abort(404)
        rows = queries.session_rows(conn(), sid, date, thr)
        if not rows:
            abort(404)
        count = lambda st: sum(r["state"] == st for r in rows)
        return render_template("session.html", sid=sid, date=date, rows=rows, thr=thr,
                               counts={"auto": count("auto"), "pending": count("pending"),
                                       "resolved": count("resolved"), "duplicate": count("duplicate")},
                               missing=queries.not_on_sheet(conn(), sid, date))

    @app.post("/classes/<sid>/sessions/<date>/decide")
    def session_decide(sid, date):
        try:
            workbench.override_attendance(conn(), student_id=request.form["student_id"], section_id=sid,
                                          session_date=date, final_status=request.form["final_status"],
                                          reviewer=me(), note="set from results page")
            flash("Saved.", "ok")
        except (PermissionError, ValueError, KeyError) as e:
            flash(str(e), "bad")
        return back(url_for("session_page", sid=sid, date=date))

    def send_export(sid, date, kind, suffix, mimetype, name, fn):
        if not DATE_RE.fullmatch(date):
            abort(404)
        tmp = tempfile.NamedTemporaryFile(suffix=suffix, delete=False)
        tmp.close()
        fn(conn(), sid, date, tmp.name)
        with conn():
            audit.log(conn(), "EXPORT", me().user_id, {"section_id": sid, "session_date": date, "format": kind})
        resp = send_file(tmp.name, mimetype=mimetype, as_attachment=True, download_name=name)
        resp.call_on_close(lambda: os.unlink(tmp.name))
        return resp

    @app.get("/classes/<sid>/sessions/<date>/export.csv")
    def session_export(sid, date):
        return send_export(sid, date, "csv", ".csv", "text/csv", f"attendance_{sid}_{date}.csv", export.export_csv)

    @app.get("/classes/<sid>/sessions/<date>/export-canvas.csv")
    def session_export_canvas(sid, date):
        return send_export(sid, date, "canvas-csv", ".csv", "text/csv", f"canvas_import_{sid}_{date}.csv",
                           export.export_canvas_csv)

    @app.get("/classes/<sid>/sessions/<date>/export.xlsx")
    def session_export_xlsx(sid, date):
        return send_export(sid, date, "xlsx", ".xlsx",
                           "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                           f"attendance_{sid}_{date}.xlsx", export.export_xlsx)

    # ---- images ------------------------------------------------------------------------------
    def png(blob):
        if not blob:
            abort(404)
        r = Response(blob, mimetype="image/png")
        r.headers["Cache-Control"] = "private, max-age=300"
        return r

    @app.get("/scanrow/<scan_id>/<int:row>.png")
    def scanrow_png(scan_id, row):
        r = conn().execute("SELECT png FROM display_images WHERE kind='row' AND key1=? AND key2=?", (scan_id, row)).fetchone()
        if r is None:
            r = conn().execute("SELECT crop AS png FROM row_records WHERE scan_id=? AND row_index=?", (scan_id, row)).fetchone()
        return png(r["png"] if r else None)

    @app.get("/student/<path:sid>/reference.png")
    def student_ref(sid):
        r = conn().execute("SELECT version, image FROM reference_signatures WHERE student_id=? ORDER BY version DESC LIMIT 1", (sid,)).fetchone()
        if r is None:
            abort(404)
        d = conn().execute("SELECT png FROM display_images WHERE kind='ref' AND key1=? AND key2=?", (sid, r["version"])).fetchone()
        return png(d["png"] if d else r["image"])

    # ---- review queue ------------------------------------------------------------------------
    @app.get("/sections/<sid>/review")
    def review_list(sid):
        return render_template("review_list.html", sid=sid, items=workbench.get_pending(conn(), sid))

    @app.get("/review/<int:item_id>")
    def review_detail(item_id):
        c = conn()
        try:
            d = workbench.get_item_detail(c, item_id)
        except KeyError:
            abort(404)
        thr = c.execute("SELECT threshold FROM section_config WHERE section_id=?", (d["section_id"],)).fetchone()["threshold"]
        pend = workbench.get_pending(c, d["section_id"])
        ids = [p["item_id"] for p in pend]
        name = c.execute("SELECT name FROM students WHERE student_id=?", (d["student_id"],)).fetchone()
        info = c.execute("SELECT ocr_name FROM row_info WHERE scan_id=? AND row_index=?", (d["scan_id"], d["row_index"])).fetchone()
        return render_template("review_detail.html", d=d, band=workbench.confidence_band(d["confidence"], thr),
                               name=name["name"] if name else None, ocr_name=info["ocr_name"] if info else None,
                               pos=(ids.index(item_id) + 1) if item_id in ids else None, total=len(ids),
                               thr=thr, pending=d["status"] == "PENDING")

    @app.get("/review/<int:item_id>/<which>.png")
    def image(item_id, which):
        d = workbench.get_item_detail(conn(), item_id)
        return png(d.get("scan_png" if which == "scan" else "reference_png"))

    def _decide(item_id, reviewer_id, final_status, note):
        c = conn()
        try:
            workbench.submit_decision(c, item_id, final_status, auth.get_actor(c, reviewer_id), note)
        except PermissionError as e:
            return {"error": str(e)}, 403
        except (ValueError, KeyError) as e:
            return {"error": str(e)}, 400
        return {"ok": True}, 200

    @app.post("/review/<int:item_id>/decision")
    def form_decide(item_id):
        f = request.form
        actor = me()
        body, code = _decide(item_id, actor.user_id if actor else None, f["final_status"], f.get("note"))
        if code != 200:
            flash(body["error"], "bad")
            return redirect(url_for("review_detail", item_id=item_id))
        row = conn().execute("SELECT section_id FROM review_items WHERE item_id=?", (item_id,)).fetchone()
        sid = row["section_id"]
        nxt = [p["item_id"] for p in workbench.get_pending(conn(), sid)]
        later = [i for i in nxt if i > item_id] or nxt
        if later:
            return redirect(url_for("review_detail", item_id=later[0]))
        flash("That was the last flagged row. Nice work.", "ok")
        return redirect(url_for("class_page", sid=sid))

    # ---- audit + identity ----------------------------------------------------------------------
    @app.get("/audit")
    def audit_page():
        ev, st = request.args.get("event") or None, request.args.get("student") or None
        types = [r[0] for r in conn().execute("SELECT DISTINCT event_type FROM audit_log ORDER BY 1")]
        return render_template("audit.html", entries=queries.audit_view(conn(), st, ev), types=types, event=ev, student=st)

    @app.post("/whoami")
    def whoami():
        resp = make_response(redirect(request.referrer or "/"))
        resp.set_cookie("asrs_user", request.form.get("user_id", ""), samesite="Strict")
        return resp

    # ---- JSON API (FR-11) ------------------------------------------------------------------
    @app.get("/api/sections/<sid>/pending")
    def api_pending(sid):
        return jsonify(workbench.get_pending(conn(), sid))

    @app.post("/api/review/<int:item_id>/decision")
    def api_decide(item_id):
        j = request.get_json(force=True)
        body, code = _decide(item_id, j.get("reviewer_id"), j.get("final_status"), j.get("note"))
        return jsonify(body), code

    return app


if __name__ == "__main__":
    create_app().run(host="127.0.0.1", port=int(os.environ.get("PORT", 5000)), debug=False, threaded=True)
