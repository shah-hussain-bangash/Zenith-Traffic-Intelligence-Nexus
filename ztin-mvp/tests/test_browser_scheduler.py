import asyncio
import os
import sqlite3
from fixture_db import fixture_connection
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException
from pydantic import ValidationError
from starlette.requests import Request

from ztin.app import create_app, Registration
from ztin.browser_sessions import BrowserSessionRequest, ScheduleRequest, ScheduleAction, CampaignPreview, DAY


class BrowserSchedulerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "scheduler.db"
        self.app = create_app(self.path)
        for n in (1, 2):
            self.call("signup", Registration(name="QA", email=f"qa{n}@example.org", password="test-password-123"))
        self.request = Request({"type":"http","scheme":"http","server":("127.0.0.1",8001),"headers":[],"path":"/qa-lab"})
        self.env = patch.dict(os.environ, {"ZTIN_QA_BROWSER_SESSIONS":"1","ZTIN_QA_BROWSER_SCHEDULER":"1","ZTIN_QA_BROWSER_FAST_TEST":"0"})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.clock = patch("ztin.browser_sessions.time.time", return_value=2000000000)
        self.time = self.clock.start()
        self.addCleanup(self.clock.stop)
        self.runner = patch("ztin.browser_sessions.run_fixture",return_value=("passed",100,{"interaction":True}))
        self.run = self.runner.start()
        self.addCleanup(self.runner.stop)

    def call(self,name,*args):
        route=next(r.endpoint for r in self.app.routes if getattr(getattr(r,"endpoint",None),"__name__",None)==name)
        return asyncio.run(route(*args))

    def create(self,user=1,**kwargs):
        item=ScheduleRequest(**{"authorized":True,"viewport":"mobile","interval_minutes":5,"max_runs":3,**kwargs})
        return self.call("browser_qa_schedule_create",item,self.request,user)

    def status(self,user=1):
        return self.call("browser_qa_schedules",self.request,user)

    def control(self,schedule,action,user=1):
        return self.call("browser_qa_schedule_control",schedule,ScheduleAction(action=action),self.request,user)

    def advance(self,seconds):
        self.time.return_value += seconds

    def tick(self):
        return self.app.state.browser_qa_tick()

    def test_schedule_is_bounded_opt_in_and_owned(self):
        for kwargs in ({"url":"https://example.org"},{"interval_minutes":1},{"max_runs":13},{"max_runs":True}):
            with self.assertRaises(ValidationError):self.create(**kwargs)
        with self.assertRaises(HTTPException):self.create(authorized=False)
        with self.assertRaises(HTTPException):self.create(interval_minutes=1440,max_runs=2)
        with patch.dict(os.environ,{"ZTIN_QA_BROWSER_SCHEDULER":"0"}):
            with self.assertRaises(HTTPException):self.create()
            self.assertFalse(self.tick())
        job=self.create()
        with self.assertRaises(HTTPException):self.create()
        self.assertEqual(self.status(2)["schedules"],[])
        with self.assertRaises(HTTPException) as err:self.control(job["id"],"stop",2)
        self.assertEqual(err.exception.status_code,404)
        cross=Request({"type":"http","scheme":"http","server":("127.0.0.1",8001),"headers":[(b"origin",b"https://example.org")],"path":"/qa-lab"})
        with self.assertRaises(HTTPException):self.call("browser_qa_schedule_create",ScheduleRequest(authorized=True,viewport="desktop",interval_minutes=5,max_runs=1),cross,2)
        self.run.assert_not_called()

    def preview(self,target=500,interval=5,user=1):
        return self.call("browser_qa_campaign_preview",CampaignPreview(target_attempts=target,interval_minutes=interval),self.request,user)

    def test_campaign_capacity_and_named_execution(self):
        preview=self.preview()
        self.assertEqual((preview["target_attempts"],preview["maximum_now"],preview["unschedulable_attempts"]),(500,12,488))
        self.assertFalse(preview["eligible"])
        self.assertEqual(preview["scope"],"fixed_offline_qa")
        self.assertEqual(preview["analytics"],"optional_single_qa_summary")
        self.assertEqual(self.status()["schedules"],[])
        self.run.assert_not_called()
        self.assertFalse(self.preview(2,1440)["eligible"])
        self.assertFalse(self.preview(2,2)["eligible"])
        self.assertTrue(self.preview(2)["eligible"])
        job=self.create(max_runs=2,campaign_name="  Daily QA  ")
        self.assertEqual(job["campaign_name"],"Daily QA")
        self.assertFalse(self.preview(1)["eligible"])
        self.assertTrue(self.preview(1,user=2)["eligible"])
        self.assertTrue(self.tick());self.advance(300);self.assertTrue(self.tick())
        result=self.status()["schedules"][0]
        self.assertEqual((result["campaign_name"],result["state"],result["passed"]),("Daily QA","completed",2))
        self.assertEqual(self.preview(1)["rolling_day_remaining"],22)
        self.assertEqual(self.status(2)["schedules"],[])
        with fixture_connection(self.path) as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM browser_qa_reports").fetchone()[0],0)
            self.assertEqual(c.execute("SELECT COUNT(*) FROM metrics").fetchone()[0],0)

    def test_campaign_capacity_rechecked_and_schema(self):
        self.assertTrue(self.preview(2)["eligible"])
        self.create(user=2,max_runs=1)
        with fixture_connection(self.path) as c:
            sid=c.execute("SELECT id FROM browser_qa_schedules").fetchone()[0]
            c.executemany("INSERT INTO browser_qa_sessions(account_id,viewport,started,state,schedule_id) VALUES(2,'desktop',?,'passed',?)",[(self.time.return_value-1000-i*300,sid) for i in range(23)])
        self.assertEqual(self.preview(2)["maximum_now"],1)
        with self.assertRaises(HTTPException) as err:self.create(max_runs=2,campaign_name="QA")
        self.assertEqual(err.exception.status_code,409)
        with self.assertRaises(HTTPException):self.create(max_runs=1,campaign_name=" ")
        with self.assertRaises(ValidationError):CampaignPreview(target_attempts=500,interval_minutes=5,url="https://example.org")
        with self.assertRaises(ValidationError):CampaignPreview(target_attempts=True,interval_minutes=5)
        with patch.dict(os.environ,{"ZTIN_QA_BROWSER_SCHEDULER":"0"}):
            self.assertFalse(self.preview(1)["eligible"])
        self.run.assert_not_called()

    def test_pause_resume_cooldown_and_restart(self):
        job=self.create()
        self.assertTrue(self.tick())
        self.run.assert_called_once_with("mobile")
        self.assertFalse(self.tick())
        with self.assertRaises(HTTPException) as err:
            self.call("browser_session_run",BrowserSessionRequest(authorized=True,viewport="desktop"),self.request,2)
        self.assertEqual(err.exception.status_code,429)
        self.control(job["id"],"pause")
        self.advance(3600)
        self.assertFalse(self.tick())
        self.app=create_app(self.path)
        self.assertEqual(self.status()["schedules"][0]["state"],"paused")
        self.control(job["id"],"resume")
        self.assertTrue(self.tick())
        self.assertFalse(self.tick())  # no catch-up
        self.advance(300)
        self.assertTrue(self.tick())
        row=self.status()["schedules"][0]
        self.assertEqual((row["state"],row["attempts"],row["passed"],row["average_ms"]),("completed",3,3,100))
        self.advance(300)
        self.assertFalse(self.tick())
        self.assertEqual(self.run.call_count,3)
        self.assertEqual(len(self.call("browser_sessions",self.request,1)["sessions"]),3)
        with fixture_connection(self.path) as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM metrics").fetchone()[0],0)

    def test_stop_expiry_disabled_account_and_recovery(self):
        job=self.create()
        self.control(job["id"],"stop")
        self.assertFalse(self.tick())
        job=self.create()
        self.advance(DAY)
        self.assertFalse(self.tick())
        self.assertEqual(self.status()["schedules"][0]["state"],"expired")
        job=self.create(max_runs=1)
        # Simulate a process crash after the durable reservation.
        with fixture_connection(self.path) as c:
            c.execute("INSERT INTO browser_qa_sessions(account_id,viewport,started,state,schedule_id) VALUES(1,'mobile',?,'running',?)",(self.time.return_value,job["id"]))
        self.assertFalse(self.tick())
        self.advance(300)
        self.assertFalse(self.tick())
        row=self.status()["schedules"][0]
        self.assertEqual((row["state"],row["failed"]),("completed",1))
        self.create(user=2)
        with fixture_connection(self.path) as c:c.execute("UPDATE accounts SET disabled=1 WHERE id=2")
        self.assertFalse(self.tick())
        self.assertEqual(self.status(2)["schedules"][0]["state"],"stopped")
        self.run.assert_not_called()

    def test_manual_and_scheduled_share_cooldown_and_daily_limit(self):
        self.create()
        self.call("browser_session_run",BrowserSessionRequest(authorized=True,viewport="desktop"),self.request,2)
        self.assertFalse(self.tick())
        self.advance(300)
        self.assertTrue(self.tick())
        job=self.status()["schedules"][0]["id"]
        self.advance(300)
        with fixture_connection(self.path) as c:
            # Historical terminal schedules count toward the service cap too.
            previous=c.execute("INSERT INTO browser_qa_schedules(account_id,viewport,interval_minutes,max_runs,created,expires,next_run,state) VALUES(2,'desktop',5,12,?,?,?,'completed')",(self.time.return_value-8000,self.time.return_value,self.time.return_value)).lastrowid
            c.executemany("INSERT INTO browser_qa_sessions(account_id,viewport,started,state,schedule_id) VALUES(2,'desktop',?,'passed',?)",[(self.time.return_value-1000-i*300,previous) for i in range(23)])
        self.assertFalse(self.tick())
        self.assertEqual(self.status()["schedules"][0]["id"],job)
        self.assertEqual(self.run.call_count,2)

    def test_fast_mode_is_opt_in_and_still_bounded(self):
        with self.assertRaises(HTTPException) as err:
            self.create(interval_minutes=2)
        self.assertEqual(err.exception.status_code,422)
        with patch.dict(os.environ,{"ZTIN_QA_BROWSER_FAST_TEST":"1"}):
            job=self.create(interval_minutes=2,max_runs=3)
            self.assertEqual(self.status()["min_interval_minutes"],2)
            self.assertTrue(self.tick())
            self.advance(119)
            self.assertFalse(self.tick())
            self.advance(1)
            self.assertTrue(self.tick())
            self.assertFalse(self.tick())
        # Reverting the profile restores the normal shared cooldown even for
        # already-persisted two-minute schedules.
        self.advance(120)
        self.assertFalse(self.tick())
        self.advance(180)
        self.assertTrue(self.tick())
        self.assertEqual(self.status()["schedules"][0]["state"],"completed")
        self.assertEqual(self.run.call_count,3)

    def test_background_lifecycle(self):
        self.create(max_runs=1)
        async def exercise():
            await self.app.state.browser_qa_startup()
            try:
                for _ in range(200):
                    with fixture_connection(self.path) as c:
                        if c.execute("SELECT state FROM browser_qa_schedules").fetchone()[0]=="completed":
                            break
                    await asyncio.sleep(0.01)
                else:
                    self.fail("Background worker did not complete the due fixture")
            finally:
                await self.app.state.browser_qa_shutdown()
        asyncio.run(exercise())
        self.run.assert_called_once_with("mobile")

    def test_http_auth_and_validation(self):
        from fastapi.testclient import TestClient
        with TestClient(self.app,base_url="http://127.0.0.1:8001") as client:
            endpoint="/api/browser-qa/schedules"
            self.assertEqual(client.get(endpoint).status_code,401)
            self.assertEqual(client.post("/api/browser-qa/campaign-preview",json={"target_attempts":500,"interval_minutes":5}).status_code,401)
            self.assertEqual(client.post("/api/auth/signup",json={"name":"QA","email":"qa3@example.org","password":"test-password-123"}).status_code,201)
            preview={"target_attempts":500,"interval_minutes":5}
            self.assertEqual(client.post("/api/browser-qa/campaign-preview",json=preview).json()["eligible"],False)
            self.assertEqual(client.post("/api/browser-qa/campaign-preview",json=preview,headers={"Origin":"https://example.org"}).status_code,403)
            valid={"authorized":True,"viewport":"desktop","interval_minutes":5,"max_runs":1}
            self.assertEqual(client.post(endpoint,json={**valid,"url":"https://example.org"}).status_code,422)
            self.assertEqual(client.post(endpoint,json=valid,headers={"Origin":"https://example.org"}).status_code,403)
            created=client.post(endpoint,json=valid)
            self.assertEqual(created.status_code,201)
            self.assertEqual(client.get(endpoint).json()["schedules"][0]["id"],created.json()["id"])
            self.assertEqual(client.post(endpoint+"/"+str(created.json()["id"])+"/control",json={"action":"stop"}).status_code,200)

    def test_worker_exception_is_saved_and_no_retry_burst(self):
        self.create(max_runs=1)
        self.run.side_effect=RuntimeError("test failure")
        with self.assertLogs("ztin.browser_sessions",level="ERROR"):
            self.assertTrue(self.tick())
        row=self.status()["schedules"][0]
        self.assertEqual((row["state"],row["failed"]),("completed",1))
        self.advance(300)
        self.assertFalse(self.tick())


if __name__ == "__main__":
    unittest.main()

