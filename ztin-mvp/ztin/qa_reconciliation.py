"""Read-only QA report reconciliation; never submits or retries analytics events."""
import http.client
import json
import os
import re
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

from fastapi import HTTPException
from .qa_analytics import configuration
from .qa_telemetry import EVENT

INTERVAL=60
LEASE=120
WINDOW=7*86400
INITIAL_DELAY=15*60
# Relative to each actual claim; missed intervals never produce a catch-up burst.
RETRY_DELAYS=(3600,6*3600,24*3600,24*3600)
MAX_AUTO_ATTEMPTS=1+len(RETRY_DELAYS)
CONFIRMED=("observed","duplicate_observed")
RETRYABLE=("not_observed","check_custom_dimension","report_quota","report_unavailable")
SCOPE="https://www.googleapis.com/auth/analytics.readonly"
DIMENSION="customEvent:qa_report_id"
PREFIX="ZTIN_QA_GA4_READ_"


def configured():
    return os.getenv(PREFIX+"ENABLED")=="1" and all(os.getenv(PREFIX+k) for k in ("CLIENT_ID","CLIENT_SECRET","REFRESH_TOKEN"))


def auto_enabled():
    return os.getenv("ZTIN_QA_GA4_AUTO_RECONCILE")=="1" and configured()


def _busy(c, stamp):
    return c.execute("""SELECT 1 FROM browser_qa_reports
        WHERE verified_at>? OR (verification_state='checking' AND verified_at>?) LIMIT 1""",
        (stamp-INTERVAL,stamp-LEASE)).fetchone() is not None


def _matches(c, row, user_id):
    config=configuration(c,user_id)
    return config["enabled"] and (row["property_id"],row["measurement_id"])==(
        config.get("property_id"),config.get("measurement_id"))


def _finish(db, log, row, user_id, stamp, automatic):
    state,count=read_report(row["property_id"],row["report_ref"],row["attempted"])
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        current=c.execute("SELECT * FROM browser_qa_reports WHERE schedule_id=?",(row["schedule_id"],)).fetchone()
        # A stale worker may finish after another claim. Never overwrite newer evidence.
        if not current or current["verified_at"]!=stamp or current["verification_state"]!="checking":
            return {"state":"superseded","count":None}
        auto_state=current["auto_state"]
        next_at=current["auto_next_at"]
        if row["report_ref"] and state in CONFIRMED:
            auto_state,next_at=state,None
        elif automatic:
            if state not in RETRYABLE:
                auto_state,next_at="blocked",None
            elif current["auto_attempts"]>=MAX_AUTO_ATTEMPTS:
                auto_state,next_at="exhausted",None
            else:
                auto_state="waiting"
        c.execute("""UPDATE browser_qa_reports SET verification_state=?,observed_count=?,
            auto_state=?,auto_next_at=? WHERE schedule_id=?""",
            (state,count,auto_state,next_at,row["schedule_id"]))
        c.execute("""INSERT INTO browser_qa_receipt_checks(schedule_id,started,finished,mode,state,observed_count)
            VALUES(?,?,?,?,?,?)""",(row["schedule_id"],stamp,int(time.time()),"automatic" if automatic else "manual",state,count))
        log(c,user_id,"qa.telemetry_auto_verified" if automatic else "qa.telemetry_verified",
            f"Schedule {row['schedule_id']}: {state}")
    return {"state":state,"count":count}


def _recover(c,stamp):
    # Recover interrupted claims after their lease expires; the claim consumed
    # its attempt and its persisted next time remains in force.
    c.execute("""UPDATE browser_qa_reports SET verification_state='report_unavailable',
        auto_state=CASE WHEN auto_state='checking' AND auto_attempts>=? THEN 'exhausted'
                        WHEN auto_state='checking' THEN 'waiting' ELSE auto_state END,
        auto_next_at=CASE WHEN auto_state='checking' AND auto_attempts>=? THEN NULL ELSE auto_next_at END
        WHERE verification_state='checking' AND verified_at<=?""",
        (MAX_AUTO_ATTEMPTS,MAX_AUTO_ATTEMPTS,stamp-LEASE))


def tick(db,log):
    """Claim one authorized exact-reference lookup; never submit analytics events."""
    if not auto_enabled():
        return False
    stamp=int(time.time())
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        _recover(c,stamp)
        c.execute("""UPDATE browser_qa_reports SET auto_state='expired',auto_next_at=NULL
            WHERE report_ref IS NOT NULL AND state IN ('http_accepted','delivery_unknown')
            AND attempted<? AND COALESCE(auto_state,'') NOT IN ('observed','duplicate_observed','exhausted','blocked','expired')
            AND COALESCE(verification_state,'') NOT IN ('observed','duplicate_observed','checking')""",(stamp-WINDOW,))
        if _busy(c,stamp):
            return False
        rows=c.execute("""SELECT r.*,j.account_id FROM browser_qa_reports r
            JOIN browser_qa_schedules j ON j.id=r.schedule_id JOIN accounts a ON a.id=j.account_id
            WHERE a.disabled=0 AND r.report_ref IS NOT NULL AND r.state IN ('http_accepted','delivery_unknown')
            AND r.attempted BETWEEN ? AND ? AND COALESCE(r.auto_state,'') NOT IN ('observed','duplicate_observed','exhausted','blocked','expired')
            AND COALESCE(r.verification_state,'') NOT IN ('observed','duplicate_observed','checking')
            AND r.auto_attempts<? AND COALESCE(r.auto_next_at,r.attempted+?)<=?
            ORDER BY COALESCE(r.auto_next_at,r.attempted+?),r.schedule_id""",
            (stamp-WINDOW,stamp,MAX_AUTO_ATTEMPTS,INITIAL_DELAY,stamp,INITIAL_DELAY)).fetchall()
        for row in rows:
            if not _matches(c,row,row["account_id"]) or not re.fullmatch(r"[a-f0-9]{32}",row["report_ref"]):
                c.execute("UPDATE browser_qa_reports SET auto_state='blocked',auto_next_at=NULL WHERE schedule_id=?",(row["schedule_id"],))
                log(c,row["account_id"],"qa.telemetry_auto_blocked",f"Schedule {row['schedule_id']}: destination or reference invalid")
                continue
            attempt=row["auto_attempts"]+1
            # Store the next slot before network I/O so crashes cannot reset the budget.
            next_at=stamp+RETRY_DELAYS[attempt-1] if attempt<MAX_AUTO_ATTEMPTS else None
            c.execute("""UPDATE browser_qa_reports SET verification_state='checking',verified_at=?,
                auto_state='checking',auto_attempts=?,auto_next_at=? WHERE schedule_id=?""",
                (stamp,attempt,next_at,row["schedule_id"]))
            break
        else:
            return False
    _finish(db,log,row,row["account_id"],stamp,True)
    return True


def _json_request(host,path,body,headers):
    connection=http.client.HTTPSConnection(host,timeout=10)
    try:
        connection.request("POST",path,body=body,headers=headers)
        response=connection.getresponse()
        data=response.read(131073)
        if len(data)>131072:
            return 502,{}
        try:
            result=json.loads(data)
        except (ValueError,UnicodeError):
            result={}
        return response.status,result if isinstance(result,dict) else {}
    finally:
        connection.close()


def read_report(property_id, report_ref, attempted):
    """Query exact report reference when available; older reports aggregate only."""
    try:
        status,data=_json_request("oauth2.googleapis.com","/token",urlencode({
            "grant_type":"refresh_token","client_id":os.environ[PREFIX+"CLIENT_ID"],
            "client_secret":os.environ[PREFIX+"CLIENT_SECRET"],"refresh_token":os.environ[PREFIX+"REFRESH_TOKEN"],
            "scope":SCOPE}),{"Content-Type":"application/x-www-form-urlencoded"})
        if status==429:
            return "report_quota",None
        if status>=500:
            return "report_unavailable",None
        token=data.get("access_token")
        if status!=200 or not isinstance(token,str) or not token or "\r" in token or "\n" in token:
            return "oauth_failed",None
        # Reject a response that explicitly grants more than the dedicated read scope.
        if "scope" in data and set(str(data["scope"]).split())!={SCOPE}:
            return "oauth_scope_mismatch",None
        filters=[{"filter":{"fieldName":"eventName","stringFilter":{"matchType":"EXACT","value":EVENT,"caseSensitive":True}}}]
        dimensions=[{"name":"eventName"}]
        if report_ref:
            if not re.fullmatch(r"[a-f0-9]{32}",report_ref):
                return "invalid_reference",None
            dimensions.append({"name":DIMENSION})
            filters.append({"filter":{"fieldName":DIMENSION,"stringFilter":{"matchType":"EXACT","value":report_ref,"caseSensitive":True}}})
        # Include the previous UTC calendar date for property timezone offsets;
        # callers restrict verification to the last seven days.
        start=(datetime.fromtimestamp(attempted,timezone.utc).date()-timedelta(days=1)).isoformat()
        body={"dateRanges":[{"startDate":start,"endDate":"today"}],"dimensions":dimensions,
              "metrics":[{"name":"eventCount"}],"dimensionFilter":{"andGroup":{"expressions":filters}} if report_ref else filters[0],
              "limit":"10"}
        status,data=_json_request("analyticsdata.googleapis.com",f"/v1beta/properties/{property_id}:runReport",json.dumps(body),
                                  {"Content-Type":"application/json","Authorization":"Bearer "+token})
        if status==400 and report_ref:
            return "check_custom_dimension",None
        if status in (401,403):
            return "report_access_denied",None
        if status==429:
            return "report_quota",None
        if status!=200:
            return "report_unavailable",None
        rows=data.get("rows",[])
        if not isinstance(rows,list) or len(rows)>1 or int(data.get("rowCount",len(rows)))!=len(rows):
            return "unexpected_report",None
        if not rows:
            return "not_observed",0
        expected=[EVENT]+([report_ref] if report_ref else [])
        if [v["value"] for v in rows[0]["dimensionValues"]]!=expected:
            return "unexpected_report",None
        values=rows[0]["metricValues"]
        if len(values)!=1 or not re.fullmatch(r"[0-9]{1,12}",values[0]["value"]):
            return "unexpected_report",None
        count=int(values[0]["value"])
        if not count:
            return "not_observed",0
        return ("observed" if count==1 else "duplicate_observed") if report_ref else "aggregate_observed",count
    except Exception:
        return "report_unavailable",None


def verify(db,log,user_id,schedule_id):
    stamp=int(time.time())
    if not configured():
        raise HTTPException(503,"Configure dedicated read-only GA4 OAuth credentials")
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        row=c.execute("""SELECT r.* FROM browser_qa_reports r JOIN browser_qa_schedules j ON j.id=r.schedule_id
            WHERE r.schedule_id=? AND j.account_id=?""",(schedule_id,user_id)).fetchone()
        if not row:
            raise HTTPException(404,"QA report not found")
        if not _matches(c,row,user_id):
            raise HTTPException(403,"Dedicated QA destination changed or is blocked")
        if row["state"] not in ("http_accepted","delivery_unknown") or not row["attempted"]:
            raise HTTPException(409,"Only submitted or uncertain reports can be checked")
        if stamp-row["attempted"]>WINDOW:
            raise HTTPException(409,"Live verification window is seven days; inspect older results manually")
        if row["verification_state"] in ("observed","duplicate_observed"):
            return {"state":row["verification_state"],"count":row["observed_count"]}
        _recover(c,stamp)
        if _busy(c,stamp):
            raise HTTPException(429,"Wait one minute before another read-only verification")
        c.execute("UPDATE browser_qa_reports SET verification_state='checking',verified_at=? WHERE schedule_id=?",(stamp,schedule_id))
    return _finish(db,log,row,user_id,stamp,False)
