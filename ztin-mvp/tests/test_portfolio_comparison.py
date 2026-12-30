import unittest
from ztin.portfolio_comparison import direction, comparisons


def provider(metric, current=0, previous=0, current_state="ready", previous_state="ready"):
    return {"current":{"state":current_state},"previous":{"state":previous_state},
            "delta":{metric:current-previous} if current_state==previous_state=="ready" else None}


def site(search, ga4):
    return {"search":search,"ga4":ga4}


class PortfolioComparisonTests(unittest.TestCase):
    def test_direction_and_observed_zero(self):
        self.assertEqual(direction(provider("clicks",0,5),"clicks"),"decreased")
        self.assertEqual(direction(provider("clicks",0,0),"clicks"),"unchanged")
        self.assertEqual(direction(provider("clicks",10,0),"clicks"),"increased")

    def test_limited_current_and_missing_previous(self):
        for p in (provider("sessions",current_state="limited"),provider("sessions",previous_state="missing")):
            self.assertEqual(direction(p,"sessions"),"unavailable")

    def test_counts_no_mixed_metrics(self):
        rows=[site(provider("clicks",10,4),provider("sessions",10,20)),
              site(provider("clicks",0,0),provider("sessions",current_state="missing")),
              site(provider("clicks",current_state="setup_required"),provider("sessions",20,10))]
        result=comparisons(rows)
        self.assertEqual(result["search"]["paired"],2)
        self.assertEqual(result["search"]["unchanged"],1)
        self.assertEqual(result["search"]["current_states"]["setup_required"],1)
        self.assertEqual(result["ga4"]["increased"],1)
        self.assertEqual(result["ga4"]["decreased"],1)
        self.assertEqual(result["both_paired"],1)
        self.assertEqual(result["ga4"]["unavailable"],1)

    def test_empty(self):
        result=comparisons([])
        self.assertEqual(result["both_paired"],0)
        self.assertEqual(result["search"]["paired"],0)

    def test_320_sites_partition(self):
        rows=[site(provider("clicks",current_state="missing"),provider("sessions",3,2)) for _ in range(320)]
        result=comparisons(rows)
        self.assertEqual(result["ga4"]["paired"],320)
        self.assertEqual(result["search"]["unavailable"],320)
        self.assertEqual(result["both_paired"],0)
        self.assertEqual(sum(result["ga4"]["current_states"].values()),320)
