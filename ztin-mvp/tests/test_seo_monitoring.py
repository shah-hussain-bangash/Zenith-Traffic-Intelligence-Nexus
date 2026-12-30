"""Recurring SEO schedule and reports on offline synthetic data; no website requests."""
import json
import os
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
from fixture_db import fixture_connection
from ztin.app import create_app

class Monitoring(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)/"monitor.db"
        env=patch.dict(os.environ,{"ZTIN_SEO_CRAWLER":"1","ZTIN_SEO_CRAWLER_ALLOWED_HOSTS":"example.org,other.example.org","ZTIN_SEO_MONITORING":"1"})
        env.start();self.addCleanup(env.stop)
        self.app=create_app(self.path);self.owner=await self.account("owner@example.org");self.other=await self.account("other@example.org")
        self.sid=await self.add_site("example.org")
        with fixture_connection(self.path) as c:self.uid=c.execute("SELECT account_id FROM sites WHERE id=?",(self.sid,)).fetchone()[0]
    async def account(self,email,app=None,login=False):
        c=httpx.AsyncClient(transport=httpx.ASGITransport(app=app or self.app),base_url="http://127.0.0.1:8001");self.addAsyncCleanup(c.aclose)
        r=await c.post("/api/auth/"+("login" if login else "signup"),json={"email":email,"password":"monitor-test-password",**({} if login else {"name":"Fixture"})})
        self.assertEqual(r.status_code,200 if login else 201,r.text);return c
    async def add_site(self,host,cadence=24):
        r=await self.owner.post("/api/sites",json={"name":host,"url":"https://"+host});self.assertEqual(r.status_code,201,r.text);sid=r.json()["id"]
        r=await self.owner.post("/api/seo-registry/policy",json={"targets":[{"site_id":sid,"version":0,"url":"https://"+host}],"platform":"wordpress","cadence_hours":cadence,"checks":["technical"],"priority":"normal","valid_days":90,"evidence_reference":"fixture approval","authorized":True})
        self.assertEqual(r.status_code,200,r.text);return sid
    async def schedule(self,sid=None,revision=0,**changes):
        return await self.owner.post(f"/api/seo-monitoring/sites/{sid or self.sid}/schedule",json={"policy_version":1,"expected_revision":revision,"cadence_hours":24,"priority":"normal","authorized":True,**changes})
    async def pause(self,revision=1):
        return await self.owner.post(f"/api/seo-monitoring/sites/{self.sid}/pause",json={"expected_revision":revision,"confirm":True})
    async def inventory(self,client=None):
        r=await (client or self.owner).get("/api/seo-monitoring");self.assertEqual(r.status_code,200,r.text);return r.json()
    def jobs(self):
        with fixture_connection(self.path) as c:
            c.row_factory=sqlite3.Row
            return [dict(r) for r in c.execute("SELECT * FROM seo_crawl_jobs ORDER BY id")]
    async def test_authorization_disabled_and_isolation(self):
        self.assertEqual((await self.schedule(authorized=False)).status_code,422)
        self.assertEqual((await self.schedule(policy_version=2)).status_code,409)
        other=self.other
        r=await other.post(f"/api/seo-monitoring/sites/{self.sid}/schedule",json={"policy_version":1,"expected_revision":0,"cadence_hours":24,"priority":"normal","authorized":True});self.assertEqual(r.status_code,404)
        with patch.dict(os.environ,{"ZTIN_SEO_MONITORING":"0"}):
            r=await self.schedule();self.assertEqual(r.status_code,200);self.assertFalse(r.json()["worker_enabled"])
            self.assertFalse(self.app.state.seo_monitor_tick());self.assertEqual(self.jobs(),[])
        self.assertEqual((await self.schedule()).status_code,409)
        self.assertEqual((await self.inventory(other))["sites"],[])
        self.assertEqual((await other.get(f"/api/seo-monitoring/sites/{self.sid}/history")).status_code,404)
    async def test_single_queue_pause_and_restart(self):
        r=await self.schedule();self.assertEqual(r.status_code,200,r.text)
        self.assertTrue(self.app.state.seo_monitor_tick());self.assertFalse(self.app.state.seo_monitor_tick())
        j=self.jobs()[0];self.assertEqual(j["state"],"queued")
        with fixture_connection(self.path) as c:c.row_factory=sqlite3.Row;self.assertTrue(self.app.state.seo_monitor_job_allowed(c,j["id"]))
        self.assertEqual((await self.pause()).status_code,200);self.assertEqual(self.jobs()[0]["state"],"cancelled")
        with fixture_connection(self.path) as c:c.row_factory=sqlite3.Row;self.assertFalse(self.app.state.seo_monitor_job_allowed(c,j["id"]))
        restored=await self.account("owner@example.org",create_app(self.path),True)
        self.assertEqual((await self.inventory(restored))["sites"][0]["schedule"]["state"],"paused")
        r=await self.owner.get(f"/api/seo-monitoring/sites/{self.sid}/history");self.assertEqual([x["action"] for x in r.json()["history"]],["paused","queued","authorized"])
    async def test_cadence_priority_no_backlog_and_revocation(self):
        other=await self.add_site("other.example.org",168)
        self.assertEqual((await self.schedule(other)).status_code,422)
        self.assertEqual((await self.schedule(other,cadence_hours=168,priority="critical")).status_code,200)
        self.assertEqual((await self.schedule(priority="normal")).status_code,200)
        stamp=int(time.time())
        with fixture_connection(self.path) as c:c.execute("UPDATE seo_monitor_schedules SET next_due=?,next_attempt=?",(stamp,stamp))
        self.assertTrue(self.app.state.seo_monitor_tick())
        self.assertEqual(self.jobs()[0]["site_id"],other)
        self.assertFalse(self.app.state.seo_monitor_tick())
        with fixture_connection(self.path) as c:c.execute("UPDATE seo_crawl_jobs SET state='cancelled' WHERE id=?",(self.jobs()[0]["id"],))
        r=await self.owner.post("/api/seo-registry/revoke",json={"targets":[{"site_id":self.sid,"version":1,"url":"https://example.org"}],"confirm":True});self.assertEqual(r.status_code,200,r.text)
        self.assertFalse(self.app.state.seo_monitor_tick())
        x=next(s for s in (await self.inventory())["sites"] if s["id"]==self.sid)
        self.assertEqual(x["schedule"]["state"],"blocked")
    async def test_budget_and_host_cooldown(self):
        await self.schedule()
        stamp=int(time.time())
        with fixture_connection(self.path) as c:
            for i in range(20):
                c.execute("INSERT INTO seo_crawl_jobs(site_id,account_id,host,url,policy_version,state,created,expires,started,finished) VALUES(?,?,?,?,?,'completed',?,?,?,?)",(self.sid,self.uid,"example.org","https://example.org",1,stamp,stamp+3600,stamp,stamp))
        self.assertFalse(self.app.state.seo_monitor_tick())
        self.assertEqual((await self.inventory())["remaining_budget"],0)
        with fixture_connection(self.path) as c:c.execute("DELETE FROM seo_crawl_jobs WHERE id>1")
        self.assertFalse(self.app.state.seo_monitor_tick())
        x=(await self.inventory())["sites"][0]["schedule"]
        self.assertGreater(x["next_attempt"],stamp)
    async def test_pause_running_guard_and_operator_switch(self):
        await self.schedule();self.assertTrue(self.app.state.seo_monitor_tick());j=self.jobs()[0]
        with fixture_connection(self.path) as c:c.execute("UPDATE seo_crawl_jobs SET state='running',started=? WHERE id=?",(int(time.time()),j["id"]))
        with patch.dict(os.environ,{"ZTIN_SEO_MONITORING":"0"}):
            with fixture_connection(self.path) as c:c.row_factory=sqlite3.Row;self.assertFalse(self.app.state.seo_monitor_job_allowed(c,j["id"]))
        await self.pause()
        with fixture_connection(self.path) as c:c.row_factory=sqlite3.Row;self.assertFalse(self.app.state.seo_monitor_job_allowed(c,j["id"]))
    async def test_report_observed_changes_and_no_data(self):
        r=await self.owner.get("/api/seo-monitoring/report?days=7");self.assertEqual(r.status_code,200,r.text);self.assertEqual(r.json()["findings"],[])
        good={"title_count":1,"title_characters":20,"meta_description_count":1,"h1_count":1,"canonical_count":1,"missing_alt_attribute":0,"meta_robots_noindex":False}
        for fields in [{**good,"title_count":0,"title_characters":0},{**good,"title_count":0,"title_characters":0},good]:
            stamp=int(time.time())
            with fixture_connection(self.path) as c:
                j=c.execute("INSERT INTO seo_crawl_jobs(site_id,account_id,host,url,policy_version,state,created,expires,finished) VALUES(?,?,?,?,?,'completed',?,?,?)",(self.sid,self.uid,"example.org","https://example.org",1,stamp,stamp+3600,stamp)).lastrowid
                c.execute("INSERT INTO seo_crawl_observations(job_id,path,state,http_status,mime,bytes,complete,sha256,fields,created) VALUES(?,?,?,?,?,?,?,?,?,?)",(j,"/","ok",200,"text/html",100,1,"a"*64,json.dumps(fields),stamp))
            r=await self.owner.post(f"/api/seo-diagnostics/jobs/{j}/analyze",json={});self.assertEqual(r.status_code,200,r.text)
        r=await self.owner.get(f"/api/seo-monitoring/report?days=7&site_id={self.sid}");self.assertEqual(r.status_code,200,r.text)
        d=r.json();counts={x["change"]:x["count"] for x in d["findings"]};self.assertEqual(counts["new_flag"],1);self.assertEqual(counts["persistent"],1);self.assertEqual(counts["reobserved_clear"],1)
        self.assertEqual([a["change"] for a in d["notifications"]],["reobserved_clear","new_flag"])
        self.assertEqual((await self.other.get(f"/api/seo-monitoring/report?site_id={self.sid}")).status_code,404)
        self.assertEqual((await self.owner.get("/api/seo-monitoring/report?days=2")).status_code,422)
    async def test_scheduled_job_runs_through_existing_worker_and_no_replay(self):
        await self.schedule();self.assertTrue(self.app.state.seo_monitor_tick())
        def collect(host,allowed,save):
            self.assertEqual(host,"example.org");self.assertTrue(allowed())
            return "completed"
        with patch("ztin.seo_crawler.collect",side_effect=collect) as worker:
            self.assertTrue(self.app.state.seo_crawler_tick());worker.assert_called_once()
        self.assertEqual(self.jobs()[0]["state"],"completed")
        self.assertFalse(self.app.state.seo_monitor_tick())
    async def test_320_registered_inventory_shared_capacity(self):
        with fixture_connection(self.path) as c:
            c.executemany("INSERT INTO sites(account_id,name,url,demo,created) VALUES(?,?,?,0,'fixture')",[(self.uid,f"fixture-{i}",f"https://fixture-{i}.example.org") for i in range(319)])
        r=await self.schedule();self.assertEqual(r.status_code,200,r.text)
        d=await self.inventory()
        self.assertEqual(len(d["sites"]),320);self.assertEqual(sum(s["eligible"] for s in d["sites"]),1)
        self.assertTrue(self.app.state.seo_monitor_tick());self.assertFalse(self.app.state.seo_monitor_tick())
        self.assertEqual(len(self.jobs()),1)
    async def test_manual_job_guard_and_local_scope(self):
        r=await self.owner.post("/api/seo-crawler/jobs",json={"targets":[{"site_id":self.sid,"version":1}],"authorized":True});self.assertEqual(r.status_code,201,r.text)
        with patch.dict(os.environ,{"ZTIN_SEO_MONITORING":"0"}):
            with fixture_connection(self.path) as c:c.row_factory=sqlite3.Row;self.assertTrue(self.app.state.seo_monitor_job_allowed(c,r.json()["job_ids"][0]))
        self.assertEqual((await self.owner.get("/seo-monitoring")).status_code,200)
        self.assertEqual((await self.owner.get("/static/seo-monitoring.js")).status_code,200)
        self.assertEqual((await self.owner.get("/api/seo-monitoring",headers={"Origin":"https://outside.example"})).status_code,403)
