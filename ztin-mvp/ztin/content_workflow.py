"""Evidence-bound, human-reviewed content and organic distribution plans.

No crawler, publication, messaging, analytics writes or traffic delivery.
"""
import hashlib
import json
from datetime import date, timedelta
from typing import Literal
from urllib.parse import urlsplit

from fastapi import Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from . import seo_intelligence


def canonical_json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def digest(value):
    return hashlib.sha256(canonical_json(value).encode()).hexdigest()


def evidence_key(report, opportunity):
    return digest({"report": report, "opportunity": opportunity})


def with_keys(result):
    for row in result["opportunities"]:
        row["evidence_key"] = evidence_key(result["report"], row)
    return result


def current(c, selected):
    profile = c.execute("SELECT search_property FROM site_profiles WHERE site_id=?", (selected["id"],)).fetchone()
    ref = profile["search_property"] if profile else ""
    return ref, with_keys(seo_intelligence.recommendations(c, selected["id"], selected["url"], ref))


def same_origin(site_url, target):
    try:
        if any(ord(ch) <= 32 or ord(ch) == 127 or ch == "\\" for ch in target):
            return False
        a, b = urlsplit(site_url), urlsplit(target)
        def origin(u):
            return u.scheme, u.hostname, u.port if u.port is not None else (443 if u.scheme == "https" else 80)
        return bool(b.scheme in ("https", "http") and b.hostname and b.username is None and b.password is None
                    and not b.fragment and origin(a) == origin(b))
    except (ValueError, AttributeError):
        return False


class Draft(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    site_id: int = Field(gt=0)
    evidence_key: str = Field(pattern=r"^[a-f0-9]{64}$")
    target_url: str = Field(min_length=8, max_length=2048)
    title: str = Field(min_length=5, max_length=120)
    description: str = Field(min_length=10, max_length=320)
    content_notes: str = Field(min_length=10, max_length=1500)
    internal_links: str = Field(min_length=5, max_length=500)
    channel: Literal["none", "owned_social", "opt_in_email", "earned_referral"]
    distribution: str = Field(default="", max_length=1000)
    authorized: StrictBool


class Review(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_hash: str = Field(pattern=r"^[a-f0-9]{64}$")
    decision: Literal["approved", "rejected"]
    authorized: StrictBool


class Completion(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    expected_hash: str = Field(pattern=r"^[a-f0-9]{64}$")
    evidence: str = Field(min_length=10, max_length=1000)
    authorized: StrictBool


def weekly(c, selected, ref):
    result = {"state":"unavailable", "note":"Requires two consecutive seven-day property reports; descriptive only, not attributed to editorial work."}
    if not seo_intelligence.matching_property(selected["url"], ref):
        return result
    latest = c.execute("""SELECT start,end,totals,created FROM portfolio_search_reports
        WHERE site_id=? AND property=? AND julianday(end)-julianday(start)=6
        ORDER BY end DESC,created DESC LIMIT 1""",(selected["id"],ref)).fetchone()
    if not latest:
        return result
    try:
        prior_end = date.fromisoformat(latest["start"])-timedelta(days=1)
        prior_start = prior_end-timedelta(days=6)
        prev = c.execute("""SELECT start,end,totals,created FROM portfolio_search_reports
            WHERE site_id=? AND property=? AND start=? AND end=?""",
            (selected["id"],ref,str(prior_start),str(prior_end))).fetchone()
        if not prev:
            return result
        def observation(row):
            return {"start":row["start"],"end":row["end"],"retrieved":row["created"],
                    **seo_intelligence.counts(json.loads(row["totals"]))}
        before, after = observation(prev), observation(latest)
        return {"state":"ready","property":ref,"note":result["note"],"previous":before,"latest":after,
                "clicks_delta":after["clicks"]-before["clicks"],"impressions_delta":after["impressions"]-before["impressions"]}
    except (TypeError, ValueError, OverflowError, KeyError):
        return result


def install(app, db, site, log, require_user, now):
    with db() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS content_plans(
            id INTEGER PRIMARY KEY,site_id INTEGER NOT NULL REFERENCES sites(id),
            payload TEXT NOT NULL,payload_hash TEXT NOT NULL,state TEXT NOT NULL DEFAULT 'draft',
            created TEXT NOT NULL,reviewed TEXT,completed TEXT,completion_evidence TEXT,
            UNIQUE(site_id,payload_hash))""")

    def real_site(c, site_id, user_id):
        s = site(c, site_id, user_id)
        if s["demo"]:
            raise HTTPException(409, "Demo websites cannot create content plans")
        return s

    def plan(c, plan_id, user_id):
        r = c.execute("""SELECT p.* FROM content_plans p JOIN sites s ON s.id=p.site_id
            WHERE p.id=? AND s.account_id=? AND s.demo=0""",(plan_id,user_id)).fetchone()
        if not r:
            raise HTTPException(404, "Content plan not found")
        return r

    def serialize(r):
        return {**dict(r),"payload":json.loads(r["payload"])}

    @app.get("/api/content-plans/{site_id}")
    async def list_plans(site_id:int, user_id:int=Depends(require_user)):
        with db() as c:
            s = real_site(c,site_id,user_id)
            profile = c.execute("SELECT search_property FROM site_profiles WHERE site_id=?",(site_id,)).fetchone()
            ref = profile["search_property"] if profile else ""
            rows = c.execute("SELECT * FROM content_plans WHERE site_id=? ORDER BY id DESC LIMIT 100",(site_id,))
            return {"plans":[serialize(r) for r in rows],"weekly":weekly(c,s,ref),
                    "execution":"Local drafts and operator-supplied records; no publishing or distribution requests."}

    @app.post("/api/content-plans",status_code=201)
    async def content_plan_create(item:Draft,user_id:int=Depends(require_user)):
        if not item.authorized:
            raise HTTPException(422,"Confirm authorization for the website and proposed content")
        if (item.channel != "none" and len(item.distribution) < 10) or (item.channel == "none" and item.distribution):
            raise HTTPException(422,"Describe the authorized distribution plan only when a channel is selected")
        with db() as c:
            c.execute("BEGIN IMMEDIATE")
            s = real_site(c,item.site_id,user_id)
            ref, data = current(c,s)
            opp = next((x for x in data["opportunities"] if x["evidence_key"] == item.evidence_key),None)
            if not opp:
                raise HTTPException(409,"Search evidence changed or is unavailable; refresh opportunities")
            if not same_origin(s["url"],item.target_url) or (opp["dimension"]=="page" and opp["label"]!=item.target_url):
                raise HTTPException(422,"Choose a page on the registered origin; page opportunities must use the exact observed page")
            payload = {"site_url":s["url"],"property":ref,"report":data["report"],"opportunity":opp,
                       **item.model_dump(exclude={"authorized","site_id","evidence_key"})}
            h = digest(payload)
            if c.execute("SELECT 1 FROM content_plans WHERE site_id=? AND payload_hash=?",(item.site_id,h)).fetchone():
                raise HTTPException(409,"This exact plan already exists")
            pid = c.execute("INSERT INTO content_plans(site_id,payload,payload_hash,created) VALUES(?,?,?,?)",
                            (item.site_id,canonical_json(payload),h,now())).lastrowid
            log(c,user_id,"content.drafted",str(pid))
            return {"id":pid,"state":"draft","payload_hash":h}

    @app.post("/api/content-plans/{plan_id}/review")
    async def review(plan_id:int,item:Review,user_id:int=Depends(require_user)):
        if not item.authorized:
            raise HTTPException(422,"Confirm review of the exact plan")
        with db() as c:
            c.execute("BEGIN IMMEDIATE")
            row = plan(c,plan_id,user_id)
            payload = json.loads(row["payload"])
            if row["state"]!="draft" or row["payload_hash"]!=item.expected_hash or digest(payload)!=item.expected_hash:
                raise HTTPException(409,"Plan is already reviewed or the payload changed")
            if item.decision=="approved":
                s = real_site(c,row["site_id"],user_id)
                ref,data = current(c,s)
                if (payload["site_url"]!=s["url"] or payload["property"]!=ref
                    or not any(x["evidence_key"]==payload["opportunity"]["evidence_key"] for x in data["opportunities"])):
                    raise HTTPException(409,"Source evidence or website changed; create a fresh draft")
            c.execute("UPDATE content_plans SET state=?,reviewed=? WHERE id=?",(item.decision,now(),plan_id))
            log(c,user_id,"content.reviewed",f"{plan_id}:{item.decision}")
        return {"state":item.decision,"execution":"Manual only; no content or message was published"}

    @app.post("/api/content-plans/{plan_id}/complete")
    async def content_plan_complete(plan_id:int,item:Completion,user_id:int=Depends(require_user)):
        if not item.authorized:
            raise HTTPException(422,"Confirm this work was completed manually")
        with db() as c:
            c.execute("BEGIN IMMEDIATE")
            row=plan(c,plan_id,user_id)
            if row["state"]!="approved" or row["payload_hash"]!=item.expected_hash or digest(json.loads(row["payload"]))!=item.expected_hash:
                raise HTTPException(409,"Only an exact approved plan may be recorded once")
            c.execute("UPDATE content_plans SET state='recorded',completed=?,completion_evidence=? WHERE id=?",(now(),item.evidence,plan_id))
            log(c,user_id,"content.recorded",str(plan_id))
        return {"state":"recorded","verification":"Operator-supplied, not independently verified"}
