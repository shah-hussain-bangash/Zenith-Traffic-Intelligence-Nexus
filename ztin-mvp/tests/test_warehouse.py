import json
import os
import sqlite3
from fixture_db import fixture_connection
import tempfile
import time
import unittest
from datetime import datetime, timezone, timedelta
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from ztin.app import create_app
from ztin import warehouse, portfolio_sync


class WarehouseTests(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory();self.addCleanup(folder.cleanup)
        self.path=Path(folder.name)/"warehouse.db"
        self.app=create_app(self.path)
        self.c=TestClient(self.app,base_url="http://127.0.0.1:8001")
        self.other=TestClient(self.app,base_url="http://127.0.0.1:8001")
        for i,c in enumerate((self.c,self.other)):
            self.addCleanup(c.close)
            self.assertEqual(c.post("/api/auth/signup",json={"name":"Warehouse","email":f"warehouse{i}@example.org","password":"test-password-123"}).status_code,201)
        self.a=self.site(self.c,"one.example.org","123")
        self.b=self.site(self.c,"two.example.org","456")
        self.foreign=self.site(self.other,"other.example.org","789")
        self.end=datetime.now(timezone.utc).date()-timedelta(days=10)
        self.start=self.end-timedelta(days=2)
        e=patch.dict(os.environ,{"ZTIN_QA_GA4_PROPERTY_ID":"999","ZTIN_SYNC_WORKER":"0"});e.start();self.addCleanup(e.stop)

    def site(self,c,host,ref):
        r=c.post("/api/sites",json={"name":host,"url":"https://"+host});self.assertEqual(r.status_code,201)
        sid=r.json()["id"]
        self.assertEqual(c.post(f"/api/portfolio/{sid}/profile",json={"ga4_property":ref,"search_property":"sc-domain:"+host}).status_code,200)
        return sid

    def ga(self,sid,host,ref,start,end,totals,created="2026-12-28T10:00:00+00:00",limited=False,comparison=None):
        payload={"property_id":ref,"hostname":host,"start":str(start),"end":str(end),"totals":totals,"totals_limited":limited}
        if comparison:payload["comparison"]=comparison
        with fixture_connection(self.path) as c:c.execute("INSERT OR REPLACE INTO advanced_ga4_reports(site_id,start,end,payload,created) VALUES(?,?,?,?,?)",(sid,str(start),str(end),json.dumps(payload),created))

    def search(self,start,end,totals,ref="sc-domain:one.example.org"):
        with fixture_connection(self.path) as c:c.execute("INSERT OR REPLACE INTO portfolio_search_reports(site_id,start,end,property,totals,created) VALUES(?,?,?,?,?,?)",(self.a,str(start),str(end),ref,json.dumps(totals),"2026-12-28T10:00:00+00:00"))

    def backfill(self,**kw):
        return self.c.post("/api/warehouse/backfill",json={"start":str(self.start-timedelta(days=3)),"end":str(self.end),"confirm":True,**kw})

    def overview(self,provider="GA4",metric="sessions",client=None,**kw):
        r=(client or self.c).get("/api/warehouse",params={"provider":provider,"metric":metric,"start":str(self.start),"end":str(self.end),"grain":"day",**kw});self.assertEqual(r.status_code,200,r.text);return r.json()

    def row(self,d,sid):
        return next(r for r in d["ranking"] if r["id"]==sid)

    def test_backfill_revision_scope_and_comparison(self):
        prior=self.start-timedelta(days=3)
        prev={"start":str(prior),"end":str(self.start-timedelta(days=1)),"totals":{"sessions":20},"limited":False}
        self.ga(self.a,"one.example.org","123",self.start,self.end,{"sessions":40},comparison=prev)
        self.ga(self.b,"two.example.org","999",self.start,self.end,{"sessions":999})
        self.ga(self.foreign,"other.example.org","789",self.start,self.end,{"sessions":999})
        self.assertEqual(self.backfill(confirm=False).status_code,403)
        self.assertEqual(self.backfill(site_id=self.foreign).status_code,404)
        r=self.backfill().json();self.assertEqual((r["added"],r["skipped"]),(2,1))
        self.assertEqual(self.backfill().json()["duplicate"],2)
        d=self.overview(site_id=self.a);a=self.row(d,self.a)
        self.assertEqual((a["current"]["value"],a["previous"]["value"],a["change"],a["review"]),(40,20,1,True))
        self.assertEqual(len(d["revisions"]),1)
        self.assertTrue(all(r["state"]=="missing" for r in d["timeline"]))
        self.assertEqual(self.overview(client=self.other)["summary"]["available"],0)
        self.ga(self.a,"one.example.org","123",self.start,self.end,{"sessions":60},created="2026-12-28T11:00:00+00:00")
        self.assertEqual(self.backfill().json()["added"],1)
        d=self.overview(site_id=self.a);self.assertEqual(self.row(d,self.a)["current"]["value"],60);self.assertEqual(d["revision_total"],2)
        self.c.post(f"/api/portfolio/{self.a}/profile",json={"ga4_property":"321","search_property":"sc-domain:one.example.org"})
        self.assertEqual(self.overview(site_id=self.a)["summary"]["available"],0)

    def test_additive_complete_weighted_ctr_and_no_overlapping_rollup(self):
        for i,(clicks,impressions) in enumerate(((1,2),(2,10),(3,20))):
            d=self.start+timedelta(days=i)
            self.search(d,d,{"clicks":clicks,"impressions":impressions,"ctr":clicks/impressions,"position":3})
            self.ga(self.a,"one.example.org","123",d,d,{"sessions":3,"screenPageViews":5})
        self.search(self.start,self.start+timedelta(days=1),{"clicks":99,"impressions":100})
        self.backfill()
        self.assertEqual(self.row(self.overview("Search Console","clicks"),self.a)["current"]["value"],6)
        self.assertAlmostEqual(self.row(self.overview("Search Console","ctr"),self.a)["current"]["value"],6/32)
        self.assertEqual(self.row(self.overview("Search Console","position"),self.a)["current"]["state"],"missing")
        self.assertEqual(self.row(self.overview(metric="screenPageViews"),self.a)["current"]["value"],15)
        self.assertEqual(self.row(self.overview(),self.a)["current"]["state"],"missing")
        self.ga(self.a,"one.example.org","123",self.start,self.end,{"sessions":30},limited=True)
        self.backfill();self.assertEqual(self.row(self.overview(),self.a)["current"]["state"],"limited")
        self.search(self.end,self.end,{"clicks":1,"impressions":1},ref="sc-domain:wrong.example.org")
        self.assertGreaterEqual(self.backfill().json()["skipped"],1)

    def test_automatic_scheduled_capture_and_access(self):
        env={"ZTIN_PORTFOLIO_SYNC":"1"}
        for p in ("GA4","GSC"):
            for k in ("CLIENT_ID","CLIENT_SECRET","REFRESH_TOKEN"):env[f"ZTIN_SITE_{self.a}_{p}_{k}"]="fixture-secret"
        def ga(client,token,url,profile,st,en):
            return {"property_id":"123","hostname":"one.example.org","start":str(st),"end":str(en),"totals":{"sessions":12}}
        def gsc(client,token,url,profile,st,en):
            return {"property":"sc-domain:one.example.org","start":str(st),"end":str(en),"totals":{"clicks":3}}
        with patch.dict(os.environ,env),patch("ztin.sync.credential",return_value="fixture-token"),patch("ztin.portfolio_sync.ga4_snapshot",side_effect=ga),patch("ztin.portfolio_sync.seo_snapshot",side_effect=gsc),patch("ztin.portfolio_sync.time.time",return_value=int(time.time())) as clock:
            for provider in ("GA4","Search Console"):
                self.assertEqual(self.c.post("/api/portfolio-sync/plans",json={"site_ids":[self.a],"provider":provider,"interval_hours":24,"days":7,"cycles":1,"authorized":True}).status_code,201)
            self.assertTrue(self.app.state.portfolio_sync_tick());clock.return_value+=60;self.assertTrue(self.app.state.portfolio_sync_tick())
            st,en=portfolio_sync.report_window(clock.return_value,7)
        for provider,metric,value in (("GA4","sessions",12),("Search Console","clicks",3)):
            d=self.overview(provider,metric,start=str(st),end=str(en),site_id=self.a)
            self.assertEqual(self.row(d,self.a)["current"]["value"],value)
            self.assertNotIn("fixture-secret",json.dumps(d))
        self.assertEqual(self.c.get("/analytics-warehouse").status_code,200)
        self.assertEqual(self.c.get("/static/analytics-warehouse.js").status_code,200)
        self.assertEqual(self.c.get("/api/warehouse/sites",headers={"Origin":"https://foreign.example.org"}).status_code,403)
        with TestClient(self.app,base_url="http://127.0.0.1:8001") as guest:self.assertEqual(guest.get("/analytics-warehouse").status_code,401)
        r=self.c.get("/api/warehouse/export",params={"start":str(st),"end":str(en)})
        self.assertEqual(r.status_code,200);self.assertIn("attachment",r.headers["Content-Disposition"])
        self.assertEqual(self.c.get("/api/warehouse",params={"start":str(st),"end":str(en),"site_id":self.foreign}).status_code,404)

    def test_missing_not_zero(self):
        self.search(self.start,self.start,{"clicks":0,"impressions":0})
        self.search(self.end,self.end,{"clicks":0,"impressions":0})
        self.backfill()
        v=self.row(self.overview("Search Console","clicks"),self.a)["current"]
        self.assertEqual(v["state"],"missing");self.assertIsNone(v["value"])
        self.assertEqual(v["covered_days"],2)

