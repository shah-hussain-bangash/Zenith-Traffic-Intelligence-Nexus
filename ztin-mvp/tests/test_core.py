"""Direct route/business workflow tests, without sockets or ASGI test threads."""
import tempfile
import unittest
import json
from pathlib import Path

from fastapi import HTTPException
from pydantic import ValidationError
from starlette.requests import Request
from ztin.app import create_app, SiteInput, MetricInput, Decision, Registration, Credentials, Recovery, CampaignInput, CampaignStatus, AccountStatus


class CoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.app = create_app(Path(self.tmp.name) / "test.db")
        self.route = {r.endpoint.__name__: r.endpoint for r in self.app.routes if hasattr(r, "endpoint")}
        self.call('signup', Registration(name='Owner', email='owner@example.org', password='long-password-123'))

    def tearDown(self):
        self.tmp.cleanup()

    def call(self, name, *args):
        coro = self.route[name](*args)
        try:
            coro.send(None)
        except StopIteration as stop:
            return stop.value
        finally:
            coro.close()
        self.fail("Unexpected async suspension in local core route")

    def test_demo_to_export(self):
        s = self.call("demo",1)
        self.assertEqual(s["id"], self.call("demo",1)["id"])
        self.assertEqual({m["kind"] for m in self.call("metrics", s["id"],1)}, {"observed", "estimate", "synthetic"})
        ops = self.call("analyze", s["id"],1)
        self.assertEqual(len(ops), 2)
        self.assertEqual(len(self.call("analyze", s["id"],1)), 2)
        op = ops[0]
        with self.assertRaises(HTTPException):
            self.call("export_plan", op["id"],1)
        with self.assertRaises(HTTPException):
            self.call("decide", op["id"], Decision(decision="approve", expected_hash="0"*64),1)
        self.call("decide", op["id"], Decision(decision="approve", expected_hash=op["hash"]),1)
        self.assertIn(b"not published", self.call("export_plan", op["id"],1).body)
        with self.assertRaises(HTTPException):
            self.call("decide", op["id"], Decision(decision="reject", expected_hash=op["hash"]),1)

    def test_registry_and_metric_validation(self):
        s = self.call("register", SiteInput(name="Test site", url="https://example.org"),1)
        payload = dict(site_id=s["id"], source="GA4", metric="sessions", value=20, start="2026-12-01", end="2026-12-02", evidence="Manual sample")
        self.assertEqual(self.call("import_metric", MetricInput(**payload),1)["kind"], "observed")
        with self.assertRaises(HTTPException):
            self.call("import_metric", MetricInput(**payload),1)
        with self.assertRaises(ValidationError):
            MetricInput(**{**payload, "source":"Ahrefs"})
        with self.assertRaises(ValidationError):
            MetricInput(**{**payload, "start":"2026-12-03"})
        with self.assertRaises(ValidationError):
            SiteInput(name="Bad", url="https://user:secret@example.org")

    def test_activity_and_assets(self):
        self.assertEqual(self.call("health")["status"], "ok")
        self.assertIn(b"Zenith Traffic Intelligence Nexus", self.call("landing").body)
        self.assertIn(b"fetch", self.call("static_file", "app.js").body)
        self.assertIn(b"growth-studio.jpg", self.call("landing").body)
        for asset in ("hero-city.jpg", "growth-studio.jpg"):
            response = self.call("static_file", asset)
            self.assertEqual(response.headers["content-type"], "image/jpeg")
            self.assertTrue(response.body.startswith(bytes.fromhex("ffd8ff")))
        with self.assertRaises(HTTPException):
            self.call("static_file", "unlisted.jpg")
        self.call("demo",1)
        self.assertEqual(self.call("activity",1)[0]["action"], "demo.loaded")

    def test_account_session_recovery_and_isolation(self):
        request=lambda cookie="": Request({"type":"http","headers":[(b"cookie",cookie.encode())]})
        self.assertEqual(self.call("portal",request()).status_code,303)
        response=self.call("signup",Registration(name="Other",email="other@example.org",password="another-password-123"))
        code=json.loads(response.body)["recovery_code"]
        cookie=response.headers["set-cookie"].split(";",1)[0]
        self.assertIn("httponly",response.headers["set-cookie"].lower())
        self.assertEqual(self.call("portal",request(cookie)).status_code,200)
        owned=self.call("register",SiteInput(name="Owner site",url="https://example.org"),1)
        self.assertEqual(self.call("sites",2),[])
        with self.assertRaises(HTTPException):
            self.call("metrics",owned["id"],2)
        recovered=self.call("recover",Recovery(email="other@example.org",password="changed-password-123",recovery_code=code))
        self.assertEqual(self.call("portal",request(cookie)).status_code,303)
        self.assertNotEqual(json.loads(recovered.body)["recovery_code"],code)
        with self.assertRaises(HTTPException):
            self.call("recover",Recovery(email="other@example.org",password="changed-password-123",recovery_code=code))
        with self.assertRaises(HTTPException):
            self.call("login",Credentials(email="other@example.org",password="another-password-123"))
        self.call("login",Credentials(email="other@example.org",password="changed-password-123"))

    def test_campaign_reports_and_admin(self):
        self.call("signup",Registration(name="Member",email="member@example.org",password="member-password-123"))
        owned=self.call("register",SiteInput(name="Owner site",url="https://example.org"),1)
        item=CampaignInput(site_id=owned["id"],name="SEO plan",channel="Organic search",objective="Improve useful pages",start="2026-12-25",end="2027-01-01")
        with self.assertRaises(HTTPException):self.call("create_campaign",item,2)
        campaign=self.call("create_campaign",item,1)
        with self.assertRaises(HTTPException):self.call("campaign_status",campaign["id"],CampaignStatus(status="completed"),1)
        self.call("campaign_status",campaign["id"],CampaignStatus(status="in_progress"),1)
        self.call("campaign_status",campaign["id"],CampaignStatus(status="paused"),1)
        self.assertEqual(json.loads(self.call("report",owned["id"],1).body)["campaign_plans"][0]["status"],"paused")
        with self.assertRaises(HTTPException):self.call("report",owned["id"],2)
        with self.assertRaises(HTTPException):self.call("admin_accounts",2)
        self.assertEqual(len(self.call("admin_accounts",1)),2)
        self.call("admin_status",2,AccountStatus(disabled=True),1)
        with self.assertRaises(HTTPException):self.call("login",Credentials(email="member@example.org",password="member-password-123"))
        with self.assertRaises(HTTPException):self.call("admin_status",1,AccountStatus(disabled=True),1)


if __name__ == "__main__":
    unittest.main()


