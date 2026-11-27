"""Review UI + HTTP interface for the Decision Review Workbench (FR-7, FR-11).
Run: python -m asrs.app  (set ASRS_DB to point at a database)."""
import os
from flask import Flask, g, Response, abort, jsonify, redirect, render_template_string, request
from . import auth, db, workbench
from .constants import *

PAGE = """<!doctype html><title>ASRS Review</title>
<style>body{font:16px system-ui;max-width:900px;margin:2rem auto;padding:0 1rem}
table{border-collapse:collapse;width:100%}td,th{border:1px solid #ccc;padding:.4rem .6rem;text-align:left}
img{border:1px solid #888;max-width:100%;background:#fff}.row{display:flex;gap:1rem}.row>div{flex:1}
.High{color:#0a7a2f}.Close{color:#b36b00}.Low,.Not{color:#b00020}button{padding:.5rem 1rem;margin:.2rem}</style>
{% block %}{% endblock %}"""

LIST = PAGE.replace("{% block %}{% endblock %}", """
<h1>Flagged rows – {{sid}}</h1>
{% if not items %}<p>Nothing waiting for review.</p>{% else %}
<table><tr><th>Student</th><th>Reason</th><th>Match confidence</th><th></th></tr>
{% for i in items %}<tr><td>{{i.name or i.student_id or 'Unidentified row'}}{% if i.overdue %} <b>(OVERDUE)</b>{% endif %}</td>
<td>{{i.reason}}</td><td class="{{i.band.split()[0]}}">{{i.band}}{% if i.confidence is not none %} ({{'%.2f'|format(i.confidence)}}){% endif %}</td>
<td><a href="/review/{{i.item_id}}">Review</a></td></tr>{% endfor %}</table>{% endif %}""")

DETAIL = PAGE.replace("{% block %}{% endblock %}", """
<p><a href="/sections/{{d.section_id}}/review">&larr; back</a></p>
<h1>{{d.student_id}} – {{d.session_date}}</h1>
<p>Reason flagged: <b>{{d.reason}}</b>. Match confidence: <b class="{{band.split()[0]}}">{{band}}</b>
{% if d.confidence is not none %}({{'%.2f'|format(d.confidence)}}){% endif %}</p>
<div class="row"><div><h3>Signed on sheet</h3>{% if d.scan_png %}<img src="/review/{{d.item_id}}/scan.png">{% else %}<p>No image</p>{% endif %}</div>
<div><h3>Reference on file</h3>{% if d.reference_png %}<img src="/review/{{d.item_id}}/reference.png">{% else %}<p>No reference on file</p>{% endif %}</div></div>
<form method="post" action="/review/{{d.item_id}}/decision">
<p>Signed in as <select name="reviewer_id">{% for u in staff %}<option value="{{u.user_id}}">{{u.name}} ({{u.role}})</option>{% endfor %}</select></p>
<p><input name="note" placeholder="Note (optional)" size="50"></p>
<button name="final_status" value="PRESENT_CONFIRMED">Confirm present</button>
<button name="final_status" value="ABSENT">Mark absent</button></form>""")


def create_app(db_path=None):
    app = Flask(__name__)
    path = db_path or os.environ.get("ASRS_DB", "asrs.db")

    def conn():
        if "db" not in g:
            g.db = db.connect(path)
        return g.db

    @app.teardown_appcontext
    def _close(_exc):
        c = g.pop("db", None)
        if c is not None:
            c.close()

    @app.get("/")
    def home():
        row = conn().execute("SELECT section_id FROM section_config LIMIT 1").fetchone()
        return redirect(f"/sections/{row['section_id']}/review") if row else ("No sections configured", 404)

    @app.get("/sections/<sid>/review")
    def review_list(sid):
        return render_template_string(LIST, sid=sid, items=workbench.get_pending(conn(), sid))

    @app.get("/review/<int:item_id>")
    def review_detail(item_id):
        c = conn()
        try:
            d = workbench.get_item_detail(c, item_id)
        except KeyError:
            abort(404)
        thr = c.execute("SELECT threshold FROM section_config WHERE section_id=?", (d["section_id"],)).fetchone()
        staff = c.execute("SELECT * FROM users WHERE role IN ('instructor','ta')").fetchall()
        return render_template_string(DETAIL, d=d, staff=staff,
                                      band=workbench.confidence_band(d["confidence"], thr["threshold"]))

    @app.get("/review/<int:item_id>/<which>.png")
    def image(item_id, which):
        d = workbench.get_item_detail(conn(), item_id)
        blob = d.get("scan_png" if which == "scan" else "reference_png")
        return Response(blob, mimetype="image/png") if blob else abort(404)

    def _decide(item_id, reviewer_id, final_status, note):
        c = conn()
        try:
            workbench.submit_decision(c, item_id, final_status, auth.get_actor(c, reviewer_id), note)
        except PermissionError as e:
            return {"error": str(e)}, 403
        except (ValueError, KeyError) as e:
            return {"error": str(e)}, 400
        return {"ok": True}, 200

    @app.get("/api/sections/<sid>/pending")
    def api_pending(sid):
        items = workbench.get_pending(conn(), sid)
        return jsonify([{k: v for k, v in i.items()} for i in items])

    @app.post("/api/review/<int:item_id>/decision")
    def api_decide(item_id):
        j = request.get_json(force=True)
        body, code = _decide(item_id, j.get("reviewer_id"), j.get("final_status"), j.get("note"))
        return jsonify(body), code

    @app.post("/review/<int:item_id>/decision")
    def form_decide(item_id):
        f = request.form
        body, code = _decide(item_id, f["reviewer_id"], f["final_status"], f.get("note"))
        if code != 200:
            return body["error"], code
        sid = conn().execute("SELECT section_id FROM review_items WHERE item_id=?", (item_id,)).fetchone()[0]
        return redirect(f"/sections/{sid}/review")

    return app


if __name__ == "__main__":
    create_app().run(debug=False, port=5000)
