import json
import sqlite3
from fixture_db import fixture_connection
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
from ztin.app import create_app
from ztin.warehouse import capture


class GrowthCommandTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "test.db"
        self.app = create_app(self.path)
        self.client = await self.account("growth@example.org")
        self.other = await self.account("another@example.org")
        self.end = datetime.now(timezone.utc).date() - timedelta(days=4)
        self.start = self.end - timedelta(days=6)
        self.prior_end = self.start - timedelta(days=1)
        self.prior_start = self.prior_end - timedelta(days=6)
        self.sid = await self.site(self.client, "example.org")
        self.other_id = await self.site(self.other, "other.org")

    async def account(self, email):
        c = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://testserver")
        self.addAsyncCleanup(c.aclose)
        r = await c.post("/api/auth/signup", json={"name":"Editor","email":email,"password":"long-password-123"})
        self.assertEqual(r.status_code, 201)
        return c

    async def site(self, client, host):
        r = await client.post("/api/sites", json={"name":host,"url":"https://"+host})
        self.assertEqual(r.status_code, 201)
        sid = r.json()["id"]
        r = await client.post(f"/api/portfolio/{sid}/profile", json={"search_property":"sc-domain:"+host,"ga4_property":"123456"})
        self.assertEqual(r.status_code, 200)
        return sid

    def save(self, sid, host, start, end, counts, provider="Search Console", limited=False, retrieved=None):
        ref = "sc-domain:"+host if provider == "Search Console" else "123456"
        payload = {"property":ref,"property_id":ref,"hostname":host,"start":str(start),"end":str(end),
                   "totals":counts,"totals_limited":limited}
        stamp = retrieved or str(end)+"T12:00:00Z"
        with fixture_connection(self.path) as c:
            self.assertEqual(capture(c,sid,provider,"https://"+host,ref,str(start),str(end),payload,stamp,stamp),"added")

    async def get_report(self, days=7):
        r = await self.client.get("/api/growth-command",params={"end":str(self.end),"days":days})
        self.assertEqual(r.status_code,200,r.text)
        return r.json()

    async def test_exact_period_zero_revision_limited_and_isolation(self):
        self.save(self.sid,"example.org",self.prior_start,self.prior_end,{"clicks":20,"impressions":100})
        self.save(self.sid,"example.org",self.start,self.end,{"clicks":10,"impressions":50})
        self.save(self.sid,"example.org",self.start,self.end,{"clicks":0,"impressions":50},retrieved=str(self.end)+"T13:00:00Z")
        self.save(self.sid,"example.org",self.start,self.end,{"sessions":100},"GA4",True)
        self.save(self.other_id,"other.org",self.start,self.end,{"clicks":100,"impressions":200})
        data=await self.get_report()
        self.assertEqual(data["summary"]["websites"],1)
        self.assertEqual(data["summary"]["declining"],1)
        self.assertEqual(data["summary"]["ga4_ready"],0)
        item=data["sites"][0]
        self.assertEqual(item["search"]["current"]["values"]["clicks"],0)
        self.assertEqual(item["search"]["delta"]["clicks"],-20)
        self.assertEqual(item["ga4"]["current"]["state"],"limited")
        self.assertEqual(item["search_direction"],"decreased")
        self.assertEqual(item["ga4_direction"],"unavailable")
        self.assertEqual(data["summary"]["comparisons"]["search"]["paired"],1)
        self.assertEqual(data["summary"]["comparisons"]["both_paired"],0)
        self.assertIsNone(item["weekly_review"]["seo_count"])
        self.assertIsNone((await self.get_report(1))["sites"][0]["weekly_review"])
        self.assertIsNone(item["ga4"]["current"]["values"])
        self.assertIsNone((await self.get_report(1))["sites"][0]["search"]["current"]["values"])
        with fixture_connection(self.path) as c:
            c.execute("UPDATE site_profiles SET search_property='sc-domain:changed.org' WHERE site_id=?",(self.sid,))
        self.assertEqual((await self.get_report())["sites"][0]["search"]["current"]["state"],"setup_required")

    async def test_portfolio_320_and_workflow_counts(self):
        with fixture_connection(self.path) as c:
            uid=c.execute("SELECT account_id FROM sites WHERE id=?",(self.sid,)).fetchone()[0]
            c.executemany("INSERT INTO sites(account_id,name,url,demo,created) VALUES(?,?,?,0,'now')",
                          [(uid,f"Site {i}",f"https://site{i}.example.org") for i in range(319)])
            c.execute("INSERT INTO sites(account_id,name,url,demo,created) VALUES(?,'Demo','https://demo.example.org',1,'now')",(uid,))
            c.execute("INSERT INTO content_plans(site_id,payload,payload_hash,state,created) VALUES(?,'{}','test','approved','now')",(self.sid,))
            c.execute("INSERT INTO organic_pilots(site_id,name,baseline,created) VALUES(?,'Pilot','[]','now')",(self.sid,))
        d=await self.get_report()
        self.assertEqual(d["summary"]["websites"],320)
        self.assertEqual(d["summary"]["comparisons"]["ga4"]["unavailable"],320)
        self.assertEqual(d["summary"]["comparisons"]["both_paired"],0)
        self.assertEqual(d["summary"]["approved"],1)
        self.assertEqual(d["summary"]["pilots"],1)
        self.assertEqual(d["summary"]["search_ready"],0)
        self.assertTrue(all(s["search"]["current"]["values"] is None for s in d["sites"]))

    async def test_performance_report_snapshot_real_portfolio(self):
        self.save(self.sid,"example.org",self.start,self.end,{"clicks":0,"impressions":50})
        r=await self.client.post("/api/performance-reports",json={"days":7,"end":str(self.end)})
        self.assertEqual(r.status_code,201,r.text)
        path="/api/performance-reports/"+str(r.json()["id"])
        data=(await self.client.get(path)).json()["payload"]
        self.assertEqual(data["summary"]["websites"],1)
        self.assertEqual(data["sites"][0]["search"]["current"]["values"]["clicks"],0)
        self.assertEqual((await self.other.get(path)).status_code,404)
        self.assertEqual((await self.client.get(path+"/csv")).status_code,200)
        self.assertEqual((await self.client.get("/performance-reports")).status_code,200)
        self.assertEqual((await self.client.get("/static/performance-reports.js")).status_code,200)

    async def test_auth_and_validation(self):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app),base_url="http://testserver") as c:
            r=await c.get("/growth-command")
            self.assertEqual(r.status_code,303)
            self.assertEqual(r.headers["location"],"/login?next=growth-command")
            self.assertEqual((await c.get("/api/growth-command")).status_code,401)
        self.assertEqual((await self.client.get("/growth-command")).status_code,200)
        self.assertEqual((await self.client.get("/static/growth-command.js")).status_code,200)
        self.assertEqual((await self.client.get("/static/growth-command.css")).status_code,200)
        for p in ({"days":2},{"end":"9999-12-31"},{"end":"2001-01-01"}):
            self.assertEqual((await self.client.get("/api/growth-command",params=p)).status_code,422)

