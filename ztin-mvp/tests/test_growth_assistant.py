import sqlite3
import tempfile
import unittest
from contextlib import contextmanager
from datetime import date
from pathlib import Path

import httpx
from fastapi import FastAPI, HTTPException, Request
from ztin.growth_assistant import install, site_actions, portfolio_actions, campaign_actions


def sample(sid=1,complete=True,decline=True):
    sr={"state":"ready","values":{"clicks":0},"retrieved":"fixture"}
    prior={"state":"ready","values":{"clicks":10},"retrieved":"fixture"}
    return {"id":sid,"name":f"Site {sid}","url":"https://example.org","evidence_score":100 if complete else 50,
            "coverage":{"current_totals":True,"previous_totals":True,"current_detail":complete,"previous_detail":complete},
            "current":sr,"previous":prior,"click_change":-10 if decline else None,
            "traffic_review":{"state":"review" if decline else "missing_evidence","flags":["session_spike"] if decline else [],
                              "complete":complete,"current_sessions":1000 if complete else None,"previous_sessions":100,
                              "current_clicks":0,"previous_clicks":10},
            "seo_recommendation_count":0,"seo_recommendation_state":"ready" if complete else "missing_evidence","detail_retrieved":{}}


class AssistantRules(unittest.TestCase):
    def test_zero_observed_and_traffic_flag(self):
        actions=site_actions(sample())
        self.assertEqual([a["category"] for a in actions],["seo","traffic"])
        self.assertEqual(actions[0]["evidence"]["current_clicks"],0)
        self.assertIn("do not infer bot",actions[1]["next_step"])

    def test_missing_does_not_create_decline(self):
        actions=site_actions(sample(complete=False,decline=False))
        self.assertTrue(actions)
        self.assertTrue(all(a["category"]=="coverage" for a in actions))
        self.assertIsNone(actions[1]["evidence"]["current_sessions"])

    def test_portfolio_bound_and_counts(self):
        result=portfolio_actions([sample(i) for i in range(320)],"plan")
        self.assertEqual(result["summary"]["websites"],320)
        self.assertEqual(result["summary"]["click_declines"],320)
        self.assertEqual(len(result["sites"]),20)
        self.assertTrue(result["truncated"])

    def test_topics(self):
        self.assertEqual([a["category"] for a in site_actions(sample(),"traffic")],["traffic"])
        self.assertEqual([a["category"] for a in site_actions(sample(),"seo")],["seo"])
        self.assertEqual(site_actions(sample(),"coverage"),[])


class AssistantRoutes(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)/"test.db"
        with self.db() as c:
            c.executescript("""CREATE TABLE sites(id INTEGER,account_id INTEGER,name TEXT,url TEXT,ref TEXT);
                INSERT INTO sites VALUES(1,1,'Owned','https://example.org','sc-domain:example.org'),(2,2,'Other','https://other.org','sc-domain:other.org');
                CREATE TABLE organic_campaign_plans(id INTEGER,site_id INTEGER,state TEXT,name TEXT,site_url TEXT,reference TEXT,
                metric TEXT,baseline_value REAL,baseline_retrieved TEXT,target INTEGER,start TEXT,end TEXT);
                INSERT INTO organic_campaign_plans VALUES(1,1,'active','Own campaign','https://example.org','sc-domain:example.org','clicks',10,'fixture',20,'2026-12-21','2026-12-27');
                INSERT INTO organic_campaign_plans VALUES(2,2,'active','Other campaign','https://other.org','sc-domain:other.org','clicks',0,'fixture',0,'2026-12-21','2026-12-27');""")
        self.p=(date(2026,12,21),date(2026,12,27),date(2026,12,14),date(2026,12,20))
        self.observed=0
        app=FastAPI()
        async def user(request:Request):
            if "x-user" not in request.headers:raise HTTPException(401)
            return int(request.headers["x-user"])
        install(app,self.db,user,self.inventory,lambda c,s,p,include_keywords=False:sample(s["id"]),
                lambda end:self.p,lambda p:dict(zip(("start","end","previous_start","previous_end"),map(str,p))),
                self.observation)
        self.client=httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url="http://test",headers={"x-user":"1"})
        self.anon=httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url="http://test")
        self.addAsyncCleanup(self.client.aclose);self.addAsyncCleanup(self.anon.aclose)

    @contextmanager
    def db(self):
        c=sqlite3.connect(self.path);c.row_factory=sqlite3.Row
        try:
            with c:yield c
        finally:c.close()

    def inventory(self,c,uid,sid=None):
        return c.execute("SELECT * FROM sites WHERE account_id=?"+(" AND id=?" if sid is not None else ""),
                         (uid,sid) if sid is not None else (uid,))

    def observation(self,c,s,provider,ref,start,end,keys):
        if self.observed is None:return {"state":"missing","values":None,"retrieved":None}
        return {"state":"ready","values":{keys[0]:self.observed},"retrieved":"fixture"}

    async def test_auth_scope_and_topic_validation(self):
        self.assertEqual((await self.anon.get("/api/growth-assistant")).status_code,401)
        self.assertEqual((await self.client.get("/api/growth-assistant?site_id=2")).status_code,404)
        self.assertEqual((await self.client.get("/api/growth-assistant?topic=unknown")).status_code,422)
        self.assertEqual((await self.client.get("/api/growth-assistant?topic=campaigns")).status_code,422)
        d=(await self.client.get("/api/growth-assistant")).json()
        self.assertEqual(d["summary"]["websites"],1)
        self.assertEqual(d["mode"],"local_rules")
        self.assertEqual(len((await self.client.get("/api/growth-assistant/sites")).json()["sites"]),1)

    async def test_campaign_observed_zero_and_missing(self):
        path="/api/growth-assistant?site_id=1&topic=campaigns"
        d=(await self.client.get(path)).json()
        self.assertEqual(len(d["actions"]),1)
        e=d["actions"][0]["evidence"];self.assertEqual(e["observed"],0)
        self.assertFalse(e["target_met"])
        self.observed=None
        e=(await self.client.get(path)).json()["actions"][0]["evidence"]
        self.assertIsNone(e["observed"])
        self.assertNotIn("target_met",e)

    async def test_campaign_scope_change(self):
        with self.db() as c:c.execute("UPDATE sites SET ref='sc-domain:changed.org' WHERE id=1")
        e=(await self.client.get("/api/growth-assistant?topic=campaigns&site_id=1")).json()["actions"][0]["evidence"]
        self.assertEqual(e["state"],"scope_changed")
        self.assertIsNone(e["observed"])
