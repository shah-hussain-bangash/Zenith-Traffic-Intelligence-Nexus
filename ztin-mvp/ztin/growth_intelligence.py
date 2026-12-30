"""V4.6: weekly observed growth intelligence, not ranking or traffic forecasts."""
import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from fastapi import Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, JSONResponse

from .growth_command import observation
from .traffic_quality import review as traffic_review
from .seo_intelligence import matching_property
from .seo_recommendations import recommendations

STATIC = Path(__file__).parent / "static"
DAY = timedelta(days=1)
CRITERIA = ("current_totals", "previous_totals", "current_detail", "previous_detail")


def periods(end):
    today = datetime.now(timezone.utc).date()
    end = end or today - timedelta(days=3)
    if end >= today or end < date(2001, 1, 14):
        raise HTTPException(422, "Choose a historical end date with room for two seven-day periods")
    start = end - 6*DAY
    return start, end, start-7*DAY, start-DAY


def inventory(c, user_id, site_id=None):
    sql = """SELECT s.id,s.name,s.url,COALESCE(p.search_property,'') ref,
        COALESCE(p.ga4_property,'') AS ga FROM sites s LEFT JOIN site_profiles p
        ON p.site_id=s.id WHERE s.account_id=? AND s.demo=0"""
    params = [user_id]
    if site_id is not None:
        sql += " AND s.id=?"
        params.append(site_id)
    return c.execute(sql+" ORDER BY s.id", params)


def detail(c, s, start, end):
    if not matching_property(s["url"], s["ref"]):
        return None
    row = c.execute("""SELECT e.payload,e.retrieved FROM seo_evidence e
        JOIN portfolio_search_reports r ON r.site_id=e.site_id AND r.start=e.start
        AND r.end=e.end AND r.property=e.property AND r.created=e.retrieved
        WHERE e.site_id=? AND e.site_url=? AND e.property=? AND e.start=? AND e.end=?""",
        (s["id"],s["url"],s["ref"],str(start),str(end))).fetchone()
    if not row:
        return None
    payload = json.loads(row["payload"])
    if payload["totals"] is None:
        return None
    return {**payload, "retrieved":row["retrieved"]}


def keywords(current, previous):
    # An absent row in a bounded top-20 result is not a zero observation.
    curr = {r["label"]:r for r in current["queries"]} if current else {}
    prev = {r["label"]:r for r in previous["queries"]} if previous else {}
    baseline = current["totals"]["ctr"] if current else None
    rows = []
    for label in curr.keys() | prev.keys():
        a, b = curr.get(label), prev.get(label)
        delta = a["clicks"]-b["clicks"] if a is not None and b is not None else None
        ctr_delta = (a["ctr"]-b["ctr"] if a and b and a["ctr"] is not None and b["ctr"] is not None else None)
        position_change = (b["position"]-a["position"] if a and b and a["position"] is not None and b["position"] is not None else None)
        reason = ("Review measured click decline and check search intent."
                  if delta is not None and delta < 0 else
                  "Review relevance, useful content and title/description."
                  if a and a["impressions"] >= 50 and baseline is not None and a["ctr"] is not None and a["ctr"] < baseline else None)
        rows.append({"keyword":label,"current":a,"previous":b,"click_change":delta,"ctr_change":ctr_delta,
                     "position_improvement":position_change,"recommendation":reason})
    rows.sort(key=lambda r:(r["recommendation"] is None,
                            r["click_change"] if r["click_change"] is not None else 0,
                            -((r["current"] or {}).get("impressions",0)),r["keyword"]))
    return rows


def evaluate(c, s, p, include_keywords=False):
    start, end, prior_start, prior_end = p
    current = observation(c,s,"Search Console",s["ref"],start,end,("clicks","impressions"))
    previous = observation(c,s,"Search Console",s["ref"],prior_start,prior_end,("clicks","impressions"))
    ga = observation(c,s,"GA4",s["ga"],start,end,("sessions",))
    prior_ga = observation(c,s,"GA4",s["ga"],prior_start,prior_end,("sessions",))
    review = traffic_review(ga,prior_ga,current,previous)
    a,b = detail(c,s,start,end),detail(c,s,prior_start,prior_end)
    checks = dict(zip(CRITERIA,(current["state"]=="ready",previous["state"]=="ready",a is not None,b is not None)))
    score = 25*sum(checks.values())
    changes = keywords(a,b)
    recommendations_report = recommendations(a,b)
    recommendations_count = len(recommendations_report["items"])
    flagged = sum(r["recommendation"] is not None for r in changes)
    delta = current["values"]["clicks"]-previous["values"]["clicks"] if checks["current_totals"] and checks["previous_totals"] else None
    if not matching_property(s["url"],s["ref"]):
        priority, action = "setup", "Configure the authorized matching Search Console property."
    elif delta is not None and delta < 0:
        priority, action = "decline", "Investigate the observed site-wide click decline; review comparable query detail."
    elif flagged:
        priority, action = "opportunity", "Review flagged queries and create a reviewed content plan where relevant."
    elif score < 100:
        priority, action = "evidence", "Retrieve both exact weekly reports and archive totals; inspect missing detail."
    else:
        priority, action = "monitor", "Monitor the next completed reporting period."
    result = {"id":s["id"],"name":s["name"],"url":s["url"],"evidence_score":score,
              "coverage":checks,"priority":priority,"action":action,"current":current,
              "previous":previous,"ga4":ga,"traffic_review":review,"click_change":delta,"query_review_count":flagged,
              "seo_recommendation_count":recommendations_count,
              "seo_recommendation_state":recommendations_report["state"],
              "detail_retrieved":{"current":a["retrieved"] if a else None,"previous":b["retrieved"] if b else None}}
    if include_keywords:
        result["keywords"] = changes
        result["seo_recommendations"] = recommendations_report
    return result


def report_period(p):
    return dict(zip(("start","end","previous_start","previous_end"),map(str,p)))


def install(app, db, require_user):
    @app.get("/growth-intelligence", include_in_schema=False)
    async def growth_intelligence_page(request: Request):
        try:
            await require_user(request)
        except HTTPException as exc:
            if exc.status_code != 401:
                raise
            return RedirectResponse("/login?next=growth-intelligence", status_code=303,
                                    headers={"Cache-Control":"no-store"})
        return HTMLResponse((STATIC/"growth-intelligence.html").read_text(encoding="utf-8"),
            headers={"Cache-Control":"no-store","Content-Security-Policy":
                     "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"})

    @app.get("/api/growth-intelligence")
    async def growth_intelligence_queue(end: date | None = None,user_id: int = Depends(require_user)):
        p = periods(end)
        with db() as c:
            rows = [evaluate(c,s,p) for s in inventory(c,user_id)]
        order = {"decline":0,"opportunity":1,"setup":2,"evidence":3,"monitor":4}
        rows.sort(key=lambda r:(order[r["priority"]],r["click_change"] if r["priority"]=="decline" else 0,
                                -r["query_review_count"],r["name"].casefold(),r["id"]))
        counts = {key:sum(r["priority"]==key for r in rows) for key in order}
        return JSONResponse({"period":report_period(p),"summary":{"websites":len(rows),
            "complete_evidence":sum(r["evidence_score"]==100 for r in rows),"priorities":counts,
            "traffic_review_count":sum(r["traffic_review"]["state"]=="review" for r in rows),
            "seo_recommendation_count":sum(r["seo_recommendation_count"] for r in rows)},"sites":rows},
            headers={"Cache-Control":"no-store"})

    @app.get("/api/growth-intelligence/site/{site_id}")
    async def growth_intelligence_site(site_id:int,end:date|None=None,user_id:int=Depends(require_user)):
        p = periods(end)
        with db() as c:
            s = inventory(c,user_id,site_id).fetchone()
            if not s:
                raise HTTPException(404,"Website not found")
            item = evaluate(c,s,p,True)
        return JSONResponse({"period":report_period(p),"site":item},headers={"Cache-Control":"no-store"})
