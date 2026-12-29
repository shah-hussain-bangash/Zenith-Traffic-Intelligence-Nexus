"""Read-only SEO suggestions derived from saved final Search Console reports."""
import json
import math
from datetime import date
from urllib.parse import urlsplit


def schema(c):
    c.execute("""CREATE TABLE IF NOT EXISTS seo_evidence(
        site_id INTEGER NOT NULL REFERENCES sites(id), site_url TEXT NOT NULL,
        property TEXT NOT NULL, start TEXT NOT NULL, end TEXT NOT NULL,
        payload TEXT NOT NULL, retrieved TEXT NOT NULL,
        PRIMARY KEY(site_id,start,end))""")


def matching_property(url, ref):
    try:
        host = urlsplit(url).hostname
        return bool(host and ref and ((ref.startswith("sc-domain:") and ref[10:].lower() == host.lower())
                                     or (not ref.startswith("sc-domain:") and ref.rstrip("/") == url.rstrip("/"))))
    except (ValueError, AttributeError):
        return False


def counts(item):
    if not isinstance(item, dict):
        raise ValueError("Missing metrics")
    result = {}
    for name in ("clicks", "impressions"):
        v = item.get(name)
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or not 0 <= v <= 1e12 or v != int(v):
            raise ValueError("Invalid counts")
        result[name] = int(v)
    if result["clicks"] > result["impressions"]:
        raise ValueError("Invalid click count")
    position = item.get("position")
    if position is not None and (isinstance(position, bool) or not isinstance(position, (float, int)) or not math.isfinite(position) or not 0 <= position <= 1e12):
        raise ValueError("Invalid position")
    result["position"] = position
    result["ctr"] = result["clicks"] / result["impressions"] if result["impressions"] else None
    return result


def capture(c, site_id, url, ref, start, end, report, retrieved):
    """Keep bounded query/page detail, separate from warehouse totals.

    Incomplete detail does not qualify as evidence. The read endpoint matches
    the exact latest report revision and current property before using it.
    """
    c.execute("DELETE FROM seo_evidence WHERE site_id=? AND start=? AND end=?", (site_id,start,end))
    try:
        if (not matching_property(url, ref) or report.get("property") != ref
                or report.get("start") != start or report.get("end") != end
                or not 0 <= (date.fromisoformat(end)-date.fromisoformat(start)).days <= 90):
            return False
        data = {"totals": counts(report["totals"]) if report["totals"] is not None else None}
        for key in ("queries", "pages"):
            rows = report[key]
            if not isinstance(rows, list) or len(rows) > 20:
                return False
            seen = set()
            data[key] = []
            for row in rows:
                label = row["label"]
                if not isinstance(label, str) or not 1 <= len(label) <= 4096 or label in seen:
                    return False
                seen.add(label)
                data[key].append({"label": label, **counts(row)})
        body = json.dumps(data, allow_nan=False, ensure_ascii=False)
    except (KeyError, ValueError, TypeError, AttributeError, OverflowError):
        return False
    c.execute("""INSERT INTO seo_evidence(site_id,site_url,property,start,end,payload,retrieved)
        VALUES(?,?,?,?,?,?,?) ON CONFLICT(site_id,start,end) DO UPDATE SET
        site_url=excluded.site_url,property=excluded.property,payload=excluded.payload,retrieved=excluded.retrieved""",
        (site_id,url,ref,start,end,body,retrieved))
    return True


def recommendations(c, site_id, url, ref):
    result = {"state": "setup_required", "report": None, "opportunities": [],
              "note": "Priorities use a site's observed property CTR, not a forecast or industry benchmark. Query and page totals are separate, limited top-20 samples; no estimated visits or automatic publishing."}
    if not matching_property(url, ref):
        return result
    result["state"] = "no_report"
    latest = c.execute("""SELECT start,end,created FROM portfolio_search_reports
        WHERE site_id=? AND property=? ORDER BY end DESC,created DESC,start DESC LIMIT 1""", (site_id,ref)).fetchone()
    if not latest:
        return result
    result["state"] = "detail_unavailable"
    row = c.execute("""SELECT payload,retrieved FROM seo_evidence WHERE site_id=? AND site_url=?
        AND property=? AND start=? AND end=? AND retrieved=?""",
        (site_id,url,ref,latest["start"],latest["end"],latest["created"])).fetchone()
    if not row:
        return result
    data = json.loads(row["payload"])
    totals = data["totals"]
    result["report"] = {"start":latest["start"],"end":latest["end"],"retrieved":row["retrieved"],
                        "property":ref,"totals":totals,"query_rows":len(data["queries"]),"page_rows":len(data["pages"])}
    result["state"] = "ready"
    if not totals or not totals["ctr"]:
        return result
    rules = {
        "queries": "Review search intent and relevant existing content; improve accurate answers, titles or descriptions where appropriate.",
        "pages": "Review the page's title, description, content alignment and internal links before making editorial changes."
    }
    for group in ("queries","pages"):
        candidates = [r for r in data[group] if r["impressions"] >= 50 and r["ctr"] is not None and r["ctr"] < totals["ctr"]]
        for r in sorted(candidates,key=lambda x:(-x["impressions"],x["ctr"],x["label"]))[:10]:
            result["opportunities"].append({"dimension": "query" if group == "queries" else "page",
                                          **r, "recommendation":rules[group]})
    return result
