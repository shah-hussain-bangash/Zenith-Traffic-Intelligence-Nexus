"""Exact-period read-only lead event reports, separate from QA and search counts."""
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from fastapi import Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StrictBool
from starlette.concurrency import run_in_threadpool

from .growth_command import observation
from .warehouse import valid_ref

STATIC = Path(__file__).parent / "static"
EVENT = "generate_lead"
NOTE = ("GA4 generate_lead counts are event occurrences, not unique people, qualified leads or CRM records. "
        "Search Console clicks and GA4 sessions have different definitions; they are not a conversion funnel. "
        "Missing or limited records are not zero. No visits or events are generated.")


class LeadRead(BaseModel):
    model_config = ConfigDict(extra="forbid")
    site_id: int = Field(gt=0)
    start: date
    end: date
    authorized: StrictBool


def window(start, end):
    if start < date(2001,1,1) or start > end or (end-start).days > 30 or end >= datetime.now(timezone.utc).date():
        raise HTTPException(422, "Choose a completed period of at most 31 days")


def read_event(client, token, url, ref, start, end):
    host = urlsplit(url).hostname
    if not valid_ref(url, "GA4", ref):
        raise HTTPException(422, "Configure a non-QA GA4 property first")
    def exact(field, value, sensitive):
        return {"filter":{"fieldName":field,"stringFilter":{"matchType":"EXACT","value":value,"caseSensitive":sensitive}}}
    body = {"dateRanges":[{"startDate":str(start),"endDate":str(end)}],
            "dimensions":[{"name":"eventName"}],"metrics":[{"name":"eventCount"}],
            "dimensionFilter":{"andGroup":{"expressions":[exact("hostName",host,False),exact("eventName",EVENT,True)]}},
            "limit":"1"}
    try:
        r = client.post("https://analyticsdata.googleapis.com/v1beta/properties/"+ref+":runReport",
                        headers={"Authorization":"Bearer "+token},json=body)
        if r.status_code in (401,403): raise HTTPException(403,"Google denied GA4 report access")
        if r.status_code == 429: raise HTTPException(429,"Google quota exceeded")
        if not r.is_success: raise HTTPException(502,"GA4 event report failed")
        d = r.json()
        meta = d.get("metadata",{})
        if any(meta.get(k) for k in ("subjectToThresholding","dataLossFromOtherRow","samplingMetadatas")):
            return "limited", None
        rows = d.get("rows",[])
        count = d.get("rowCount",len(rows))
        if type(count) is not int or count != len(rows) or count > 1: raise ValueError()
        if not rows: return "no_data", None
        if [x["name"] for x in d["dimensionHeaders"]] != ["eventName"] or [x["name"] for x in d["metricHeaders"]] != ["eventCount"]:
            raise ValueError()
        row = rows[0]
        if row["dimensionValues"] != [{"value":EVENT}] or len(row["metricValues"]) != 1: raise ValueError()
        raw = row["metricValues"][0]["value"]
        if not isinstance(raw,str) or not raw.isascii() or not raw.isdigit() or len(raw)>13: raise ValueError()
        n = int(raw)
        if n > 10**12: raise ValueError()
        return "ready",n
    except HTTPException: raise
    except (ValueError, TypeError, KeyError, AttributeError, httpx.HTTPError, OverflowError):
        raise HTTPException(502,"Invalid or unavailable GA4 event report") from None


def install(app, db, site, log, require_user, now, configured, credential_source, credential, acquire, release):
    with db() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS lead_event_reports(
            id INTEGER PRIMARY KEY, site_id INTEGER NOT NULL REFERENCES sites(id),
            url TEXT NOT NULL, reference TEXT NOT NULL, start TEXT NOT NULL, end TEXT NOT NULL,
            state TEXT NOT NULL, event_count INTEGER, retrieved TEXT NOT NULL,
            UNIQUE(site_id,url,reference,start,end))""")
    def scope(c,sid,uid):
        s=site(c,sid,uid)
        if s["demo"]: raise HTTPException(409,"Demo sites cannot use lead intelligence")
        p=c.execute("SELECT ga4_property,search_property FROM site_profiles WHERE site_id=?",(sid,)).fetchone()
        return s, (p["ga4_property"] or "") if p else "", (p["search_property"] or "") if p else ""

    @app.get("/lead-intelligence",include_in_schema=False)
    async def lead_intelligence_page(request:Request):
        try: await require_user(request)
        except HTTPException as exc:
            if exc.status_code!=401: raise
            return RedirectResponse("/login?next=lead-intelligence",303,headers={"Cache-Control":"no-store"})
        return HTMLResponse((STATIC/"lead-intelligence.html").read_text(encoding="utf8"),headers={
            "Cache-Control":"no-store","Content-Security-Policy":"default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"})

    @app.get("/api/lead-intelligence")
    async def lead_intelligence_sites(user_id:int=Depends(require_user)):
        with db() as c:
            sites=[dict(r) for r in c.execute("""SELECT s.id,s.name,s.url,COALESCE(p.ga4_property,'') AS property
                FROM sites s LEFT JOIN site_profiles p ON p.site_id=s.id WHERE s.account_id=? AND s.demo=0 ORDER BY s.name,s.id""",(user_id,))]
            for s in sites: s["configured"]=valid_ref(s["url"],"GA4",s["property"]) and configured(credential_source(c,s["id"],"GA4"),"GA4")
        return {"sites":sites,"today":str(datetime.now(timezone.utc).date()),"note":NOTE}

    @app.get("/api/lead-intelligence/report")
    async def lead_intelligence_report(site_id:int,start:date,end:date,user_id:int=Depends(require_user)):
        window(start,end)
        with db() as c:
            s,ga,gsc=scope(c,site_id,user_id)
            def record(st,en):
                lead={"state":"setup_required","event_count":None,"retrieved":None}
                if valid_ref(s["url"],"GA4",ga):
                    lead["state"]="missing"
                    row=c.execute("""SELECT state,event_count,retrieved FROM lead_event_reports WHERE site_id=? AND url=? AND reference=? AND start=? AND end=?""",
                                  (site_id,s["url"],ga,str(st),str(en))).fetchone()
                    if row: lead=dict(row)
                return {"start":str(st),"end":str(en),"lead":lead,
                        "ga4":observation(c,s,"GA4",ga,st,en,("sessions",)),
                        "search":observation(c,s,"Search Console",gsc,st,en,("clicks","impressions"))}
            prior_end=start-timedelta(days=1)
            prior_start=prior_end-(end-start)
            prior=record(prior_start,prior_end) if prior_start>=date(2001,1,1) else None
            current=record(start,end)
            change=(current["lead"]["event_count"]-prior["lead"]["event_count"]) if prior and current["lead"]["state"]==prior["lead"]["state"]=="ready" else None
            return JSONResponse({"site":s["name"],"property":ga,"event":EVENT,"current":current,"previous":prior,"event_delta":change,"note":NOTE},headers={"Cache-Control":"no-store"})

    @app.post("/api/lead-intelligence/pull")
    async def lead_intelligence_pull(item:LeadRead,user_id:int=Depends(require_user)):
        window(item.start,item.end)
        if not item.authorized: raise HTTPException(422,"Authorize this read-only GA4 report")
        with db() as c:
            s,ga,_=scope(c,item.site_id,user_id)
            url=s["url"]
            if not valid_ref(url,"GA4",ga): raise HTTPException(422,"Configure a non-QA GA4 property")
            source=credential_source(c,item.site_id,"GA4")
        if not configured(source,"GA4"): raise HTTPException(503,"Configure Google credentials first")
        key=(item.site_id,"GA4")
        if not acquire(key): raise HTTPException(409,"A GA4 report is already running")
        try:
            def pull():
                with httpx.Client(timeout=25,follow_redirects=False,trust_env=False) as client:
                    return read_event(client,credential(client,source,"GA4"),url,ga,item.start,item.end)
            state,count=await run_in_threadpool(pull)
            with db() as c:
                c.execute("BEGIN IMMEDIATE")
                selected,ref,_=scope(c,item.site_id,user_id)
                active=c.execute("SELECT disabled FROM accounts WHERE id=?",(user_id,)).fetchone()
                if selected["url"]!=url or ref!=ga or not active or active["disabled"] or not valid_ref(url,"GA4",ga) or credential_source(c,item.site_id,"GA4")!=source:
                    raise HTTPException(409,"Website or credential mapping changed; retry after checking settings")
                stamp=now()
                c.execute("""INSERT INTO lead_event_reports(site_id,url,reference,start,end,state,event_count,retrieved)
                    VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(site_id,url,reference,start,end) DO UPDATE SET state=excluded.state,event_count=excluded.event_count,retrieved=excluded.retrieved""",
                    (item.site_id,url,ga,str(item.start),str(item.end),state,count,stamp))
                log(c,user_id,"analytics.lead_read","Read scoped GA4 generate_lead report")
            return {"state":state,"event_count":count,"retrieved":stamp}
        finally: release(key)
