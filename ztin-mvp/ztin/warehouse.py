"""Append-only normalized Google report evidence; never calls a provider or invents facts."""
import hashlib
import json
import math
from datetime import date, datetime, timezone, timedelta
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from fastapi import Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel, ConfigDict, StrictBool

from . import browser_sessions, website_monitor

STATIC=Path(__file__).parent/"static"
METRICS={
    "GA4":("sessions","activeUsers","newUsers","screenPageViews","engagementRate","userEngagementDuration","engagedSessions","bounceRate"),
    "Search Console":("clicks","impressions","ctr","position")
}
ADDITIVE={"GA4":{"screenPageViews","userEngagementDuration"},"Search Console":{"clicks","impressions"}}
BACKFILL_LIMIT=1000
QUERY_LIMIT=100000
DAY=timedelta(days=1)


class Backfill(BaseModel):
    model_config=ConfigDict(extra="forbid")
    start:date
    end:date
    site_id:int|None=None
    confirm:StrictBool=False


def schema(c):
    c.executescript("""
    CREATE TABLE IF NOT EXISTS warehouse_reports(
        id INTEGER PRIMARY KEY,site_id INTEGER NOT NULL REFERENCES sites(id),provider TEXT NOT NULL,
        reference TEXT NOT NULL,site_url TEXT NOT NULL,start TEXT NOT NULL,end TEXT NOT NULL,
        totals TEXT NOT NULL,limited INTEGER NOT NULL,digest TEXT NOT NULL,
        retrieved TEXT NOT NULL,archived TEXT NOT NULL,source TEXT NOT NULL,
        UNIQUE(site_id,provider,reference,site_url,start,end,digest,retrieved));
    CREATE INDEX IF NOT EXISTS warehouse_scope ON warehouse_reports(site_id,provider,reference,site_url,start,end,id);
    """)


def valid_ref(url, provider, ref):
    from .portfolio_sync import valid_reference
    return valid_reference(url,provider,ref)


def capture(c,sid,provider,url,ref,st,en,report,retrieved,archived):
    """Capture only current scoped, validated provider totals; skip absent/invalid evidence."""
    try:
        if not valid_ref(url,provider,ref) or not isinstance(report,dict):
            return "skipped"
        if report.get("start")!=st or report.get("end")!=en:
            return "skipped"
        if provider=="GA4":
            if report.get("property_id")!=ref or report.get("hostname")!=urlsplit(url).hostname:
                return "skipped"
        elif report.get("property")!=ref:
            return "skipped"
        begin,end=date.fromisoformat(st),date.fromisoformat(en)
        if begin>end or end>=datetime.now(timezone.utc).date():
            return "skipped"
        raw=report.get("totals")
        if not isinstance(raw,dict):
            return "skipped"
        totals={}
        for k in METRICS[provider]:
            if k not in raw:
                continue
            v=raw[k]
            if isinstance(v,bool) or not isinstance(v,(int,float)) or not math.isfinite(v) or not 0<=v<=1e12:
                return "skipped"
            if k in ("engagementRate","bounceRate","ctr") and v>1:
                return "skipped"
            totals[k]=float(v)
        if not totals or ("clicks" in totals and "impressions" in totals and totals["clicks"]>totals["impressions"]):
            return "skipped"
        limited=bool(report.get("totals_limited")) if provider=="GA4" else False
        body=json.dumps(totals,sort_keys=True,separators=(",",":"),allow_nan=False)
        digest=hashlib.sha256((body+":"+str(limited)).encode()).hexdigest()
        source="advanced_ga4_reports" if provider=="GA4" else "portfolio_search_reports"
        # Keep separate revisions of the same exact period; repeated backfill is idempotent.
        count=c.execute("""INSERT OR IGNORE INTO warehouse_reports(site_id,provider,reference,site_url,start,end,totals,limited,digest,retrieved,archived,source)
                           VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",(sid,provider,ref,url,st,en,body,int(limited),digest,retrieved,archived,source)).rowcount
        return "added" if count else "duplicate"
    except (ValueError,TypeError,OverflowError,KeyError):
        return "skipped"


def capture_snapshot(c,sid,provider,url,ref,st,en,report,retrieved,archived,minimum=None,maximum=None):
    """Archive current totals and the explicitly dated GA4 comparison, if present."""
    results=[capture(c,sid,provider,url,ref,st,en,report,retrieved,archived)]
    if provider=="GA4" and isinstance(report,dict) and valid_ref(url,provider,ref) and report.get("property_id")==ref and report.get("hostname")==urlsplit(url).hostname and report.get("start")==st and report.get("end")==en:
        previous=report.get("comparison")
        if isinstance(previous,dict):
            try:
                begin,end=date.fromisoformat(st),date.fromisoformat(en)
                pe=begin-DAY;ps=begin-timedelta(days=(end-begin).days+1)
                if previous.get("start")==str(ps) and previous.get("end")==str(pe) and (minimum is None or ps>=minimum) and (maximum is None or pe<=maximum):
                    payload={"property_id":ref,"hostname":report["hostname"],"start":str(ps),"end":str(pe),"totals":previous.get("totals"),"totals_limited":previous.get("limited")}
                    results.append(capture(c,sid,provider,url,ref,str(ps),str(pe),payload,retrieved,archived))
            except (ValueError,TypeError,OverflowError):pass
    return results


def validate_dates(start,end):
    if start>end or (end-start).days>365 or end>=datetime.now(timezone.utc).date() or start<date(2001,1,1):
        raise HTTPException(422,"Choose a historical period of at most 366 days, beginning in 2001 or later")


def buckets(start,end,grain):
    cur=start
    while cur<=end:
        if grain=="day":stop=cur
        elif grain=="week":stop=cur+timedelta(days=6-cur.weekday())
        elif grain=="month":stop=(cur.replace(day=28)+timedelta(days=4)).replace(day=1)-DAY
        else:stop=date(cur.year,12,31)
        stop=min(stop,end)
        yield cur,stop
        cur=stop+DAY


def value_for(records,provider,metric,st,en):
    """Exact matching report first; only complete non-overlapping daily additive facts may roll up."""
    key=(str(st),str(en))
    exact=records.get(key)
    days=(en-st).days+1
    def result(state,value=None,method=None,evidence=None,covered=0):
        return {"state":state,"value":value,"method":method,"evidence":evidence or [],"covered_days":covered,"days":days}
    if exact and metric in exact["totals"]:
        return result("limited" if exact["limited"] else "available",exact["totals"][metric],"exact",[exact["id"]],days)
    daily=[]
    for i in range(days):
        d=str(st+timedelta(days=i))
        r=records.get((d,d))
        if r and not r["limited"] and (metric in r["totals"] or metric=="ctr" and {"clicks","impressions"}<=r["totals"].keys()):
            daily.append(r)
    if len(daily)==days and (metric in ADDITIVE[provider] or provider=="Search Console" and metric=="ctr" and all({"clicks","impressions"}<=r["totals"].keys() for r in daily)):
        if metric=="ctr":
            denom=sum(r["totals"]["impressions"] for r in daily)
            if denom==0:return result("missing",covered=days)
            v=sum(r["totals"]["clicks"] for r in daily)/denom
        else:v=sum(r["totals"][metric] for r in daily)
        return result("available",v,"daily_rollup",[r["id"] for r in daily],days)
    return result("missing",covered=len(daily))


def install(app,db,log,require_user,now):
    with db() as c:schema(c)

    def inventory(c,user_id):
        return [dict(r) for r in c.execute("""SELECT s.id,s.name,s.url,COALESCE(p.ga4_property,'') ga4_property,
           COALESCE(p.search_property,'') search_property FROM sites s LEFT JOIN site_profiles p ON p.site_id=s.id
           WHERE s.account_id=? AND s.demo=0 ORDER BY s.name,s.id""",(user_id,))]

    def local_backfill(c,user_id,item):
        sites={s["id"]:s for s in inventory(c,user_id)}
        if item.site_id is not None and item.site_id not in sites:raise HTTPException(404,"Website not found")
        args=(user_id,str(item.start),str(item.end),item.site_id,item.site_id)
        ga="""SELECT r.site_id,r.start,r.end,r.payload raw,r.created,'' ref,'GA4' provider FROM advanced_ga4_reports r JOIN sites s ON s.id=r.site_id
              WHERE s.account_id=? AND s.demo=0 AND r.start>=? AND r.end<=? AND (? IS NULL OR s.id=?)"""
        search="""SELECT r.site_id,r.start,r.end,r.totals raw,r.created,r.property ref,'Search Console' provider FROM portfolio_search_reports r JOIN sites s ON s.id=r.site_id
              WHERE s.account_id=? AND s.demo=0 AND r.start>=? AND r.end<=? AND (? IS NULL OR s.id=?)"""
        rows=c.execute(ga+" UNION ALL "+search+" LIMIT ?",(*args,*args,BACKFILL_LIMIT+1)).fetchall()
        if len(rows)>BACKFILL_LIMIT:raise HTTPException(422,"More than 1,000 source reports. Narrow the period or select a single website.")
        counts={"added":0,"duplicate":0,"skipped":0,"source_reports":len(rows)}
        archived=now()
        for row in rows:
            s=sites[row["site_id"]]
            provider=row["provider"]
            ref=s["ga4_property" if provider=="GA4" else "search_property"]
            try:
                payload=json.loads(row["raw"])
                if provider=="Search Console":
                    payload={"property":row["ref"],"start":row["start"],"end":row["end"],"totals":payload}
                results=capture_snapshot(c,s["id"],provider,s["url"],ref,row["start"],row["end"],payload,row["created"],archived,item.start,item.end)
            except (ValueError,TypeError):results=["skipped"]
            for result in results:counts[result]+=1
        return counts

    def overview(c,user_id,provider,metric,start,end,site_id,grain):
        validate_dates(start,end)
        if provider not in METRICS or metric not in METRICS[provider]:raise HTTPException(422,"Choose a metric supported by the provider")
        if grain not in ("day","week","month","year"):raise HTTPException(422,"Invalid calendar granularity")
        sites=inventory(c,user_id)
        selected=next((s for s in sites if s["id"]==site_id),None) if site_id is not None else None
        if site_id is not None and not selected:raise HTTPException(404,"Website not found")
        prior_end=start-DAY;prior_start=start-timedelta(days=(end-start).days+1)
        # Restrict to matching current registered destinations, and retain latest revision per exact period.
        ref_key="ga4_property" if provider=="GA4" else "search_property"
        site_map={s["id"]:s for s in sites if valid_ref(s["url"],provider,s[ref_key])}
        query=f"""WITH ranked AS (
           SELECT w.*,ROW_NUMBER() OVER(PARTITION BY w.site_id,w.reference,w.site_url,w.start,w.end ORDER BY w.retrieved DESC,w.id DESC) rn
           FROM warehouse_reports w JOIN sites s ON s.id=w.site_id JOIN site_profiles p ON p.site_id=s.id
           WHERE s.account_id=? AND s.demo=0 AND w.provider=? AND w.reference=p.{ref_key} AND w.site_url=s.url
           AND w.start>=? AND w.end<=?
           AND ((w.start=? AND w.end=?) OR (w.start=? AND w.end=?) OR (w.start=w.end AND ?) OR w.site_id=?)
           ) SELECT * FROM ranked WHERE rn=1 LIMIT ?"""
        rows=c.execute(query,(user_id,provider,str(prior_start),str(end),str(start),str(end),str(prior_start),str(prior_end),int(metric in ADDITIVE[provider] or metric=="ctr"),site_id,QUERY_LIMIT+1)).fetchall()
        if len(rows)>QUERY_LIMIT:raise HTTPException(422,"Historical result exceeds 100,000 records; narrow the date range")
        records={}
        for row in rows:
            if row["site_id"] not in site_map:continue
            d=dict(row);d["totals"]=json.loads(d["totals"])
            records.setdefault(d["site_id"],{})[(d["start"],d["end"])]=d
        ranking=[]
        for s in sites:
            rs=records.get(s["id"],{})
            current=value_for(rs,provider,metric,start,end);previous=value_for(rs,provider,metric,prior_start,prior_end)
            change=None
            if current["state"]==previous["state"]=="available" and previous["value"]>0:
                change=(current["value"]-previous["value"])/previous["value"]
            review=bool(change is not None and metric not in ("engagementRate","bounceRate","ctr","position") and previous["value"]>=10 and abs(change)>=.5)
            ranking.append({"id":s["id"],"name":s["name"],"url":s["url"],"current":current,"previous":previous,"change":change,"review":review})
        ranking.sort(key=lambda r:(r["current"]["state"]!="available", (r["current"]["value"] or 0)*(1 if metric=="position" else -1),r["name"].casefold(),r["id"]))
        timeline=[]
        if selected:
            rs=records.get(selected["id"],{})
            timeline=[{"start":str(a),"end":str(b),**value_for(rs,provider,metric,a,b)} for a,b in buckets(start,end,grain)]
        # Evidence metadata is bounded and never includes credentials or dimension labels.
        used=set()
        for r in ranking:
            used.update(r["current"]["evidence"]);used.update(r["previous"]["evidence"])
        for r in timeline:used.update(r["evidence"])
        evidence=[]
        for rs in records.values():
            for r in rs.values():
                if r["id"] in used:
                    evidence.append({k:r[k] for k in ("id","site_id","provider","reference","start","end","limited","retrieved","archived","source","digest")})
        evidence.sort(key=lambda r:r["id"],reverse=True)
        revisions=[]
        revision_total=0
        if selected and selected["id"] in site_map:
            args=(selected["id"],provider,selected[ref_key],selected["url"],str(start),str(end))
            condition="site_id=? AND provider=? AND reference=? AND site_url=? AND start=? AND end=?"
            revision_total=c.execute("SELECT COUNT(*) FROM warehouse_reports WHERE "+condition,args).fetchone()[0]
            for row in c.execute("SELECT id,totals,limited,retrieved,archived,digest,source FROM warehouse_reports WHERE "+condition+" ORDER BY retrieved DESC,id DESC LIMIT 100",args):
                r=dict(row);r["totals"]=json.loads(r["totals"]);revisions.append(r)
        return {"revisions":revisions,"revision_total":revision_total,"provider":provider,"metric":metric,"start":str(start),"end":str(end),"prior_start":str(prior_start),"prior_end":str(prior_end),
                "site_id":site_id,"grain":grain,"sites":[{k:s[k] for k in ("id","name","url")} for s in sites],
                "ranking":ranking,"timeline":timeline,"summary":{"sites":len(sites),"available":sum(r["current"]["state"]=="available" for r in ranking),
                "limited":sum(r["current"]["state"]=="limited" for r in ranking),"missing":sum(r["current"]["state"]=="missing" for r in ranking),
                "review":sum(r["review"] for r in ranking)},"evidence":evidence[:1000],"evidence_total":len(evidence),"generated":now()}

    @app.get("/analytics-warehouse",include_in_schema=False)
    async def warehouse_page(request:Request,user_id:int=Depends(require_user)):
        browser_sessions.local_only(request)
        return HTMLResponse((STATIC/"analytics-warehouse.html").read_text(encoding="utf-8"),headers={**website_monitor.HEADERS,"Content-Security-Policy":website_monitor.CSP})

    @app.get("/api/warehouse/sites")
    async def warehouse_sites(request:Request,user_id:int=Depends(require_user)):
        browser_sessions.local_only(request)
        with db() as c:
            return JSONResponse([{"id":s["id"],"name":s["name"],"url":s["url"]} for s in inventory(c,user_id)],headers=website_monitor.HEADERS)

    @app.post("/api/warehouse/backfill")
    async def warehouse_backfill(item:Backfill,request:Request,user_id:int=Depends(require_user)):
        browser_sessions.local_only(request)
        validate_dates(item.start,item.end)
        if not item.confirm:raise HTTPException(403,"Confirm local archive backfill; no provider requests are made")
        with db() as c:
            c.execute("BEGIN IMMEDIATE")
            result=local_backfill(c,user_id,item)
            log(c,user_id,"warehouse.backfill",f"{result['added']} archived; {result['duplicate']} duplicate; {result['skipped']} skipped")
        return result

    @app.get("/api/warehouse")
    async def warehouse_status(request:Request,start:date,end:date,provider:str="GA4",metric:str="sessions",site_id:int|None=None,grain:str="week",user_id:int=Depends(require_user)):
        browser_sessions.local_only(request)
        with db() as c:
            c.execute("BEGIN")
            return JSONResponse(overview(c,user_id,provider,metric,start,end,site_id,grain),headers=website_monitor.HEADERS)

    @app.get("/api/warehouse/export")
    async def warehouse_export(request:Request,start:date,end:date,provider:str="GA4",metric:str="sessions",site_id:int|None=None,grain:str="week",user_id:int=Depends(require_user)):
        browser_sessions.local_only(request)
        with db() as c:
            c.execute("BEGIN")
            return JSONResponse(overview(c,user_id,provider,metric,start,end,site_id,grain),headers={**website_monitor.HEADERS,"Content-Disposition":'attachment; filename="ztin-historical-intelligence.json"'})
