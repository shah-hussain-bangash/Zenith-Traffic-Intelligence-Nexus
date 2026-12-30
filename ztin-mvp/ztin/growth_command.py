"""Read-only portfolio growth priorities from exact, scoped historical evidence."""
import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from fastapi import Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from . import seo_intelligence, warehouse
from .portfolio_comparison import comparisons, direction
from .traffic_quality import review as traffic_review
from .seo_recommendations import recommendations

STATIC = Path(__file__).parent / "static"
DAY = timedelta(days=1)


def observation(c, site, provider, ref, start, end, keys):
    result = {"state": "setup_required", "values": None, "retrieved": None}
    if not warehouse.valid_ref(site["url"], provider, ref):
        return result
    result["state"] = "missing"
    row = c.execute("""SELECT totals,limited,retrieved FROM warehouse_reports
        WHERE site_id=? AND provider=? AND reference=? AND site_url=? AND start=? AND end=?
        ORDER BY retrieved DESC,id DESC LIMIT 1""",
        (site["id"], provider, ref, site["url"], str(start), str(end))).fetchone()
    if not row:
        return result
    result["retrieved"] = row["retrieved"]
    values = json.loads(row["totals"])
    if row["limited"]:
        result["state"] = "limited"
    elif not all(k in values for k in keys):
        result["state"] = "incomplete"
    else:
        result.update(state="ready", values={k: values[k] for k in keys})
    return result


def portfolio(c, user_id, end, days):
    start = end - timedelta(days=days-1)
    prior_end = start - DAY
    prior_start = prior_end - timedelta(days=days-1)
    sites = []
    for s in c.execute("""SELECT s.id,s.name,s.url,COALESCE(p.ga4_property,'') AS ga,
        COALESCE(p.search_property,'') AS gsc FROM sites s LEFT JOIN site_profiles p
        ON p.site_id=s.id WHERE s.account_id=? AND s.demo=0 ORDER BY s.id""", (user_id,)):
        item = {k: s[k] for k in ("id", "name", "url")}
        for label, provider, ref, keys in (
            ("search", "Search Console", s["gsc"], ("clicks", "impressions")),
            ("ga4", "GA4", s["ga"], ("sessions",)),
        ):
            current = observation(c, s, provider, ref, start, end, keys)
            prior = observation(c, s, provider, ref, prior_start, prior_end, keys)
            item[label] = {"current": current, "previous": prior,
                "delta": {k: current["values"][k]-prior["values"][k] for k in keys}
                if current["state"] == prior["state"] == "ready" else None}
        item["search_direction"] = direction(item["search"], "clicks")
        item["ga4_direction"] = direction(item["ga4"], "sessions")
        item["weekly_review"] = None
        if days == 7:
            # Import lazily because growth_intelligence uses observation from this module.
            from .growth_intelligence import detail
            scope = {"id": s["id"], "url": s["url"], "ref": s["gsc"]}
            rec = recommendations(detail(c,scope,start,end),detail(c,scope,prior_start,prior_end))
            traffic = traffic_review(item["ga4"]["current"],item["ga4"]["previous"],
                                     item["search"]["current"],item["search"]["previous"])
            item["weekly_review"] = {"seo_count": len(rec["items"]) if rec["state"] == "ready" else None,
                                     "traffic_state": traffic["state"], "traffic_flags": traffic["flags"]}
        seo = seo_intelligence.recommendations(c, s["id"], s["url"], s["gsc"])
        report = seo.get("report")
        item["seo_opportunities"] = len(seo["opportunities"]) if (
            seo["state"] == "ready" and report["start"] == str(start) and report["end"] == str(end)
        ) else None
        counts = {r["state"]: r["n"] for r in c.execute(
            "SELECT state,count(*) n FROM content_plans WHERE site_id=? GROUP BY state", (s["id"],))}
        item["editorial"] = {k: counts.get(k, 0) for k in ("draft", "approved", "recorded", "rejected")}
        item["pilots"] = c.execute("SELECT count(*) FROM organic_pilots WHERE site_id=?", (s["id"],)).fetchone()[0]
        delta = item["search"]["delta"]
        item["priority"] = ("decline" if delta and delta["clicks"] < 0 else
                            "opportunity" if item["seo_opportunities"] else
                            "evidence_needed" if not delta or item["ga4"]["current"]["state"] != "ready" else
                            "monitor")
        sites.append(item)
    order = {"decline": 0, "opportunity": 1, "evidence_needed": 2, "monitor": 3}
    sites.sort(key=lambda s: (order[s["priority"]], (s["search"]["delta"] or {}).get("clicks", 0)
                             if s["priority"] == "decline" else 0, -(s["seo_opportunities"] or 0),
                             s["name"].casefold(), s["id"]))
    return {"period": {"start": str(start), "end": str(end), "previous_start": str(prior_start), "previous_end": str(prior_end)},
            "summary": {"websites": len(sites),
                "search_ready": sum(s["search"]["current"]["state"] == "ready" for s in sites),
                "ga4_ready": sum(s["ga4"]["current"]["state"] == "ready" for s in sites),
                "declining": sum(s["priority"] == "decline" for s in sites),
                "drafts": sum(s["editorial"]["draft"] for s in sites),
                "approved": sum(s["editorial"]["approved"] for s in sites),
                "recorded": sum(s["editorial"]["recorded"] for s in sites),
                "pilots": sum(s["pilots"] for s in sites),
                "comparisons": comparisons(sites),
                "weekly_seo_sites": sum((s["weekly_review"] or {}).get("seo_count") is not None and (s["weekly_review"] or {}).get("seo_count",0)>0 for s in sites) if days==7 else None,
                "weekly_traffic_review_sites": sum((s["weekly_review"] or {}).get("traffic_state")=="review" for s in sites) if days==7 else None}, "sites": sites}


def install(app, db, require_user):
    @app.get("/growth-command", include_in_schema=False)
    async def growth_command_page(request: Request):
        try:
            await require_user(request)
        except HTTPException as exc:
            if exc.status_code != 401:
                raise
            return RedirectResponse("/login?next=growth-command", status_code=303,
                                    headers={"Cache-Control": "no-store"})
        return HTMLResponse((STATIC / "growth-command.html").read_text(encoding="utf-8"),
                            headers={"Cache-Control": "no-store", "Content-Security-Policy":
                                     "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"})

    @app.get("/api/growth-command")
    async def growth_command_report(end: date | None = None, days: int = 7, user_id: int = Depends(require_user)):
        if days not in (1, 7):
            raise HTTPException(422, "Choose 1 or 7 days")
        today = datetime.now(timezone.utc).date()
        end = end or today - timedelta(days=3)
        if end >= today or end < date(2001, 1, 1) + timedelta(days=2*days-1):
            raise HTTPException(422, "Choose a historical date with room for both comparison periods")
        with db() as c:
            return portfolio(c, user_id, end, days)
