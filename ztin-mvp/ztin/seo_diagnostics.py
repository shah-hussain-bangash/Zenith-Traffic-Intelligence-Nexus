"""Read-only, evidence-bound technical SEO diagnostics and reviewed draft proposals."""
import hashlib
import json
import os
import time
from pathlib import Path
from typing import Literal

import httpx
from fastapi import Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import BaseModel, ConfigDict, Field, StrictBool
from starlette.concurrency import run_in_threadpool

from . import seo_registry
from .browser_sessions import local_only

STATIC = Path(__file__).parent / "static"
VERSION = "6.3.1"
TERMINAL = ("completed", "partial", "robots_blocked")
CSP = "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
NOTE = "Static sampled evidence, not proof of search rankings or complete site health. Review intent and rendered pages before changing anything. Approval records a plan only; no website writes."
# Code, priority, hypothesis, repair recommendation, validation. No inferred facts.
RULES = {
    "http_availability": ("high", "The sampled URL returned a failing HTTP response; server, routing or access policy may be responsible.", "Investigate server logs, routing and access policy; preserve intended access restrictions.", "Confirm intended HTTP status on the authorized URL."),
    "redirect": ("medium", "The sampled URL returned a redirect; destination and chain were not followed.", "Review the intended redirect destination and canonical policy manually.", "Confirm destination and status in a separately authorized check."),
    "collection": ("medium", "The collection could not establish complete static HTML evidence.", "Investigate collection constraints; do not loosen access or robots policies just for this diagnosis.", "Obtain a complete authorized observation or record why unavailable."),
    "robots_policy": ("medium", "The conservative crawler could not proceed under the observed robots policy; this is not proof Google is blocked.", "Review robots directives and intended crawler access with the site owner.", "Confirm intended robots policy; keep deliberate restrictions."),
    "title_missing": ("high", "No nonempty title was observed in the static source; template or rendering may be responsible.", "Draft a unique descriptive title matching the page purpose; confirm rendering before publishing.", "Observe one nonempty intended title on the rendered and static page."),
    "title_multiple": ("medium", "Multiple title elements were observed in static source; competing templates may be responsible.", "Review head templates and retain one intended title.", "Observe one intended title."),
    "description_missing": ("medium", "No nonempty meta description was observed; a template or editorial omission is possible.", "Draft a relevant page-specific description for editorial review.", "Observe one intended nonempty description."),
    "description_multiple": ("low", "Multiple nonempty descriptions were observed; competing templates may be responsible.", "Review metadata generation and select one intended description.", "Observe one intended description."),
    "heading_missing": ("medium", "No H1 was observed in static source; client-side rendering may supply one.", "Review rendered heading structure; add an appropriate primary heading if needed.", "Verify meaningful rendered heading hierarchy."),
    "heading_multiple": ("low", "Multiple H1 elements were observed; this is a structural review signal, not a ranking penalty.", "Review heading hierarchy and intended document semantics.", "Confirm a coherent heading hierarchy."),
    "canonical_missing": ("medium", "No canonical link was observed; absence alone does not establish duplication.", "Review duplicate URL strategy; add a canonical only if appropriate.", "Confirm intended canonical policy and destination."),
    "canonical_multiple": ("high", "Multiple canonical link elements were observed; conflicting templates may be responsible.", "Inspect canonical targets and retain a consistent intended declaration.", "Verify the intended canonical destination."),
    "alt_missing": ("medium", "Image elements without alt attributes were observed; accessibility context is not known.", "Review each image; provide meaningful alt text or empty alt for decorative images as appropriate.", "Verify image alternatives with an accessibility review."),
    "noindex": ("high", "A meta robots noindex directive was observed; it may be intentional.", "Confirm indexing intent with the owner before considering any change to noindex.", "Verify the intended indexing directive; do not assume indexation."),
}

def assess(obs):
    """Emit explicit flagged/clear/unknown states; absence of evidence never clears an issue."""
    try:
        fields = json.loads(obs["fields"])
        if not isinstance(fields, dict): fields = {}
    except (ValueError, TypeError): fields = {}
    state, status = obs["state"], obs["http_status"]
    out = []
    def add(code, result, value, severity=None):
        out.append((code, result, severity or RULES[code][0], json.dumps(value, sort_keys=True)))
    if obs["path"] == "/robots.txt":
        p = fields.get("robots_policy")
        if p not in ("parsed","absent","unavailable","rate_directive","root_disallowed"):p=None
        add("robots_policy", "clear" if p in ("parsed","absent") else "flagged" if p in ("unavailable","rate_directive","root_disallowed") else "unknown", {"robots_policy":p})
        return out
    valid_status = type(status) is int and 100 <= status <= 599
    if valid_status and 400 <= status <= 599:
        add("http_availability","flagged",{"http_status":status},"critical" if obs["path"]=="/" and 500<=status else "high" if status in (404,410) or status>=500 else "medium")
    else:
        add("http_availability","clear" if valid_status and 200<=status<400 else "unknown",{"http_status":status})
    add("redirect","flagged" if valid_status and 300<=status<400 else "clear" if valid_status and 200<=status<300 else "unknown",{"http_status":status})
    complete = state=="ok" and obs["complete"]==1 and valid_status and 200<=status<300 and obs["mime"] in ("text/html","application/xhtml+xml")
    add("collection","clear" if complete else "flagged",{"state":state if state in ("ok","blocked","network_error","http_error","redirect","encoded","unsupported_type","truncated","incomplete","timeout","parse_error") else "unknown","complete":bool(obs["complete"])})
    def number(k):
        v=fields.get(k)
        return v if type(v) is int and 0<=v<=1000000 else None
    def check(code, keys, criterion):
        values={k:number(k) for k in keys}
        if complete and all(v is not None for v in values.values()):add(code,"flagged" if criterion(*values.values()) else "clear",values)
        else:add(code,"unknown",{k:None for k in keys})
    check("title_missing",("title_count","title_characters"),lambda n,c:n==0 or c==0)
    check("title_multiple",("title_count",),lambda n:n>1)
    check("description_missing",("meta_description_count",),lambda n:n==0)
    check("description_multiple",("meta_description_count",),lambda n:n>1)
    check("heading_missing",("h1_count",),lambda n:n==0)
    check("heading_multiple",("h1_count",),lambda n:n>1)
    check("canonical_missing",("canonical_count",),lambda n:n==0)
    check("canonical_multiple",("canonical_count",),lambda n:n>1)
    check("alt_missing",("missing_alt_attribute",),lambda n:n>0)
    v=fields.get("meta_robots_noindex")
    add("noindex","flagged" if v else "clear" if v is False else "unknown",{"meta_robots_noindex":v if type(v) is bool else None}) if complete and type(v) is bool else add("noindex","unknown",{"meta_robots_noindex":None})
    return out

def capture(c, job_id):
    j=c.execute("SELECT * FROM seo_crawl_jobs WHERE id=?",(job_id,)).fetchone()
    if not j or j["state"] not in TERMINAL:return False
    if not c.execute("INSERT OR IGNORE INTO seo_diagnostic_runs(job_id,rule_version,created) VALUES(?,?,?)",(job_id,VERSION,int(time.time()))).rowcount:return False
    for o in c.execute("SELECT * FROM seo_crawl_observations WHERE job_id=? ORDER BY id",(job_id,)):
        for code,result,severity,evidence in assess(o):
            _,hypothesis,repair,validation=RULES[code]
            c.execute("""INSERT INTO seo_diagnostic_findings(job_id,observation_id,path,code,result,severity,evidence,hypothesis,recommendation,validation)
            VALUES(?,?,?,?,?,?,?,?,?,?)""",(job_id,o["id"],o["path"],code,result,severity,evidence,hypothesis,repair,validation))
    # robots root disallow is evidenced by the crawl's terminal state, not by guessing a rule.
    if j["state"]=="robots_blocked":
        for f in c.execute("SELECT id,evidence FROM seo_diagnostic_findings WHERE job_id=? AND code='robots_policy'",(job_id,)):
            evidence=json.loads(f["evidence"]);evidence["crawl_terminal"]="robots_blocked"
            c.execute("UPDATE seo_diagnostic_findings SET result='flagged',evidence=? WHERE id=?",(json.dumps(evidence,sort_keys=True),f["id"]))
    return True

class ProposalInput(BaseModel):
    model_config=ConfigDict(extra="forbid")
    mode:Literal["local","ai"]="local"
    consent:StrictBool=False

class ReviewInput(BaseModel):
    model_config=ConfigDict(extra="forbid")
    decision:Literal["approved","rejected"]
    expected_hash:str=Field(pattern=r"^[a-f0-9]{64}$")

class AIDraft(BaseModel):
    model_config=ConfigDict(extra="forbid")
    recommendation:str=Field(min_length=10,max_length=1000)
    validation:str=Field(min_length=10,max_length=500)
    caveat:str=Field(min_length=5,max_length=400)

def ai_draft(f):
    key,model=os.getenv("ZTIN_OPENAI_API_KEY"),os.getenv("ZTIN_OPENAI_MODEL")
    if not key or not model:raise HTTPException(503,"Operator must configure AI model and API key")
    # Only rule code, validated numerical/boolean counts and fixed rule text sent, not URL/name/HTML/credentials.
    safe={"rule":f["code"],"severity":f["severity"],"evidence":json.loads(f["evidence"]),"baseline":RULES[f["code"]][2]}
    try:
        with httpx.Client(timeout=30,follow_redirects=False,trust_env=False) as client:
            r=client.post("https://api.openai.com/v1/responses",headers={"Authorization":"Bearer "+key},json={"model":model,"store":False,
                "instructions":"Draft a short human-reviewed SEO repair suggestion from the given static observation only. No code, credentials, tracking manipulation, automated execution, DNS changes, or removal of access restrictions. Do not assert indexing, rankings or causes. Respect deliberate noindex/robots. State uncertainty. No tools.",
                "input":json.dumps(safe),"max_output_tokens":700,"text":{"format":{"type":"json_schema","name":"seo_repair","strict":True,"schema":{"type":"object","properties":{k:{"type":"string"} for k in ("recommendation","validation","caveat")},"required":["recommendation","validation","caveat"],"additionalProperties":False}}}})
            r.raise_for_status()
            raw="".join(x["text"] for item in r.json().get("output",[]) if item.get("type")=="message" for x in item.get("content",[]) if x.get("type")=="output_text")
            return AIDraft.model_validate_json(raw).model_dump()
    except Exception:raise HTTPException(502,"AI draft failed validation; nothing saved") from None

def digest(payload):return hashlib.sha256(payload.encode()).hexdigest()

def install(app,db,log,require_user):
    with db() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS seo_diagnostic_runs(job_id INTEGER PRIMARY KEY REFERENCES seo_crawl_jobs(id),rule_version TEXT NOT NULL,created INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS seo_diagnostic_findings(id INTEGER PRIMARY KEY,job_id INTEGER NOT NULL REFERENCES seo_diagnostic_runs(job_id),observation_id INTEGER NOT NULL REFERENCES seo_crawl_observations(id),path TEXT NOT NULL,code TEXT NOT NULL,result TEXT NOT NULL,severity TEXT NOT NULL,evidence TEXT NOT NULL,hypothesis TEXT NOT NULL,recommendation TEXT NOT NULL,validation TEXT NOT NULL,UNIQUE(job_id,path,code));
        CREATE INDEX IF NOT EXISTS seo_diagnostic_lookup ON seo_diagnostic_findings(path,code,job_id);
        CREATE TABLE IF NOT EXISTS seo_repair_proposals(id INTEGER PRIMARY KEY,finding_id INTEGER NOT NULL REFERENCES seo_diagnostic_findings(id),account_id INTEGER NOT NULL REFERENCES accounts(id),payload TEXT NOT NULL,hash TEXT NOT NULL,state TEXT NOT NULL DEFAULT 'draft',created INTEGER NOT NULL,reviewed INTEGER,reviewed_by INTEGER REFERENCES accounts(id));
        """)
    def owned_job(c,jid,uid):
        j=c.execute("SELECT j.* FROM seo_crawl_jobs j JOIN sites s ON s.id=j.site_id WHERE j.id=? AND j.account_id=? AND s.account_id=? AND s.demo=0",(jid,uid,uid)).fetchone()
        if not j:raise HTTPException(404,"Crawl job not found")
        return j
    def finding(c,fid,uid,active=False):
        f=c.execute("""SELECT f.*,j.site_id,j.account_id,j.url,j.policy_version,j.finished FROM seo_diagnostic_findings f JOIN seo_crawl_jobs j ON j.id=f.job_id JOIN sites s ON s.id=j.site_id WHERE f.id=? AND j.account_id=? AND s.account_id=? AND s.demo=0""",(fid,uid,uid)).fetchone()
        if not f:raise HTTPException(404,"Finding not found")
        if active:
            s=c.execute("SELECT * FROM sites WHERE id=?",(f["site_id"],)).fetchone()
            p=c.execute("SELECT * FROM seo_registry WHERE site_id=?",(f["site_id"],)).fetchone()
            from datetime import datetime, timezone
            if f["result"]!="flagged" or s["url"]!=f["url"] or seo_registry.state(p,s["url"],datetime.now(timezone.utc).isoformat(timespec="seconds"))!="attested_read_only" or p["version"]!=f["policy_version"] or "technical" not in json.loads(p["checks"]):
                raise HTTPException(409,"Finding is not actionable under the current attestation")
            if c.execute("""SELECT 1 FROM seo_crawl_jobs WHERE site_id=? AND account_id=? AND url=? AND id>? AND state NOT IN ('cancelled','expired') LIMIT 1""",(f["site_id"],uid,f["url"],f["job_id"])).fetchone():
                raise HTTPException(409,"Newer crawl exists; review latest evidence before drafting or approval")
        return dict(f)
    def row(r):
        d=dict(r);d["evidence"]=json.loads(d["evidence"]);return d

    @app.get("/seo-diagnostics",include_in_schema=False)
    async def seo_diagnostics_page(request:Request):
        local_only(request)
        try:await require_user(request)
        except HTTPException as e:
            if e.status_code!=401:raise
            return RedirectResponse("/login?next=seo-diagnostics",303,headers={"Cache-Control":"no-store"})
        return HTMLResponse((STATIC/"seo-diagnostics.html").read_text(encoding="utf8"),headers={"Cache-Control":"no-store","Content-Security-Policy":CSP})

    @app.get("/api/seo-diagnostics")
    async def seo_diagnostics_list(request:Request,user_id:int=Depends(require_user),site_id:int|None=Query(None,gt=0),before:int=Query(2**63-1,gt=0,le=2**63-1),limit:int=Query(50,ge=1,le=100)):
        local_only(request)
        with db() as c:
            sites=[dict(r) for r in c.execute("SELECT id,name,url FROM sites WHERE account_id=? AND demo=0 ORDER BY name,id",(user_id,))]
            if site_id is not None and not any(s["id"]==site_id for s in sites):raise HTTPException(404,"Site not found")
            jobs=[dict(r) for r in c.execute("""SELECT j.*,s.name,r.rule_version,(SELECT count(*) FROM seo_diagnostic_findings f WHERE f.job_id=j.id AND result='flagged') flagged,(SELECT count(*) FROM seo_diagnostic_findings f WHERE f.job_id=j.id AND result='unknown') unknown FROM seo_crawl_jobs j JOIN sites s ON s.id=j.site_id LEFT JOIN seo_diagnostic_runs r ON r.job_id=j.id WHERE j.account_id=? AND s.account_id=? AND s.demo=0 AND (? IS NULL OR j.site_id=?) AND j.id<? AND j.state IN ('completed','partial','robots_blocked') ORDER BY j.id DESC LIMIT ?""",(user_id,user_id,site_id,site_id,before,limit+1))]
            more=len(jobs)>limit;jobs=jobs[:limit]
        return {"sites":sites,"jobs":jobs,"next_before":jobs[-1]["id"] if more else None,"rule_version":VERSION,"rule_count":len(RULES),"note":NOTE,"ai_configured":bool(os.getenv("ZTIN_OPENAI_API_KEY") and os.getenv("ZTIN_OPENAI_MODEL")),"execution_enabled":False}

    @app.post("/api/seo-diagnostics/jobs/{job_id}/analyze")
    async def seo_diagnostics_analyze(job_id:int,request:Request,user_id:int=Depends(require_user)):
        local_only(request)
        with db() as c:
            c.execute("BEGIN IMMEDIATE");j=owned_job(c,job_id,user_id)
            if j["state"] not in TERMINAL:raise HTTPException(409,"No eligible terminal crawl")
            created=capture(c,job_id)
            if created:log(c,user_id,"seo.diagnostics.captured",str(job_id))
        return {"created":created,"job_id":job_id}

    @app.get("/api/seo-diagnostics/jobs/{job_id}")
    async def seo_diagnostics_detail(job_id:int,request:Request,user_id:int=Depends(require_user)):
        local_only(request)
        with db() as c:
            j=owned_job(c,job_id,user_id)
            run=c.execute("SELECT * FROM seo_diagnostic_runs WHERE job_id=?",(job_id,)).fetchone()
            findings=[]
            for f in c.execute("SELECT * FROM seo_diagnostic_findings WHERE job_id=? ORDER BY CASE severity WHEN 'critical' THEN 0 WHEN 'high' THEN 1 WHEN 'medium' THEN 2 ELSE 3 END,path,code",(job_id,)):
                d=row(f)
                previous=c.execute("""SELECT f.result,f.job_id FROM seo_diagnostic_findings f JOIN seo_crawl_jobs j ON j.id=f.job_id WHERE j.site_id=? AND j.account_id=? AND j.url=? AND f.path=? AND f.code=? AND f.job_id<? ORDER BY f.job_id DESC LIMIT 1""",(j["site_id"],user_id,j["url"],f["path"],f["code"],job_id)).fetchone()
                d["previous"]=dict(previous) if previous else None
                d["change"]="not_assessed" if f["result"]=="unknown" else "reobserved_clear" if previous and previous["result"]=="flagged" and f["result"]=="clear" else "persistent" if previous and previous["result"]=="flagged" and f["result"]=="flagged" else "observed_"+f["result"]
                findings.append(d)
            proposals=[{**dict(p),"payload":json.loads(p["payload"])} for p in c.execute("""SELECT p.* FROM seo_repair_proposals p JOIN seo_diagnostic_findings f ON f.id=p.finding_id WHERE f.job_id=? AND p.account_id=? ORDER BY p.id DESC LIMIT 100""",(job_id,user_id))]
        return {"job":dict(j),"run":dict(run) if run else None,"findings":findings,"proposals":proposals,"note":NOTE}

    @app.post("/api/seo-diagnostics/findings/{finding_id}/proposals",status_code=201)
    async def seo_diagnostics_propose(finding_id:int,item:ProposalInput,request:Request,user_id:int=Depends(require_user)):
        local_only(request)
        if item.mode=="ai" and not item.consent:raise HTTPException(422,"Explicit consent required for AI provider")
        with db() as c:
            f=finding(c,finding_id,user_id,True)
            if c.execute("SELECT count(*) FROM seo_repair_proposals WHERE finding_id=?",(finding_id,)).fetchone()[0]>=5:raise HTTPException(409,"Draft limit reached")
        draft=await run_in_threadpool(ai_draft,f) if item.mode=="ai" else {"recommendation":f["recommendation"],"validation":f["validation"],"caveat":f["hypothesis"]}
        payload=json.dumps({"finding_id":finding_id,"job_id":f["job_id"],"site_id":f["site_id"],"url":f["url"],"path":f["path"],"policy_version":f["policy_version"],"rule_version":VERSION,"rule":f["code"],"evidence":json.loads(f["evidence"]),"mode":item.mode,"draft":draft,"execution":"none"},sort_keys=True,separators=(",",":"))
        with db() as c:
            c.execute("BEGIN IMMEDIATE");finding(c,finding_id,user_id,True)
            if c.execute("SELECT count(*) FROM seo_repair_proposals WHERE finding_id=?",(finding_id,)).fetchone()[0]>=5:raise HTTPException(409,"Draft limit reached")
            pid=c.execute("INSERT INTO seo_repair_proposals(finding_id,account_id,payload,hash,created) VALUES(?,?,?,?,?)",(finding_id,user_id,payload,digest(payload),int(time.time()))).lastrowid
            log(c,user_id,"seo.repair.draft",str(pid))
        return {"id":pid,"state":"draft","hash":digest(payload),"execution":"none"}

    @app.post("/api/seo-diagnostics/proposals/{proposal_id}/review")
    async def seo_diagnostics_review(proposal_id:int,item:ReviewInput,request:Request,user_id:int=Depends(require_user)):
        local_only(request)
        with db() as c:
            c.execute("BEGIN IMMEDIATE")
            p=c.execute("SELECT * FROM seo_repair_proposals WHERE id=? AND account_id=?",(proposal_id,user_id)).fetchone()
            if not p:raise HTTPException(404,"Proposal not found")
            finding(c,p["finding_id"],user_id,item.decision=="approved")
            if p["state"]!="draft" or p["hash"]!=item.expected_hash or digest(p["payload"])!=item.expected_hash:raise HTTPException(409,"Proposal changed or already reviewed")
            c.execute("UPDATE seo_repair_proposals SET state=?,reviewed=?,reviewed_by=? WHERE id=?",(item.decision,int(time.time()),user_id,proposal_id))
            log(c,user_id,"seo.repair.review",f"{proposal_id}:{item.decision}")
        return {"state":item.decision,"execution":"none; approval of plan only"}
