"""Editorial campaign planning with exact, scoped Search Console evidence."""
import math
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Literal

from fastapi import Depends, HTTPException, Request, Query
from fastapi.responses import HTMLResponse, RedirectResponse, JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt

STATIC = Path(__file__).parent / "static"
NOTE = ("Targets are planning goals, not predicted or guaranteed traffic. "
        "Comparisons describe observed Search Console results; they do not establish causal impact.")
CHANNELS = ("content", "technical_seo", "internal_links", "owned_social", "opt_in_email", "earned_referral")


class CampaignInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    site_id: int = Field(gt=0)
    name: str = Field(min_length=3, max_length=120)
    channel: Literal["content","technical_seo","internal_links","owned_social","opt_in_email","earned_referral"]
    objective: str = Field(min_length=10, max_length=1000)
    metric: Literal["clicks","impressions"]
    start: date
    days: Literal[7,14,28]
    baseline_end: date
    target: StrictInt = Field(ge=0, le=10**12)
    authorized: StrictBool


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["activate","cancel"]
    confirm: StrictBool


class WorkInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    evidence: str = Field(min_length=10, max_length=1000)


def today_utc():
    return datetime.now(timezone.utc).date()


def ranges(start, days, baseline_end, today):
    if start < today or start > today + timedelta(days=365):
        raise ValueError("Campaign start must be today or within the next 365 days")
    if baseline_end >= min(start,today) or baseline_end < date(2001,1,28):
        raise ValueError("Choose a completed baseline ending before the campaign")
    return baseline_end-timedelta(days=days-1), start+timedelta(days=days-1)


def progress(baseline, target, observed):
    if observed["state"] != "ready":
        return {"state":observed["state"],"value":None,"delta":None,"target_met":None,"retrieved":observed["retrieved"]}
    value = observed["values"]
    return {"state":"ready","value":value,"delta":value-baseline,
            "target_met":value>=target,"retrieved":observed["retrieved"]}



def campaign_recommendation(current, prior, uplift):
    """Deterministic editorial guidance; never predicts audience or sends traffic."""
    def counts(record):
        if record["state"]!="ready":
            return None
        values=record["values"]
        if not isinstance(values,dict):return None
        pair=[]
        for k in ("clicks","impressions"):
            v=values.get(k)
            if isinstance(v,bool) or not isinstance(v,(int,float)) or not math.isfinite(v) or not 0<=v<=10**12 or int(v)!=v:
                return None
            pair.append(int(v))
        if pair[0]>pair[1]:return None
        return tuple(pair)
    cur=counts(current);old=counts(prior)
    if cur is None:
        return {"state":current["state"] if current["state"]!="ready" else "invalid_evidence","draft":None}
    clicks,impressions=cur
    if impressions==0:
        reason="no_observed_visibility";metric="impressions";channel="technical_seo"
        title="Search visibility review"
        tasks=["Check Search Console indexing and sitemap reports for relevant pages.",
               "Review canonical URLs, crawl access and useful content coverage.",
               "Document verified fixes and recheck after the campaign."]
    elif clicks==0:
        reason="impressions_without_clicks";metric="clicks";channel="content"
        title="Search result relevance review"
        tasks=["Inspect observed queries and landing pages in Search Console.",
               "Review titles, descriptions and content intent for accuracy.",
               "Record approved improvements and monitor the exact comparison period."]
    elif old and impressions<old[1]:
        reason="impressions_declined";metric="impressions";channel="technical_seo"
        title="Search visibility recovery review"
        tasks=["Review indexing, sitemap, canonical and page availability reports.",
               "Check whether affected pages lost query visibility; consider seasonality.",
               "Document verified improvements and measure the subsequent period."]
    elif old and clicks<old[0]:
        reason="clicks_declined";metric="clicks";channel="content"
        title="Organic click recovery review"
        tasks=["Inspect queries and landing pages with declining clicks.",
               "Review content usefulness, title accuracy and search intent.",
               "Record approved editorial changes and compare actual clicks."]
    else:
        reason="maintain_or_explore" if old else "baseline_only"
        metric="clicks";channel="internal_links";title="Organic content discovery review"
        tasks=["Review existing useful content and relevant navigation.",
               "Identify related pages where helpful internal links are missing.",
               "Record approved edits and compare observed search results."]
    baseline=clicks if metric=="clicks" else impressions
    # Integer arithmetic avoids floating precision; uplift is an operator-selected goal.
    target=min(10**12,(baseline*(100+uplift)+99)//100)
    return {"state":"ready","reason":reason,"current":{"clicks":clicks,"impressions":impressions},
            "previous":{"clicks":old[0],"impressions":old[1]} if old else None,
            "draft":{"name":title,"channel":channel,"metric":metric,"target":target,
                     "objective":" ".join(tasks)},"checklist":tasks,"zero_baseline":baseline==0,
            "target_capped":baseline*(100+uplift)>10**14}

def scope(c, sid):
    return c.execute("""SELECT s.id,s.name,s.url,COALESCE(p.search_property,'') AS ref
                        FROM sites s LEFT JOIN site_profiles p ON p.site_id=s.id
                        WHERE s.id=?""",(sid,)).fetchone()


def install(app, db, site, log, require_user, now, observation):
    with db() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS organic_campaign_plans(
            id INTEGER PRIMARY KEY, site_id INTEGER NOT NULL REFERENCES sites(id),
            name TEXT NOT NULL, channel TEXT NOT NULL, objective TEXT NOT NULL,
            metric TEXT NOT NULL, site_url TEXT NOT NULL, reference TEXT NOT NULL,
            baseline_start TEXT NOT NULL, baseline_end TEXT NOT NULL,
            baseline_value REAL NOT NULL, baseline_retrieved TEXT NOT NULL,
            start TEXT NOT NULL, end TEXT NOT NULL, target INTEGER NOT NULL,
            state TEXT NOT NULL CHECK(state IN ('draft','active','cancelled')),
            created TEXT NOT NULL, updated TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS organic_campaign_site ON organic_campaign_plans(site_id,id);
        CREATE TABLE IF NOT EXISTS organic_campaign_work(
            id INTEGER PRIMARY KEY, campaign_id INTEGER NOT NULL REFERENCES organic_campaign_plans(id),
            evidence TEXT NOT NULL, created TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS organic_campaign_work_id ON organic_campaign_work(campaign_id,id);
        """)

    def owned(c, cid, uid):
        row=c.execute("""SELECT p.*,s.name AS site_name FROM organic_campaign_plans p
                         JOIN sites s ON s.id=p.site_id WHERE p.id=? AND s.account_id=? AND s.demo=0""",
                      (cid,uid)).fetchone()
        if row is None:
            raise HTTPException(404,"Campaign not found")
        return row

    def report(c,row):
        item=dict(row)
        selected=scope(c,row["site_id"])
        today=today_utc()
        if row["state"]=="cancelled":
            state="cancelled"
        elif selected["url"]!=row["site_url"] or selected["ref"]!=row["reference"]:
            state="scope_changed"
        elif row["state"]=="draft":
            state="draft" if str(today)<=row["start"] else "expired_draft"
        elif str(today)<row["start"]:
            state="scheduled"
        elif str(today)<=row["end"]:
            state="in_progress"
        else:
            result=observation(c,selected,"Search Console",row["reference"],row["start"],row["end"],(row["metric"],))
            state=result["state"]
            if state=="ready":
                result={**result,"values":result["values"][row["metric"]]}
            item["measurement"]=progress(row["baseline_value"],row["target"],result)
        if "measurement" not in item:
            item["measurement"]={"state":state,"value":None,"delta":None,"target_met":None,"retrieved":None}
        item["work_count"]=c.execute("SELECT count(*) FROM organic_campaign_work WHERE campaign_id=?",(row["id"],)).fetchone()[0]
        return item

    @app.get("/organic-campaigns",include_in_schema=False)
    async def organic_campaign_page(request:Request):
        try:
            await require_user(request)
        except HTTPException as exc:
            if exc.status_code!=401:
                raise
            return RedirectResponse("/login?next=organic-campaigns",status_code=303,headers={"Cache-Control":"no-store"})
        return HTMLResponse((STATIC/"organic-campaigns.html").read_text(encoding="utf-8"),
                            headers={"Cache-Control":"no-store","Content-Security-Policy":
                                     "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"})

    @app.get("/api/organic-campaigns")
    async def organic_campaign_list(offset:int=Query(0,ge=0),limit:int=Query(25,ge=1,le=100),user_id:int=Depends(require_user)):
        with db() as c:
            sites=[dict(r) for r in c.execute("""SELECT s.id,s.name,s.url,COALESCE(p.search_property,'') AS reference
                  FROM sites s LEFT JOIN site_profiles p ON p.site_id=s.id
                  WHERE s.account_id=? AND s.demo=0 ORDER BY s.name,s.id""",(user_id,))]
            total=c.execute("""SELECT count(*) FROM organic_campaign_plans p JOIN sites s ON s.id=p.site_id
                              WHERE s.account_id=? AND s.demo=0""",(user_id,)).fetchone()[0]
            rows=c.execute("""SELECT p.*,s.name AS site_name FROM organic_campaign_plans p JOIN sites s ON s.id=p.site_id
                  WHERE s.account_id=? AND s.demo=0 ORDER BY p.id DESC LIMIT ? OFFSET ?""",(user_id,limit,offset)).fetchall()
            return JSONResponse({"sites":sites,"campaigns":[report(c,r) for r in rows],"total":total,
                                 "today":str(today_utc()),"note":NOTE},headers={"Cache-Control":"no-store"})

    @app.post("/api/organic-campaigns",status_code=201)
    async def organic_campaign_create(item:CampaignInput,user_id:int=Depends(require_user)):
        if not item.authorized:
            raise HTTPException(422,"Confirm website authorization")
        try:
            baseline_start,end=ranges(item.start,item.days,item.baseline_end,today_utc())
        except ValueError as exc:
            raise HTTPException(422,str(exc)) from None
        with db() as c:
            c.execute("BEGIN IMMEDIATE")
            selected=site(c,item.site_id,user_id)
            if selected["demo"]:
                raise HTTPException(409,"Demo sites are not eligible")
            s=scope(c,item.site_id)
            obs=observation(c,s,"Search Console",s["ref"],baseline_start,item.baseline_end,(item.metric,))
            if obs["state"]!="ready":
                raise HTTPException(409,"Exact baseline evidence unavailable ("+obs["state"]+"). Synchronize and archive the selected period first.")
            stamp=now()
            cid=c.execute("""INSERT INTO organic_campaign_plans(site_id,name,channel,objective,metric,site_url,reference,
                baseline_start,baseline_end,baseline_value,baseline_retrieved,start,end,target,state,created,updated)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,'draft',?,?)""",
                (item.site_id,item.name,item.channel,item.objective,item.metric,s["url"],s["ref"],str(baseline_start),
                 str(item.baseline_end),obs["values"][item.metric],obs["retrieved"],str(item.start),str(end),item.target,stamp,stamp)).lastrowid
            log(c,user_id,"organic.campaign_created",str(cid))
            return {"id":cid,"state":"draft"}

    @app.get("/api/organic-campaigns/recommendation")
    async def organic_campaign_recommendation(site_id:int,start:date,baseline_end:date,
            days:int=Query(7,ge=7,le=28),uplift:int=Query(0,ge=0,le=50),user_id:int=Depends(require_user)):
        if days not in (7,14,28):raise HTTPException(422,"Choose 7, 14 or 28 days")
        try:
            baseline_start,end=ranges(start,days,baseline_end,today_utc())
        except ValueError as exc:
            raise HTTPException(422,str(exc)) from None
        previous_end=baseline_start-timedelta(days=1)
        previous_start=previous_end-timedelta(days=days-1)
        with db() as c:
            c.execute("BEGIN")
            selected=site(c,site_id,user_id)
            if selected["demo"]:raise HTTPException(409,"Demo sites are not eligible")
            s=scope(c,site_id)
            current=observation(c,s,"Search Console",s["ref"],baseline_start,baseline_end,("clicks","impressions"))
            previous=observation(c,s,"Search Console",s["ref"],previous_start,previous_end,("clicks","impressions"))
            suggestion=campaign_recommendation(current,previous,uplift)
            overlapping=c.execute("""SELECT COUNT(*) FROM organic_campaign_plans
                WHERE site_id=? AND state!='cancelled' AND start<=? AND end>=?""",(site_id,str(end),str(start))).fetchone()[0]
            return JSONResponse({**suggestion,"site_id":site_id,"start":str(start),"end":str(end),
                "baseline_start":str(baseline_start),"baseline_end":str(baseline_end),
                "previous_start":str(previous_start),"previous_end":str(previous_end),
                "baseline_retrieved":current["retrieved"],"previous_state":previous["state"],
                "previous_retrieved":previous["retrieved"],"uplift_goal_percent":uplift,
                "overlapping_campaigns":overlapping,"note":NOTE},headers={"Cache-Control":"no-store"})

    @app.get("/api/organic-campaigns/{cid}")
    async def organic_campaign_detail(cid:int,user_id:int=Depends(require_user)):
        with db() as c:
            row=owned(c,cid,user_id)
            item=report(c,row)
            item["work"]=[dict(r) for r in c.execute("SELECT id,evidence,created FROM organic_campaign_work WHERE campaign_id=? ORDER BY id DESC",(cid,))]
            return JSONResponse({"campaign":item,"note":NOTE},headers={"Cache-Control":"no-store"})

    @app.post("/api/organic-campaigns/{cid}/decision")
    async def organic_campaign_decide(cid:int,item:Decision,user_id:int=Depends(require_user)):
        if not item.confirm:
            raise HTTPException(422,"Confirmation required")
        with db() as c:
            c.execute("BEGIN IMMEDIATE")
            row=owned(c,cid,user_id)
            if item.action=="activate":
                s=scope(c,row["site_id"])
                if row["state"]!="draft" or str(today_utc())>row["start"] or s["url"]!=row["site_url"] or s["ref"]!=row["reference"]:
                    raise HTTPException(409,"Only a draft with unchanged scope can be activated by its start date")
                state="active"
            else:
                if row["state"]=="cancelled" or (row["state"]=="active" and str(today_utc())>row["end"]):
                    raise HTTPException(409,"Cancelled or completed campaigns cannot be cancelled")
                state="cancelled"
            c.execute("UPDATE organic_campaign_plans SET state=?,updated=? WHERE id=?",(state,now(),cid))
            log(c,user_id,"organic.campaign_"+state,str(cid))
            return {"state":state}

    @app.post("/api/organic-campaigns/{cid}/work",status_code=201)
    async def organic_campaign_work(cid:int,item:WorkInput,user_id:int=Depends(require_user)):
        with db() as c:
            c.execute("BEGIN IMMEDIATE")
            row=owned(c,cid,user_id)
            s=scope(c,row["site_id"])
            if row["state"]!="active" or not row["start"]<=str(today_utc())<=row["end"] or s["url"]!=row["site_url"] or s["ref"]!=row["reference"]:
                raise HTTPException(409,"Work can be recorded only during an active campaign with unchanged scope")
            count=c.execute("SELECT count(*) FROM organic_campaign_work WHERE campaign_id=?",(cid,)).fetchone()[0]
            if count>=100:
                raise HTTPException(409,"Campaign work-log limit reached")
            wid=c.execute("INSERT INTO organic_campaign_work(campaign_id,evidence,created) VALUES(?,?,?)",(cid,item.evidence,now())).lastrowid
            log(c,user_id,"organic.campaign_work_recorded",str(cid))
            return {"id":wid,"verification":"Operator supplied; not independently verified"}
