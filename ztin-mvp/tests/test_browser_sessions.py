import asyncio
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException
from pydantic import ValidationError
from starlette.requests import Request

from ztin.app import create_app, Registration, SiteInput
from ztin.browser_sessions import BrowserSessionRequest, FIXTURE
from ztin.qa_analytics import QAAnalyticsAuthorization
from ztin.enterprise import SiteProfile


class BrowserSessionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.app = create_app(Path(self.temp.name) / "session.db")
        self.routes = {r.endpoint.__name__:r.endpoint for r in self.app.routes if hasattr(r,"endpoint")}
        for number in (1,2):
            self.call("signup",Registration(name="Owner",email=f"owner{number}@example.org",password="long-password-123"))
        self.request = Request({"type":"http","scheme":"http","server":("127.0.0.1",8001),"headers":[],"path":"/qa-lab"})

    def tearDown(self):
        self.temp.cleanup()

    def call(self, route, *args):
        return asyncio.run(self.routes[route](*args))

    def test_fixed_fixture_only(self):
        self.assertIn("default-src 'none'", FIXTURE)
        self.assertNotIn("http://", FIXTURE)
        self.assertNotIn("https://", FIXTURE)
        with self.assertRaises(ValidationError):
            BrowserSessionRequest(authorized=True,viewport="desktop",url="https://example.org")
        with self.assertRaises(ValidationError):
            BrowserSessionRequest(authorized=True,viewport="invalid")

    def test_run_is_opt_in_local_and_rate_limited(self):
        valid=BrowserSessionRequest(authorized=True,viewport="desktop")
        site=self.call("register",SiteInput(name="Test site",url="https://example.org"),1)
        with patch.dict(os.environ,{"ZTIN_QA_BROWSER_SESSIONS":"0"}):
            with self.assertRaises(HTTPException) as err:self.call("browser_session_run",valid,self.request,1)
            self.assertEqual(err.exception.status_code,503)
        external=Request({"type":"http","scheme":"https","server":("example.org",443),"headers":[],"path":"/qa-lab"})
        cross=Request({"type":"http","scheme":"http","server":("127.0.0.1",8001),"headers":[(b"origin",b"https://example.org")],"path":"/qa-lab"})
        with patch.dict(os.environ,{"ZTIN_QA_BROWSER_SESSIONS":"1"}),patch("ztin.browser_sessions.run_fixture",return_value=("passed",120,{"interaction":True})) as runner:
            for req in (external,cross):
                with self.assertRaises(HTTPException):self.call("browser_session_run",valid,req,1)
            with self.assertRaises(HTTPException):self.call("browser_session_run",BrowserSessionRequest(authorized=False,viewport="desktop"),self.request,1)
            result=self.call("browser_session_run",valid,self.request,1)
            self.assertEqual(result["state"],"passed")
            runner.assert_called_once_with("desktop")
            self.assertEqual(self.call("browser_sessions",self.request,1)["sessions"][0]["checks"],{"interaction":True})
            self.assertEqual(self.call("browser_sessions",self.request,2)["sessions"],[])
            with self.assertRaises(HTTPException) as limited:self.call("browser_session_run",valid,self.request,2)
            self.assertEqual(limited.exception.status_code,429)
            self.assertEqual(self.call("metrics",site["id"],1),[])

    def test_ga4_page_view_explicitly_enabled_and_shared_throttle(self):
        config={"ZTIN_QA_GA4_ENABLED":"1","ZTIN_QA_GA4_ACCOUNT_ID":"1","ZTIN_QA_GA4_PROPERTY_ID":"123456","ZTIN_QA_GA4_MEASUREMENT_ID":"G-TEST12345","ZTIN_QA_GA4_PAGEVIEW_ENABLED":"0"}
        request=QAAnalyticsAuthorization(authorized=True,property_id="123456",measurement_id="G-TEST12345",mode="page_view")
        with patch.dict(os.environ,config):
            with self.assertRaises(HTTPException) as blocked:self.call("qa_analytics_authorize",request,self.request,1)
            self.assertEqual(blocked.exception.status_code,403)
        with patch.dict(os.environ,{**config,"ZTIN_QA_GA4_PAGEVIEW_ENABLED":"1"}):
            self.assertTrue(json.loads(self.call("qa_analytics_status",self.request,1).body)["page_view_enabled"])
            approval=json.loads(self.call("qa_analytics_authorize",request,self.request,1).body)
            self.assertEqual(approval["mode"],"page_view")
            diagnostic=QAAnalyticsAuthorization(authorized=True,property_id="123456",measurement_id="G-TEST12345")
            with self.assertRaises(HTTPException) as limited:self.call("qa_analytics_authorize",diagnostic,self.request,1)
            self.assertEqual(limited.exception.status_code,429)
            site=self.call("register",SiteInput(name="Production",url="https://example.org"),1)
            self.call("site_profile",site["id"],SiteProfile(ga4_property="123456"),1)
            with self.assertRaises(HTTPException) as blocked:self.call("qa_analytics_authorize",request,self.request,1)
            self.assertEqual(blocked.exception.status_code,403)
            self.assertEqual(self.call("metrics",site["id"],1),[])
