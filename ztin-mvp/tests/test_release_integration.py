"""Integrated release acceptance using isolated SQLite and archived fixtures only."""
import json
import sqlite3
from fixture_db import fixture_connection
import tempfile
import unittest
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import httpx
from ztin.app import create_app
from ztin.seo_intelligence import capture as capture_detail
from ztin.warehouse import capture

PAGES=("/seo-staging","/seo-repair-intelligence","/seo-worker","/seo-control","/seo-agents","/seo-learning","/seo-monitoring","/seo-remediation","/seo-diagnostics","/seo-crawler","/seo-registry","/lead-intelligence","/growth-command","/portfolio-onboarding","/website-portfolio","/analytics-sync","/analytics-warehouse",
       "/growth-intelligence","/organic-campaigns","/performance-reports","/growth-assistant",
       "/qa-lab","/browser-journeys","/qa-observability")


class IntegratedRelease(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup)
        self.root=Path(temp.name);self.path=self.root/"source.sqlite3"
        self.app=create_app(self.path)
        self.client=await self.account(self.app,"release@example.org")
        self.sid=(await self.client.post("/api/sites",json={"name":"Release fixture","url":"https://example.org"})).json()["id"]
        r=await self.client.post(f"/api/portfolio/{self.sid}/profile",json={"search_property":"sc-domain:example.org","ga4_property":"123456"})
        self.assertEqual(r.status_code,200,r.text)
        self.end=datetime.now(timezone.utc).date()-timedelta(days=4)

    async def account(self,app,email,login=False):
        c=httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url="http://127.0.0.1:8001")
        self.addAsyncCleanup(c.aclose)
        body={"email":email,"password":"release-test-password"}
        if not login:body["name"]="Release reviewer"
        r=await c.post("/api/auth/"+("login" if login else "signup"),json=body)
        self.assertEqual(r.status_code,200 if login else 201,r.text)
        return c

    def evidence(self,end,clicks,sessions):
        start=str(end-timedelta(days=6));end=str(end);stamp=end+"T12:00:00Z"
        ref="sc-domain:example.org"
        totals={"clicks":clicks,"impressions":1000,"position":10}
        search={"property":ref,"start":start,"end":end,"totals":totals,
                "queries":[{"label":"fixture query","clicks":clicks,"impressions":100,"position":10}],"pages":[]}
        ga={"property_id":"123456","hostname":"example.org","start":start,"end":end,"totals":{"sessions":sessions}}
        with fixture_connection(self.path) as c:
            c.execute("INSERT INTO portfolio_search_reports VALUES(?,?,?,?,?,?)",(self.sid,start,end,ref,json.dumps(totals),stamp))
            self.assertTrue(capture_detail(c,self.sid,"https://example.org",ref,start,end,search,stamp))
            self.assertEqual(capture(c,self.sid,"Search Console","https://example.org",ref,start,end,search,stamp,stamp),"added")
            self.assertEqual(capture(c,self.sid,"GA4","https://example.org","123456",start,end,ga,stamp,stamp),"added")

    async def test_navigation_and_unique_route_names(self):
        r=await self.client.get("/portal");self.assertEqual(r.status_code,200)
        for page in PAGES:
            self.assertIn(f'href="{page}"',r.text)
            result=await self.client.get(page)
            self.assertEqual(result.status_code,200,page)
        names=defaultdict(set)
        for route in self.app.routes:
            if hasattr(route,"endpoint"):
                names[route.endpoint.__name__].add(route.endpoint)
        self.assertEqual([k for k,v in names.items() if len(v)>1],[])

    async def test_archive_to_assistant_report_and_restored_database(self):
        self.evidence(self.end-timedelta(days=7),10,100)
        self.evidence(self.end,0,900)
        params={"end":str(self.end),"days":7}
        r=await self.client.get("/api/growth-command",params=params)
        self.assertEqual(r.status_code,200,r.text)
        row=r.json()["sites"][0]
        self.assertEqual(row["search"]["current"]["values"]["clicks"],0)
        self.assertEqual(row["ga4"]["delta"]["sessions"],800)
        assistant=await self.client.get("/api/growth-assistant",params={"end":str(self.end),"site_id":self.sid})
        self.assertEqual(assistant.status_code,200,assistant.text)
        self.assertIn("traffic",[a["category"] for a in assistant.json()["actions"]])
        r=await self.client.post("/api/performance-reports",json=params)
        self.assertEqual(r.status_code,201,r.text);rid=r.json()["id"]
        path=f"/api/performance-reports/{rid}"
        before=(await self.client.get(path)).json()["payload"]
        self.assertEqual(before["sites"][0]["search"]["current"]["values"]["clicks"],0)
        restored=self.root/"restored.sqlite3"
        with fixture_connection(self.path) as src,fixture_connection(restored) as dst:
            src.backup(dst)
            self.assertEqual(dst.execute("PRAGMA integrity_check").fetchone()[0],"ok")
            self.assertEqual(dst.execute("PRAGMA foreign_key_check").fetchall(),[])
        restored_app=create_app(restored)
        owner=await self.account(restored_app,"release@example.org",login=True)
        self.assertEqual((await owner.get(path)).json()["payload"],before)
        self.assertEqual((await owner.get(path+"/csv")).status_code,200)
        other=await self.account(restored_app,"isolation@example.org")
        self.assertEqual((await other.get(path)).status_code,404)
        self.assertEqual((await other.get("/api/growth-assistant",params={"site_id":self.sid})).status_code,404)

    async def test_lead_scope_and_evidence(self):
        self.evidence(self.end,20,100)
        start=self.end-timedelta(days=6)
        params={"site_id":self.sid,"start":str(start),"end":str(self.end)}
        path="/api/lead-intelligence/report"
        result=(await self.client.get(path,params=params)).json()
        self.assertEqual(result["current"]["lead"]["state"],"missing")
        self.assertEqual(result["current"]["ga4"]["values"]["sessions"],100)
        self.assertEqual((await self.client.post("/api/lead-intelligence/pull",json={**params,"authorized":False})).status_code,422)
        prefix=f"ZTIN_SITE_{self.sid}_GA4_"
        with patch.dict("os.environ",{prefix+k:"fixture" for k in ("CLIENT_ID","CLIENT_SECRET","REFRESH_TOKEN")}), patch("ztin.sync.credential",return_value="fixture"), patch("ztin.lead_intelligence.read_event",return_value=("ready",0)) as read:
            pulled=await self.client.post("/api/lead-intelligence/pull",json={**params,"authorized":True})
            self.assertEqual(pulled.status_code,200,pulled.text)
            self.assertEqual(pulled.json()["event_count"],0)
            read.assert_called_once()
        result=(await self.client.get(path,params=params)).json()
        self.assertEqual(result["current"]["lead"]["event_count"],0)
        self.assertIsNone(result["event_delta"])
        other=await self.account(self.app,"other-lead@example.org")
        self.assertEqual((await other.get(path,params=params)).status_code,404)
        self.assertEqual((await other.post("/api/lead-intelligence/pull",json={**params,"authorized":True})).status_code,404)
        with fixture_connection(self.path) as c:
            c.execute("UPDATE site_profiles SET ga4_property='654321' WHERE site_id=?",(self.sid,))
        result=(await self.client.get(path,params=params)).json()
        self.assertEqual(result["current"]["lead"]["state"],"missing")
