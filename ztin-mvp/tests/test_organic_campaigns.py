"""Exercise campaign routes against isolated SQLite and a provider-evidence adapter."""
import sqlite3
import tempfile
import unittest
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from unittest.mock import patch

import httpx
from fastapi import FastAPI, HTTPException, Request
from ztin.organic_campaigns import install, ranges, campaign_recommendation


class CampaignTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)/"test.db"
        self.today=date(2026,12,30)
        self.addCleanup(patch.stopall)
        patch("ztin.organic_campaigns.today_utc",side_effect=lambda:self.today).start()
        self.evidence={}
        with self.db() as c:
            c.executescript("""CREATE TABLE sites(id INTEGER PRIMARY KEY,account_id INTEGER,name TEXT,url TEXT,demo INTEGER);
                CREATE TABLE site_profiles(site_id INTEGER PRIMARY KEY,search_property TEXT);
                INSERT INTO sites VALUES(1,1,'Website','https://example.org',0),(2,2,'Other','https://other.org',0),(3,1,'Demo','https://demo.org',1);
                INSERT INTO site_profiles VALUES(1,'sc-domain:example.org'),(2,'sc-domain:other.org'),(3,'sc-domain:demo.org');""")
        app=FastAPI()
        async def require_user(request:Request):
            if "x-test-user" not in request.headers: raise HTTPException(401)
            return int(request.headers["x-test-user"])
        install(app,self.db,self.site,lambda *a:None,require_user,lambda:str(self.today),self.observation)
        self.client=httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url="http://test",headers={"x-test-user":"1"})
        self.other=httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url="http://test",headers={"x-test-user":"2"})
        self.anon=httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url="http://test")
        for c in (self.client,self.other,self.anon): self.addAsyncCleanup(c.aclose)
        self.payload={"site_id":1,"name":"Editorial campaign","channel":"content","objective":"Improve accurate page content",
                      "metric":"clicks","start":"2026-12-30","days":7,"baseline_end":"2026-12-26","target":20,"authorized":True}

    @contextmanager
    def db(self):
        c=sqlite3.connect(self.path)
        c.row_factory=sqlite3.Row
        try:
            with c: yield c
        finally: c.close()

    def site(self,c,sid,uid):
        r=c.execute("SELECT * FROM sites WHERE id=? AND account_id=?",(sid,uid)).fetchone()
        if not r: raise HTTPException(404)
        return r

    def observation(self,c,s,provider,ref,start,end,keys):
        return self.evidence.get((s["id"],ref,str(start),str(end),keys[0]),{"state":"missing","values":None,"retrieved":None})

    def save(self,start,end,value,metric="clicks"):
        self.evidence[(1,"sc-domain:example.org",start,end,metric)]={"state":"ready","values":{metric:value},"retrieved":"fixture"}

    async def create(self,**changes):
        return await self.client.post("/api/organic-campaigns",json={**self.payload,**changes})

    async def test_recommendation_scope_preview_and_goal(self):
        params={"site_id":1,"start":"2026-12-30","baseline_end":"2026-12-26","days":7,"uplift":10}
        path="/api/organic-campaigns/recommendation"
        self.assertEqual((await self.client.get(path,params=params)).json()["state"],"missing")
        self.evidence[(1,"sc-domain:example.org","2026-12-20","2026-12-26","clicks")]={"state":"ready","values":{"clicks":10,"impressions":100},"retrieved":"fixture"}
        self.evidence[(1,"sc-domain:example.org","2026-12-13","2026-12-19","clicks")]={"state":"ready","values":{"clicks":20,"impressions":100},"retrieved":"prior"}
        r=await self.client.get(path,params=params);self.assertEqual(r.status_code,200,r.text)
        d=r.json();self.assertEqual(d["reason"],"clicks_declined")
        self.assertEqual(d["draft"]["target"],11)
        self.assertEqual(d["previous"]["clicks"],20)
        self.assertEqual(d["overlapping_campaigns"],0)
        self.assertEqual((await self.client.get("/api/organic-campaigns")).json()["total"],0)
        self.assertEqual((await self.other.get(path,params=params)).status_code,404)
        self.assertEqual((await self.anon.get(path,params=params)).status_code,401)
        self.assertEqual((await self.client.get(path,params={**params,"site_id":3})).status_code,409)
        self.assertEqual((await self.client.get(path,params={**params,"days":8})).status_code,422)
        self.assertEqual((await self.client.get(path,params={**params,"uplift":51})).status_code,422)
        # Existing draft is only created after the normal authorization.
        self.assertEqual((await self.create(**d["draft"],authorized=False)).status_code,422)
        self.assertEqual((await self.create(**d["draft"])).status_code,201)
        self.assertEqual((await self.client.get(path,params=params)).json()["overlapping_campaigns"],1)

    def test_recommendation_rules_no_forecasts(self):
        def record(c,i):return {"state":"ready","values":{"clicks":c,"impressions":i}}
        absent={"state":"missing","values":None}
        self.assertEqual(campaign_recommendation(record(0,0),absent,10)["reason"],"no_observed_visibility")
        zero=campaign_recommendation(record(0,50),absent,20)
        self.assertEqual(zero["reason"],"impressions_without_clicks")
        self.assertTrue(zero["zero_baseline"]);self.assertEqual(zero["draft"]["target"],0)
        self.assertEqual(campaign_recommendation(record(5,40),record(4,50),0)["reason"],"impressions_declined")
        self.assertEqual(campaign_recommendation(record(5,40),absent,0)["reason"],"baseline_only")
        self.assertEqual(campaign_recommendation(record(5,40),record(5,40),0)["reason"],"maintain_or_explore")
        self.assertIsNone(campaign_recommendation({"state":"limited","values":None},absent,0)["draft"])
        self.assertEqual(campaign_recommendation(record(8,2),absent,0)["state"],"invalid_evidence")
        self.assertEqual(campaign_recommendation(record(True,2),absent,0)["state"],"invalid_evidence")
        cap=campaign_recommendation(record(10**12,10**12),absent,50)
        self.assertTrue(cap["target_capped"]);self.assertEqual(cap["draft"]["target"],10**12)

    async def test_lifecycle_and_fixed_baseline(self):
        self.assertEqual((await self.create()).status_code,409)
        self.save("2026-12-20","2026-12-26",10)
        r=await self.create();self.assertEqual(r.status_code,201,r.text)
        path="/api/organic-campaigns/"+str(r.json()["id"])
        self.save("2026-12-20","2026-12-26",99)
        self.assertEqual((await self.client.get(path)).json()["campaign"]["baseline_value"],10)
        self.assertEqual((await self.client.post(path+"/work",json={"evidence":"Reviewed page content"})).status_code,409)
        self.assertEqual((await self.client.post(path+"/decision",json={"action":"activate","confirm":True})).status_code,200)
        self.assertEqual((await self.client.post(path+"/work",json={"evidence":"Reviewed page content"})).status_code,201)
        self.assertEqual((await self.client.get(path)).json()["campaign"]["measurement"]["state"],"in_progress")
        self.today=date(2027,1,6)
        item=(await self.client.get(path)).json()["campaign"]
        self.assertIsNone(item["measurement"]["target_met"])
        self.assertEqual(item["measurement"]["state"],"missing")
        self.save("2026-12-30","2027-01-05",22)
        item=(await self.client.get(path)).json()["campaign"]
        self.assertEqual(item["measurement"]["delta"],12)
        self.assertTrue(item["measurement"]["target_met"])
        self.assertEqual(item["work_count"],1)

    async def test_auth_and_scope(self):
        self.save("2026-12-20","2026-12-26",0)
        self.assertEqual((await self.create(authorized=False)).status_code,422)
        self.assertEqual((await self.create(site_id=2)).status_code,404)
        self.assertEqual((await self.create(site_id=3)).status_code,409)
        r=await self.create();path="/api/organic-campaigns/"+str(r.json()["id"])
        self.assertEqual((await self.anon.get(path)).status_code,401)
        self.assertEqual((await self.other.get(path)).status_code,404)
        self.assertEqual((await self.other.get("/api/organic-campaigns")).json()["total"],0)
        self.assertEqual((await self.other.post(path+"/decision",json={"action":"activate","confirm":True})).status_code,404)
        with self.db() as c:c.execute("UPDATE site_profiles SET search_property='sc-domain:changed.org' WHERE site_id=1")
        self.assertEqual((await self.client.get(path)).json()["campaign"]["measurement"]["state"],"scope_changed")
        self.assertEqual((await self.client.post(path+"/decision",json={"action":"activate","confirm":True})).status_code,409)

    async def test_dates_and_cancel(self):
        self.save("2026-12-20","2026-12-26",0)
        self.assertEqual((await self.create(start="2026-12-29")).status_code,422)
        self.assertEqual((await self.create(baseline_end="2026-12-30")).status_code,422)
        self.assertEqual((await self.create(target=True)).status_code,422)
        r=await self.create();path="/api/organic-campaigns/"+str(r.json()["id"])
        self.assertEqual((await self.client.post(path+"/decision",json={"action":"cancel","confirm":False})).status_code,422)
        self.assertEqual((await self.client.post(path+"/decision",json={"action":"cancel","confirm":True})).status_code,200)
        self.assertEqual((await self.client.post(path+"/decision",json={"action":"activate","confirm":True})).status_code,409)
        self.assertEqual((await self.client.get(path)).json()["campaign"]["measurement"]["state"],"cancelled")

    async def test_expired_draft_and_pagination(self):
        self.save("2026-12-20","2026-12-26",0)
        for _ in range(3):self.assertEqual((await self.create()).status_code,201)
        self.today=date(2026,12,31)
        data=(await self.client.get("/api/organic-campaigns?limit=2&offset=1")).json()
        self.assertEqual(data["total"],3)
        self.assertEqual(len(data["campaigns"]),2)
        self.assertEqual(data["campaigns"][0]["measurement"]["state"],"expired_draft")
        self.assertEqual((await self.client.get("/api/organic-campaigns?limit=101")).status_code,422)

    async def test_exact_period_and_zero(self):
        self.save("2026-12-20","2026-12-26",0)
        r=await self.create(target=0);path="/api/organic-campaigns/"+str(r.json()["id"])
        self.assertEqual((await self.client.post(path+"/decision",json={"action":"activate","confirm":True})).status_code,200)
        self.today=date(2027,1,6)
        self.save("2026-12-31","2027-01-06",999)
        self.assertIsNone((await self.client.get(path)).json()["campaign"]["measurement"]["value"])
        self.save("2026-12-30","2027-01-05",0)
        self.assertEqual((await self.client.get(path)).json()["campaign"]["measurement"]["value"],0)
        self.assertTrue((await self.client.get(path)).json()["campaign"]["measurement"]["target_met"])

