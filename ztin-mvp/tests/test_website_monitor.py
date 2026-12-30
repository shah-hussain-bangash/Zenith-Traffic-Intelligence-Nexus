import json
import os
import sqlite3
from fixture_db import fixture_connection
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from ztin.app import create_app
from ztin import website_monitor as monitor


class WebsiteMonitorTests(unittest.TestCase):
    def setUp(self):
        d=tempfile.TemporaryDirectory();self.addCleanup(d.cleanup);self.path=Path(d.name)/"monitor.db"
        self.app=create_app(self.path)
        self.client=TestClient(self.app,base_url="http://127.0.0.1:8001")
        self.other=TestClient(self.app,base_url="http://127.0.0.1:8001")
        self.addCleanup(self.client.close);self.addCleanup(self.other.close)
        for i,c in enumerate((self.client,self.other),1):
            self.assertEqual(c.post("/api/auth/signup",json={"name":"QA","email":f"monitor{i}@example.org","password":"test-password-123"}).status_code,201)
        self.one=self.site(self.client,"one.example.org")
        self.two=self.site(self.client,"two.example.org")
        self.unapproved=self.site(self.client,"three.example.org")
        self.foreign=self.site(self.other,"foreign.example.org")
        env=patch.dict(os.environ,{"ZTIN_WEBSITE_MONITOR":"1","ZTIN_QA_ALLOWED_HOSTS":"one.example.org,two.example.org,foreign.example.org","ZTIN_QA_PAGE_VISITS":"0","ZTIN_QA_BROWSER_SNAPSHOT":"0"})
        env.start();self.addCleanup(env.stop)
        clock=patch("ztin.website_monitor.time.time",return_value=int(time.time()))
        self.clock=clock.start();self.addCleanup(clock.stop)
        self.probe=patch("ztin.website_monitor.diagnostic",return_value={"result":"ok","status_code":200,"latency_ms":120,"tls_state":"verified","certificate_expires":self.clock.return_value+100*86400})
        self.mock=self.probe.start();self.addCleanup(self.probe.stop)

    def site(self,c,host):
        r=c.post("/api/sites",json={"name":host,"url":"https://"+host});self.assertEqual(r.status_code,201);return r.json()["id"]

    def create(self,ids,**kw):
        return self.client.post("/api/website-monitor/schedules",json={"site_ids":ids,"authorized":True,"interval_minutes":60,"attempts":2,"mode":"head",**kw})

    def data(self,client=None):
        r=(client or self.client).get("/api/website-monitor");self.assertEqual(r.status_code,200);return r.json()

    def tick(self):return self.app.state.website_monitor_tick()

    def test_authorization_batch_atomicity_and_isolation(self):
        self.assertEqual(self.create([self.one],authorized=False).status_code,403)
        self.assertEqual(self.create([self.one,self.foreign]).status_code,404)
        self.assertEqual(self.create([self.one,self.unapproved]).status_code,409)
        self.assertEqual(self.create([self.one,self.one]).status_code,422)
        self.assertEqual(self.create([self.one],attempts=5).status_code,422)
        self.assertEqual(self.create([self.one],interval_minutes=2).status_code,422)
        self.assertEqual(self.create([self.one],mode="outline").status_code,503)
        self.assertEqual(self.data()["jobs"],[])
        with patch.dict(os.environ,{"ZTIN_WEBSITE_MONITOR":"0"}):
            self.assertEqual(self.create([self.one]).status_code,503)
            self.assertFalse(self.tick())
        r=self.create([self.one,self.two]);self.assertEqual(r.status_code,201)
        self.assertEqual(self.create([self.one]).status_code,409)
        self.assertEqual(self.data(self.other)["jobs"],[])
        self.assertEqual(self.other.get(f"/api/website-monitor/export?site_id={self.one}").status_code,404)
        self.mock.assert_not_called()

    def test_finite_scheduler_history_pause_and_restart(self):
        r=self.create([self.one,self.two]);a,b=r.json()["job_ids"]
        self.assertTrue(self.tick());self.assertFalse(self.tick())
        self.clock.return_value+=60
        self.assertTrue(self.tick());self.assertEqual(self.mock.call_count,2)
        self.assertEqual(self.client.post(f"/api/website-monitor/schedules/{a}/control",json={"action":"pause"}).status_code,200)
        self.clock.return_value+=3600
        self.app=create_app(self.path)
        self.assertTrue(self.tick())
        d=self.data();self.assertEqual(d["history_total"],3)
        self.assertEqual({x["state"] for x in d["jobs"]},{"paused","completed"})
        self.assertEqual(self.client.post(f"/api/website-monitor/schedules/{a}/control",json={"action":"resume"}).status_code,200)
        self.assertFalse(self.tick())
        self.clock.return_value+=60
        self.assertTrue(self.tick())
        d=self.data();self.assertEqual(d["history_total"],4)
        self.assertTrue(all(x["state"]=="completed" for x in d["jobs"]))
        self.assertFalse(self.tick())
        evidence=self.client.get(f"/api/website-monitor/export?site_id={self.one}")
        self.assertEqual(evidence.status_code,200);self.assertEqual(len(evidence.json()["history"]),2)
        self.assertEqual({x["site_id"] for x in evidence.json()["history"]},{self.one})
        self.assertIn("attachment",evidence.headers["Content-Disposition"])

    def test_allowlist_revocation_and_interrupted_budget(self):
        r=self.create([self.one,self.two],attempts=1);a,b=r.json()["job_ids"]
        with fixture_connection(self.path) as c:
            c.execute("INSERT INTO website_monitor_checks(job_id,host,started,result) VALUES(?,?,?,'running')",
                (a,"one.example.org",self.clock.return_value-monitor.LEASE))
        with patch.dict(os.environ,{"ZTIN_QA_ALLOWED_HOSTS":"one.example.org"}):
            self.assertFalse(self.tick())
        d=self.data()
        self.assertEqual({j["id"]:j["state"] for j in d["jobs"]},{a:"completed",b:"blocked"})
        self.assertEqual(d["history"][0]["result"],"interrupted")
        self.mock.assert_not_called()

    def test_legacy_campaign_coordination(self):
        from datetime import datetime,timedelta
        from ztin.qa import DUBAI
        today=datetime.now(DUBAI).date()
        plan=self.client.post("/api/campaigns",json={"site_id":self.one,"name":"Availability","channel":"Website QA",
            "objective":"Availability check","start":today.isoformat(),"end":(today+timedelta(days=1)).isoformat(),"target":1})
        self.assertEqual(plan.status_code,201)
        url=f"/api/qa/{plan.json()['id']}/schedule"
        job=self.create([self.one],attempts=1)
        self.assertEqual(job.status_code,201)
        with patch.dict(os.environ,{"ZTIN_QA_WORKER":"1"}),patch("ztin.qa.head_check",return_value=("ok",200,42)) as head:
            self.assertEqual(self.client.post(url,json={"authorized":True}).status_code,409)
            self.assertTrue(self.tick())
            self.assertEqual(self.client.post(url,json={"authorized":True}).status_code,201)
            self.assertFalse(self.app.state.qa_tick())
            self.assertEqual(self.create([self.one]).status_code,409)
            self.clock.return_value+=monitor.HOST_INTERVAL
            self.assertTrue(self.app.state.qa_tick())
            head.assert_called_once()

    def test_daily_budget_and_local_routes(self):
        r=self.create([self.one,self.two]);a,b=r.json()["job_ids"]
        with fixture_connection(self.path) as c:
            c.executemany("INSERT INTO website_monitor_checks(job_id,host,started,finished,result) VALUES(?,?,?,?,'ok')",
                [(a,"one.example.org",self.clock.return_value-3600,self.clock.return_value-3599)]*monitor.DAILY_LIMIT)
        self.assertFalse(self.tick());self.mock.assert_not_called()
        anonymous=TestClient(self.app,base_url="http://127.0.0.1:8001");self.addCleanup(anonymous.close)
        for path in ("/qa-monitor","/api/website-monitor","/api/website-monitor/export"):
            self.assertEqual(anonymous.get(path).status_code,401)
            self.assertEqual(self.client.get(path,headers={"Origin":"https://external.example"}).status_code,403)
        self.assertIn("connect-src 'self'",self.client.get("/qa-monitor").headers["Content-Security-Policy"])
        for asset in ("qa-monitor.js","qa-monitor.css"):
            self.assertEqual(self.client.get("/static/"+asset).status_code,200)


class NetworkTests(unittest.TestCase):
    def test_pinned_head_tls_and_no_redirect_follow(self):
        with patch.dict(os.environ,{"ZTIN_QA_ALLOWED_HOSTS":"example.org"}),patch("ztin.qa.public_address",return_value="93.184.216.34"),patch("ztin.website_monitor.http.client.HTTPSConnection") as factory,patch("ztin.website_monitor.socket.create_connection") as socket_call:
            conn=factory.return_value
            conn.sock.getpeercert.return_value={"notAfter":"Jan 1 12:00:00 2030 GMT"}
            conn.getresponse.return_value.status=302
            r=monitor.diagnostic("https://example.org","head")
            self.assertEqual(r["result"],"redirect")
            self.assertEqual(r["tls_state"],"verified")
            self.assertIsNotNone(r["certificate_expires"])
            conn.request.assert_called_once()
            self.assertEqual(conn.request.call_args.args,("HEAD","/"))
            self.assertIn("ZTIN-Authorized-WebsiteMonitor",conn.request.call_args.kwargs["headers"]["User-Agent"])
            conn._create_connection(("example.org",443),8)
            socket_call.assert_called_once_with(("93.184.216.34",443),8,None)
            conn.close.assert_called_once()
        with patch.dict(os.environ,{"ZTIN_QA_ALLOWED_HOSTS":"example.org"}),patch("ztin.qa.public_address",side_effect=ValueError),patch("ztin.website_monitor.http.client.HTTPSConnection") as factory:
            self.assertEqual(monitor.diagnostic("https://example.org","head")["result"],"dns_blocked")
            self.assertEqual(monitor.diagnostic("https://example.org/private","head")["result"],"blocked")
            factory.assert_not_called()

    def test_single_html_get_and_offline_viewports(self):
        opts={"ZTIN_QA_ALLOWED_HOSTS":"example.org","ZTIN_QA_PAGE_VISITS":"1","ZTIN_QA_BROWSER_SNAPSHOT":"1"}
        with patch.dict(os.environ,opts),patch("ztin.qa.public_address",return_value="93.184.216.34"),patch("ztin.website_monitor.http.client.HTTPSConnection") as factory,patch("ztin.browser_snapshot.render_outline",return_value={"state":"rendered","overflow":False}) as render:
            conn=factory.return_value;conn.sock.getpeercert.return_value={};resp=conn.getresponse.return_value
            resp.status=200;resp.getheader.side_effect=lambda name,default="": "text/html" if name=="Content-Type" else "identity"
            resp.read1.side_effect=[b"<h1>Fixture</h1><script>bad()</script>",b""]
            result=monitor.diagnostic("https://example.org","outline")
            self.assertEqual(result["result"],"ok")
            conn.request.assert_called_once()
            self.assertEqual(conn.request.call_args.args,("GET","/"))
            self.assertEqual(render.call_count,2)
            self.assertEqual(render.call_args_list[1].kwargs["viewport"],{"width":390,"height":844})
            conn.close.assert_called_once()


if __name__=="__main__":
    unittest.main()

