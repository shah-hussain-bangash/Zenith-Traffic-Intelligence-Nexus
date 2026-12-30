"""V6.4 governed remediation rehearsal. Only synthetic SQLite documents are writable."""
import hashlib
import json
import time
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from fastapi import Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import BaseModel, ConfigDict, Field, StrictBool, field_validator

from . import seo_registry
from .browser_sessions import local_only
from .seo_diagnostics import RULES

STATIC=Path(__file__).parent/"static"
VERSION="6.4.1"
CSP="default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
NOTE="Synthetic local staging only. No CMS connection, production backup, website edit, publication or analytics request. Approvals and rollback apply only to the rehearsal fixture."
# Platform names are declared workflow labels, not actual API field names or connectors.
ADAPTERS={"wordpress":{"title":"WordPress title review","description":"WordPress meta description review","h1":"WordPress heading review"},
          "chatgpt_sites":{"title":"ChatGPT Sites title review","description":"ChatGPT Sites description review","h1":"ChatGPT Sites heading review"},
          "custom":{"title":"Custom page title review","description":"Custom page description review","h1":"Custom heading review"}}
ALLOWED={"title_missing":("major","title",120),"description_missing":("minor","description",300),"heading_missing":("major","h1",160)}
MANUAL={"noindex","robots_policy","canonical_missing","canonical_multiple","http_availability","redirect","collection"}
def policy(code):
    if code in ALLOWED:
        risk,field,limit=ALLOWED[code]
        return {"risk":risk,"field":field,"max_length":limit,"rehearsal":True}
    return {"risk":"high" if code in MANUAL else "manual_review","field":None,"max_length":0,"rehearsal":False}

def pack(value):return json.dumps(value,sort_keys=True,separators=(",",":"),ensure_ascii=False)
def digest(text):return hashlib.sha256(text.encode("utf-8")).hexdigest()
def require(condition,message,status=409):
    if not condition:raise HTTPException(status,message)

class Prepare(BaseModel):
    model_config=ConfigDict(extra="forbid",str_strip_whitespace=True)
    replacement:str=Field(min_length=1,max_length=300)
    confirm_fixture:StrictBool
    @field_validator("replacement")
    @classmethod
    def plain_text(cls,v):
        if any(unicodedata.category(ch).startswith("C") or ch in "<>" for ch in v):
            raise ValueError("Use plain text without markup or control characters")
        return v

class Decision(BaseModel):
    model_config=ConfigDict(extra="forbid")
    expected_hash:str=Field(pattern="^[a-f0-9]{64}$")
    decision:Literal["approved","rejected"]

class Action(BaseModel):
    model_config=ConfigDict(extra="forbid")
    expected_hash:str=Field(pattern="^[a-f0-9]{64}$")
    confirm:StrictBool

def verify_fixture(before,after,field,replacement):
    return (set(before)==set(after)=={"title","description","h1"} and field in before and before[field]=="" and
            after[field]==replacement and bool(replacement.strip()) and all(after[k]==before[k] for k in before if k!=field))

def install(app,db,log,require_user):
    with db() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS seo_remediation_plans(
            id INTEGER PRIMARY KEY,proposal_id INTEGER NOT NULL UNIQUE REFERENCES seo_repair_proposals(id),
            account_id INTEGER NOT NULL REFERENCES accounts(id),site_id INTEGER NOT NULL REFERENCES sites(id),
            payload TEXT NOT NULL,hash TEXT NOT NULL,state TEXT NOT NULL DEFAULT 'draft',created INTEGER NOT NULL,
            reviewed INTEGER,reviewed_by INTEGER REFERENCES accounts(id),executed INTEGER,rolled_back INTEGER);
        CREATE TABLE IF NOT EXISTS seo_remediation_fixtures(
            plan_id INTEGER PRIMARY KEY REFERENCES seo_remediation_plans(id),document TEXT NOT NULL,hash TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS seo_remediation_backups(
            plan_id INTEGER PRIMARY KEY REFERENCES seo_remediation_plans(id),document TEXT NOT NULL,hash TEXT NOT NULL,created INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS seo_remediation_events(
            id INTEGER PRIMARY KEY,plan_id INTEGER NOT NULL REFERENCES seo_remediation_plans(id),account_id INTEGER NOT NULL REFERENCES accounts(id),
            action TEXT NOT NULL,detail TEXT NOT NULL,created INTEGER NOT NULL);
        CREATE INDEX IF NOT EXISTS seo_remediation_scope ON seo_remediation_plans(account_id,id);
        """)
    def source(c,pid,uid,active=True):
        f=c.execute("""SELECT p.id proposal_id,p.payload,p.hash,p.state,p.reviewed_by,f.id finding_id,f.code,f.result,f.path,
          j.id job_id,j.site_id,j.url,j.policy_version,s.url current_url,s.name site_name
          FROM seo_repair_proposals p JOIN seo_diagnostic_findings f ON f.id=p.finding_id
          JOIN seo_crawl_jobs j ON j.id=f.job_id JOIN sites s ON s.id=j.site_id
          WHERE p.id=? AND p.account_id=? AND j.account_id=? AND s.account_id=? AND s.demo=0""",(pid,uid,uid,uid)).fetchone()
        if not f:raise HTTPException(404,"Approved proposal not found")
        f=dict(f)
        if active:
            require(f["state"]=="approved" and f["reviewed_by"]==uid and digest(f["payload"])==f["hash"],"Source proposal not approved or integrity check failed")
            doc=json.loads(f["payload"])
            for key in ("finding_id","job_id","site_id","url","path","policy_version"):
                require(doc.get(key)==f[key],"Source scope mismatch")
            require(doc.get("rule")==f["code"] and f["result"]=="flagged","Source finding changed")
            p=c.execute("SELECT * FROM seo_registry WHERE site_id=?",(f["site_id"],)).fetchone()
            require(f["current_url"]==f["url"] and seo_registry.state(p,f["current_url"],datetime.now(timezone.utc).isoformat(timespec="seconds"))=="attested_read_only" and p["version"]==f["policy_version"] and "technical" in json.loads(p["checks"]),"Current technical attestation required")
            require(p["platform"] in ADAPTERS,"Declared supported platform required")
            require(not c.execute("SELECT 1 FROM seo_crawl_jobs WHERE site_id=? AND account_id=? AND url=? AND id>? AND state NOT IN ('cancelled','expired') LIMIT 1",(f["site_id"],uid,f["url"],f["job_id"])).fetchone(),"Newer crawl exists; review latest evidence")
            f["platform"]=p["platform"]
        return f
    def plan(c,pid,uid):
        r=c.execute("""SELECT p.* FROM seo_remediation_plans p JOIN sites s ON s.id=p.site_id WHERE p.id=? AND p.account_id=? AND s.account_id=? AND s.demo=0""",(pid,uid,uid)).fetchone()
        if not r:raise HTTPException(404,"Rehearsal plan not found")
        return dict(r)
    def exact(p,expected):
        require(p["hash"]==expected and digest(p["payload"])==expected,"Plan hash changed")
        return json.loads(p["payload"])
    def scope(c,p,d,uid):
        f=source(c,p["proposal_id"],uid)
        require(d["source_hash"]==f["hash"] and d["platform"]==f["platform"] and d["site_id"]==f["site_id"] and d["url"]==f["url"] and d["path"]==f["path"] and d["policy_version"]==f["policy_version"] and policy(f["code"])["rehearsal"],"Source or platform changed")
        return f
    def event(c,pid,uid,action,detail):
        c.execute("INSERT INTO seo_remediation_events(plan_id,account_id,action,detail,created) VALUES(?,?,?,?,?)",(pid,uid,action,pack(detail),int(time.time())))
        log(c,uid,"seo.remediation."+action,str(pid))

    @app.get("/seo-remediation",include_in_schema=False)
    async def seo_remediation_page(request:Request):
        local_only(request)
        try:await require_user(request)
        except HTTPException as e:
            if e.status_code!=401:raise
            return RedirectResponse("/login?next=seo-remediation",303,headers={"Cache-Control":"no-store"})
        return HTMLResponse((STATIC/"seo-remediation.html").read_text(encoding="utf8"),headers={"Cache-Control":"no-store","Content-Security-Policy":CSP})

    @app.get("/api/seo-remediation")
    async def seo_remediation_list(request:Request,user_id:int=Depends(require_user),before:int=Query(2**63-1,gt=0,le=2**63-1),limit:int=Query(50,ge=1,le=100)):
        local_only(request)
        with db() as c:
            candidates=[]
            for r in c.execute("""SELECT p.id,f.code,j.site_id,s.name,j.url,f.path FROM seo_repair_proposals p JOIN seo_diagnostic_findings f ON f.id=p.finding_id JOIN seo_crawl_jobs j ON j.id=f.job_id JOIN sites s ON s.id=j.site_id WHERE p.account_id=? AND j.account_id=? AND s.account_id=? AND s.demo=0 AND p.state='approved' AND NOT EXISTS(SELECT 1 FROM seo_remediation_plans x WHERE x.proposal_id=p.id) ORDER BY p.id DESC LIMIT 100""",(user_id,user_id,user_id)):
                d=dict(r);d.update(policy(r["code"]))
                try:
                    f=source(c,r["id"],user_id);d["platform"]=f["platform"];d["eligible"]=d["rehearsal"];d["reason"]="" if d["eligible"] else "Manual review only"
                except HTTPException as e:d["eligible"]=False;d["reason"]=str(e.detail)
                candidates.append(d)
            rows=[{**dict(r),"payload":json.loads(r["payload"])} for r in c.execute("""SELECT p.* FROM seo_remediation_plans p JOIN sites s ON s.id=p.site_id WHERE p.account_id=? AND s.account_id=? AND s.demo=0 AND p.id<? ORDER BY p.id DESC LIMIT ?""",(user_id,user_id,before,limit+1))]
            more=len(rows)>limit;rows=rows[:limit]
        return {"candidates":candidates,"plans":rows,"next_before":rows[-1]["id"] if more else None,"policies":[{"code":code,**policy(code)} for code in RULES],"platforms":list(ADAPTERS),"production_enabled":False,"note":NOTE}

    @app.post("/api/seo-remediation/proposals/{proposal_id}/prepare",status_code=201)
    async def seo_remediation_prepare(proposal_id:int,item:Prepare,request:Request,user_id:int=Depends(require_user)):
        local_only(request);require(item.confirm_fixture,"Confirm synthetic local rehearsal",422)
        with db() as c:
            c.execute("BEGIN IMMEDIATE");f=source(c,proposal_id,user_id);p=policy(f["code"])
            require(p["rehearsal"],"Unsupported or high-risk rule: manual review only")
            require(len(item.replacement)<=p["max_length"],"Replacement exceeds rehearsal field limit",422)
            require(not c.execute("SELECT 1 FROM seo_remediation_plans WHERE proposal_id=?",(proposal_id,)).fetchone(),"Plan already exists for this proposal")
            field=p["field"];before={"title":"Fixture title","description":"Fixture description","h1":"Fixture heading"};before[field]="";after={**before,field:item.replacement}
            require(verify_fixture(before,after,field,item.replacement),"Invalid fixture diff")
            payload=pack({"version":VERSION,"environment":"synthetic_local_only","source_hash":f["hash"],"proposal_id":proposal_id,"finding_id":f["finding_id"],"site_id":f["site_id"],"site_name":f["site_name"],"url":f["url"],"path":f["path"],"policy_version":f["policy_version"],"platform":f["platform"],"adapter_label":ADAPTERS[f["platform"]][field],"rule":f["code"],"risk":p["risk"],"field":field,"before":before,"after":after,"before_hash":digest(pack(before)),"after_hash":digest(pack(after))})
            pid=c.execute("INSERT INTO seo_remediation_plans(proposal_id,account_id,site_id,payload,hash,created) VALUES(?,?,?,?,?,?)",(proposal_id,user_id,f["site_id"],payload,digest(payload),int(time.time()))).lastrowid
            c.execute("INSERT INTO seo_remediation_fixtures VALUES(?,?,?)",(pid,pack(before),digest(pack(before))))
            event(c,pid,user_id,"prepared",{"plan_hash":digest(payload),"environment":"synthetic_local_only"})
        return {"id":pid,"state":"draft","hash":digest(payload)}

    @app.get("/api/seo-remediation/plans/{plan_id}")
    async def seo_remediation_detail(plan_id:int,request:Request,user_id:int=Depends(require_user)):
        local_only(request)
        with db() as c:
            p=plan(c,plan_id,user_id);fixture=c.execute("SELECT * FROM seo_remediation_fixtures WHERE plan_id=?",(plan_id,)).fetchone();backup=c.execute("SELECT * FROM seo_remediation_backups WHERE plan_id=?",(plan_id,)).fetchone()
            history=[{**dict(r),"detail":json.loads(r["detail"])} for r in c.execute("SELECT * FROM seo_remediation_events WHERE plan_id=? AND account_id=? ORDER BY id",(plan_id,user_id))]
        return {"plan":{**p,"payload":json.loads(p["payload"])},"fixture":dict(fixture) if fixture else None,"backup":dict(backup) if backup else None,"history":history,"production_enabled":False}

    @app.post("/api/seo-remediation/plans/{plan_id}/review")
    async def seo_remediation_review(plan_id:int,item:Decision,request:Request,user_id:int=Depends(require_user)):
        local_only(request)
        with db() as c:
            c.execute("BEGIN IMMEDIATE");p=plan(c,plan_id,user_id);d=exact(p,item.expected_hash);require(p["state"]=="draft","Plan already reviewed")
            if item.decision=="approved":scope(c,p,d,user_id)
            c.execute("UPDATE seo_remediation_plans SET state=?,reviewed=?,reviewed_by=? WHERE id=?",(item.decision,int(time.time()),user_id,plan_id));event(c,plan_id,user_id,item.decision,{"plan_hash":p["hash"]})
        return {"state":item.decision,"production_enabled":False}

    @app.post("/api/seo-remediation/plans/{plan_id}/execute")
    async def seo_remediation_execute(plan_id:int,item:Action,request:Request,user_id:int=Depends(require_user)):
        local_only(request);require(item.confirm,"Confirm synthetic execution",422)
        with db() as c:
            c.execute("BEGIN IMMEDIATE");p=plan(c,plan_id,user_id);d=exact(p,item.expected_hash);require(p["state"]=="approved" and p["reviewed_by"]==user_id,"Owner-reviewed plan required")
            scope(c,p,d,user_id)
            fixture=c.execute("SELECT * FROM seo_remediation_fixtures WHERE plan_id=?",(plan_id,)).fetchone()
            require(fixture and fixture["hash"]==d["before_hash"] and digest(fixture["document"])==d["before_hash"] and fixture["document"]==pack(d["before"]),"Fixture changed; no execution")
            require(digest(pack(d["after"]))==d["after_hash"] and verify_fixture(d["before"],d["after"],d["field"],d["after"][d["field"]]),"Invalid staged diff")
            c.execute("INSERT INTO seo_remediation_backups VALUES(?,?,?,?)",(plan_id,fixture["document"],fixture["hash"],int(time.time())))
            event(c,plan_id,user_id,"backup_created",{"hash":fixture["hash"]})
            c.execute("SAVEPOINT apply_fixture")
            try:
                c.execute("UPDATE seo_remediation_fixtures SET document=?,hash=? WHERE plan_id=?",(pack(d["after"]),d["after_hash"],plan_id))
                actual=c.execute("SELECT * FROM seo_remediation_fixtures WHERE plan_id=?",(plan_id,)).fetchone()
                if actual["document"]!=pack(d["after"]) or digest(actual["document"])!=actual["hash"] or not verify_fixture(d["before"],json.loads(actual["document"]),d["field"],d["after"][d["field"]]):raise ValueError("post-validation failed")
            except Exception:
                c.execute("ROLLBACK TO apply_fixture");c.execute("RELEASE apply_fixture")
                c.execute("UPDATE seo_remediation_plans SET state='failed' WHERE id=?",(plan_id,));event(c,plan_id,user_id,"validation_failed",{"restored_pre_change":True})
                return {"state":"failed","production_enabled":False}
            c.execute("RELEASE apply_fixture");c.execute("UPDATE seo_remediation_plans SET state='executed',executed=? WHERE id=?",(int(time.time()),plan_id));event(c,plan_id,user_id,"validated",{"hash":d["after_hash"],"fixture_only":True})
        return {"state":"executed","production_enabled":False}

    @app.post("/api/seo-remediation/plans/{plan_id}/rollback")
    async def seo_remediation_rollback(plan_id:int,item:Action,request:Request,user_id:int=Depends(require_user)):
        local_only(request);require(item.confirm,"Confirm synthetic rollback",422)
        with db() as c:
            c.execute("BEGIN IMMEDIATE");p=plan(c,plan_id,user_id);d=exact(p,item.expected_hash);require(p["state"]=="executed","Executed rehearsal required")
            # Rollback only touches the isolated local fixture; remains available after attestation expiry/revocation.
            backup=c.execute("SELECT * FROM seo_remediation_backups WHERE plan_id=?",(plan_id,)).fetchone();fixture=c.execute("SELECT * FROM seo_remediation_fixtures WHERE plan_id=?",(plan_id,)).fetchone()
            require(backup and backup["hash"]==d["before_hash"] and digest(backup["document"])==d["before_hash"] and backup["document"]==pack(d["before"]),"Backup integrity mismatch")
            require(fixture and fixture["hash"]==d["after_hash"] and digest(fixture["document"])==d["after_hash"] and fixture["document"]==pack(d["after"]),"Fixture changed; rollback refused")
            c.execute("UPDATE seo_remediation_fixtures SET document=?,hash=? WHERE plan_id=?",(backup["document"],backup["hash"],plan_id))
            c.execute("UPDATE seo_remediation_plans SET state='rolled_back',rolled_back=? WHERE id=?",(int(time.time()),plan_id));event(c,plan_id,user_id,"rolled_back",{"restored_hash":backup["hash"]})
        return {"state":"rolled_back","production_enabled":False}
