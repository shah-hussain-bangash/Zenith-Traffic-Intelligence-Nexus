import tempfile
import sqlite3
from fixture_db import fixture_connection
from datetime import datetime, timedelta, timezone
from ztin.warehouse import capture
import unittest
from pathlib import Path

import httpx
from ztin.app import create_app


class OrganicPilotTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.app = create_app(Path(self.tmp.name) / "test.db")
        self.client = await self.new_client("owner@example.org")
        self.site = (await self.client.post("/api/sites", json={"name": "Pilot", "url": "https://example.org"})).json()["id"]

    async def new_client(self, email):
        client = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://testserver")
        self.addAsyncCleanup(client.aclose)
        r = await client.post("/api/auth/signup", json={"name": "Owner", "email": email, "password": "long-password-123"})
        self.assertEqual(r.status_code, 201)
        return client

    async def asyncTearDown(self):
        self.tmp.cleanup()

    async def observation(self, source, metric, value, start, end):
        r = await self.client.post("/api/metrics", json={"site_id": self.site, "source": source, "metric": metric,
            "value": value, "start": start, "end": end, "evidence": "Test report evidence"})
        self.assertEqual(r.status_code, 201, r.text)

    async def test_pilot_snapshot_comparable_and_account_scope(self):
        payload = {"site_id": self.site, "name": "Free pilot", "authorized": True}
        self.assertEqual((await self.client.post("/api/organic-pilots", json=payload)).status_code, 409)
        await self.observation("QA", "test_requests", 100, "2026-11-01", "2026-11-07")
        self.assertEqual((await self.client.post("/api/organic-pilots", json=payload)).status_code, 409)
        await self.observation("Search Console", "clicks", 10, "2026-11-01", "2026-11-07")
        self.assertEqual((await self.client.post("/api/organic-pilots", json={**payload, "authorized": False})).status_code, 422)
        resp = await self.client.post("/api/organic-pilots", json=payload)
        self.assertEqual(resp.status_code, 201, resp.text)
        pilot = resp.json()["id"]
        await self.observation("Search Console", "clicks", 99, "2026-11-07", "2026-11-13")
        await self.observation("Search Console", "clicks", 18, "2026-11-08", "2026-11-14")
        await self.observation("Search Console", "clicks", 300, "2026-11-15", "2026-11-25")
        data = (await self.client.get("/api/organic-pilots")).json()["pilots"][0]
        self.assertEqual(len(data["measurements"]), 1)
        self.assertEqual(data["measurements"][0]["baseline"]["value"], 10)
        self.assertEqual(data["measurements"][0]["followup"]["delta"], 8)
        path = f"/api/organic-pilots/{pilot}/tasks/content/complete"
        self.assertEqual((await self.client.post(path, json={"evidence": "Reviewed updated page"})).status_code, 200)
        self.assertEqual((await self.client.post(path, json={"evidence": "Repeated"})).status_code, 409)
        other = await self.new_client("other@example.org")
        self.assertEqual((await other.get("/api/organic-pilots")).json()["pilots"], [])
        self.assertEqual((await other.post(path, json={"evidence": "Unauthorized update"})).status_code, 404)
        self.assertEqual((await other.post("/api/organic-pilots", json=payload)).status_code, 404)
        self.assertEqual((await self.client.get("/organic-pilots")).status_code, 200)
        self.assertEqual((await self.client.get("/static/organic-pilots.js")).status_code, 200)
        self.assertEqual((await self.client.get("/static/organic-pilots.css")).status_code, 200)

    async def test_campaign_uses_real_warehouse_adapter(self):
        host="example.org"
        r=await self.client.post(f"/api/portfolio/{self.site}/profile",json={"search_property":"sc-domain:"+host})
        self.assertEqual(r.status_code,200,r.text)
        today=datetime.now(timezone.utc).date()
        end=str(today-timedelta(days=3));start=str(today-timedelta(days=9))
        stamp=end+"T12:00:00Z"
        report={"property":"sc-domain:"+host,"start":start,"end":end,"totals":{"clicks":0,"impressions":100}}
        with fixture_connection(Path(self.tmp.name)/"test.db") as c:
            self.assertEqual(capture(c,self.site,"Search Console","https://"+host,"sc-domain:"+host,
                                     start,end,report,stamp,stamp),"added")
        rec=await self.client.get("/api/organic-campaigns/recommendation",params={"site_id":self.site,"start":str(today),"baseline_end":end,"days":7,"uplift":10})
        self.assertEqual(rec.status_code,200,rec.text)
        self.assertEqual(rec.json()["reason"],"impressions_without_clicks")
        self.assertEqual(rec.json()["draft"]["target"],0)
        self.assertEqual((await self.client.get("/api/organic-campaigns")).json()["total"],0)
        payload={"site_id":self.site,"name":"Content plan","channel":"content","objective":"Review page content",
                 "metric":"clicks","start":str(today),"days":7,"baseline_end":end,"target":5,"authorized":True}
        r=await self.client.post("/api/organic-campaigns",json=payload)
        self.assertEqual(r.status_code,201,r.text)
        data=(await self.client.get("/api/organic-campaigns/"+str(r.json()["id"]))).json()["campaign"]
        self.assertEqual(data["baseline_value"],0)
        self.assertEqual(data["reference"],"sc-domain:"+host)
        self.assertEqual((await self.client.get("/organic-campaigns")).status_code,200)
        self.assertEqual((await self.client.get("/static/organic-campaigns.js")).status_code,200)

    async def test_baseline_readiness(self):
        rows = (await self.client.get("/api/organic-pilots")).json()["sites"]
        self.assertEqual(rows[0]["baseline"], [])
        await self.observation("QA", "test_requests", 10, "2026-11-01", "2026-11-07")
        self.assertEqual((await self.client.get("/api/organic-pilots")).json()["sites"][0]["baseline"], [])
        await self.observation("GA4", "sessions", 0, "2026-11-01", "2026-11-07")
        baseline = (await self.client.get("/api/organic-pilots")).json()["sites"][0]["baseline"]
        self.assertEqual(len(baseline), 1)
        self.assertEqual(baseline[0]["value"], 0)
        other = await self.new_client("readiness-other@example.org")
        self.assertEqual((await other.get("/api/organic-pilots")).json()["sites"], [])

    async def test_unauthenticated_and_demo(self):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://testserver") as anon:
            self.assertEqual((await anon.get("/api/organic-pilots")).status_code, 401)
            redirect = await anon.get("/organic-pilots?utm_source=test")
            self.assertEqual(redirect.status_code, 303)
            self.assertEqual(redirect.headers["location"], "/login?next=organic-pilots")
        demo = (await self.client.post("/api/demo", json={})).json()["id"]
        self.assertEqual((await self.client.post("/api/organic-pilots", json={"site_id": demo, "name": "Demo", "authorized": True})).status_code, 409)

