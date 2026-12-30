"""Portfolio coverage and direction summaries without mixing provider totals."""
from collections import Counter


def direction(provider, metric):
    """Missing or limited periods cannot be classified as unchanged."""
    if provider["current"]["state"] != "ready" or provider["previous"]["state"] != "ready":
        return "unavailable"
    delta = provider["delta"]
    if delta is None or metric not in delta:
        return "unavailable"
    value = delta[metric]
    return "increased" if value > 0 else "decreased" if value < 0 else "unchanged"


def comparisons(sites):
    result = {}
    for provider, metric in (("search", "clicks"), ("ga4", "sessions")):
        directions = Counter(direction(s[provider], metric) for s in sites)
        coverage = Counter(s[provider]["current"]["state"] for s in sites)
        paired = sum(directions[k] for k in ("increased", "decreased", "unchanged"))
        result[provider] = {
            "paired": paired,
            "increased": directions["increased"],
            "decreased": directions["decreased"],
            "unchanged": directions["unchanged"],
            "unavailable": directions["unavailable"],
            "current_states": {k: coverage[k] for k in
                               ("ready", "setup_required", "missing", "limited", "incomplete")},
        }
    result["both_paired"] = sum(direction(s["search"], "clicks") != "unavailable" and
                                direction(s["ga4"], "sessions") != "unavailable" for s in sites)
    return result
