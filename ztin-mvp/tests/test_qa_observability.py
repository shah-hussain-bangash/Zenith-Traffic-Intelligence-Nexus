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
from ztin import qa_reconciliation as recon
from ztin.qa_observability import dashboard


class ObservabilityTests(unittest.TestCase):
    def setUp(self):
        directory=tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path=Path(directory.name)/"observability.db"
        self.app=create_app(self.path)
        self.client=TestClient(self.app,base_url="http://127.0.0.1:8001")
        self.other=TestClient(self.app,base_url="http://127.0.0.1:8001")
        self.addCleanup(self.client.close)
        self.addCleanup(self.other.close)
        for i,client in enumerate((self.client,self.other),1):
            self.assertEqual(client.post("/api/auth/signup",json={
                "name":"Tester","email":f"qa{i}@example.org","password":"test-password-123"}).status_code,201)
        self.now=int(time.time())
        env=patch.dict(os.environ,{
            "ZTIN_QA_GA4_ENABLED":"1","ZTIN_QA_GA4_ACCOUNT_ID":"1","ZTIN_QA_GA4_PROPERTY_ID":"123456",
            "ZTIN_QA_GA4_MEASUREMENT_ID":"G-TEST1234","ZTIN_QA_GA4_TELEMETRY":"1",
            "ZTIN_QA_GA4_API_SECRET":"do-not-export-secret","ZTIN_QA_GA4_READ_ENABLED":"1",
            "ZTIN_QA_GA4_READ_CLIENT_ID":"test-client","ZTIN_QA_GA4_READ_CLIENT_SECRET":"private-test-secret",
            "ZTIN_QA_GA4_READ_REFRESH_TOKEN":"private-refresh","ZTIN_QA_GA4_AUTO_RECONCILE":"1"})
        env.start();self.addCleanup(env.stop)
        with fixture_connection(self.path) as c:
            for job,account in ((1,1),(2,1),(3,2)):
                c.execute("""INSERT INTO browser_qa_schedules(id,account_id,viewport,interval_minutes,max_runs,
                    created,expires,next_run,state) VALUES(?,?,'desktop',5,1,?,?,?,'completed')""",
                    (job,account,self.now-30,self.now+100,self.now))
            for i,(owner,state,elapsed,job,started) in enumerate([
                (1,"passed",200,1,self.now-20),(1,"browser_error",400,2,self.now-10),
                (1,"running",None,None,self.now),(2,"passed",9999,3,self.now-10),
                (1,"passed",100,None,self.now-40*86400)],1):
                c.execute("""INSERT INTO browser_qa_sessions(id,account_id,viewport,started,finished,state,elapsed_ms,schedule_id)
                    VALUES(?,?,'desktop',?,?,?,?,?)""",(i,owner,started,None if state=="running" else started+1,state,elapsed,job))
            for job,ref,receipt,count in [(1,"a"*32,"duplicate_observed",2),(2,None,"aggregate_observed",12),(3,"b"*32,"observed",1)]:
                c.execute("""INSERT INTO browser_qa_reports(schedule_id,property_id,measurement_id,state,attempted,finished,
                    report_ref,verification_state,observed_count,verified_at,auto_attempts,auto_state)
                    VALUES(?,'123456','G-TEST1234','http_accepted',?,?,?,?,?,?,1,?)""",
                    (job,self.now-30,self.now-29,ref,receipt,count,self.now-15,receipt if ref else None))
            c.execute("""INSERT INTO browser_qa_receipt_checks(schedule_id,started,finished,mode,state,observed_count)
                VALUES(1,?,?,'automatic','duplicate_observed',2)""",(self.now-15,self.now-14))

    def get(self,days="7"):
        r=self.client.get("/api/browser-qa/observability",params={"days":days})
        self.assertEqual(r.status_code,200)
        return r.json()

    def test_aggregate_and_isolation(self):
        with patch("ztin.qa_reconciliation.read_report") as read, patch("ztin.qa_telemetry.transmit") as send:
            d=self.get()
            self.assertEqual(d["summary"],{"attempts":3,"passed":1,"failed":1,"running":1,"average_ms":300.0,"pass_rate":50.0})
            self.assertEqual(len(d["daily"]),7)
            self.assertEqual(sum(x["attempts"] for x in d["daily"]),3)
            self.assertEqual(d["receipt_states"],{"duplicate_observed":1,"legacy_aggregate_only":1})
            self.assertEqual(d["connection"]["health"],"read_succeeded")
            self.assertEqual(d["detail_totals"],{"sessions":3,"reports":2,"receipt_checks":1})
            self.assertEqual({row["schedule_id"] for row in d["reports"]},{1,2})
            self.assertNotIn("b"*32,json.dumps(d))
            other=self.other.get("/api/browser-qa/observability").json()
            self.assertEqual(other["summary"]["attempts"],1)
            self.assertFalse(other["connection"]["destination"])
            self.assertFalse(other["connection"]["oauth_configured"])
            self.assertIsNone(other["connection"]["last_check_state"])
            self.assertNotIn("a"*32,json.dumps(other))
            read.assert_not_called();send.assert_not_called()

    def test_auth_local_only_export_and_assets(self):
        anonymous=TestClient(self.app,base_url="http://127.0.0.1:8001")
        self.addCleanup(anonymous.close)
        for path in ("/qa-observability","/api/browser-qa/observability","/api/browser-qa/observability/export"):
            self.assertEqual(anonymous.get(path).status_code,401)
            self.assertEqual(self.client.get(path,headers={"Origin":"https://external.example"}).status_code,403)
            self.assertEqual(self.client.get(path,headers={"Host":"external.example"}).status_code,403)
        page=self.client.get("/qa-observability")
        self.assertIn("QA Observability",page.text)
        self.assertIn("connect-src 'self'",page.headers["Content-Security-Policy"])
        for asset in ("qa-observability.css","qa-observability.js"):
            self.assertEqual(self.client.get("/static/"+asset).status_code,200)
        self.assertIn("/qa-observability",self.client.get("/qa-lab").text)
        export=self.client.get("/api/browser-qa/observability/export?days=30")
        self.assertEqual(export.status_code,200)
        self.assertIn("ztin-qa-evidence-30d.json",export.headers["Content-Disposition"])
        self.assertEqual(export.headers["Cache-Control"],"no-store")
        self.assertEqual(export.json()["scope"],"synthetic_local_qa_only")
        for secret in ("do-not-export-secret","private-test-secret","private-refresh"):
            self.assertNotIn(secret,export.text)
        self.assertEqual(self.client.get("/api/browser-qa/observability?days=365").status_code,422)

    def test_details_bounded_but_aggregates_complete(self):
        with fixture_connection(self.path) as c:
            c.executemany("""INSERT INTO browser_qa_sessions(account_id,viewport,started,state,elapsed_ms)
                VALUES(1,'mobile',?,'passed',500)""",[(self.now,)]*105)
        d=self.get()
        self.assertEqual(d["summary"]["attempts"],108)
        self.assertEqual(len(d["sessions"]),100)
        self.assertEqual(d["detail_totals"]["sessions"],108)
        self.assertEqual(d["detail_limit"],100)

    def test_auto_lookup_audit_and_no_resend(self):
        with fixture_connection(self.path) as c:
            c.execute("UPDATE browser_qa_reports SET verified_at=NULL")
            c.execute("UPDATE browser_qa_reports SET verification_state=NULL,auto_state=NULL,auto_attempts=0,attempted=? WHERE schedule_id=1",(self.now-901,))
        with patch("ztin.qa_reconciliation.read_report",return_value=("not_observed",0)) as read, patch("ztin.qa_telemetry.transmit") as send:
            self.assertTrue(self.app.state.browser_qa_reconciliation_tick())
            read.assert_called_once()
            send.assert_not_called()
        d=self.get()
        self.assertEqual(d["receipt_checks"][0]["mode"],"automatic")
        self.assertEqual(d["receipt_checks"][0]["state"],"not_observed")
        self.assertEqual(d["automatic_states"]["waiting"],1)
        self.assertEqual(d["connection"]["health"],"read_succeeded")

    def test_completed_lookup_recorded_not_cached_lookup(self):
        with fixture_connection(self.path) as c:
            c.execute("UPDATE browser_qa_reports SET verification_state=NULL,verified_at=NULL,auto_state=NULL WHERE schedule_id=1")
            c.execute("UPDATE browser_qa_reports SET verified_at=NULL WHERE schedule_id IN (2,3)")
        with patch("ztin.qa_reconciliation.read_report",return_value=("observed",1)) as read:
            for _ in range(2):
                r=self.client.post("/api/browser-qa/schedules/1/verify")
                self.assertEqual(r.status_code,200)
                self.assertEqual(r.json()["state"],"observed")
            read.assert_called_once()
        d=self.get()
        self.assertEqual(d["detail_totals"]["receipt_checks"],2)
        self.assertEqual(d["receipt_checks"][0]["mode"],"manual")
        self.assertEqual(d["receipt_checks"][0]["state"],"observed")


if __name__=="__main__":
    unittest.main()

