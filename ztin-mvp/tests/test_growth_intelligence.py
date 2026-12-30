import json
import sqlite3
from fixture_db import fixture_connection
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
from ztin.app import create_app
from ztin.seo_intelligence import capture as capture_detail
from ztin.warehouse import capture as capture_totals


class GrowthIntelligenceTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)/"test.db"
        self.app = create_app(self.path)
        self.client = await self.account("review@example.org")
        self.other = await self.account("another@example.org")
        self.sid = await self.site(self.client,"example.org")
        self.other_id = await self.site(self.other,"other.org")
        self.end = datetime.now(timezone.utc).date()-timedelta(days=4)

    async def account(self, email):
        c = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app),base_url="http://testserver")
        self.addAsyncCleanup(c.aclose)
        r = await c.post("/api/auth/signup",json={"name":"Reviewer","email":email,"password":"long-password-123"})
        self.assertEqual(r.status_code,201)
        return c

    async def site(self, c, host):
        r=await c.post("/api/sites",json={"name":host,"url":"https://"+host})
        self.assertEqual(r.status_code,201)
        sid=r.json()["id"]
        r=await c.post(f"/api/portfolio/{sid}/profile",json={"search_property":"sc-domain:"+host,"ga4_property":"123456"})
        self.assertEqual(r.status_code,200)
        return sid

    def save(self, end, clicks, rows, sid=None, host="example.org"):
        sid=sid or self.sid
        end=str(end);start=str(datetime.fromisoformat(end).date()-timedelta(days=6))
        ref="sc-domain:"+host;stamp=end+"T12:00:00Z"
        totals={"clicks":clicks,"impressions":1000,"position":10}
        report={"property":ref,"start":start,"end":end,"totals":totals,"queries":rows,"pages":[]}
        with fixture_connection(self.path) as c:
            c.execute("INSERT INTO portfolio_search_reports VALUES(?,?,?,?,?,?)",(sid,start,end,ref,json.dumps(totals),stamp))
            self.assertTrue(capture_detail(c,sid,"https://"+host,ref,start,end,report,stamp))
            self.assertEqual(capture_totals(c,sid,"Search Console","https://"+host,ref,start,end,report,stamp,stamp),"added")

    async def report(self, sid=None):
        path="/api/growth-intelligence"+(f"/site/{sid}" if sid else "")
        return await self.client.get(path,params={"end":str(self.end)})

    async def test_exact_week_keyword_pairs_and_isolation(self):
        self.save(self.end-timedelta(days=7),100,[{"label":"paired","clicks":10,"impressions":100,"position":8},
            {"label":"prior only","clicks":4,"impressions":100,"position":2}])
        self.save(self.end,80,[{"label":"paired","clicks":0,"impressions":100,"position":4},
            {"label":"new sample","clicks":1,"impressions":100,"position":5}])
        response=await self.report(self.sid)
        self.assertEqual(response.status_code,200,response.text)
        self.assertEqual(response.headers["cache-control"],"no-store")
        s=response.json()["site"]
        self.assertEqual(s["evidence_score"],100)
        self.assertEqual(s["priority"],"decline")
        self.assertEqual(s["click_change"],-20)
        rows={r["keyword"]:r for r in s["keywords"]}
        self.assertEqual(rows["paired"]["click_change"],-10)
        self.assertEqual(rows["paired"]["position_improvement"],4)
        self.assertIsNone(rows["new sample"]["click_change"])
        self.assertIsNone(rows["prior only"]["current"])
        self.assertIsNone(rows["prior only"]["click_change"])
        self.assertEqual((await self.report(self.other_id)).status_code,404)
        queue=(await self.report()).json()
        self.assertEqual(queue["summary"]["websites"],1)
        self.assertEqual(queue["summary"]["priorities"]["decline"],1)
        self.assertNotIn("keywords",queue["sites"][0])

    async def test_missing_revision_changed_scope_and_zero(self):
        self.save(self.end,0,[])
        s=(await self.report(self.sid)).json()["site"]
        self.assertEqual(s["evidence_score"],50)
        self.assertEqual(s["current"]["values"]["clicks"],0)
        self.assertIsNone(s["click_change"])
        self.assertEqual(s["priority"],"evidence")
        with fixture_connection(self.path) as c:
            c.execute("UPDATE portfolio_search_reports SET created='changed' WHERE site_id=?",(self.sid,))
        s=(await self.report(self.sid)).json()["site"]
        self.assertEqual(s["evidence_score"],25)
        self.assertIsNone(s["detail_retrieved"]["current"])
        with fixture_connection(self.path) as c:
            c.execute("UPDATE site_profiles SET search_property='sc-domain:wrong.org' WHERE site_id=?",(self.sid,))
        s=(await self.report(self.sid)).json()["site"]
        self.assertEqual(s["evidence_score"],0)
        self.assertEqual(s["priority"],"setup")
        self.assertEqual(s["keywords"],[])

    async def test_opportunity_and_portfolio_capacity(self):
        self.save(self.end,80,[{"label":"review","clicks":1,"impressions":100,"position":8}])
        with fixture_connection(self.path) as c:
            uid=c.execute("SELECT account_id FROM sites WHERE id=?",(self.sid,)).fetchone()[0]
            c.executemany("INSERT INTO sites(account_id,name,url,demo,created) VALUES(?,?,?,0,'now')",
                [(uid,f"Site {i}",f"https://site{i}.example.org") for i in range(319)])
            c.execute("INSERT INTO sites(account_id,name,url,demo,created) VALUES(?,'Demo','https://demo.example.org',1,'now')",(uid,))
        queue=(await self.report()).json()
        self.assertEqual(queue["summary"]["websites"],320)
        self.assertEqual(queue["summary"]["priorities"]["opportunity"],1)
        self.assertEqual(queue["summary"]["priorities"]["setup"],319)
        self.assertEqual(queue["sites"][0]["id"],self.sid)

    async def test_traffic_review_uses_exact_archived_periods(self):
        self.save(self.end,0,[])
        self.save(self.end-timedelta(days=7),3,[])
        with fixture_connection(self.path) as c:
            for end, sessions in ((self.end,900),(self.end-timedelta(days=7),100)):
                start=str(end-timedelta(days=6));end=str(end);stamp=end+"T12:00:00Z"
                report={"property_id":"123456","hostname":"example.org","start":start,"end":end,
                        "totals":{"sessions":sessions}}
                self.assertEqual(capture_totals(c,self.sid,"GA4","https://example.org","123456",
                                                start,end,report,stamp,stamp),"added")
        queue=(await self.report()).json()
        self.assertEqual(queue["summary"]["traffic_review_count"],1)
        review=queue["sites"][0]["traffic_review"]
        self.assertEqual(review["flags"],["session_spike","search_clicks_not_increasing","zero_search_clicks"])
        self.assertTrue(review["complete"])
        self.assertEqual((await self.report(self.sid)).json()["site"]["traffic_review"],review)
        with fixture_connection(self.path) as c:
            c.execute("UPDATE site_profiles SET ga4_property='654321' WHERE site_id=?",(self.sid,))
        review=(await self.report(self.sid)).json()["site"]["traffic_review"]
        self.assertEqual(review["state"],"missing_evidence")
        self.assertEqual(review["flags"],[])

    async def test_ranked_seo_recommendations_and_scope(self):
        self.save(self.end-timedelta(days=7),100,[{"label":"decline","clicks":10,"impressions":100,"position":8}])
        self.save(self.end,80,[{"label":"decline","clicks":2,"impressions":100,"position":8},
                               {"label":"review","clicks":1,"impressions":100,"position":9}])
        queue=(await self.report()).json()
        self.assertEqual(queue["summary"]["seo_recommendation_count"],2)
        self.assertNotIn("seo_recommendations",queue["sites"][0])
        report=(await self.report(self.sid)).json()["site"]["seo_recommendations"]
        self.assertEqual([r["priority"] for r in report["items"]],["high","medium"])
        self.assertIsNone(report["items"][1]["click_change"])
        self.assertEqual((await self.report(self.other_id)).status_code,404)
        with fixture_connection(self.path) as c:
            c.execute("UPDATE portfolio_search_reports SET created='changed' WHERE site_id=?",(self.sid,))
        report=(await self.report(self.sid)).json()["site"]["seo_recommendations"]
        self.assertEqual(report["state"],"missing_evidence")
        self.assertEqual(report["items"],[])

    async def test_growth_assistant_actual_evidence(self):
        self.save(self.end-timedelta(days=7),100,[{"label":"review","clicks":10,"impressions":100,"position":8}])
        self.save(self.end,0,[{"label":"review","clicks":0,"impressions":100,"position":8}])
        r=await self.client.get("/api/growth-assistant",params={"site_id":self.sid,"end":str(self.end),"topic":"seo"})
        self.assertEqual(r.status_code,200,r.text)
        data=r.json()
        self.assertEqual(data["mode"],"local_rules")
        self.assertEqual(data["actions"][0]["category"],"seo")
        self.assertEqual(data["actions"][0]["evidence"]["current_clicks"],0)
        self.assertEqual((await self.client.get("/api/growth-assistant",params={"site_id":self.other_id})).status_code,404)
        self.assertEqual((await self.client.get("/growth-assistant")).status_code,200)
        self.assertEqual((await self.client.get("/static/growth-assistant.js")).status_code,200)

    async def test_auth_dates_and_static(self):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app),base_url="http://testserver") as c:
            r=await c.get("/growth-intelligence")
            self.assertEqual(r.status_code,303)
            self.assertEqual(r.headers["location"],"/login?next=growth-intelligence")
            self.assertEqual((await c.get("/api/growth-intelligence")).status_code,401)
        self.assertEqual((await self.client.get("/growth-intelligence")).status_code,200)
        self.assertEqual((await self.client.get("/static/growth-intelligence.js")).status_code,200)
        for date in ("9999-12-31","2001-01-01"):
            self.assertEqual((await self.client.get("/api/growth-intelligence",params={"end":date})).status_code,422)

