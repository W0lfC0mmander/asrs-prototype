"""Tiny in-memory background-job runner so the browser can show progress while OCR runs.
State lives in this process only (fine for a single-user localhost tool)."""
import threading
import uuid

_JOBS, _LOCK = {}, threading.Lock()


def submit(fn, *, sync=False, title="", on_done_url=None, summarize=None):
    """fn(progress) runs in a thread; progress(fraction, message) updates the job. Returns job id."""
    jid = uuid.uuid4().hex[:10]
    job = {"id": jid, "title": title, "status": "running", "progress": 0.0, "message": "Starting…",
           "error": None, "result": None, "url": None, "summary": None}
    with _LOCK:
        _JOBS[jid] = job

    def progress(frac, msg):
        job["progress"], job["message"] = max(0.0, min(1.0, frac)), msg

    def run():
        try:
            job["result"] = fn(progress)
            job["status"], job["progress"], job["message"] = "done", 1.0, "Finished"
            if callable(summarize):
                job["summary"] = summarize(job["result"])
            if callable(on_done_url):
                job["url"] = on_done_url(job["result"])
        except Exception as e:                       # shown to the person; details stay in the audit log
            job["status"], job["error"] = "error", str(e) or e.__class__.__name__

    if sync:
        run()
    else:
        threading.Thread(target=run, daemon=True).start()
    return jid


def get(jid):
    return _JOBS.get(jid)
