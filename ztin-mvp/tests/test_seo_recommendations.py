import unittest
from ztin.seo_recommendations import recommendations


def row(label, clicks, impressions, position=10):
    return {"label":label,"clicks":clicks,"impressions":impressions,
            "ctr":clicks/impressions if impressions else None,"position":position}


def report(queries=(), pages=(), ctr=.1):
    return {"totals":{"ctr":ctr},"queries":list(queries),"pages":list(pages)}


class RecommendationTests(unittest.TestCase):
    def test_ranked_and_deduplicated(self):
        data=report([row("decline",4,100),row("ctr",2,100),row("visible",20,100)],
                    [row("https://example.org",1,100)])
        before=report([row("decline",10,100)])
        items=recommendations(data,before)["items"]
        self.assertEqual([r["priority"] for r in items],["high","medium","medium","low"])
        self.assertEqual(items[0]["click_change"],-6)
        self.assertEqual(len(items),4)
        self.assertEqual({r["dimension"] for r in items},{"query","page"})

    def test_missing_current(self):
        self.assertEqual(recommendations(None,None)["state"],"missing_evidence")

    def test_missing_prior_not_zero(self):
        item=recommendations(report([row("new",1,100)]),None)["items"][0]
        self.assertIsNone(item["click_change"])
        self.assertIsNone(item["previous"])

    def test_absent_current_not_decline(self):
        self.assertEqual(recommendations(report(),report([row("old",20,100)]))["items"],[])

    def test_thresholds_and_baseline(self):
        self.assertEqual(recommendations(report([row("small",0,49),row("zero",0,0)]),None)["items"],[])
        self.assertEqual(recommendations(report([row("no baseline",0,60)],ctr=0),None)["items"],[])

    def test_positive_click_change_no_decline(self):
        items=recommendations(report([row("growth",20,100)]),report([row("growth",10,100)]))["items"]
        self.assertEqual(items[0]["rule"],"visibility_review")
        self.assertEqual(items[0]["click_change"],10)

    def test_no_position_does_not_trigger_visibility(self):
        self.assertEqual(recommendations(report([row("unknown",20,100,None)]),None)["items"],[])

    def test_click_decline_can_have_zero_current(self):
        items=recommendations(report([row("observed",0,0,None)]),report([row("observed",5,50)]))["items"]
        self.assertEqual(items[0]["rule"],"click_decline")

    def test_page_and_query_label_are_separate(self):
        res=recommendations(report([row("same",0,50)],[row("same",0,50)]),None)
        self.assertEqual(len(res["items"]),2)

    def test_decline_threshold_inclusive(self):
        r=recommendations(report([row("three",2,10)]),report([row("three",5,10)]))["items"]
        self.assertEqual(r[0]["priority"],"high")
