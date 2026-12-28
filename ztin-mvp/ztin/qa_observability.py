"""Local, account-scoped QA evidence. Dashboard reads never contact external services."""
import time
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Literal

from fastapi import Depends, Request
from fastapi.responses import HTMLResponse, JSONResponse

from . import browser_sessions, qa_reconciliation, qa_telemetry
from .qa_analytics import configuration

STATIC = Path(__file__).parent / "static"
LIMIT = 100
DAY = 86400
NO_STORE = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}
CSP = "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
READ_SUCCESS = {"observed", "duplicate_observed", "aggregate_observed", "not_observed"}


def _counts(c, sql, args):
    return {row["state"]: row["n"] for row in c.execute(sql, args)}


def dashboard(c, user_id, days, stamp):
    # Inclusive UTC calendar dates, ending at the snapshot timestamp.
    today = datetime.fromtimestamp(stamp, timezone.utc).date()
    first = today - timedelta(days=days-1)
    start = int(datetime.combine(first, datetime.min.time(), timezone.utc).timestamp())
    bounds = (user_id, start, stamp)
    session_where = "account_id=? AND started BETWEEN ? AND ?"
    summary = dict(c.execute(f"""SELECT COUNT(*) attempts,
        COUNT(CASE WHEN state='passed' THEN 1 END) passed,
        COUNT(CASE WHEN state NOT IN ('passed','running') THEN 1 END) failed,
        COUNT(CASE WHEN state='running' THEN 1 END) running,
        ROUND(AVG(CASE WHEN state!='running' AND elapsed_ms>0 THEN elapsed_ms END)) average_ms
        FROM browser_qa_sessions WHERE {session_where}""", bounds).fetchone())
    completed = summary["passed"] + summary["failed"]
    summary["pass_rate"] = round(100*summary["passed"]/completed, 1) if completed else None
    daily_rows = c.execute(f"""SELECT date(started,'unixepoch') day,COUNT(*) attempts,
        COUNT(CASE WHEN state='passed' THEN 1 END) passed,
        COUNT(CASE WHEN state NOT IN ('passed','running') THEN 1 END) failed,
        COUNT(CASE WHEN state='running' THEN 1 END) running,
        ROUND(AVG(CASE WHEN state!='running' AND elapsed_ms>0 THEN elapsed_ms END)) average_ms
        FROM browser_qa_sessions WHERE {session_where} GROUP BY day""", bounds).fetchall()
    daily = {row["day"]: dict(row) for row in daily_rows}
    trend = [daily.get(day, {"day":day,"attempts":0,"passed":0,"failed":0,"running":0,"average_ms":None})
             for day in ((first+timedelta(days=i)).isoformat() for i in range(days))]
    viewports = [dict(row) for row in c.execute(f"""SELECT viewport,COUNT(*) attempts,
        COUNT(CASE WHEN state='passed' THEN 1 END) passed,
        COUNT(CASE WHEN state NOT IN ('passed','running') THEN 1 END) failed,
        ROUND(AVG(CASE WHEN state!='running' AND elapsed_ms>0 THEN elapsed_ms END)) average_ms
        FROM browser_qa_sessions WHERE {session_where} GROUP BY viewport ORDER BY viewport""", bounds)]
    sessions = [dict(row) for row in c.execute(f"""SELECT id,viewport,started,finished,state,elapsed_ms,schedule_id
        FROM browser_qa_sessions WHERE {session_where} ORDER BY started DESC,id DESC LIMIT ?""", (*bounds,LIMIT))]
    schedules = _counts(c, """SELECT state,COUNT(*) n FROM browser_qa_schedules
        WHERE account_id=? AND created BETWEEN ? AND ? GROUP BY state""", bounds)
    report_from = """ FROM browser_qa_reports r JOIN browser_qa_schedules j ON j.id=r.schedule_id
        WHERE j.account_id=? AND COALESCE(r.attempted,j.created) BETWEEN ? AND ? """
    delivery = _counts(c, "SELECT r.state,COUNT(*) n"+report_from+"GROUP BY r.state", bounds)
    # Legacy reports cannot provide exact-reference confirmation.
    receipts = _counts(c, """SELECT CASE WHEN r.report_ref IS NULL THEN 'legacy_aggregate_only'
        ELSE COALESCE(r.verification_state,'unchecked') END state, COUNT(*) n"""+report_from+
        "AND r.state IN ('http_accepted','delivery_unknown') GROUP BY 1", bounds)
    auto = _counts(c, """SELECT COALESCE(r.auto_state,'not_started') state,COUNT(*) n"""+report_from+
        "AND r.report_ref IS NOT NULL AND r.state IN ('http_accepted','delivery_unknown') GROUP BY 1", bounds)
    reports = [dict(row) for row in c.execute("""SELECT r.schedule_id,r.property_id,r.measurement_id,r.report_ref,
        r.state delivery_state,r.attempted,r.finished,r.verification_state,r.observed_count,r.verified_at,
        r.auto_state,r.auto_attempts,r.auto_next_at"""+report_from+
        "ORDER BY COALESCE(r.attempted,j.created) DESC,r.schedule_id DESC LIMIT ?", (*bounds,LIMIT))]
    for row in reports:
        if not row["report_ref"]:
            row["receipt_kind"] = "legacy_aggregate_only" if row["delivery_state"] in ("http_accepted","delivery_unknown") else "not_submitted"
        else:
            row["receipt_kind"] = "exact_reference"
            if row["auto_state"] is None and row["attempted"] and row["delivery_state"] in ("http_accepted","delivery_unknown"):
                row["auto_next_at"] = row["attempted"] + qa_reconciliation.INITIAL_DELAY
    checks_from = """ FROM browser_qa_receipt_checks k JOIN browser_qa_schedules j ON j.id=k.schedule_id
        WHERE j.account_id=? AND k.started BETWEEN ? AND ? """
    checks = [dict(row) for row in c.execute("SELECT k.schedule_id,k.started,k.finished,k.mode,k.state,k.observed_count"+
        checks_from+"ORDER BY k.started DESC,k.id DESC LIMIT ?", (*bounds,LIMIT))]
    check_total = c.execute("SELECT COUNT(*)"+checks_from,bounds).fetchone()[0]
    config = configuration(c,user_id)
    latest = None
    if config["enabled"]:
        latest = c.execute("""SELECT r.verified_at,r.verification_state FROM browser_qa_reports r
            JOIN browser_qa_schedules j ON j.id=r.schedule_id
            WHERE j.account_id=? AND r.property_id=? AND r.measurement_id=? AND r.verified_at IS NOT NULL
            ORDER BY r.verified_at DESC,r.schedule_id DESC LIMIT 1""",
            (user_id,config["property_id"],config["measurement_id"])).fetchone()
    connection = {"destination": config["enabled"], "property_id":config.get("property_id"),
        "measurement_id":config.get("measurement_id"),"oauth_configured":qa_reconciliation.configured() and config["enabled"],
        "auto_enabled":qa_reconciliation.auto_enabled() and config["enabled"],
        "summary_enabled":qa_telemetry.telemetry_config(c,user_id)["enabled"],
        "browser_enabled":browser_sessions.enabled(),"scheduler_enabled":browser_sessions.scheduler_enabled(),
        "last_check_at":latest["verified_at"] if latest else None,
        "last_check_state":latest["verification_state"] if latest else None}
    state = connection["last_check_state"]
    connection["health"] = ("not_configured" if not connection["oauth_configured"] else
        "read_succeeded" if state in READ_SUCCESS else "checking" if state=="checking" else
        "read_error" if state else "not_checked")
    alerts = []
    def alert(level, code, count, message):
        if count:
            alerts.append({"level":level,"code":code,"count":count,"message":message})
    alert("warning","browser_failures",summary["failed"],"Local browser QA failures or interruptions.")
    alert("warning","duplicate_receipts",receipts.get("duplicate_observed",0),"Exact report references with duplicate GA4 events.")
    alert("warning","delivery_errors",sum(n for k,n in delivery.items() if k in
        ("validation_failed","http_rejected","delivery_unknown","blocked","expired","interrupted")),"QA summary delivery failed, was blocked, or remains uncertain.")
    alert("warning","auto_blocked",sum(auto.get(k,0) for k in ("blocked","exhausted","expired")),"Automatic receipt checking blocked, expired, or exhausted.")
    alert("info","unconfirmed",sum(n for k,n in receipts.items() if k not in
        ("observed","duplicate_observed","legacy_aggregate_only")),"Exact GA4 receipts not yet confirmed; missing rows do not prove loss.")
    alert("info","legacy",receipts.get("legacy_aggregate_only",0),"Legacy aggregate-only summaries cannot prove individual receipts.")
    alert("warning","connection_error",int(connection["health"]=="read_error"),"Most recent dedicated QA Data API lookup failed.")
    return {"schema_version":1,"scope":"synthetic_local_qa_only","timezone":"UTC",
        "generated_at":stamp,"period":{"days":days,"start":start,"end":stamp},
        "summary":summary,"daily":trend,"viewports":viewports,"schedule_states":schedules,
        "delivery_states":delivery,"receipt_states":receipts,"automatic_states":auto,
        "connection":connection,"auto_attempt_limit":qa_reconciliation.MAX_AUTO_ATTEMPTS,"alerts":alerts,"sessions":sessions,"reports":reports,
        "receipt_checks":checks,"detail_limit":LIMIT,"detail_totals":{"sessions":summary["attempts"],
        "reports":sum(delivery.values()),"receipt_checks":check_total},
        "history_note":"Individual completed read checks recorded from Phase 3.4; earlier results are represented only by their latest saved snapshot."}


def install(app, db, require_user):
    @app.get("/qa-observability", include_in_schema=False)
    async def qa_observability_page(request: Request, user_id: int=Depends(require_user)):
        browser_sessions.local_only(request)
        return HTMLResponse((STATIC/"qa-observability.html").read_text(encoding="utf-8"),
            headers={**NO_STORE,"Content-Security-Policy":CSP})

    def snapshot(request, days, user_id):
        browser_sessions.local_only(request)
        with db() as c:
            c.execute("BEGIN")
            return dashboard(c,user_id,int(days),int(time.time()))

    @app.get("/api/browser-qa/observability")
    async def qa_observability_data(request: Request, days: Literal["1","7","30"]="7", user_id: int=Depends(require_user)):
        return JSONResponse(snapshot(request,days,user_id),headers=NO_STORE)

    @app.get("/api/browser-qa/observability/export")
    async def qa_observability_export(request: Request, days: Literal["1","7","30"]="7", user_id: int=Depends(require_user)):
        return JSONResponse(snapshot(request,days,user_id),headers={**NO_STORE,
            "Content-Disposition":f'attachment; filename="ztin-qa-evidence-{days}d.json"'})
