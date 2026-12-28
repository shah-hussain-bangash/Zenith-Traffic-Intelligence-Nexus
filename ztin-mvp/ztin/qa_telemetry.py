"""Finite, explicitly authorized QA schedule summaries; never page views or visits."""
import http.client
import json
import os
import re
import secrets
import time
from urllib.parse import urlencode

from .qa_analytics import configuration

EVENT = "ztin_qa_schedule_result"
DAY = 86400
REPORT_LIMIT = 4
REPORT_COOLDOWN = 300
REPORT_FRESHNESS = 900


def telemetry_config(c, user_id):
    config = configuration(c, user_id)
    secret = os.getenv("ZTIN_QA_GA4_API_SECRET", "")
    if (os.getenv("ZTIN_QA_GA4_TELEMETRY") != "1" or not config["enabled"]
            or not re.fullmatch(r"[A-Za-z0-9_-]{10,256}", secret)):
        return {"enabled": False}
    return {"enabled": True, "property_id": config["property_id"], "measurement_id": config["measurement_id"]}


def install_tables(c):
    c.execute("""CREATE TABLE IF NOT EXISTS browser_qa_reports(
        schedule_id INTEGER PRIMARY KEY REFERENCES browser_qa_schedules(id),
        property_id TEXT NOT NULL, measurement_id TEXT NOT NULL,
        state TEXT NOT NULL DEFAULT 'pending', attempted INTEGER, finished INTEGER)""")
    c.execute("""CREATE TABLE IF NOT EXISTS browser_qa_telemetry_identity(
        id INTEGER PRIMARY KEY CHECK(id=1), client_id TEXT NOT NULL)""")
    c.execute("INSERT OR IGNORE INTO browser_qa_telemetry_identity VALUES(1,?)",
              (f"{secrets.randbelow(2147483646)+1}.{secrets.randbelow(2147483646)+1}",))


def _post(path, measurement_id, secret, body):
    # Fixed Google origin, TLS, no redirects, no URL/secret logging, bounded response.
    connection = http.client.HTTPSConnection("www.google-analytics.com", timeout=8)
    try:
        connection.request("POST", path+"?"+urlencode({"measurement_id":measurement_id,"api_secret":secret}),
                           body=json.dumps(body), headers={"Content-Type":"application/json"})
        response = connection.getresponse()
        return response.status, response.read(32769)
    finally:
        connection.close()


def transmit(measurement_id, secret, payload):
    """Validate then submit once. HTTP acceptance is not analytics receipt."""
    try:
        status, raw = _post("/debug/mp/collect", measurement_id, secret,
                            {**payload,"validation_behavior":"ENFORCE_RECOMMENDATIONS"})
        if not 200 <= status < 300 or len(raw)>32768:
            return "validation_failed"
        report=json.loads(raw)
        if not isinstance(report,dict) or report.get("validationMessages") != []:
            return "validation_failed"
    except Exception:
        return "validation_failed"
    try:
        status, _ = _post("/mp/collect", measurement_id, secret, payload)
        return "http_accepted" if 200 <= status < 300 else "http_rejected"
    except Exception:
        # Unknown outcome: never retry a potentially received event.
        return "delivery_unknown"


def tick(db, log):
    stamp=int(time.time())
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        c.execute("""UPDATE browser_qa_reports SET state='delivery_unknown',finished=?
            WHERE state='sending' AND attempted<=?""",(stamp,stamp-REPORT_COOLDOWN))
        c.execute("""UPDATE browser_qa_reports SET state='cancelled',finished=?
            WHERE state='pending' AND schedule_id IN (SELECT j.id FROM browser_qa_schedules j
            JOIN accounts a ON a.id=j.account_id WHERE j.state IN ('stopped','expired') OR a.disabled=1)""",(stamp,))
        c.execute("""UPDATE browser_qa_reports SET state='expired',finished=?
            WHERE state='pending' AND schedule_id IN (SELECT j.id FROM browser_qa_schedules j
            WHERE j.state='completed' AND (SELECT MAX(s.finished) FROM browser_qa_sessions s
            WHERE s.schedule_id=j.id)<=?)""",(stamp,stamp-REPORT_FRESHNESS))
        if os.getenv("ZTIN_QA_GA4_TELEMETRY") != "1":
            return False
        if c.execute("SELECT COUNT(*) FROM browser_qa_reports WHERE attempted>?",(stamp-DAY,)).fetchone()[0]>=REPORT_LIMIT:
            return False
        if c.execute("SELECT 1 FROM browser_qa_reports WHERE state='sending' OR attempted>? LIMIT 1",(stamp-REPORT_COOLDOWN,)).fetchone():
            return False
        row=c.execute("""SELECT r.*,j.account_id,j.viewport FROM browser_qa_reports r
            JOIN browser_qa_schedules j ON j.id=r.schedule_id JOIN accounts a ON a.id=j.account_id
            WHERE r.state='pending' AND j.state='completed' AND a.disabled=0
            ORDER BY r.schedule_id LIMIT 1""").fetchone()
        if not row:
            return False
        config=telemetry_config(c,row["account_id"])
        if not config["enabled"] or (row["property_id"],row["measurement_id"]) != (config.get("property_id"),config.get("measurement_id")):
            c.execute("UPDATE browser_qa_reports SET state='blocked',finished=? WHERE schedule_id=?",(stamp,row["schedule_id"]))
            return False
        summary=c.execute("""SELECT COUNT(*) attempts,SUM(CASE WHEN state='passed' THEN 1 ELSE 0 END) passed,
            AVG(elapsed_ms) average_ms FROM browser_qa_sessions WHERE schedule_id=? AND account_id=? AND state!='running'""",
                          (row["schedule_id"],row["account_id"])).fetchone()
        if not summary["attempts"]:
            c.execute("UPDATE browser_qa_reports SET state='blocked',finished=? WHERE schedule_id=?",(stamp,row["schedule_id"]))
            return False
        attempts=int(summary["attempts"]);passed=int(summary["passed"])
        # No fabricated session IDs, engagement, traffic sources, page URLs or page_view events.
        payload={"client_id":c.execute("SELECT client_id FROM browser_qa_telemetry_identity WHERE id=1").fetchone()[0],
                 "events":[{"name":EVENT,"params":{"qa_scope":"synthetic_offline","qa_schedule_id":str(row["schedule_id"]),
                     "qa_viewport":row["viewport"],"qa_attempts":attempts,"qa_passed":passed,
                     "qa_failed":attempts-passed,"qa_average_ms":round(summary["average_ms"] or 0),
                     "qa_result":"passed" if passed==attempts else "failed","debug_mode":1}}]}
        secret=os.environ["ZTIN_QA_GA4_API_SECRET"]
        c.execute("UPDATE browser_qa_reports SET state='sending',attempted=? WHERE schedule_id=?",(stamp,row["schedule_id"]))
        log(c,row["account_id"],"qa.telemetry_claimed",str(row["schedule_id"]))
    state=transmit(row["measurement_id"],secret,payload)
    with db() as c:
        c.execute("UPDATE browser_qa_reports SET state=?,finished=? WHERE schedule_id=? AND state='sending'",
                  (state,int(time.time()),row["schedule_id"]))
        log(c,row["account_id"],"qa.telemetry_finished",state)
    return True
