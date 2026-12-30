"""Local, deterministic decision-support assistant over scoped analytics evidence."""
from collections import Counter
from datetime import date
from pathlib import Path
from typing import Literal

from fastapi import Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

STATIC=Path(__file__).parent/"static"
NOTE=("Rule-based decision support, not a generative AI model. Suggestions require human review. "
      "Missing evidence is not zero. Traffic flags are not proof of bots, SEO defects or campaign impact. "
      "Portfolio review shows up to 20 sites and 3 actions per site; website SEO review shows up to 10 sample recommendations.")
LIMIT=20
TOPICS=Literal["plan","seo","traffic","coverage","campaigns"]
FLAG_LABELS={"session_spike":"Session spike","search_clicks_not_increasing":"Search clicks not increasing",
             "zero_search_clicks":"Zero observed search clicks"}


def action(priority,category,title,reason,next_step,evidence):
    return {"priority":priority,"category":category,"title":title,"reason":reason,"next_step":next_step,"evidence":evidence}


def site_actions(row,topic="plan"):
    items=[]
    coverage=row["coverage"]
    sr=row["current"];prev=row["previous"];review=row["traffic_review"]
    if topic in ("plan","coverage"):
        if row["evidence_score"]<100:
            missing=[k.replace("_"," ") for k,v in coverage.items() if not v]
            setup=sr["state"]=="setup_required"
            items.append(action("high" if setup else "medium","coverage",
                "Configure property access" if setup else "Complete weekly search evidence",
                "Missing checks: "+", ".join(missing),
                "Map the authorized matching Search Console property." if setup else "Retrieve and archive both exact completed weekly reports; review query detail.",
                {"source":"Search Console","current_state":sr["state"],"previous_state":prev["state"],
                 "current_retrieved":sr["retrieved"],"previous_retrieved":prev["retrieved"],"coverage":row["evidence_score"]}))
        if not review["complete"]:
            items.append(action("medium","coverage","Complete traffic comparison",
                "At least one GA4 or Search Console observation is unavailable.",
                "Review mappings, synchronization and warehouse evidence for both periods.",
                {"source":"GA4 and Search Console","current_sessions":review["current_sessions"],"previous_sessions":review["previous_sessions"],
                 "current_clicks":review["current_clicks"],"previous_clicks":review["previous_clicks"]}))
    if topic in ("plan","seo"):
        if row["click_change"] is not None and row["click_change"]<0:
            items.append(action("high","seo","Investigate observed search click decline",
                "Matched property-level weekly search clicks declined.",
                "Review search demand, indexed pages, search queries and recent site changes before editing content.",
                {"source":"Search Console","current_clicks":sr["values"]["clicks"],"previous_clicks":prev["values"]["clicks"],
                 "click_change":row["click_change"],"current_retrieved":sr["retrieved"],"previous_retrieved":prev["retrieved"]}))
        rec=row.get("seo_recommendations")
        if rec is not None:
            for r in rec["items"][:10]:
                items.append(action(r["priority"],"seo",r["dimension"]+" · "+r["label"],r["reason"],r["action"],
                    {"source":"Search Console","rule":r["rule"],"current":r["current"],"previous":r["previous"],
                     "property_ctr":r["property_ctr"],"click_change":r["click_change"],"detail_retrieved":row["detail_retrieved"]}))
        elif row["seo_recommendation_count"]:
            items.append(action("medium","seo","Review page and query opportunities",
                "Matched samples contain editorial review recommendations.",
                "Open this website in the assistant for the prioritized page and query evidence.",
                {"source":"Search Console","recommendation_count":row["seo_recommendation_count"],
                 "detail_retrieved":row["detail_retrieved"]}))
        if row["seo_recommendation_state"]!="ready" and topic=="seo":
            items.append(action("medium","coverage","Retrieve current search detail","Matched query and page evidence is unavailable.",
                "Synchronize the exact period and inspect saved report coverage.","Search Console"))
    if topic in ("plan","traffic"):
        if review["flags"]:
            items.append(action("high","traffic","Review traffic discrepancy",
                "; ".join(FLAG_LABELS.get(f,f) for f in review["flags"]),
                "Investigate attribution, tagging, campaign records and known automation; do not infer bot activity from these signals.",
                {"source":"GA4 and Search Console","current_sessions":review["current_sessions"],"previous_sessions":review["previous_sessions"],
                 "current_clicks":review["current_clicks"],"previous_clicks":review["previous_clicks"],"complete":review["complete"]}))
        elif not review["complete"] and topic=="traffic":
            items.append(action("medium","coverage","Retrieve missing traffic comparison",
                "One or more exact observations are missing or limited.",
                "Archive the comparable periods before interpreting traffic changes.",
                {"source":"GA4 and Search Console","current_sessions":review["current_sessions"],"previous_sessions":review["previous_sessions"],
                 "current_clicks":review["current_clicks"],"previous_clicks":review["previous_clicks"]}))
    order={"high":0,"medium":1,"low":2}
    items.sort(key=lambda x:order[x["priority"]])
    return items


def campaign_actions(c,s,p,observation):
    start,end,_,_=p
    rows=c.execute("""SELECT * FROM organic_campaign_plans WHERE site_id=? AND state='active'
                      AND end>=? AND end<=? ORDER BY end DESC,id DESC LIMIT ?""",
                   (s["id"],str(start),str(end),LIMIT+1)).fetchall()
    result=[]
    for r in rows[:LIMIT]:
        evidence={"source":"Search Console","campaign_id":r["id"],"metric":r["metric"],"baseline":r["baseline_value"],
                  "baseline_retrieved":r["baseline_retrieved"],"target":r["target"],"start":r["start"],"end":r["end"]}
        if r["site_url"]!=s["url"] or r["reference"]!=s["ref"]:
            evidence["state"]="scope_changed";evidence["observed"]=None
        else:
            obs=observation(c,s,"Search Console",r["reference"],r["start"],r["end"],(r["metric"],))
            evidence.update(state=obs["state"],observed=obs["values"][r["metric"]] if obs["state"]=="ready" else None,retrieved=obs["retrieved"])
        if evidence["observed"] is None:
            result.append(action("medium","campaign","Review "+r["name"],"Campaign outcome evidence is unavailable.",
                "Verify the property scope and obtain the exact campaign-period report.",evidence))
        else:
            met=evidence["observed"]>=r["target"]
            evidence.update(target_met=met,delta=evidence["observed"]-r["baseline_value"])
            result.append(action("low" if met else "medium","campaign","Review "+r["name"],
                "Observed target met." if met else "Observed target not met.",
                "Review the recorded work and contextual factors; this comparison does not establish causal impact.",evidence))
    return result,len(rows)>LIMIT


def portfolio_actions(rows,topic):
    summary=Counter()
    ranked=[]
    for r in rows:
        actions=site_actions(r,topic)
        if r["evidence_score"]==100:summary["complete_evidence"]+=1
        if r["traffic_review"]["state"]=="review":summary["traffic_reviews"]+=1
        if r["click_change"] is not None and r["click_change"]<0:summary["click_declines"]+=1
        if r["seo_recommendation_count"]:summary["seo_review_sites"]+=1
        if actions:
            summary["actionable_sites"]+=1
            ranked.append({"id":r["id"],"name":r["name"],"url":r["url"],"actions":actions[:3]})
    order={"high":0,"medium":1,"low":2}
    ranked.sort(key=lambda r:(order[r["actions"][0]["priority"]],r["name"].casefold(),r["id"]))
    return {"summary":{"websites":len(rows),**{k:summary[k] for k in ("complete_evidence","traffic_reviews","click_declines","seo_review_sites","actionable_sites")}},
            "sites":ranked[:LIMIT],"truncated":len(ranked)>LIMIT}


def install(app,db,require_user,inventory,evaluate,periods,report_period,observation):
    @app.get("/growth-assistant",include_in_schema=False)
    async def growth_assistant_page(request:Request):
        try:await require_user(request)
        except HTTPException as exc:
            if exc.status_code!=401:raise
            return RedirectResponse("/login?next=growth-assistant",status_code=303,headers={"Cache-Control":"no-store"})
        return HTMLResponse((STATIC/"growth-assistant.html").read_text(encoding="utf-8"),
            headers={"Cache-Control":"no-store","Content-Security-Policy":"default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"})

    @app.get("/api/growth-assistant/sites")
    async def growth_assistant_sites(user_id:int=Depends(require_user)):
        with db() as c:
            rows=inventory(c,user_id).fetchmany(501)
            if len(rows)>500:raise HTTPException(409,"Assistant portfolio exceeds 500 sites")
            return JSONResponse({"sites":[{k:s[k] for k in ("id","name","url")} for s in rows]},headers={"Cache-Control":"no-store"})

    @app.get("/api/growth-assistant")
    async def growth_assistant_answer(topic:TOPICS="plan",end:date|None=None,site_id:int|None=Query(None,gt=0),user_id:int=Depends(require_user)):
        p=periods(end)
        with db() as c:
            if site_id is not None:
                s=inventory(c,user_id,site_id).fetchone()
                if not s:raise HTTPException(404,"Website not found")
                if topic=="campaigns":
                    actions,truncated=campaign_actions(c,s,p,observation)
                else:
                    row=evaluate(c,s,p,True)
                    actions=site_actions(row,topic)
                    truncated=topic in ("plan","seo") and row["seo_recommendation_count"]>10
                data={"site":{"id":s["id"],"name":s["name"],"url":s["url"]},"actions":actions,"truncated":truncated}
            else:
                if topic=="campaigns":raise HTTPException(422,"Select a website for campaign outcome review")
                rows=inventory(c,user_id).fetchmany(501)
                if len(rows)>500:raise HTTPException(409,"Assistant portfolio exceeds 500 sites")
                data=portfolio_actions([evaluate(c,s,p) for s in rows],topic)
            return JSONResponse({"period":report_period(p),"topic":topic,"mode":"local_rules","note":NOTE,**data},
                                headers={"Cache-Control":"no-store"})
