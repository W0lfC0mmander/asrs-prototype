"""End-to-end demo producing the evidence listed in report Section 8.4.
Run: python demo.py   (creates ./demo_out/)"""
import json, os, shutil
from asrs import audit, auth, demo_data as dd, export, pipeline, workbench
from asrs import synthetic as syn
from asrs.constants import *

out = "demo_out"
shutil.rmtree(out, ignore_errors=True); os.makedirs(out)
db_path = f"{out}/asrs.db"
conn = dd.build(db_path)

# Sheet: 0-4 genuine; 5 = proxy-signed (someone else's signature); 6 = blank; 7 genuine; 8 = no reference on file
sigs = [syn.signature(i, 50_000 + i) for i in range(5)] + [
    syn.signature(3, 50_005), None, syn.signature(7, 50_007), syn.signature(8, 50_008)]
sheet = syn.make_sheet(dd.NAMES, sigs, f"{out}/sheet_2026-11-03.jpg", seed=3)

res = pipeline.process_scan(conn, sheet, dd.SECTION, "2026-11-03", uploaded_by="ta1")
print("== Pipeline outcomes (Sequence 1 / start of Sequence 2) ==")
for i, sid, o in res["outcomes"]:
    print(f"  row {i}  {sid}  {dd.NAMES[i]:<14} -> {o}")

print("\n== Review queue (Decision Review Workbench) ==")
for it in workbench.get_pending(conn, dd.SECTION):
    print(f"  item {it['item_id']}  {it['student_id']}  {it['reason']:<22} band={it['band']}")

print("\n== Reviewer resolves flagged rows (Sequence 2) ==")
ta = auth.get_actor(conn, "ta1")
for it in workbench.get_pending(conn, dd.SECTION):
    status = PRESENT_CONFIRMED if it["student_id"] == "S008" else ABSENT
    workbench.submit_decision(conn, it["item_id"], status, ta, note="demo decision")
    print(f"  item {it['item_id']} {it['student_id']} -> {status} by ta1")

print("\n== Audit log query for this scan ==")
for e in audit.query_log(conn, scan_id=res["scan_id"]):
    p = json.loads(e["payload"])
    print(f"  #{e['entry_id']:<3} {e['event_type']:<17} {e['student_id']}  {e['actor']:<7} {p.get('outcome')}")

n = export.export_csv(conn, dd.SECTION, "2026-11-03", f"{out}/attendance_2026-11-03.csv")
print(f"\n== Export: {n} rows -> {out}/attendance_2026-11-03.csv ==")
print(open(f"{out}/attendance_2026-11-03.csv").read())
print(f"Review UI: ASRS_DB={db_path} python -m asrs.app")
