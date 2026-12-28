import asyncio
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException
from starlette.requests import Request
from ztin.app import create_app,Registration,SiteInput
from ztin.browser_sessions import ScheduleRequest,ScheduleAction
from ztin.enterprise import SiteProfile
from ztin import qa_telemetry


REAL_TRANSMIT=qa_telemetry.transmit


class TelemetryTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.app=create_app(Path(tmp.name)/"test.db")
        self.call("signup",Registration(name="QA",email="qa@example.org",password="test-password-123"))
        self.request=Request({"type":"http","scheme":"http","server":("127.0.0.1",8001),"headers":[],"path":"/qa-lab"})
        config={"ZTIN_QA_BROWSER_SESSIONS":"1","ZTIN_QA_BROWSER_SCHEDULER":"1",
                "ZTIN_QA_BROWSER_FAST_TEST":"0","ZTIN_QA_GA4_ENABLED":"1","ZTIN_QA_GA4_ACCOUNT_ID":"1",
                "ZTIN_QA_GA4_PROPERTY_ID":"123456","ZTIN_QA_GA4_MEASUREMENT_ID":"G-TEST1234",
                "ZTIN_QA_GA4_TELEMETRY":"1","ZTIN_QA_GA4_API_SECRET":"synthetic_test_secret"}
        env=patch.dict(os.environ,config);env.start();self.addCleanup(env.stop)
        clock=patch("ztin.qa_telemetry.time.time",return_value=2000000000);self.clock=clock.start();self.addCleanup(clock.stop)
        runner=patch("ztin.browser_sessions.run_fixture",return_value=("passed",150,{"interaction":True}))
        runner.start();self.addCleanup(runner.stop)
        transport=patch("ztin.qa_telemetry.transmit",return_value="http_accepted")
        self.transport=transport.start();self.addCleanup(transport.stop)

    def call(self,name,*args):
        route=next(r.endpoint for r in self.app.routes if getattr(getattr(r,"endpoint",None),"__name__",None)==name)
        return asyncio.run(route(*args))

    def create(self,report=True,**kwargs):
        params={"authorized":True,"viewport":"mobile","interval_minutes":5,"max_runs":1,"report_qa":report}
        if report:params.update(qa_property_id="123456",qa_measurement_id="G-TEST1234")
        params.update(kwargs)
        return self.call("browser_qa_schedule_create",ScheduleRequest(**params),self.request,1)

    def status(self):
        return self.call("browser_qa_schedules",self.request,1)

    def test_one_grounded_summary_after_completion(self):
        job=self.create(max_runs=2)
        self.assertFalse(self.app.state.browser_qa_telemetry_tick())
        self.assertTrue(self.app.state.browser_qa_tick())
        self.assertFalse(self.app.state.browser_qa_telemetry_tick())
        self.clock.return_value+=300
        with patch("ztin.browser_sessions.run_fixture",return_value=("failed",250,{"interaction":False})):
            self.assertTrue(self.app.state.browser_qa_tick())
        self.assertTrue(self.app.state.browser_qa_telemetry_tick())
        self.assertFalse(self.app.state.browser_qa_telemetry_tick())
        self.transport.assert_called_once()
        measurement,secret,payload=self.transport.call_args.args
        self.assertEqual(measurement,"G-TEST1234")
        self.assertEqual(payload["events"][0]["name"],"ztin_qa_schedule_result")
        params=payload["events"][0]["params"]
        self.assertEqual((params["qa_attempts"],params["qa_passed"],params["qa_failed"],params["qa_average_ms"]),(2,1,1,200))
        self.assertEqual(params["qa_scope"],"synthetic_offline")
        for forbidden in ("page_view","session_id","engagement_time_msec","user_id","page_location"):
            self.assertNotIn(forbidden,json.dumps(payload))
        status=self.status()
        self.assertEqual(status["schedules"][0]["telemetry_state"],"http_accepted")
        self.assertNotIn(secret,json.dumps(status))
        self.clock.return_value+=300
        self.create()
        self.assertTrue(self.app.state.browser_qa_tick())
        self.assertTrue(self.app.state.browser_qa_telemetry_tick())
        self.assertEqual(self.transport.call_args.args[2]["client_id"],payload["client_id"])

    def test_no_consent_or_changed_or_production_destination(self):
        self.create(report=False)
        self.app.state.browser_qa_tick()
        self.assertFalse(self.app.state.browser_qa_telemetry_tick())
        self.clock.return_value+=300
        with self.assertRaises(HTTPException):self.create(qa_measurement_id="G-OTHER123")
        with patch.dict(os.environ,{"ZTIN_QA_GA4_TELEMETRY":"0"}):
            with self.assertRaises(HTTPException):self.create()
        self.create()
        self.app.state.browser_qa_tick()
        site=self.call("register",SiteInput(name="Production",url="https://example.org"),1)
        self.call("site_profile",site["id"],SiteProfile(ga4_property="123456"),1)
        self.assertFalse(self.app.state.browser_qa_telemetry_tick())
        self.assertEqual(self.status()["schedules"][0]["telemetry_state"],"blocked")
        self.transport.assert_not_called()

    def test_stop_and_unknown_delivery_no_retry(self):
        job=self.create()
        self.call("browser_qa_schedule_control",job["id"],ScheduleAction(action="stop"),self.request,1)
        self.assertFalse(self.app.state.browser_qa_telemetry_tick())
        self.assertEqual(self.status()["schedules"][0]["telemetry_state"],"cancelled")
        self.create()
        self.app.state.browser_qa_tick()
        self.transport.return_value="delivery_unknown"
        self.assertTrue(self.app.state.browser_qa_telemetry_tick())
        self.clock.return_value+=600
        self.assertFalse(self.app.state.browser_qa_telemetry_tick())
        self.transport.assert_called_once()

    def test_report_rate_limit_and_freshness(self):
        for _ in range(4):
            self.create()
            self.assertTrue(self.app.state.browser_qa_tick())
            self.assertTrue(self.app.state.browser_qa_telemetry_tick())
            self.clock.return_value+=300
        self.create()
        self.assertTrue(self.app.state.browser_qa_tick())
        self.assertFalse(self.app.state.browser_qa_telemetry_tick())
        self.clock.return_value+=900
        self.assertFalse(self.app.state.browser_qa_telemetry_tick())
        self.assertEqual(self.status()["schedules"][0]["telemetry_state"],"expired")
        self.assertEqual(self.transport.call_count,4)

    def test_validation_precedes_submission(self):
        payload={"client_id":"1.2","events":[{"name":"ztin_qa_schedule_result","params":{"qa_scope":"synthetic_offline"}}]}
        with patch("ztin.qa_telemetry._post",side_effect=[(200,b'{"validationMessages":[]}'),(204,b"")]) as post:
            self.assertEqual(REAL_TRANSMIT("G-TEST1234","fake_secret",payload),"http_accepted")
            self.assertEqual([c.args[0] for c in post.call_args_list],["/debug/mp/collect","/mp/collect"])
            self.assertNotIn("validation_behavior",post.call_args.args[3])
        with patch("ztin.qa_telemetry._post",return_value=(200,b'{"validationMessages":[{"description":"invalid"}]}')) as post:
            self.assertEqual(REAL_TRANSMIT("G-TEST1234","fake_secret",payload),"validation_failed")
            post.assert_called_once()


if __name__=="__main__":
    unittest.main()
