"""Direct route/business workflow tests, without sockets or ASGI test threads."""
import tempfile
import unittest
import json
from pathlib import Path

from fastapi import HTTPException
from pydantic import ValidationError
from starlette.requests import Request
from ztin.app import create_app, SiteInput, MetricInput, Decision, Registration, Credentials, Recovery, CampaignInput, CampaignStatus, AccountStatus
from ztin.enterprise import BulkSites, SiteProfile, AudienceImport, TicketInput, KeyInput
from datetime import date
import time
import httpx
from unittest.mock import patch
from ztin.providers import PullInput, request_report
from ztin.security import SecurityPassword, ConfirmMFA, Code, totp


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

    def test_enterprise_portfolio_audience_and_key(self):
        self.call("signup",Registration(name="Other",email="other@example.org",password="other-password-123"))
        batch=BulkSites(csv_text="name,url\nOne,https://one.example.org\nTwo,https://two.example.org\n")
        self.assertEqual(self.call("bulk_sites",batch,1)["added"],2)
        self.assertEqual(self.call("bulk_sites",batch,1)["duplicates"],2)
        s=self.call("portfolio",1)[0]
        self.call("site_profile",s["id"],SiteProfile(client="Zenith",ga4_property="123456"),1)
        self.assertEqual(self.call("portfolio",1)[0]["client"],"Zenith")
        with self.assertRaises(HTTPException): self.call("site_profile",s["id"],SiteProfile(client="Other"),2)
        item=AudienceImport(site_id=s["id"],csv_text="date,segment,value\n2026-12-01,all,40\n2026-12-02,all,60",evidence="Authorized sample export",source="GA4",metric="sessions",dimension="daily")
        self.assertEqual(self.call("audience_import",item,1)["added"],2)
        self.assertEqual(self.call("audience_import",item,1)["duplicates"],2)
        with self.assertRaises(HTTPException): self.call("audience_import",item,2)
        result=self.call("audience",s["id"],"GA4","sessions","daily",date(2026,12,1),date(2026,12,1),1)
        self.assertEqual(result["rows"][0]["value"],40)
        self.assertEqual(len(result["rows"]),1)
        self.assertIn(b"Authorized sample export",self.call("audience_csv",s["id"],"GA4","sessions","daily",date(2026,12,1),date(2026,12,31),1).body)
        self.call("import_metric",MetricInput(site_id=s["id"],source="GA4",metric="sessions",value=100,start="2026-12-01",end="2026-12-02",evidence="Imported report"),1)
        key=self.call("create_key",KeyInput(site_id=s["id"],name="Test"),1)
        self.assertNotIn("token",self.call("keys",1)[0])
        self.assertEqual(self.call("key_observations","Bearer "+key["token"])["observations"][0]["value"],100)
        self.call("revoke_key",key["id"],1)
        with self.assertRaises(HTTPException): self.call("key_observations","Bearer "+key["token"])
        demo=self.call("demo",1)
        data=self.call("audience",demo["id"],"GA4","sessions","daily",date(2026,12,1),date(2026,12,31),1)
        self.assertTrue(data["demo"])
        self.assertEqual(sum(r["value"] for r in data["rows"]),920)

    def test_enterprise_campaign_support_and_usage(self):
        s=self.call("register",SiteInput(name="Test",url="https://example.org"),1)
        c=self.call("create_campaign",CampaignInput(site_id=s["id"],name="Newsletter",channel="Opt-in email",objective="Reach subscribed readers",start="2026-12-25",end="2026-12-31",budget=250,audience="Subscribers",target=100,utm_source="newsletter",utm_medium="email",utm_campaign="winter"),1)
        plan=self.call("campaigns",1)[0]
        self.assertEqual(plan["budget"],250)
        self.assertIn("utm_campaign=winter",plan["utm_url"])
        t=self.call("create_ticket",TicketInput(subject="Import help",message="Need help importing a report"),1)
        self.assertEqual(self.call("usage",1)["tickets"],1)
        self.call("close_ticket",t["id"],1)
        self.assertEqual(self.call("usage",1)["tickets"],0)
        self.assertFalse(self.call("usage",1)["billing_enabled"])

    def test_read_only_provider_adapters(self):
        fixture={"GA4":{"rows":[{"metricValues":[{"value":"120"}]}]},
                 "Search Console":{"rows":[{"clicks":30,"impressions":700}]},
                 "Ahrefs":{"metrics":{"org_traffic":55}},
                 "Similarweb":{"meta":{"status":"Success"},"visits":[{"date":"2026-11-01","visits":400.5}]}}
        for name,expected in [("GA4",120),("Search Console",30),("Ahrefs",55),("Similarweb",400.5)]:
            seen=[]
            def fixture_handler(request):
                seen.append(request)
                return httpx.Response(200,json=fixture[name])
            start="2026-11-30" if name=="Ahrefs" else "2026-11-01"
            item=PullInput(site_id=1,provider=name,start=start,end="2026-11-30",credential="test-token-not-real",authorized=True)
            with httpx.Client(transport=httpx.MockTransport(fixture_handler)) as client:
                rows=request_report(client,item,"https://example.org",{"ga4_property":"123","search_property":"sc-domain:example.org"})
            self.assertEqual(rows[0][2],expected)
            self.assertNotIn("test-token-not-real",str(rows))
            self.assertEqual(len(seen),1)
            self.assertEqual(rows[0][1],"estimate" if name in {"Ahrefs","Similarweb"} else "observed")
        with httpx.Client(transport=httpx.MockTransport(lambda r:httpx.Response(401))) as client:
            with self.assertRaises(HTTPException) as exc:request_report(client,item,"https://example.org",{})
            self.assertEqual(exc.exception.status_code,403)

    def test_optional_security_flows(self):
        self.assertFalse(self.call("security_status",1)["mfa_enabled"])
        with patch("ztin.security.send_email") as mail:
            self.call("email_send",1)
            code=mail.call_args.args[1]
        self.call("email_verify",Code(code=code),1)
        self.assertTrue(self.call("security_status",1)["email_verified"])
        self.assertFalse(self.call("security_status",1)["mfa_enabled"])
        pw="long-password-123"
        key=self.call("mfa_setup",SecurityPassword(password=pw),1)["secret"]
        step=int(time.time())//30
        self.call("mfa_confirm",ConfirmMFA(password=pw,code=totp(key,step)),1)
        self.assertTrue(self.call("security_status",1)["mfa_enabled"])
        with self.assertRaises(HTTPException):self.call("login",Credentials(email="owner@example.org",password=pw))
        otp=totp(key,step+1)
        self.call("login",Credentials(email="owner@example.org",password=pw,otp=otp))
        with self.assertRaises(HTTPException):self.call("login",Credentials(email="owner@example.org",password=pw,otp=otp))


if __name__ == "__main__":
    unittest.main()


