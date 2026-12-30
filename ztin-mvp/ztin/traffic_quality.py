"""Read-only weekly traffic review signals; not invalid-traffic detection."""
import math

DISCLAIMER = ("GA4 all-channel sessions and Search Console organic clicks measure different things. "
              "Review channel attribution, campaign records, tagging and known automation; "
              "these signals do not establish invalid traffic or organic growth.")


def observed(report, key):
    if report.get("state") != "ready":
        return None
    value = (report.get("values") or {}).get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return value if math.isfinite(value) and value >= 0 else None


def review(current_ga, previous_ga, current_search, previous_search):
    sessions = observed(current_ga, "sessions")
    prior = observed(previous_ga, "sessions")
    clicks = observed(current_search, "clicks")
    prior_clicks = observed(previous_search, "clicks")
    flags = []
    if sessions is not None and prior is not None and prior >= 10:
        if sessions >= 2 * prior and sessions - prior >= 100:
            flags.append("session_spike")
            if clicks is not None and prior_clicks is not None and clicks <= prior_clicks:
                flags.append("search_clicks_not_increasing")
    if sessions is not None and sessions >= 100 and clicks == 0:
        flags.append("zero_search_clicks")
    complete = all(v is not None for v in (sessions, prior, clicks, prior_clicks))
    return {
        "state": "review" if flags else "no_flags" if complete else "missing_evidence",
        "complete": complete, "flags": flags,
        "current_sessions": sessions, "previous_sessions": prior,
        "current_clicks": clicks, "previous_clicks": prior_clicks,
        "note": DISCLAIMER,
    }
