"""Evidence-driven growth recommendations with optional AI and exact-payload review."""
import json
import hashlib
import os
import httpx
from fastapi import Depends, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

class GrowRequest(BaseModel):
    site_id:int=Field(gt=0)
    mode:str="local"
    authorized:bool=False

class GrowthAction(BaseModel):
    channel:str
    action:str=Field(min_length=5,max_length=1000)
    success_metric:str=Field(min_length=3,max_length=200)
    evidence:str=Field(min_length=3,max_length=500)

class GrowthDraft(BaseModel):
    actions:list[GrowthAction]=Field(min_length=1,max_length=5)

class GrowthReview(BaseModel):
    decision:str
    expected_hash:str=Field(min_length=64,max_length=64)

CHANNELS=["Technical SEO","Content","Local SEO","Opt-in email","Earned referrals","Organic social"]
def digest(payload):
    return hashlib.sha256(payload.encode()).hexdigest()

def local_plan(metrics):
    rows=[{"channel":"Technical SEO","action":"Review indexability, sitemap, canonical tags and mobile performance. Document and approve fixes before publishing.","success_metric":"Valid indexed pages and search clicks","evidence":"Baseline technical review; no crawl executed."},
          {"channel":"Content","action":"Review relevant landing pages and improve useful titles, answers and internal navigation using actual search report queries.","success_metric":"Search Console clicks and qualified GA4 conversions","evidence":"Content evaluation requires an authorized search report."}]
    if any(r["source"]=="GA4" and r["metric"]=="sessions" for r in metrics):
        rows.append({"channel":"Organic social","action":"Prepare useful property guidance and distribute it through your owned social channels for human review; measure referral outcomes with accurate UTM links.","success_metric":"Actual GA4 social sessions and conversions","evidence":"GA4 sessions observation is available; channel attribution needs a breakdown."})
    return GrowthDraft(actions=rows)

def llm_plan(metrics):
    key=os.getenv("ZTIN_OPENAI_API_KEY")
    model=os.getenv("ZTIN_OPENAI_MODEL")
    if not key or not model:raise HTTPException(503,"Operator must configure AI model and API key")
    schema={"type":"object","properties":{"actions":{"type":"array","items":{"type":"object","properties":{"channel":{"type":"string","enum":CHANNELS},"action":{"type":"string"},"success_metric":{"type":"string"},"evidence":{"type":"string"}},"required":["channel","action","success_metric","evidence"],"additionalProperties":False}}},"required":["actions"],"additionalProperties":False}
    try:
        with httpx.Client(timeout=45,follow_redirects=False,trust_env=False) as client:
            r=client.post("https://api.openai.com/v1/responses",headers={"Authorization":"Bearer "+key},json={"model":model,"store":False,
                "instructions":"Produce 1-5 actionable legitimate audience-growth proposals from the aggregate evidence. Only technical SEO, useful content, local SEO, opted-in email, earned referrals or organic social. Never invent rankings, generate visits, automate search clicks, spoof referrers, spam or fabricate analytics. Distinguish assumptions and missing data. No execution tools.",
                "input":json.dumps(metrics),"text":{"format":{"type":"json_schema","name":"ztin_growth_plan","strict":True,"schema":schema}}})
            if not r.is_success:raise ValueError()
            d=r.json()
            text="".join(c["text"] for item in d.get("output",[]) if item.get("type")=="message" for c in item.get("content",[]) if c.get("type")=="output_text")
            plan=GrowthDraft.model_validate_json(text)
            if any(a.channel not in CHANNELS for a in plan.actions):raise ValueError()
            return plan
    except Exception:raise HTTPException(502,"AI response failed validation; no plan saved") from None

def install(app,db,site,log,require_user,now):
    with db() as c:c.execute("CREATE TABLE IF NOT EXISTS growth_plans(id INTEGER PRIMARY KEY,site_id INTEGER NOT NULL REFERENCES sites(id),origin TEXT NOT NULL,payload TEXT NOT NULL,hash TEXT NOT NULL,status TEXT NOT NULL DEFAULT 'draft',created TEXT NOT NULL)")

    @app.get("/api/growth-workflows/{site_id}")
    async def growth_workflows(site_id:int,user_id:int=Depends(require_user)):
        with db() as c:
            site(c,site_id,user_id)
            return [{**dict(r),"payload":json.loads(r["payload"])} for r in c.execute("SELECT * FROM growth_plans WHERE site_id=? ORDER BY id DESC LIMIT 100",(site_id,))]

    @app.post("/api/growth-workflows")
    async def growth_create(item:GrowRequest,user_id:int=Depends(require_user)):
        if item.mode not in {"local","ai"}:raise HTTPException(422,"Unknown planning mode")
        if item.mode=="ai" and not item.authorized:raise HTTPException(422,"Consent to send aggregate metrics to model provider")
        with db() as c:
            s=site(c,item.site_id,user_id)
            if s["demo"] and item.mode=="ai":raise HTTPException(409,"AI is disabled for illustrative demo data")
            metrics=[dict(r) for r in c.execute("SELECT source,metric,kind,value,start,end FROM metrics WHERE site_id=? AND kind!='synthetic' ORDER BY end DESC LIMIT 30",(item.site_id,))]
        plan=await run_in_threadpool(llm_plan,metrics) if item.mode=="ai" else local_plan(metrics)
        # Exact payload and data class are hashed; approval is never external execution.
        payload=json.dumps({"actions":[a.model_dump() for a in plan.actions],"demo":bool(s["demo"]),"evidence":metrics},sort_keys=True,separators=(",",":"))
        with db() as c:
            site(c,item.site_id,user_id)
            id=c.execute("INSERT INTO growth_plans(site_id,origin,payload,hash,created) VALUES(?,?,?,?,?)",(item.site_id,item.mode,payload,digest(payload),now())).lastrowid
            log(c,user_id,"growth.workflow_drafted",str(id))
        return {"id":id,"status":"draft"}

    @app.post("/api/growth-workflows/{plan_id}/review")
    async def growth_review(plan_id:int,item:GrowthReview,user_id:int=Depends(require_user)):
        if item.decision not in {"approved","rejected"}:raise HTTPException(422,"Invalid decision")
        with db() as c:
            if not c.execute("UPDATE growth_plans SET status=? WHERE id=? AND hash=? AND status='draft' AND site_id IN (SELECT id FROM sites WHERE account_id=?)",(item.decision,plan_id,item.expected_hash,user_id)).rowcount:raise HTTPException(409,"Draft not found or changed")
            log(c,user_id,"growth.workflow_reviewed",str(plan_id))
        return {"status":item.decision,"execution":"Human review; no automated distribution"}

    @app.get("/api/growth-workflows/{plan_id}/export")
    async def growth_export(plan_id:int,user_id:int=Depends(require_user)):
        with db() as c:
            r=c.execute("SELECT p.* FROM growth_plans p JOIN sites s ON s.id=p.site_id WHERE p.id=? AND s.account_id=? AND p.status='approved'",(plan_id,user_id)).fetchone()
            if not r:raise HTTPException(404,"Approved workflow not found")
            return JSONResponse({"plan":json.loads(r["payload"]),"hash":r["hash"],"origin":r["origin"],"status":"approved for manual execution; not published"},headers={"Content-Disposition":f"attachment; filename=ztin-growth-{plan_id}.json"})
