"""Deterministic editorial review recommendations from matched weekly evidence."""

NOTE = ("Query and page samples overlap and are bounded; do not add their metrics. "
        "Priorities are review heuristics, not forecasts, ranking guarantees or measured SEO defects.")


def recommendations(current, previous):
    """Use only observed samples; absent prior rows are unknown, not zero."""
    if current is None or current.get("totals") is None:
        return {"state": "missing_evidence", "items": [], "note": NOTE}
    baseline = current["totals"]["ctr"]
    items = []
    for group, dimension in (("queries", "query"), ("pages", "page")):
        prior = {r["label"]: r for r in (previous or {}).get(group, [])}
        for row in current[group]:
            old = prior.get(row["label"])
            loss = old["clicks"] - row["clicks"] if old is not None else None
            impressions, ctr, position = row["impressions"], row["ctr"], row["position"]
            if loss is not None and loss >= 3:
                rule, priority = "click_decline", "high"
                reason = "Observed click decline of at least 3 in the matched weekly samples."
                action = ("Review changes in demand, indexing, content and competing search results "
                          "before deciding whether to revise the content.")
            elif impressions >= 50 and ctr is not None and baseline is not None and baseline > 0 and ctr < baseline:
                rule, priority = "below_property_ctr", "medium"
                reason = "At least 50 impressions and CTR below the observed property-wide CTR."
                action = ("Review search intent and the accuracy and usefulness of the relevant title, "
                          "description and content; consider an editorial revision.")
            elif impressions >= 100 and position is not None and 4 <= position <= 20:
                rule, priority = "visibility_review", "low"
                reason = "At least 100 impressions with observed average position between 4 and 20."
                action = ("Review relevant existing content, answer completeness and useful internal links; "
                          "avoid duplicate pages or keyword stuffing.")
            else:
                continue
            items.append({"rule": rule, "priority": priority, "dimension": dimension,
                          "label": row["label"], "reason": reason, "action": action,
                          "current": row, "previous": old, "property_ctr": baseline,
                          "click_change": -loss if loss is not None else None})
    order = {"high": 0, "medium": 1, "low": 2}
    items.sort(key=lambda r: (order[r["priority"]],
                              r["click_change"] if r["priority"] == "high" else 0,
                              -r["current"]["impressions"], r["dimension"], r["label"]))
    return {"state": "ready", "items": items, "note": NOTE}
