import json
import os
import sqlite3
from fixture_db import fixture_connection
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException
from fastapi.testclient import TestClient

from ztin.app import create_app
from ztin import portfolio_sync as ps


class PortfolioSyncTests(unittest.TestCase):
    def setUp(self):
        d=tempfile.TemporaryDirectory();self.addCleanup(d.cleanup);self.path=Path(d.name)/"sync.db"
        self.app=create_app(self.path)
        self.client=TestClient(self.app,base_url="http://127.0.0.1:8001")
        self.other=TestClient(self.app,base_url="http://127.0.0.1:8001")
        for i,c in enumerate((self.client,self.other)):
            self.addCleanup(c.close)
            self.assertEqual(c.post("/api/auth/signup",json={"name":"QA","email":f"rich{i}@example.org","password":"test-password-123"}).status_code,201)
        self.a=self.site(self.client,"one.example.org","123")
        self.b=self.site(self.client,"two.example.org","456")
        self.foreign=self.site(self.other,"other.example.org","789")
        env={"ZTIN_PORTFOLIO_SYNC":"1","ZTIN_QA_GA4_PROPERTY_ID":"999","ZTIN_SYNC_WORKER":"0"}
        for sid in (self.a,self.b,self.foreign):
            for p in ("GA4","GSC"):
                for k in ("CLIENT_ID","CLIENT_SECRET","REFRESH_TOKEN"):
                    env[f"ZTIN_SITE_{sid}_{p}_{k}"]="test-credential"
        e=patch.dict(os.environ,env);e.start();self.addCleanup(e.stop)
        clock=patch("ztin.portfolio_sync.time.time",return_value=int(time.time()));self.clock=clock.start();self.addCleanup(clock.stop)
        tok=patch("ztin.sync.credential",return_value="fixture-token");self.token=tok.start();self.addCleanup(tok.stop)
        ga=patch("ztin.portfolio_sync.ga4_snapshot",side_effect=self.ga_report);self.ga=ga.start();self.addCleanup(ga.stop)
        gsc=patch("ztin.portfolio_sync.seo_snapshot",side_effect=self.search_report);self.gsc=gsc.start();self.addCleanup(gsc.stop)

    def site(self,c,host,ref):
        r=c.post("/api/sites",json={"name":host,"url":"https://"+host});self.assertEqual(r.status_code,201)
        sid=r.json()["id"]
        self.assertEqual(c.post(f"/api/portfolio/{sid}/profile",json={"ga4_property":ref,"search_property":"sc-domain:"+host}).status_code,200)
        return sid

    @staticmethod
    def ga_report(client,token,url,profile,st,en):
        return {"property_id":profile["ga4_property"],"hostname":url.split("//")[1],"start":str(st),"end":str(en),"totals":{"sessions":10},"totals_limited":False}

    @staticmethod
    def search_report(client,token,url,profile,st,en):
        return {"property":profile["search_property"],"start":str(st),"end":str(en),"totals":{"clicks":2,"impressions":10}}

    def plan(self,ids,**kwargs):
        return self.client.post("/api/portfolio-sync/plans",json={"site_ids":ids,"provider":"GA4","interval_hours":24,"days":7,"cycles":1,"authorized":True,**kwargs})

    def status(self,c=None):
        r=(c or self.client).get("/api/portfolio-sync");self.assertEqual(r.status_code,200);return r.json()

    def tick(self):
        return self.app.state.portfolio_sync_tick()

    def advance(self,seconds):
        self.clock.return_value+=seconds

    def test_seo_opportunities_from_scheduled_final_report(self):
        def report(client, token, url, profile, st, en):
            return {"property": profile["search_property"], "start":str(st), "end":str(en),
                    "totals":{"clicks":100,"impressions":1000},
                    "queries":[{"label":"Useful query","clicks":2,"impressions":200},
                               {"label":"Small sample","clicks":0,"impressions":5},
                               {"label":"High CTR","clicks":40,"impressions":100}],
                    "pages":[{"label":url+"/guide","clicks":3,"impressions":100}]}
        path=f"/api/organic-pilots/seo/{self.a}"
        self.assertEqual(self.client.get(path).json()["state"],"no_report")
        self.assertEqual(self.other.get(path).status_code,404)
        self.assertEqual(self.plan([self.a],provider="Search Console").status_code,201)
        self.gsc.side_effect=report
        self.assertTrue(self.tick())
        d=self.client.get(path).json()
        self.assertEqual(d["state"],"ready")
        self.assertEqual(d["report"]["totals"]["ctr"],0.1)
        self.assertEqual([r["label"] for r in d["opportunities"]],["Useful query","https://one.example.org/guide"])
        self.assertEqual(d["opportunities"][0]["ctr"],0.01)
        self.client.post(f"/api/portfolio/{self.a}/profile",json={"search_property":"https://one.example.org/"})
        self.assertEqual(self.client.get(path).json()["state"],"no_report")

    def test_manual_seo_refresh_invalidates_missing_detail(self):
        from datetime import date, timedelta
        en=date.today()-timedelta(days=4);st=en-timedelta(days=6)
        data={"property":"sc-domain:one.example.org","start":str(st),"end":str(en),
              "totals":{"clicks":5,"impressions":100},"queries":[],"pages":[]}
        request={"site_id":self.a,"start":str(st),"end":str(en),"authorized":True}
        path=f"/api/organic-pilots/seo/{self.a}"
        with patch("ztin.sync.seo_snapshot",return_value=data):
            self.assertEqual(self.client.post("/api/sync/seo",json=request).status_code,200)
        self.assertEqual(self.client.get(path).json()["state"],"ready")
        with patch("ztin.sync.seo_snapshot",return_value={k:v for k,v in data.items() if k!="queries"}):
            self.assertEqual(self.client.post("/api/sync/seo",json=request).status_code,200)
        self.assertEqual(self.client.get(path).json()["state"],"detail_unavailable")

    def test_authorization_atomic_and_qa_exclusion(self):
        self.assertEqual(self.plan([self.a],authorized=False).status_code,403)
        self.assertEqual(self.plan([self.a,self.foreign]).status_code,404)
        self.assertEqual(self.plan([self.a,self.a]).status_code,422)
        self.assertEqual(self.plan([self.a],cycles=13).status_code,422)
        self.client.post(f"/api/portfolio/{self.b}/profile",json={"ga4_property":"999","search_property":"sc-domain:two.example.org"})
        self.assertEqual(self.plan([self.a,self.b]).status_code,409)
        self.assertFalse(self.tick())
        with patch.dict(os.environ,{"ZTIN_PORTFOLIO_SYNC":"0"}):
            self.assertEqual(self.plan([self.a]).status_code,503)
            self.assertFalse(self.tick())
        self.assertIsNone(self.status()["items"][0]["job"])
        self.token.assert_not_called()
        self.assertEqual(self.client.get("/analytics-sync").status_code,200)
        self.assertEqual(self.client.get("/static/analytics-sync.js").status_code,200)
        self.assertEqual(self.client.get("/api/portfolio-sync",headers={"Origin":"https://other.example.org"}).status_code,403)

    def test_both_providers_save_exact_shared_period(self):
        self.assertEqual(self.plan([self.a]).status_code,201)
        self.assertEqual(self.plan([self.a],provider="Search Console").status_code,201)
        self.assertTrue(self.tick());self.assertFalse(self.tick())
        self.advance(60);self.assertTrue(self.tick());self.assertFalse(self.tick())
        st,en=ps.report_window(self.clock.return_value,7)
        r=self.client.get(f"/api/portfolio/intelligence?start={st}&end={en}").json()
        site=next(s for s in r["sites"] if s["id"]==self.a)
        self.assertEqual(site["ga4"]["sessions"],10);self.assertEqual(site["search"]["clicks"],2)
        saved=[x for x in self.status()["items"] if x["id"]==self.a]
        self.assertTrue(all(x["freshness"]=="current" and x["job"]["state"]=="completed" for x in saved))
        self.assertEqual(self.status(self.other)["history"],[])
        self.assertNotIn("test-credential",json.dumps(self.status()))
        self.assertNotIn("fixture-token",json.dumps(self.status()))
        self.assertIn("attachment",self.client.get("/api/portfolio-sync/export").headers["Content-Disposition"])

    def test_verification_exact_archive_and_diagnostics(self):
        def row(provider="GA4"):
            return next(x["verification"] for x in self.status()["items"]
                        if x["id"]==self.a and x["provider"]==provider)
        self.assertEqual(row()["state"],"missing_source")
        self.assertEqual(self.plan([self.a]).status_code,201)
        self.assertEqual(self.plan([self.a],provider="Search Console").status_code,201)
        self.assertTrue(self.tick());self.advance(60);self.assertTrue(self.tick())
        result=row();self.assertEqual(result["state"],"matched")
        self.assertEqual(result["attempt"]["result"],"saved")
        self.assertEqual(result["metrics"],[{"name":"sessions","source":10.0,"archive":10.0}])
        self.assertEqual(row("Search Console")["state"],"matched")
        self.assertNotIn(self.a,[x["id"] for x in self.status(self.other)["items"]])
        with fixture_connection(self.path) as c:
            c.execute("UPDATE warehouse_reports SET retrieved='2001-01-01' WHERE site_id=? AND provider='GA4'",(self.a,))
        self.assertEqual(row()["state"],"different_revision")
        with fixture_connection(self.path) as c:
            c.execute("UPDATE warehouse_reports SET totals=? WHERE site_id=? AND provider='GA4'",(json.dumps({"sessions":11}),self.a))
        self.assertEqual(row()["state"],"mismatch")
        with fixture_connection(self.path) as c:
            c.execute("DELETE FROM warehouse_reports WHERE site_id=? AND provider='GA4'",(self.a,))
        self.assertEqual(row()["state"],"missing_archive")
        self.client.post(f"/api/portfolio/{self.a}/profile",json={"ga4_property":"777"})
        self.assertEqual(row()["state"],"missing_source")
        self.assertIsNone(row()["attempt"])
        self.assertEqual(self.ga.call_count,1)
        self.assertEqual(self.gsc.call_count,1)

    def test_verification_limited_and_invalid_evidence(self):
        self.assertEqual(self.plan([self.a]).status_code,201)
        def limited(*args):
            return {**self.ga_report(*args),"totals_limited":True}
        self.ga.side_effect=limited
        self.assertTrue(self.tick())
        def row():
            return next(x["verification"] for x in self.status()["items"]
                        if x["id"]==self.a and x["provider"]=="GA4")
        self.assertEqual(row()["state"],"matched_limited")
        with fixture_connection(self.path) as c:
            c.execute("UPDATE warehouse_reports SET totals=? WHERE site_id=?",('{"sessions":true}',self.a))
        self.assertEqual(row()["state"],"invalid_evidence")

    def test_verification_access_denied_not_zero(self):
        self.assertEqual(self.plan([self.a]).status_code,201)
        self.ga.side_effect=HTTPException(403,"private detail")
        self.assertTrue(self.tick())
        a=next(x["verification"] for x in self.status()["items"] if x["id"]==self.a and x["provider"]=="GA4")
        self.assertEqual(a["state"],"missing_source")
        self.assertEqual(a["attempt"]["result"],"access_denied")
        self.assertEqual(a["metrics"],[])
        self.assertNotIn("private detail",json.dumps(a))

    def test_retry_frozen_period_quota_and_restart(self):
        self.assertEqual(self.plan([self.a,self.b]).status_code,201)
        self.ga.side_effect=HTTPException(429,"quota")
        self.assertTrue(self.tick());self.advance(60);self.assertFalse(self.tick())
        first=self.status()["history"][0]
        self.advance(3600);self.ga.side_effect=self.ga_report
        self.app=create_app(self.path)
        self.assertTrue(self.tick());self.advance(60);self.assertTrue(self.tick())
        matches=[a for a in self.status()["history"] if a["job_id"]==first["job_id"]]
        self.assertEqual(len(matches),2)
        self.assertEqual({a["period_start"] for a in matches},{first["period_start"]})
        self.assertEqual({a["result"] for a in matches},{"quota","saved"})

    def test_config_change_and_stop_during_pull(self):
        a=self.plan([self.a]).json()["job_ids"][0]
        self.client.post(f"/api/portfolio/{self.a}/profile",json={"ga4_property":"321"})
        self.assertFalse(self.tick());self.ga.assert_not_called()
        j=next(x["job"] for x in self.status()["items"] if x["id"]==self.a and x["provider"]=="GA4")
        self.assertEqual(j["state"],"blocked")
        b=self.plan([self.b]).json()["job_ids"][0]
        self.assertEqual(self.other.post(f"/api/portfolio-sync/plans/{b}/stop").status_code,404)
        def stop(*args):
            self.assertEqual(self.client.post(f"/api/portfolio-sync/plans/{b}/stop").status_code,200)
            return self.ga_report(*args)
        self.ga.side_effect=stop
        self.assertTrue(self.tick())
        self.assertEqual(self.status()["history"][0]["result"],"cancelled")
        with fixture_connection(self.path) as c:self.assertEqual(c.execute("SELECT COUNT(*) FROM advanced_ga4_reports").fetchone()[0],0)

    def test_legacy_conflict_and_no_data(self):
        self.assertEqual(self.client.post("/api/sync",json={"site_id":self.a,"provider":"GA4","interval_hours":24,"authorized":True}).status_code,200)
        self.assertEqual(self.plan([self.a]).status_code,409)
        self.assertEqual(self.plan([self.b]).status_code,201)
        self.assertEqual(self.client.post("/api/sync",json={"site_id":self.b,"provider":"GA4","interval_hours":24,"authorized":True}).status_code,409)
        def no_data(*args):
            return {**self.ga_report(*args),"totals":None}
        self.ga.side_effect=no_data
        self.assertTrue(self.tick())
        self.assertEqual(self.status()["history"][0]["result"],"no_data")
        self.assertIsNone(next(x["latest"] for x in self.status()["items"] if x["id"]==self.b and x["provider"]=="GA4"))

    def test_large_inventory_status_is_read_only(self):
        csv_text="name,url\n"+"\n".join(f"Site {i},https://site{i}.example.org" for i in range(320))
        r=self.client.post("/api/website-portfolio/import",json={"csv_text":csv_text,"confirm":True})
        self.assertEqual(r.json()["added"],320)
        result=self.status()
        self.assertEqual(len(result["items"]),644)
        self.assertEqual(sum(x["eligible"] for x in result["items"]),4)
        self.assertEqual(result["history"],[])
        self.token.assert_not_called()

    def test_capacity_320_sites_two_providers_and_account_scope(self):
        csv_text="name,url\n"+"\n".join(f"Scale {i},https://scale{i}.example.org" for i in range(318))
        self.assertEqual(self.client.post("/api/website-portfolio/import",json={"csv_text":csv_text,"confirm":True}).json()["added"],318)
        with fixture_connection(self.path) as c:
            sites=c.execute("SELECT id,url FROM sites WHERE url LIKE 'https://scale%.example.org'").fetchall()
            for sid,url in sites:
                c.execute("INSERT OR REPLACE INTO site_profiles VALUES(?,?,?,?)",(sid,"",str(10000+sid),"sc-domain:"+url.split("//")[1]))
        env={f"ZTIN_SITE_{sid}_{p}_{k}":"fixture-only" for sid,_ in sites for p in ("GA4","GSC")
             for k in ("CLIENT_ID","CLIENT_SECRET","REFRESH_TOKEN")}
        with patch.dict(os.environ,env):
            r=self.client.get("/api/portfolio-sync/capacity?days=7")
            self.assertEqual(r.status_code,200,r.text);d=r.json()
            self.assertEqual(d["registered_sites"],320)
            self.assertEqual(d["provider_targets"],640)
            self.assertEqual(d["capacity"]["additional_cycles"],640)
            self.assertEqual(d["capacity"]["budget_days_without_retries"],7)
            self.assertEqual(d["capacity"]["budget_days_with_max_attempts"],20)
            for provider in ps.PROVIDERS:
                self.assertEqual(d["providers"][provider]["counts"]["needs_report"],320)
                self.assertEqual(d["providers"][provider]["batches"],16)
                batch=d["providers"][provider]["next_batch"]
                self.assertEqual(len(batch),20)
                self.assertNotIn(self.foreign,[x["id"] for x in batch])
            other=self.other.get("/api/portfolio-sync/capacity").json()
            self.assertEqual(other["registered_sites"],1)
            self.assertEqual(other["capacity"]["additional_cycles"],2)
            self.assertEqual(self.status()["history"],[])
            self.assertEqual(self.client.get("/api/portfolio-sync/capacity?days=8").status_code,422)
            self.assertEqual(self.client.get("/api/portfolio-sync/capacity",headers={"Origin":"https://other.example.org"}).status_code,403)
            self.token.assert_not_called()

    def test_capacity_excludes_active_current_and_access_denied(self):
        def cap():
            return self.client.get("/api/portfolio-sync/capacity").json()
        self.assertEqual(self.plan([self.a]).status_code,201)
        d=cap();self.assertEqual(d["providers"]["GA4"]["counts"]["active"],1)
        self.assertEqual(d["capacity"]["existing_worker_cycles"],1)
        self.assertTrue(self.tick())
        d=cap();self.assertEqual(d["providers"]["GA4"]["counts"]["current"],1)
        self.assertEqual(d["capacity"]["remaining_now"],ps.DAILY_LIMIT-1)
        self.advance(60);self.ga.side_effect=HTTPException(403,"denied")
        self.assertEqual(self.plan([self.b]).status_code,201);self.assertTrue(self.tick())
        d=cap();self.assertEqual(d["providers"]["GA4"]["counts"]["access_denied"],1)
        self.assertEqual(d["providers"]["GA4"]["next_batch"],[])
        self.assertEqual(d["capacity"]["additional_cycles"],2)
        self.assertEqual(self.ga.call_count,2)

    def test_interruption_and_daily_cap(self):
        a=self.plan([self.a]).json()["job_ids"][0]
        stamp=self.clock.return_value
        with fixture_connection(self.path) as c:
            c.execute("UPDATE portfolio_sync_jobs SET tries=1,period_start='2026-01-01',period_end='2026-01-07' WHERE id=?",(a,))
            c.execute("INSERT INTO portfolio_sync_attempts(job_id,provider,started,period_start,period_end,result) VALUES(?, 'GA4', ?, '2026-01-01','2026-01-07','running')",(a,stamp-ps.LEASE))
        self.assertFalse(self.tick());self.assertEqual(self.status()["history"][0]["result"],"interrupted")
        self.advance(3600)
        with patch("ztin.portfolio_sync.DAILY_LIMIT",1):
            self.assertFalse(self.tick())
        self.ga.assert_not_called()

if __name__=="__main__":unittest.main()

