"""V6.7: deterministic, evidence-only specialist workflow, no external execution."""
import hashlib
import json
import time
from collections import Counter

from fastapi import Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt

from .browser_sessions import local_only
from .seo_diagnostics import RULES, TERMINAL, VERSION
from .seo_monitoring import STATIC, CSP
from .seo_registry import clock, state
from .seo_remediation import policy as repair_policy
from .seo_learning import SOURCE, validated

WORKFLOW_VERSION = "6.7.1"
NOTE = ("Eight deterministic specialist roles analyze existing bounded crawl evidence only. "
        "No LLM invocation, crawl scheduling, traffic generation, production repair or publication. "
        "Recorded run completion means workflow recording, not successful repair or independent indexing verification.")
ROLES = ("governance", "supervisor", "technical", "content", "indexing", "internal_links", "remediation", "qa")
DEPENDENCIES = {"governance": [], "supervisor": ["governance"], "technical": ["supervisor"],
                "content": ["supervisor"], "indexing": ["supervisor"], "internal_links": ["supervisor"],
                "remediation": ["technical", "content", "indexing", "internal_links"], "qa": ["remediation"]}
GROUPS = {"technical": {"http_availability", "redirect", "collection", "alt_missing"},
          "content": {"title_missing", "title_multiple", "description_missing", "description_multiple", "heading_missing", "heading_multiple"},
          "indexing": {"robots_policy", "noindex", "canonical_missing", "canonical_multiple"}}
MAX_BATCH = 20


class Selection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    site_ids: list[StrictInt] = Field(min_length=1, max_length=MAX_BATCH)


class Commit(Selection):
    expected_hash: str = Field(pattern="^[a-f0-9]{64}$")
    confirm: StrictBool


def encode(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def fingerprint(obj):
    return hashlib.sha256(encode(obj).encode()).hexdigest()


def step(role, status, summary, **data):
    return {"role": role, "depends_on": DEPENDENCIES[role], "status": status, "summary": summary, **data}


def plan_site(c, uid, site, stamp):
    sid, url = site["id"], site["url"]
    p = c.execute("SELECT * FROM seo_registry WHERE site_id=?", (sid,)).fetchone()
    scope = state(p, url, stamp)
    checks = json.loads(p["checks"]) if p else []
    authorized = scope == "attested_read_only" and p["attested_by"] == uid and "technical" in checks
    out = {"site_id": sid, "name": site["name"], "url": url, "policy_version": p["version"] if p else 0,
           "scope": scope, "checks": checks, "job_id": None, "job_state": None, "job_finished": None, "rule_version": None, "steps": []}
    steps = out["steps"]
    steps.append(step("governance", "passed" if authorized else "blocked",
                      "Current owner-attested technical scope" if authorized else "Current owner-attested technical scope required"))
    if not authorized:
        steps.extend(step(role, "blocked", "Governance prerequisite not met") for role in ROLES[1:])
        return out
    j = c.execute("""SELECT * FROM seo_crawl_jobs WHERE account_id=? AND site_id=? AND url=?
                     ORDER BY id DESC LIMIT 1""", (uid, sid, url)).fetchone()
    if j:
        out.update(job_id=j["id"], job_state=j["state"], job_finished=j["finished"])
    r = c.execute("SELECT rule_version FROM seo_diagnostic_runs WHERE job_id=?", (j["id"],)).fetchone() if j else None
    if r:
        out["rule_version"] = r["rule_version"]
    ready = bool(j and j["state"] in TERMINAL and j["finished"] is not None and j["policy_version"] == p["version"]
                 and r and r["rule_version"] == VERSION)
    steps.append(step("supervisor", "assessed" if ready else "waiting_evidence",
                      "Latest scoped crawl selected" if ready else "Latest crawl absent, incomplete or incompatible; no older fallback"))
    if not ready:
        steps.extend(step(role, "waiting_evidence", "No compatible current diagnostic run") for role in ROLES[2:])
        return out
    findings = [dict(f) for f in c.execute("""SELECT id,observation_id,path,code,result,severity,evidence
        FROM seo_diagnostic_findings WHERE job_id=? ORDER BY id LIMIT 101""", (j["id"],))]
    if len(findings) > 100:
        steps[1] = step("supervisor", "waiting_evidence", "Finding bound exceeded; review source separately")
        steps.extend(step(role, "waiting_evidence", "No bounded evidence set") for role in ROLES[2:])
        return out
    actionable = []
    for role, codes in GROUPS.items():
        if role != "technical" and role not in checks:
            steps.append(step(role, "out_of_scope", "Category not selected in technical policy"))
            continue
        selected = [f for f in findings if f["code"] in codes and f["result"] in ("flagged", "clear", "unknown")]
        counts = Counter(f["result"] for f in selected)
        flags = [f for f in selected if f["result"] == "flagged"]
        actionable.extend(flags)
        steps.append(step(role, "assessed" if selected else "waiting_evidence",
                          "Sampled static signals; not site-wide or search-engine verification",
                          counts=dict(counts), evidence_ids=[f["id"] for f in selected],
                          evidence_hash=fingerprint(selected)))
    # Existing parser only stores counts, not a link graph. No invented destination or opportunity.
    links = []
    if "content" in checks:
        for o in c.execute("""SELECT id,path,fields FROM seo_crawl_observations WHERE job_id=? AND state='ok'
            AND complete=1 AND http_status BETWEEN 200 AND 299 AND mime IN ('text/html','application/xhtml+xml') ORDER BY id LIMIT 4""",(j["id"],)):
            try:
                n = json.loads(o["fields"]).get("eligible_same_origin_links")
            except (ValueError, AttributeError, TypeError):
                n = None
            if type(n) is int and 0 <= n <= 1000:
                links.append({"observation_id": o["id"], "path": o["path"], "eligible_links": n})
    steps.append(step("internal_links", "out_of_scope" if "content" not in checks else "assessed" if links else "waiting_evidence",
                      "Sampled link counts only; destination graph and link recommendations unavailable", observations=links))
    severity = {"critical": 0, "high": 1, "medium": 2, "low": 3}
    tasks = []
    for f in sorted(actionable, key=lambda f: (severity.get(f["severity"], 4), f["id"])):
        rule = RULES[f["code"]]
        task = {"finding_id": f["id"], "path": f["path"], "rule": f["code"], "severity": f["severity"],
                "recommendation": rule[2], "validation": rule[3], "next": "owner_review_required",
                "rehearsal_supported": repair_policy(f["code"])["rehearsal"]}
        # Surface existing proposal state without granting or transferring approval.
        proposal = c.execute(SOURCE+" AND f.id=? ORDER BY p.id DESC LIMIT 1",(uid,uid,uid,f["id"])).fetchone()
        if proposal:
            correct = validated(proposal) is not None
            reviewed = (proposal["reviewed_by"] == uid and proposal["reviewed"] is not None
                        and proposal["finished"] is not None and proposal["reviewed"] >= proposal["finished"])
            status = proposal["state"] if correct and (proposal["state"] == "draft" or reviewed) else "unverified"
            task["existing_proposal"] = {"id":proposal["id"],"hash":proposal["hash"],"state":status}
        tasks.append(task)
    steps.append(step("remediation", "awaiting_owner_review" if tasks else "no_review_candidates",
                      "Prioritized review candidates only; no proposal, approval or repair created", tasks=tasks))
    steps.append(step("qa", "assessed", "Evidence references and review handoff recorded; repair validation not performed",
                      pending_review=len(tasks), unknown_signals=sum(s.get("counts", {}).get("unknown",0) for s in steps)))
    return out


def build(c, uid, ids):
    if any(i <= 0 for i in ids) or len(set(ids)) != len(ids):
        raise HTTPException(422, "Choose unique positive website IDs")
    stamp = clock().isoformat(timespec="seconds")
    sites = []
    for sid in sorted(ids):
        s = c.execute("SELECT id,name,url FROM sites WHERE id=? AND account_id=? AND demo=0",(sid,uid)).fetchone()
        if not s:
            raise HTTPException(404,"Website not found in account scope")
        sites.append(plan_site(c,uid,s,stamp))
    return {"version": WORKFLOW_VERSION,"account_id":uid,"sites":sites,"execution":"local_read_only",
            "production_enabled":False,"llm_enabled":False}


def install(app, db, log, require_user):
    with db() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS seo_agent_runs(
          id INTEGER PRIMARY KEY,account_id INTEGER NOT NULL REFERENCES accounts(id),
          snapshot_hash TEXT NOT NULL,payload TEXT NOT NULL,created INTEGER NOT NULL,
          UNIQUE(account_id,snapshot_hash));
        CREATE INDEX IF NOT EXISTS seo_agent_history ON seo_agent_runs(account_id,id);
        """)

    @app.get("/seo-agents",include_in_schema=False)
    async def seo_agents_page(request:Request):
        local_only(request)
        try: await require_user(request)
        except HTTPException as exc:
            if exc.status_code!=401: raise
            return RedirectResponse("/login?next=seo-agents",303,headers={"Cache-Control":"no-store"})
        return HTMLResponse((STATIC/"seo-agents.html").read_text(encoding="utf8"),headers={"Cache-Control":"no-store","Content-Security-Policy":CSP})

    @app.get("/api/seo-agents")
    async def seo_agents_inventory(request:Request,user_id:int=Depends(require_user),before:int=Query(2**63-1,gt=0,le=2**63-1),limit:int=Query(25,ge=1,le=100)):
        local_only(request)
        with db() as c:
            sites=[dict(s) for s in c.execute("SELECT id,name,url FROM sites WHERE account_id=? AND demo=0 ORDER BY name,id",(user_id,))]
            rows=c.execute("SELECT id,snapshot_hash,created FROM seo_agent_runs WHERE account_id=? AND id<? ORDER BY id DESC LIMIT ?",(user_id,before,limit+1)).fetchall()
        return {"sites":sites,"history":[dict(r) for r in rows[:limit]],"next_before":rows[limit-1]["id"] if len(rows)>limit else None,
                "roles":[{"role":r,"depends_on":DEPENDENCIES[r]} for r in ROLES],"max_batch":MAX_BATCH,"note":NOTE}

    @app.post("/api/seo-agents/preview")
    async def seo_agents_preview(item:Selection,request:Request,user_id:int=Depends(require_user)):
        local_only(request)
        with db() as c:
            c.execute("BEGIN")
            payload=build(c,user_id,item.site_ids)
        return {"payload":payload,"hash":fingerprint(payload),"note":NOTE}

    @app.post("/api/seo-agents/runs",status_code=201)
    async def seo_agents_record(item:Commit,request:Request,user_id:int=Depends(require_user)):
        local_only(request)
        if not item.confirm:raise HTTPException(422,"Confirm recording of exact evidence snapshot")
        with db() as c:
            c.execute("BEGIN IMMEDIATE")
            payload=build(c,user_id,item.site_ids)
            h=fingerprint(payload)
            if h!=item.expected_hash:raise HTTPException(409,"Evidence or authorization changed; preview again")
            old=c.execute("SELECT id,payload FROM seo_agent_runs WHERE account_id=? AND snapshot_hash=?",(user_id,h)).fetchone()
            if old:
                if old["payload"]!=encode(payload):raise HTTPException(409,"Stored snapshot integrity failure")
                return {"id":old["id"],"hash":h,"duplicate":True,"production_enabled":False}
            rid=c.execute("INSERT INTO seo_agent_runs(account_id,snapshot_hash,payload,created) VALUES(?,?,?,?)",(user_id,h,encode(payload),int(time.time()))).lastrowid
            log(c,user_id,"seo.agents.recorded",f"{rid}:{h}")
        return {"id":rid,"hash":h,"duplicate":False,"production_enabled":False}

    @app.get("/api/seo-agents/runs/{run_id}")
    async def seo_agents_detail(run_id:int,request:Request,user_id:int=Depends(require_user)):
        local_only(request)
        with db() as c:
            r=c.execute("SELECT * FROM seo_agent_runs WHERE id=? AND account_id=?",(run_id,user_id)).fetchone()
            if not r:raise HTTPException(404,"Run not found")
            try: payload=json.loads(r["payload"])
            except ValueError:raise HTTPException(409,"Stored snapshot integrity failure")
            if fingerprint(payload)!=r["snapshot_hash"]:raise HTTPException(409,"Stored snapshot integrity failure")
        return {"id":r["id"],"created":r["created"],"hash":r["snapshot_hash"],"payload":payload,"historical":True,"note":NOTE}
