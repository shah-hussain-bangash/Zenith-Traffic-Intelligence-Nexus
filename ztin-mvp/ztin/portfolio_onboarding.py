"""Bulk, operator-confirmed portfolio mapping; no discovery or provider calls."""
import csv
import hashlib
import io
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from . import browser_sessions, portfolio_sync, sync, website_portfolio
from .growth_command import observation

STATIC = Path(__file__).parent / "static"
FIELDS = ("name", "url", "ga4_property", "search_property")
LIMIT = 500


class MappingInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    csv_text: str = Field(min_length=1, max_length=300000)
    confirm: StrictBool = False
    authorized: StrictBool = False
    preview_token: str = Field(default="", max_length=64)


def parse(value):
    try:
        reader = csv.DictReader(io.StringIO(value.lstrip("\ufeff")), strict=True)
        if not reader.fieldnames or tuple(reader.fieldnames) != FIELDS:
            raise HTTPException(422, "Expected CSV header: "+",".join(FIELDS))
        rows = []
        seen = set()
        for row in reader:
            if len(rows) >= LIMIT:
                raise HTTPException(422, f"Maximum {LIMIT} rows per batch")
            line = reader.line_num
            try:
                if None in row or any(v is None for v in row.values()):
                    raise ValueError()
                name = website_portfolio.clean(row["name"], True)
                url = website_portfolio.origin(row["url"])
                ga, gsc = row["ga4_property"].strip(), row["search_property"].strip()
                if len(ga)>30 or len(gsc)>500 or any(ord(x)<32 or ord(x)==127 for x in ga+gsc):
                    raise ValueError()
                if ga and not portfolio_sync.valid_reference(url,"GA4",ga):
                    raise ValueError()
                if gsc and not portfolio_sync.valid_reference(url,"Search Console",gsc):
                    raise ValueError()
                if url in seen:
                    rows.append({"line":line,"status":"invalid","reason":"Duplicate website root in this batch"})
                    continue
                seen.add(url)
                rows.append({"line":line,"name":name,"url":url,"ga4_property":ga,"search_property":gsc})
            except (ValueError,UnicodeError):
                rows.append({"line":line,"status":"invalid","reason":"Invalid name, root or property reference; QA property not permitted"})
        if not rows:
            raise HTTPException(422,"Include at least one website row")
        return rows
    except csv.Error:
        raise HTTPException(422,"Invalid CSV format") from None


def preview(c, uid, rows):
    existing = {}
    for s in c.execute("""SELECT s.id,s.name,s.url,s.demo,COALESCE(p.ga4_property,'') ga4_property,
            COALESCE(p.search_property,'') search_property FROM sites s LEFT JOIN site_profiles p ON p.site_id=s.id
            WHERE s.account_id=?""",(uid,)):
        try:
            root=website_portfolio.origin(s["url"])
        except (ValueError,UnicodeError):
            continue
        existing.setdefault(root,[]).append(dict(s))
    result=[]
    for raw in rows:
        r=dict(raw)
        if "status" in r:
            result.append(r)
            continue
        matches=existing.get(r["url"],[])
        if len(matches)>1 or (matches and matches[0]["demo"]):
            r.update(status="conflict",reason="Ambiguous or read-only existing website")
        elif not matches:
            r.update(status="new",site_id=None)
        else:
            s=matches[0]
            r["site_id"]=s["id"]
            r["existing"]={k:s[k] for k in ("name","url","ga4_property","search_property")}
            if any(r[k] and s[k] and r[k]!=s[k] for k in FIELDS[2:]):
                r.update(status="conflict",reason="Existing property differs; review it individually")
            else:
                r["status"]="fill" if any(r[k] and not s[k] for k in FIELDS[2:]) else "unchanged"
        result.append(r)
    body=json.dumps({"account":uid,"rows":result},sort_keys=True,ensure_ascii=False,separators=(",",":"))
    return {"rows":result,"preview_token":hashlib.sha256(body.encode()).hexdigest(),
        "summary":{k:sum(r["status"]==k for r in result) for k in ("new","fill","unchanged","invalid","conflict")}}


def readiness(c, uid):
    end=datetime.now(timezone.utc).date()-timedelta(days=3)
    start=end-timedelta(days=6)
    rows=[]
    for s in c.execute("""SELECT s.id,s.name,s.url,COALESCE(p.ga4_property,'') ga4_property,
            COALESCE(p.search_property,'') search_property FROM sites s LEFT JOIN site_profiles p ON p.site_id=s.id
            WHERE s.account_id=? AND s.demo=0 ORDER BY s.name,s.id""",(uid,)):
        row={k:s[k] for k in ("id","name","url")}
        for key,provider,fields in (("ga4","GA4",("sessions",)),("search","Search Console",("clicks","impressions"))):
            ref=s["ga4_property" if key=="ga4" else "search_property"]
            source=sync.credential_source(c,s["id"],provider)
            configured=bool(sync.configured(source,provider))
            valid=portfolio_sync.valid_reference(s["url"],provider,ref)
            obs=observation(c,s,provider,ref,start,end,fields)
            plan=c.execute("SELECT state,last_status,days,interval_hours FROM portfolio_sync_jobs WHERE site_id=? AND provider=? ORDER BY id DESC LIMIT 1",(s["id"],provider)).fetchone()
            legacy=bool(c.execute("SELECT 1 FROM sync_jobs WHERE site_id=? AND provider=? AND enabled=1",(s["id"],provider)).fetchone())
            state=("reference_needed" if not valid else "credentials_needed" if not configured else
                   "legacy_schedule" if legacy else "scheduled" if plan and plan["state"]=="scheduled" else "ready_to_schedule")
            row[key]={"reference":ref,"valid_reference":valid,"credentials_configured":configured,
                "state":state,"weekly_evidence":obs["state"],"plan":dict(plan) if plan else None}
        rows.append(row)
    return {"sites":rows,"period":{"start":str(start),"end":str(end)},"sync_enabled":portfolio_sync.enabled(),
        "summary":{"sites":len(rows),"mapped":sum(r["ga4"]["valid_reference"] and r["search"]["valid_reference"] for r in rows),
        "credentials":sum(r["ga4"]["credentials_configured"] and r["search"]["credentials_configured"] and r["ga4"]["valid_reference"] and r["search"]["valid_reference"] for r in rows),
        "weekly":sum(r["ga4"]["weekly_evidence"]=="ready" and r["search"]["weekly_evidence"]=="ready" for r in rows)}}


def install(app,db,log,require_user,now):
    @app.get("/portfolio-onboarding",include_in_schema=False)
    async def onboarding_page(request:Request):
        browser_sessions.local_only(request)
        try:
            await require_user(request)
        except HTTPException as exc:
            if exc.status_code!=401:
                raise
            return RedirectResponse("/login?next=portfolio-onboarding",status_code=303,headers={"Cache-Control":"no-store"})
        return HTMLResponse((STATIC/"portfolio-onboarding.html").read_text(encoding="utf-8"),
            headers={"Cache-Control":"no-store","Content-Security-Policy":"default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"})

    @app.get("/api/portfolio-onboarding")
    async def onboarding_readiness(request:Request,user_id:int=Depends(require_user)):
        browser_sessions.local_only(request)
        with db() as c:
            c.execute("BEGIN")
            return JSONResponse(readiness(c,user_id),headers={"Cache-Control":"no-store"})

    @app.get("/api/portfolio-onboarding/template")
    async def onboarding_template(request:Request,user_id:int=Depends(require_user)):
        browser_sessions.local_only(request)
        return Response(",".join(FIELDS)+"\n",media_type="text/csv",
            headers={"Cache-Control":"no-store","Content-Disposition":'attachment; filename="ztin-onboarding.csv"'})

    @app.post("/api/portfolio-onboarding/mapping")
    async def onboarding_mapping(item:MappingInput,request:Request,user_id:int=Depends(require_user)):
        browser_sessions.local_only(request)
        if item.confirm and not item.authorized:
            raise HTTPException(403,"Confirm authority for the listed websites and references")
        rows=parse(item.csv_text)
        with db() as c:
            c.execute("BEGIN IMMEDIATE" if item.confirm else "BEGIN")
            result=preview(c,user_id,rows)
            if not item.confirm:
                return JSONResponse(result,headers={"Cache-Control":"no-store"})
            if result["preview_token"]!=item.preview_token:
                raise HTTPException(409,"Preview changed; review again")
            if result["summary"]["invalid"] or result["summary"]["conflict"]:
                raise HTTPException(422,"Resolve invalid or conflicting rows first; nothing changed")
            new_ids=[]
            filled=0
            for r in result["rows"]:
                if r["status"]=="new":
                    sid=c.execute("INSERT INTO sites(account_id,name,url,created) VALUES(?,?,?,?)",
                        (user_id,r["name"],r["url"],now())).lastrowid
                    c.execute("INSERT INTO site_profiles(site_id,ga4_property,search_property) VALUES(?,?,?)",
                        (sid,r["ga4_property"],r["search_property"]))
                    new_ids.append(sid)
                elif r["status"]=="fill":
                    c.execute("""INSERT INTO site_profiles(site_id,ga4_property,search_property) VALUES(?,?,?)
                      ON CONFLICT(site_id) DO UPDATE SET
                      ga4_property=CASE WHEN site_profiles.ga4_property='' THEN excluded.ga4_property ELSE site_profiles.ga4_property END,
                      search_property=CASE WHEN site_profiles.search_property='' THEN excluded.search_property ELSE site_profiles.search_property END""",
                      (r["site_id"],r["ga4_property"],r["search_property"]))
                    filled+=1
            log(c,user_id,"portfolio_onboarding.mapped",f"{len(new_ids)} new; {filled} existing profiles filled")
            return JSONResponse({"added":len(new_ids),"filled":filled,"unchanged":result["summary"]["unchanged"],"new_site_ids":new_ids},
                headers={"Cache-Control":"no-store"})
