"""V6.1: owner-attested SEO monitoring policies; no crawler, provider calls or writes."""
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Literal

from fastapi import Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt

from .browser_sessions import local_only
from .website_portfolio import origin

STATIC = Path(__file__).parent / "static"
CHECKS = ("technical", "content", "indexing", "performance", "analytics", "infrastructure", "accessibility", "structured_data")
AGENTS = ("Technical SEO", "On-page SEO", "Content optimization", "Keyword intelligence", "Indexing intelligence",
          "Internal linking", "Website performance", "Mobile UX", "Image optimization", "Structured data",
          "GA4 analytics", "Search Console", "Competitor intelligence", "Website security", "Server monitoring",
          "Repair planning", "Quality assurance", "Continuous learning")
NOTE = "Owner attestation is not independent ownership verification. All checks are planned only; no crawl, website edits, event generation or provider calls are enabled by this module."


class Target(BaseModel):
    model_config = ConfigDict(extra="forbid")
    site_id: StrictInt = Field(gt=0)
    version: StrictInt = Field(ge=0)
    url: str = Field(min_length=1, max_length=2048)


class Policy(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    targets: list[Target] = Field(min_length=1,max_length=500)
    platform: Literal["wordpress","chatgpt_sites","custom","unknown"]
    cadence_hours: Literal[24,72,168]
    checks: list[Literal["technical","content","indexing","performance","analytics","infrastructure","accessibility","structured_data"]] = Field(min_length=1,max_length=8)
    priority: Literal["normal","high","critical"]
    valid_days: Literal[30,90,180]
    evidence_reference: str = Field(min_length=3,max_length=120)
    authorized: StrictBool


class Revoke(BaseModel):
    model_config = ConfigDict(extra="forbid")
    targets: list[Target] = Field(min_length=1,max_length=500)
    confirm: StrictBool


def clock():
    return datetime.now(timezone.utc)


def root(url):
    try: return origin(url)
    except (ValueError, UnicodeError): return None


def state(row, url, now):
    if not row: return "not_enrolled" if root(url) else "invalid_root"
    if row["status"] == "revoked": return "revoked"
    if row["site_url"] != url or row["origin"] != root(url): return "scope_changed"
    if row["expires"] <= now: return "expired"
    return "attested_read_only"


def install(app,db,site,log,require_user,now):
    with db() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS seo_registry (
          site_id INTEGER PRIMARY KEY REFERENCES sites(id), site_url TEXT NOT NULL, origin TEXT NOT NULL,
          platform TEXT NOT NULL, cadence_hours INTEGER NOT NULL, checks TEXT NOT NULL,
          priority TEXT NOT NULL, status TEXT NOT NULL, version INTEGER NOT NULL,
          evidence_reference TEXT NOT NULL, attested_by INTEGER NOT NULL REFERENCES accounts(id),
          attested_at TEXT NOT NULL, expires TEXT NOT NULL, updated TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS seo_registry_history (
          id INTEGER PRIMARY KEY, site_id INTEGER NOT NULL REFERENCES sites(id),
          account_id INTEGER NOT NULL REFERENCES accounts(id), action TEXT NOT NULL,
          version INTEGER NOT NULL, payload TEXT NOT NULL, created TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS seo_registry_history_scope ON seo_registry_history(account_id,site_id,id);
        """)

    def record(c, sid, uid, action, version, payload, stamp):
        c.execute("INSERT INTO seo_registry_history(site_id,account_id,action,version,payload,created) VALUES(?,?,?,?,?,?)",
                  (sid,uid,action,version,json.dumps(payload,sort_keys=True,separators=(",",":")),stamp))

    def validate_targets(c, targets, uid, enroll):
        if len({t.site_id for t in targets}) != len(targets): raise HTTPException(422,"Duplicate website in batch")
        active=c.execute("SELECT disabled FROM accounts WHERE id=?",(uid,)).fetchone()
        if not active or active["disabled"]: raise HTTPException(403,"Account not active")
        rows=[]
        for t in targets:
            s=site(c,t.site_id,uid)
            if s["demo"]: raise HTTPException(409,"Demo websites cannot be enrolled")
            current=c.execute("SELECT * FROM seo_registry WHERE site_id=?",(t.site_id,)).fetchone()
            if s["url"] != t.url or (current["version"] if current else 0) != t.version:
                raise HTTPException(409,"Website or policy changed; refresh and review the batch")
            if enroll and not root(s["url"]): raise HTTPException(422,"Website must have a valid HTTP(S) DNS root")
            if not enroll and (not current or current["status"]=="revoked"):
                raise HTTPException(409,"Only enrolled policies can be revoked")
            rows.append((s,current))
        return rows

    @app.get("/seo-registry",include_in_schema=False)
    async def seo_registry_page(request:Request):
        local_only(request)
        try: await require_user(request)
        except HTTPException as exc:
            if exc.status_code!=401: raise
            return RedirectResponse("/login?next=seo-registry",303,headers={"Cache-Control":"no-store"})
        return HTMLResponse((STATIC/"seo-registry.html").read_text(encoding="utf8"),headers={"Cache-Control":"no-store",
             "Content-Security-Policy":"default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"})

    @app.get("/api/seo-registry")
    async def seo_registry_inventory(request:Request,user_id:int=Depends(require_user)):
        local_only(request)
        stamp=clock().isoformat(timespec="seconds")
        with db() as c:
            rows=[]
            for s in c.execute("SELECT id,name,url FROM sites WHERE account_id=? AND demo=0 ORDER BY name,id",(user_id,)):
                p=c.execute("SELECT * FROM seo_registry WHERE site_id=?",(s["id"],)).fetchone()
                policy=dict(p) if p else None
                if policy: policy["checks"]=json.loads(policy["checks"])
                rows.append({**dict(s),"origin":root(s["url"]),"state":state(p,s["url"],stamp),
                             "version":p["version"] if p else 0,"policy":policy})
            summary={k:sum(r["state"]==k for r in rows) for k in ("not_enrolled","invalid_root","attested_read_only","expired","scope_changed","revoked")}
        return JSONResponse({"sites":rows,"summary":summary,"agents":[{"name":a,"state":"planned"} for a in AGENTS],
                             "write_enabled":False,"worker_enabled":False,"note":NOTE},headers={"Cache-Control":"no-store"})

    @app.post("/api/seo-registry/policy")
    async def seo_registry_policy(request:Request,item:Policy,user_id:int=Depends(require_user)):
        local_only(request)
        if not item.authorized: raise HTTPException(422,"Confirm ownership or authorized control of every selected website")
        if len(set(item.checks))!=len(item.checks): raise HTTPException(422,"Duplicate check category")
        if any(ord(ch)<32 or ord(ch)==127 for ch in item.evidence_reference): raise HTTPException(422,"Use a plain evidence reference, not credentials")
        current_time=clock()
        stamp=current_time.isoformat(timespec="seconds")
        expiry=(current_time+timedelta(days=item.valid_days)).isoformat(timespec="seconds")
        with db() as c:
            c.execute("BEGIN IMMEDIATE")
            rows=validate_targets(c,item.targets,user_id,True)
            for s,old in rows:
                version=(old["version"] if old else 0)+1
                checks=json.dumps(sorted(item.checks),separators=(",",":"))
                c.execute("""INSERT INTO seo_registry(site_id,site_url,origin,platform,cadence_hours,checks,priority,status,version,evidence_reference,attested_by,attested_at,expires,updated)
                    VALUES(?,?,?,?,?,?,?,'attested',?,?,?,?,?,?) ON CONFLICT(site_id) DO UPDATE SET
                    site_url=excluded.site_url,origin=excluded.origin,platform=excluded.platform,cadence_hours=excluded.cadence_hours,
                    checks=excluded.checks,priority=excluded.priority,status=excluded.status,version=excluded.version,
                    evidence_reference=excluded.evidence_reference,attested_by=excluded.attested_by,attested_at=excluded.attested_at,
                    expires=excluded.expires,updated=excluded.updated""",
                    (s["id"],s["url"],root(s["url"]),item.platform,item.cadence_hours,checks,item.priority,version,item.evidence_reference,user_id,stamp,expiry,stamp))
                payload={"site_url":s["url"],"origin":root(s["url"]),"platform":item.platform,"cadence_hours":item.cadence_hours,
                         "checks":sorted(item.checks),"priority":item.priority,"evidence_reference":item.evidence_reference,
                         "expires":expiry,"scope":"read_only_planning","write_enabled":False}
                record(c,s["id"],user_id,"attest",version,payload,stamp)
            log(c,user_id,"seo.registry.attested",f"{len(rows)} read-only policy record(s)")
        return {"updated":len(rows),"expires":expiry,"note":NOTE}

    @app.post("/api/seo-registry/revoke")
    async def seo_registry_revoke(request:Request,item:Revoke,user_id:int=Depends(require_user)):
        local_only(request)
        if not item.confirm: raise HTTPException(422,"Confirm revocation")
        stamp=clock().isoformat(timespec="seconds")
        with db() as c:
            c.execute("BEGIN IMMEDIATE")
            rows=validate_targets(c,item.targets,user_id,False)
            for s,p in rows:
                version=p["version"]+1
                c.execute("UPDATE seo_registry SET status='revoked',version=?,updated=? WHERE site_id=?",(version,stamp,s["id"]))
                record(c,s["id"],user_id,"revoke",version,{"site_url":p["site_url"],"previous_version":p["version"],"write_enabled":False},stamp)
            log(c,user_id,"seo.registry.revoked",f"{len(rows)} policy record(s)")
        return {"revoked":len(rows),"note":NOTE}

    @app.get("/api/seo-registry/history")
    async def seo_registry_history(request:Request,site_id:int=Query(gt=0),limit:int=Query(50,ge=1,le=100),
                                   before:int=Query(2**63-1,gt=0,le=2**63-1),user_id:int=Depends(require_user)):
        local_only(request)
        with db() as c:
            s=site(c,site_id,user_id)
            if s["demo"]: raise HTTPException(404,"Site not found")
            rows=[dict(r) for r in c.execute("SELECT id,action,version,payload,created FROM seo_registry_history WHERE account_id=? AND site_id=? AND id<? ORDER BY id DESC LIMIT ?",
                                            (user_id,site_id,before,limit+1))]
            more=len(rows)>limit
            rows=rows[:limit]
            for r in rows: r["payload"]=json.loads(r["payload"])
        return JSONResponse({"history":rows,"next_before":rows[-1]["id"] if more else None},headers={"Cache-Control":"no-store"})
