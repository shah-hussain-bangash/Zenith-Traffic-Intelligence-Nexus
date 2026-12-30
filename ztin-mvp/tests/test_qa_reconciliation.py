import asyncio
import json
import os
import sqlite3
from fixture_db import fixture_connection
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException
from starlette.requests import Request
from ztin.app import create_app, Registration, SiteInput
from ztin.browser_sessions import ScheduleRequest
from ztin.enterprise import SiteProfile
from ztin import qa_reconciliation as recon
from tools.connect_google import SCOPES, make_authorization, exchange_code
from urllib.parse import parse_qs, urlsplit
from io import BytesIO


class ReconciliationTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)/"test.db"
        self.app=create_app(self.path)
        for n in (1,2):
            self.call("signup",Registration(name="QA",email=f"qa{n}@example.org",password="test-password-123"))
        self.request=Request({"type":"http","scheme":"http","server":("127.0.0.1",8001),"headers":[],"path":"/qa-lab"})
        env=patch.dict(os.environ,{"ZTIN_QA_BROWSER_SESSIONS":"1","ZTIN_QA_BROWSER_SCHEDULER":"1",
            "ZTIN_QA_GA4_ENABLED":"1","ZTIN_QA_GA4_ACCOUNT_ID":"1","ZTIN_QA_GA4_PROPERTY_ID":"123456",
            "ZTIN_QA_GA4_MEASUREMENT_ID":"G-TEST1234","ZTIN_QA_GA4_TELEMETRY":"1","ZTIN_QA_GA4_API_SECRET":"synthetic_test_secret",
            "ZTIN_QA_GA4_AUTO_RECONCILE":"0","ZTIN_QA_GA4_READ_ENABLED":"1","ZTIN_QA_GA4_READ_CLIENT_ID":"test-client",
            "ZTIN_QA_GA4_READ_CLIENT_SECRET":"test-read-secret","ZTIN_QA_GA4_READ_REFRESH_TOKEN":"test-refresh"})
        env.start();self.addCleanup(env.stop)
        clock=patch("ztin.qa_reconciliation.time.time",return_value=2000000000);self.clock=clock.start();self.addCleanup(clock.stop)
        browser=patch("ztin.browser_sessions.run_fixture",return_value=("passed",100,{"interaction":True}))
        browser.start();self.addCleanup(browser.stop)
        self.sender=patch("ztin.qa_telemetry.transmit",return_value="http_accepted")
        self.send=self.sender.start();self.addCleanup(self.sender.stop)

    def call(self,name,*args):
        endpoint=next(r.endpoint for r in self.app.routes if getattr(getattr(r,"endpoint",None),"__name__",None)==name)
        return asyncio.run(endpoint(*args))

    def create_report(self):
        job=self.call("browser_qa_schedule_create",ScheduleRequest(authorized=True,viewport="desktop",interval_minutes=5,max_runs=1,
            report_qa=True,qa_property_id="123456",qa_measurement_id="G-TEST1234"),self.request,1)
        self.app.state.browser_qa_tick();self.app.state.browser_qa_telemetry_tick()
        return job["id"]

    def verify(self,job,user=1):
        return self.call("browser_qa_report_verify",job,self.request,user)

    def test_observed_reference_and_no_resend(self):
        job=self.create_report()
        payload=self.send.call_args.args[2]
        ref=payload["events"][0]["params"]["qa_report_id"]
        self.assertRegex(ref,r"^[a-f0-9]{32}$")
        self.assertNotIn("debug_mode",payload["events"][0]["params"])
        with patch("ztin.qa_reconciliation.read_report",side_effect=[("not_observed",0),("observed",1)]) as read:
            self.assertEqual(self.verify(job)["state"],"not_observed")
            with self.assertRaises(HTTPException) as err:self.verify(job)
            self.assertEqual(err.exception.status_code,429)
            self.clock.return_value+=60
            self.assertEqual(self.verify(job)["state"],"observed")
            self.assertEqual(self.verify(job)["state"],"observed")
            self.assertEqual(read.call_count,2)
            self.assertEqual(read.call_args.args[:2],("123456",ref))
        self.send.assert_called_once()
        result=self.call("browser_qa_schedules",self.request,1)
        self.assertEqual(result["schedules"][0]["telemetry_state"],"http_accepted")
        self.assertEqual(result["schedules"][0]["verification_state"],"observed")
        self.assertNotIn("test-read-secret",json.dumps(result))

    def test_legacy_reconciliation_is_aggregate_and_scoped(self):
        job=self.create_report()
        with fixture_connection(self.path) as db:
            db.execute("UPDATE browser_qa_reports SET report_ref=NULL WHERE schedule_id=?",(job,))
        with patch("ztin.qa_reconciliation.read_report",return_value=("aggregate_observed",2)) as read:
            with self.assertRaises(HTTPException):self.verify(job,2)
            with patch.dict(os.environ,{"ZTIN_QA_GA4_READ_ENABLED":"0"}):
                with self.assertRaises(HTTPException):self.verify(job)
            self.assertEqual(self.verify(job)["state"],"aggregate_observed")
            self.assertIsNone(read.call_args.args[1])
        self.clock.return_value+=60
        site=self.call("register",SiteInput(name="Production",url="https://example.org"),1)
        self.call("site_profile",site["id"],SiteProfile(ga4_property="123456"),1)
        with self.assertRaises(HTTPException):self.verify(job)

    def report(self,job):
        with fixture_connection(self.path) as db:
            db.row_factory=sqlite3.Row
            return dict(db.execute("SELECT * FROM browser_qa_reports WHERE schedule_id=?",(job,)).fetchone())

    def test_auto_delayed_retry_and_confirmation(self):
        job=self.create_report()
        tick=self.app.state.browser_qa_reconciliation_tick
        with patch("ztin.qa_reconciliation.read_report",side_effect=[("not_observed",0),("observed",1)]) as read:
            self.clock.return_value+=recon.INITIAL_DELAY
            self.assertFalse(tick()) # default off
            with patch.dict(os.environ,{"ZTIN_QA_GA4_AUTO_RECONCILE":"1"}):
                self.clock.return_value-=1
                self.assertFalse(tick())
                self.clock.return_value+=1
                self.assertTrue(tick())
                first=self.report(job)
                self.assertEqual((first["auto_state"],first["auto_attempts"]),("waiting",1))
                self.assertEqual(first["auto_next_at"],self.clock.return_value+3600)
                self.assertFalse(tick())
                with self.assertRaises(HTTPException) as err:self.verify(job)
                self.assertEqual(err.exception.status_code,429)
                self.clock.return_value=first["auto_next_at"]
                # Reopening the app preserves the budget and next check.
                self.app=create_app(self.path)
                tick=self.app.state.browser_qa_reconciliation_tick
                self.assertTrue(tick())
                self.assertEqual(self.report(job)["auto_state"],"observed")
                self.assertEqual(self.report(job)["auto_attempts"],2)
                self.clock.return_value+=86400
                self.assertFalse(tick())
                self.assertEqual(read.call_count,2)
                self.assertEqual(read.call_args.args[1],first["report_ref"])
                listing=self.call("browser_qa_schedules",self.request,1)
                self.assertTrue(listing["auto_reconciliation_enabled"])
                self.assertEqual(listing["schedules"][0]["auto_state"],"observed")
        self.send.assert_called_once()

    def test_auto_exhaustion_and_manual_still_available(self):
        job=self.create_report()
        tick=self.app.state.browser_qa_reconciliation_tick
        self.clock.return_value+=recon.INITIAL_DELAY
        with patch.dict(os.environ,{"ZTIN_QA_GA4_AUTO_RECONCILE":"1"}), patch(
            "ztin.qa_reconciliation.read_report",return_value=("not_observed",0)) as read:
            for attempt in range(recon.MAX_AUTO_ATTEMPTS):
                self.assertTrue(tick())
                row=self.report(job)
                self.assertEqual(row["auto_attempts"],attempt+1)
                if row["auto_next_at"]:
                    self.clock.return_value=row["auto_next_at"]
            self.assertEqual(row["auto_state"],"exhausted")
            self.assertIsNone(row["auto_next_at"])
            self.clock.return_value+=3600
            self.assertFalse(tick())
            self.assertEqual(read.call_count,recon.MAX_AUTO_ATTEMPTS)
            read.return_value=("duplicate_observed",2)
            self.assertEqual(self.verify(job)["state"],"duplicate_observed")
            self.assertEqual(self.report(job)["auto_state"],"duplicate_observed")
        self.send.assert_called_once()

    def test_auto_destination_disabled_legacy_and_permanent_error(self):
        job=self.create_report()
        tick=self.app.state.browser_qa_reconciliation_tick
        self.clock.return_value+=recon.INITIAL_DELAY
        ref=self.report(job)["report_ref"]
        with patch.dict(os.environ,{"ZTIN_QA_GA4_AUTO_RECONCILE":"1"}), patch(
            "ztin.qa_reconciliation.read_report",return_value=("report_access_denied",None)) as read:
            with patch.dict(os.environ,{"ZTIN_QA_GA4_READ_ENABLED":"0"}):
                self.assertFalse(tick())
            with fixture_connection(self.path) as db:
                db.execute("UPDATE browser_qa_reports SET report_ref=NULL")
            self.assertFalse(tick())
            with fixture_connection(self.path) as db:
                db.execute("UPDATE browser_qa_reports SET report_ref=?",(ref,))
                db.execute("UPDATE accounts SET disabled=1 WHERE id=1")
            self.assertFalse(tick())
            with fixture_connection(self.path) as db:
                db.execute("UPDATE accounts SET disabled=0 WHERE id=1")
            self.assertTrue(tick())
            self.assertEqual(self.report(job)["auto_state"],"blocked")
            self.clock.return_value+=86400
            self.assertFalse(tick())
            self.assertEqual(read.call_count,1)
            with fixture_connection(self.path) as db:
                db.execute("UPDATE browser_qa_reports SET auto_state=NULL")
            with patch.dict(os.environ,{"ZTIN_QA_GA4_PROPERTY_ID":"654321"}):
                self.assertFalse(tick())
            self.assertEqual(self.report(job)["auto_state"],"blocked")
            self.assertEqual(read.call_count,1)
        self.send.assert_called_once()

    def test_interrupted_auto_claim_and_expiration(self):
        job=self.create_report()
        tick=self.app.state.browser_qa_reconciliation_tick
        self.clock.return_value+=recon.INITIAL_DELAY
        stamp=self.clock.return_value
        with fixture_connection(self.path) as db:
            db.execute("""UPDATE browser_qa_reports SET auto_state='checking',auto_attempts=1,
                auto_next_at=?,verification_state='checking',verified_at=?""",(stamp+3600,stamp))
        with patch.dict(os.environ,{"ZTIN_QA_GA4_AUTO_RECONCILE":"1"}), patch(
            "ztin.qa_reconciliation.read_report",return_value=("not_observed",0)) as read:
            self.clock.return_value+=60
            self.assertFalse(tick())
            with self.assertRaises(HTTPException) as err:self.verify(job)
            self.assertEqual(err.exception.status_code,429)
            self.clock.return_value=stamp+recon.LEASE
            self.assertFalse(tick())
            self.assertEqual(self.report(job)["auto_state"],"waiting")
            self.clock.return_value=stamp+3600
            self.assertTrue(tick())
            self.assertEqual(self.report(job)["auto_attempts"],2)
            self.clock.return_value=2000000000+recon.WINDOW+1
            self.assertFalse(tick())
            self.assertEqual(self.report(job)["auto_state"],"expired")
            read.assert_called_once()
        self.send.assert_called_once()

    def test_fixed_data_api_and_exact_matching(self):
        ref="a"*32;token={"access_token":"fake","scope":recon.SCOPE}
        report={"rowCount":1,"rows":[{"dimensionValues":[{"value":recon.EVENT},{"value":ref}],"metricValues":[{"value":"1"}]}]}
        with patch("ztin.qa_reconciliation._json_request",side_effect=[(200,token),(200,report)]) as transport:
            self.assertEqual(recon.read_report("123456",ref,2000000000),("observed",1))
            host,path,body,headers=transport.call_args.args
            self.assertEqual((host,path),("analyticsdata.googleapis.com","/v1beta/properties/123456:runReport"))
            self.assertIn(ref,body);self.assertIn("customEvent:qa_report_id",body)
            self.assertNotIn("session",body)
        with patch("ztin.qa_reconciliation._json_request",side_effect=[(200,token),(400,{})]):
            self.assertEqual(recon.read_report("123456",ref,2000000000),("check_custom_dimension",None))
        with patch("ztin.qa_reconciliation._json_request",side_effect=[(200,token),(200,{"rows":[]})]):
            self.assertEqual(recon.read_report("123456",ref,2000000000),("not_observed",0))
        with patch("ztin.qa_reconciliation._json_request",return_value=(200,{"access_token":"fake","scope":"unrelated"})):
            self.assertEqual(recon.read_report("123456",ref,2000000000),("oauth_scope_mismatch",None))

    def test_qa_oauth_single_scope(self):
        scope=(SCOPES[0],)
        query=parse_qs(urlsplit(make_authorization("test.apps.googleusercontent.com","state","verifier",scope)).query)
        self.assertEqual(query["scope"],[SCOPES[0]])
        with patch("tools.connect_google.urlopen",return_value=BytesIO(json.dumps({"scope":SCOPES[0],"refresh_token":"qa-refresh"}).encode())):
            self.assertEqual(exchange_code("code","client","secret","verifier",scopes=scope),"qa-refresh")


if __name__=="__main__":
    unittest.main()

