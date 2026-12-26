"""Direct route/business workflow tests, without sockets or ASGI test threads."""
import tempfile
import unittest
import json
import re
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
from ztin.advanced import AdvancedInput, ga4_snapshot, validate_window, METRICS, BREAKDOWNS, QUALITY_METRICS, QUALITY_GROUPS, RealtimeInput, ga4_realtime, seo_snapshot
from ztin.security import SecurityPassword, ConfirmMFA, Code, totp
from ztin.agency import Invite, Join, AgencyPlan, Review
from ztin.sync import ScheduleInput, StoredGooglePull, google_pull_period, period
from ztin.growth import GrowRequest, GrowthReview, llm_plan
from ztin.billing import signed_event
import hashlib
import hmac
import os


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

    def test_dedicated_qa_analytics_lab(self):
        from ztin.qa_analytics import QAAnalyticsAuthorization
        request = Request({"type":"http","scheme":"http","server":("127.0.0.1",8001),"headers":[],"path":"/qa-lab"})
        external = Request({"type":"http","scheme":"https","server":("example.org",443),"headers":[],"path":"/qa-lab"})
        config = {"ZTIN_QA_GA4_ENABLED":"1","ZTIN_QA_GA4_ACCOUNT_ID":"1","ZTIN_QA_GA4_PROPERTY_ID":"123456789","ZTIN_QA_GA4_MEASUREMENT_ID":"G-TEST123456"}
        authorize = QAAnalyticsAuthorization(authorized=True, property_id="123456789", measurement_id="G-TEST123456")
        with patch.dict(os.environ,config):
            status = json.loads(self.call("qa_analytics_status",request,1).body)
            self.assertTrue(status["enabled"])
            self.assertFalse(json.loads(self.call("qa_analytics_status",request,2).body)["enabled"])
            with self.assertRaises(HTTPException):
                self.call("qa_analytics_status",external,1)
            with self.assertRaises(HTTPException):
                self.call("qa_analytics_authorize",QAAnalyticsAuthorization(authorized=False,property_id=authorize.property_id,measurement_id=authorize.measurement_id),request,1)
            with self.assertRaises(HTTPException):
                self.call("qa_analytics_authorize",QAAnalyticsAuthorization(authorized=True,property_id="123",measurement_id=authorize.measurement_id),request,1)
            html=self.call("qa_lab",request,1)
            self.assertNotIn(b"googletagmanager.com",html.body)
            self.assertIn(b"qa-lab.js",html.body)
            self.assertIn(b"send_page_view:false",self.call("static_file","qa-lab.js").body)
            self.assertTrue(json.loads(self.call("qa_analytics_authorize",authorize,request,1).body)["enabled"])
            with self.assertRaises(HTTPException) as throttled:
                self.call("qa_analytics_authorize",authorize,request,1)
            self.assertEqual(throttled.exception.status_code,429)
            site=self.call("register", SiteInput(name="Live site",url="https://example.org"),1)
            self.call("site_profile",site["id"],SiteProfile(ga4_property="123456789"),1)
            self.assertFalse(json.loads(self.call("qa_analytics_status",request,1).body)["enabled"])
            with self.assertRaises(HTTPException) as blocked:
                self.call("qa_analytics_authorize",authorize,request,1)
            self.assertEqual(blocked.exception.status_code,403)
            self.assertEqual(self.call("metrics",site["id"],1),[])
        with patch.dict(os.environ,{"ZTIN_QA_GA4_ENABLED":"0"}):
            self.assertFalse(json.loads(self.call("qa_analytics_status",request,1).body)["enabled"])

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

    def test_portal_static_assets_are_served(self):
        html=(Path(__file__).resolve().parents[1]/"ztin"/"static"/"index.html").read_text(encoding="utf-8")
        assets=set(re.findall(r'(?:src|href)="/static/([^"]+)"',html))
        self.assertIn("analytics.js",assets)
        self.assertIn("analytics.css",assets)
        self.assertIn("campaigns.css",assets)
        for element in ("campaignNew","campaignHome","campaignSetup","campaignTypeContinue","campaignPreviewDetails","campaignList"):
            self.assertIn(f'id="{element}"',html)
        self.assertEqual(len(re.findall(r'data-panel="[0-5]"',html)),6)
        self.assertIn('id="analyticsKpis"',html)
        for name in assets:
            response=self.call("static_file",name)
            self.assertTrue(response.body,name)
            if name.endswith((".js",".css")):
                self.assertEqual(response.headers["cache-control"],"no-store")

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

    def test_social_exact_approval_and_single_dispatch(self):
        from ztin.social import SocialDraft, SocialApproval, DUBAI
        from datetime import datetime, timedelta
        due=(datetime.now(DUBAI)+timedelta(minutes=3)).replace(second=0,microsecond=0)
        site=self.call("register",SiteInput(name="Social site",url="https://example.org"),1)
        plan=self.call("create_campaign",CampaignInput(site_id=site["id"],name="Organic social",channel="Organic social",objective="Share useful property guidance",start=due.date(),end=due.date()+timedelta(days=1),target=10),1)
        cid=plan["id"];prefix=f"ZTIN_SITE_{site['id']}_FB_"
        env={prefix+"PAGE_ID":"123456789",prefix+"PAGE_TOKEN":"mock-page-secret","ZTIN_FB_GRAPH_VERSION":"v27.0","ZTIN_SOCIAL_WORKER":"1"}
        with patch.dict(os.environ,env),patch("ztin.social.post_page",return_value=("published","123456789_456")) as post:
            item=SocialDraft(message="Read useful property guidance from our website.",publish_at=due.strftime("%Y-%m-%dT%H:%M"))
            with self.assertRaises(HTTPException):self.call("social_draft",cid,item,999)
            draft=self.call("social_draft",cid,item,1)
            self.assertIn("utm_source=facebook",draft["link"])
            self.assertNotIn("mock-page-secret",str(self.call("social_posts",1)))
            with self.assertRaises(HTTPException):self.call("social_approve",cid,SocialApproval(expected_hash=draft["payload_hash"],authorized=False),1)
            with self.assertRaises(HTTPException):self.call("social_approve",cid,SocialApproval(expected_hash="0"*64,authorized=True),1)
            self.assertFalse(self.app.state.social_tick())
            self.assertEqual(self.call("social_approve",cid,SocialApproval(expected_hash=draft["payload_hash"],authorized=True),1)["state"],"scheduled")
            with self.assertRaises(HTTPException):self.call("social_draft",cid,item,1)
            with patch("ztin.social.time.time",return_value=due.timestamp()+1):
                self.assertTrue(self.app.state.social_tick())
                self.assertFalse(self.app.state.social_tick())
            post.assert_called_once_with("123456789","mock-page-secret","v27.0",draft["message"],draft["link"])
            self.assertEqual(self.call("social_posts",1)["posts"][0]["state"],"published")
            self.assertEqual(self.call("social_posts",999)["posts"],[])
            self.assertEqual(json.loads(self.call("report",site["id"],1).body)["metrics"],[])

    def test_social_provider_uses_official_page_endpoint(self):
        from ztin.social import post_page
        with patch("ztin.social.httpx.Client") as client:
            response=client.return_value.__enter__.return_value.post.return_value
            response.is_success=True;response.json.return_value={"id":"12345_67890"}
            self.assertEqual(post_page("12345","mock-token","v27.0","A post message","https://example.org"),("published","12345_67890"))
            args=client.return_value.__enter__.return_value.post.call_args
            self.assertEqual(args.args[0],"https://graph.facebook.com/v27.0/12345/feed")
            self.assertEqual(args.kwargs["data"]["link"],"https://example.org")
            self.assertEqual(args.kwargs["headers"]["Authorization"],"Bearer mock-token")

    def test_qa_worker_authorization_and_isolated_results(self):
        from ztin.qa import QASchedule, QAControl, DUBAI
        from datetime import datetime, timedelta
        today=datetime.now(DUBAI).date()
        site=self.call("register",SiteInput(name="Monitor",url="https://example.org"),1)
        plan=self.call("create_campaign",CampaignInput(site_id=site["id"],name="QA",channel="Website QA",objective="Monitor availability",start=today,end=today+timedelta(days=1),target=1),1)
        cid=plan["id"]
        with patch.dict(os.environ,{"ZTIN_QA_WORKER":"1","ZTIN_QA_ALLOWED_HOSTS":"example.org"}),patch("ztin.qa.head_check",return_value=("ok",200,42)) as check:
            with self.assertRaises(HTTPException):self.call("qa_schedule",cid,QASchedule(authorized=False),1)
            with self.assertRaises(HTTPException):self.call("qa_schedule",cid,QASchedule(authorized=True),999)
            self.assertEqual(self.call("qa_schedule",cid,QASchedule(authorized=True),1)["state"],"scheduled")
            with self.assertRaises(HTTPException):self.call("qa_schedule",cid,QASchedule(authorized=True),1)
            self.call("qa_control",cid,QAControl(action="pause"),1)
            self.assertFalse(self.app.state.qa_tick())
            check.assert_not_called()
            self.call("qa_control",cid,QAControl(action="resume"),1)
            self.assertTrue(self.app.state.qa_tick())
            check.assert_called_once_with("https://example.org")
            self.assertFalse(self.app.state.qa_tick())
            jobs=self.call("qa_jobs",1)["jobs"]
            self.assertEqual((jobs[0]["state"],jobs[0]["completed"],jobs[0]["successful"]),("completed",1,1))
            checks=self.call("qa_checks",cid,1)
            self.assertEqual((checks[0]["status_code"],checks[0]["latency_ms"]),(200,42))
            with self.assertRaises(HTTPException):self.call("qa_checks",cid,999)
            self.assertEqual(self.call("qa_jobs",999)["jobs"],[])
            self.assertEqual(json.loads(self.call("report",site["id"],1).body)["metrics"],[])

    def test_page_visit_job_opt_in_and_separate_evidence(self):
        from ztin.qa import QASchedule,DUBAI
        from datetime import datetime,timedelta
        today=datetime.now(DUBAI).date()
        site=self.call("register",SiteInput(name="Page test",url="https://example.org"),1)
        plan=self.call("create_campaign",CampaignInput(site_id=site["id"],name="Page test",channel="Website test visits",objective="Validate homepage response",start=today,end=today+timedelta(days=1),target=1),1)
        cid=plan["id"]
        with patch.dict(os.environ,{"ZTIN_QA_WORKER":"1","ZTIN_QA_ALLOWED_HOSTS":"example.org","ZTIN_QA_PAGE_VISITS":"0"}):
            with self.assertRaises(HTTPException):self.call("qa_schedule",cid,QASchedule(authorized=True),1)
        with patch.dict(os.environ,{"ZTIN_QA_WORKER":"1","ZTIN_QA_ALLOWED_HOSTS":"example.org","ZTIN_QA_PAGE_VISITS":"1"}),patch("ztin.qa.page_check",return_value=("ok",200,50,1234,"Homepage")) as visit,patch("ztin.qa.head_check") as head:
            self.call("qa_schedule",cid,QASchedule(authorized=True),1)
            self.assertTrue(self.app.state.qa_tick())
            self.assertFalse(self.app.state.qa_tick())
            visit.assert_called_once_with("https://example.org");head.assert_not_called()
            r=self.call("qa_checks",cid,1)[0]
            self.assertEqual((r["method"],r["sample_bytes"],r["page_title"]),("GET",1234,"Homepage"))
            self.assertEqual(self.call("qa_jobs",1)["jobs"][0]["state"],"completed")
            self.assertEqual(json.loads(self.call("report",site["id"],1).body)["metrics"],[])

    def test_browser_outline_removes_active_content(self):
        from ztin.browser_snapshot import inert_document
        raw = '<head><script>secret()</script></head><body><h1 onclick="bad()">Hello &amp; welcome</h1><p>&lt;script&gt;unsafe&lt;/script&gt;</p><img src="https://tracker.example/pixel"><a href="https://evil.example">Link</a><iframe src="http://localhost/">hidden</iframe><style>body{color:red}</style></body>'
        document,headings,links,blocks=inert_document(raw)
        self.assertEqual((headings,links),(1,1))
        self.assertGreaterEqual(blocks,2)
        self.assertIn("Hello &amp; welcome",document)
        self.assertIn("&lt;script&gt;unsafe&lt;/script&gt;",document)
        for forbidden in ("onclick","tracker.example","evil.example","localhost","secret()","color:red","hidden"):
            self.assertNotIn(forbidden,document)

    def test_browser_outline_scheduled_separate_evidence(self):
        from ztin.qa import QASchedule,DUBAI
        from datetime import datetime,timedelta
        today=datetime.now(DUBAI).date()
        site=self.call("register",SiteInput(name="Outline test",url="https://example.org"),1)
        cid=self.call("create_campaign",CampaignInput(site_id=site["id"],name="Outline test",channel="Website test visits",objective="Check inert browser outline",start=today,end=today+timedelta(days=1),target=1),1)["id"]
        opts={"ZTIN_QA_WORKER":"1","ZTIN_QA_ALLOWED_HOSTS":"example.org","ZTIN_QA_PAGE_VISITS":"1","ZTIN_QA_BROWSER_SNAPSHOT":"0"}
        with patch.dict(os.environ,opts):
            with self.assertRaises(HTTPException):self.call("qa_schedule",cid,QASchedule(authorized=True,browser_snapshot=True),1)
        def simulated_page(url,snapshot_hook):
            snapshot_hook("<h1>Demo</h1>")
            return ("ok",200,25,30,"Demo")
        with patch.dict(os.environ,{**opts,"ZTIN_QA_BROWSER_SNAPSHOT":"1"}),patch("ztin.qa.page_check",side_effect=simulated_page) as page,patch("ztin.qa.render_outline",return_value={"state":"rendered","elapsed_ms":100,"blocks":1}) as renderer:
            with self.assertRaises(HTTPException):self.call("qa_schedule",cid,QASchedule(authorized=False,browser_snapshot=True),1)
            self.call("qa_schedule",cid,QASchedule(authorized=True,browser_snapshot=True),1)
            self.assertTrue(self.app.state.qa_tick())
            self.assertFalse(self.app.state.qa_tick())
            page.assert_called_once();renderer.assert_called_once_with("<h1>Demo</h1>")
            row=self.call("qa_checks",cid,1)[0]
            self.assertEqual((row["method"],row["result"],row["browser_evidence"]["state"]),("OUTLINE","ok","rendered"))
            self.assertEqual(self.call("qa_jobs",1)["jobs"][0]["successful"],1)
            self.assertEqual(self.call("metrics",site["id"],1),[])

    def test_page_visit_http_get_reads_html_without_following_redirect(self):
        from ztin.qa import page_check
        with patch.dict(os.environ,{"ZTIN_QA_ALLOWED_HOSTS":"example.org","ZTIN_QA_PAGE_VISITS":"1"}),patch("ztin.qa.public_address",return_value="93.184.216.34"),patch("ztin.qa.http.client.HTTPSConnection") as cls:
            conn=cls.return_value;res=conn.getresponse.return_value
            res.status=200
            res.getheader.side_effect=lambda name,default: "text/html" if name=="Content-Type" else default
            html=b"<html><head><title>Test &amp; page</title></head><body><script>alert(1)</script></body></html>"
            res.read1.side_effect=[html,b""]
            result=page_check("https://example.org")
            self.assertEqual((result[0],result[1],result[3],result[4]),("ok",200,len(html),"Test & page"))
            self.assertEqual(conn.request.call_args.args,("GET","/"))
            self.assertIn("ZTIN-Authorized-PageTest",conn.request.call_args.kwargs["headers"]["User-Agent"])
            res.status=302;res.read1.reset_mock()
            self.assertEqual(page_check("https://example.org")[:2],("redirect",302))
            res.read1.assert_not_called()
            self.assertEqual(conn.request.call_count,2)

    def test_qa_target_validation_and_dns_block(self):
        from ztin.qa import allowed_host, public_address, head_check
        with patch.dict(os.environ,{"ZTIN_QA_ALLOWED_HOSTS":"example.org,127.0.0.1"}):
            self.assertEqual(allowed_host("https://example.org"),"example.org")
            for url in ("http://example.org","https://example.org:444","https://127.0.0.1","https://example.org/path","https://evil.org","https://example.org@evil.org"):
                self.assertIsNone(allowed_host(url))
            with patch("ztin.qa.socket.getaddrinfo",return_value=[(2,1,6,"",("127.0.0.1",443))]):
                with self.assertRaises(ValueError):public_address("example.org")
                self.assertEqual(head_check("https://example.org"),("blocked",None,None))

    def test_website_qa_campaign_is_planning_only(self):
        site=self.call("register",SiteInput(name="QA website",url="https://example.org"),1)
        item=CampaignInput(site_id=site["id"],name="Authorized QA",channel="Website QA",objective="Verify separate test analytics",start="2026-12-26",end="2026-12-27",target=3)
        campaign=self.call("create_campaign",item,1)
        self.assertEqual(campaign["status"],"planned")
        saved=self.call("campaigns",1)[0]
        self.assertEqual(saved["channel"],"Website QA")
        self.assertEqual(saved["target"],3)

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

    def test_daily_google_reports_preserve_gaps_and_reject_bad_dates(self):
        for provider in ("GA4","Search Console"):
            item=PullInput(site_id=1,provider=provider,start="2026-12-01",end="2026-12-03",credential="fixture-token",authorized=True,daily=True)
            ga={"dimensionValues":[{"value":"20261203"}],"metricValues":[{"value":"7"}]}
            sc={"keys":["2026-12-03"],"clicks":2,"impressions":20}
            def handler(req):
                body=json.loads(req.content)
                self.assertEqual(body["dimensions"],[{"name":"date"}] if provider=="GA4" else ["date"])
                return httpx.Response(200,json={"rows":[ga if provider=="GA4" else sc]})
            profile={"ga4_property":"123","search_property":"sc-domain:example.org"}
            with httpx.Client(transport=httpx.MockTransport(handler)) as client:
                rows=request_report(client,item,"https://example.org",profile)
            self.assertEqual(len(rows),1 if provider=="GA4" else 2)
            self.assertTrue(all(r[3:5]==("2026-12-03","2026-12-03") for r in rows))
            bad={**ga,"dimensionValues":[{"value":"20261204"}]} if provider=="GA4" else {**sc,"keys":["2026-12-04"]}
            with httpx.Client(transport=httpx.MockTransport(lambda r:httpx.Response(200,json={"rows":[bad]}))) as client:
                with self.assertRaises(HTTPException):request_report(client,item,"https://example.org",profile)

    def test_advanced_ga4_snapshot_validation(self):
        rows=[{"metricHeaders":[{"name":m} for m in METRICS],"rowCount":1,"rows":[{"metricValues":[{"value":v} for v in ["12","8","5","20","0.5","180","6","0.5"]]}]}]
        for _,dimension in BREAKDOWNS:
            rows.append({"metricHeaders":[{"name":"sessions"}],"dimensionHeaders":[{"name":dimension}],"rowCount":1,"rows":[{"dimensionValues":[{"value":"Fixture"}],"metricValues":[{"value":"12"}]}]})
        for _,dimension in QUALITY_GROUPS:
            rows.append({"metricHeaders":[{"name":m} for m in QUALITY_METRICS],"dimensionHeaders":[{"name":dimension}],"rowCount":1,"rows":[{"dimensionValues":[{"value":"Fixture"}],"metricValues":[{"value":v} for v in ["12","6","0.5","0.5","180"]]}]})
        rows.append(rows[0])
        batches=[]
        def handler(req):
            body=json.loads(req.content)
            self.assertEqual(len(body["requests"]),5 if len(batches)<2 else 3)
            self.assertTrue(all(x["dimensionFilter"]["filter"]["stringFilter"]["value"]=="example.org" for x in body["requests"]))
            self.assertTrue(req.url.path.endswith("properties/123:batchRunReports"))
            offset=len(batches)*5;batches.append(body["requests"])
            return httpx.Response(200,json={"reports":rows[offset:offset+5]})
        with httpx.Client(transport=httpx.MockTransport(handler)) as client:
            report=ga4_snapshot(client,"fixture-token","https://example.org",{"ga4_property":"123"},date(2026,1,1),date(2026,1,2))
        self.assertEqual(report["totals"]["activeUsers"],8)
        self.assertEqual(report["breakdowns"]["devices"]["rows"][0]["sessions"],12)
        self.assertEqual(len(batches),3)
        self.assertEqual([r["dimensions"][0]["name"] for r in batches[1]],["countryId","city","sessionSourceMedium","browser","operatingSystem"])
        self.assertEqual(report["breakdowns"]["country_codes"]["rows"][0]["sessions"],12)
        self.assertEqual(report['quality']['sources']['rows'][0]['engagedSessions'],6)
        self.assertEqual(report['comparison']['totals']['bounceRate'],0.5)
        self.assertEqual(batches[2][-1]['dateRanges'],[{'startDate':'2025-12-30','endDate':'2025-12-31'}])
        self.assertNotIn("fixture-token",str(report))
        with httpx.Client(transport=httpx.MockTransport(lambda r:httpx.Response(200,json={"reports":rows[:1]}))) as client:
            with self.assertRaises(HTTPException):ga4_snapshot(client,"fixture-token","https://example.org",{"ga4_property":"123"},date(2026,1,1),date(2026,1,2))
        calls=[]
        def fail_second(req):
            calls.append(req)
            return httpx.Response(200,json={"reports":rows[:5]}) if len(calls)==1 else httpx.Response(429)
        with httpx.Client(transport=httpx.MockTransport(fail_second)) as client:
            with self.assertRaises(HTTPException) as failed:ga4_snapshot(client,"fixture-token","https://example.org",{"ga4_property":"123"},date(2026,1,1),date(2026,1,2))
            self.assertEqual(failed.exception.status_code,429);self.assertEqual(len(calls),2)

    def test_advanced_snapshot_owner_scope_and_storage(self):
        s=self.call("register",SiteInput(name="Advanced",url="https://advanced.example.org"),1)
        self.call("signup",Registration(name="Other",email="other@example.org",password="long-password-123"))
        item=AdvancedInput(site_id=s["id"],start="2026-01-01",end="2026-01-02",authorized=True)
        fixture={"source":"GA4 Data API","start":"2026-01-01","end":"2026-01-02","totals":{"sessions":12}}
        async def inline(fn,*args):return fn(*args)
        with patch("ztin.sync.configured",return_value=True),patch("ztin.sync.credential",return_value="fixture-token"),patch("ztin.sync.ga4_snapshot",return_value=fixture) as pull,patch("ztin.sync.run_in_threadpool",inline):
            with self.assertRaises(HTTPException):self.call("advanced_pull",item,2)
            pull.assert_not_called()
            self.assertEqual(self.call("advanced_pull",item,1)["report"],fixture)
            self.assertEqual(self.call("advanced_latest",s["id"],1)["report"],fixture)
            with self.assertRaises(HTTPException):self.call("advanced_latest",s["id"],2)
        with self.assertRaises(HTTPException):validate_window(item.model_copy(update={"authorized":False}),date(2026,2,1))
        with self.assertRaises(HTTPException):validate_window(item.model_copy(update={"end":date(2026,6,1)}),date(2026,6,2))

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

    def test_agency_role_isolation_and_revocation(self):
        s=self.call("register",SiteInput(name="Shared",url="https://shared.example.org"),1)
        self.call("signup",Registration(name="Planner",email="planner@example.org",password="planner-password-123"))
        invite=self.call("agency_invite",Invite(site_id=s["id"],email="planner@example.org",role="planner"),1)
        with self.assertRaises(HTTPException):self.call("agency_join",Join(token=invite["token"]),1)
        self.call("agency_join",Join(token=invite["token"]),2)
        with self.assertRaises(HTTPException):self.call("agency_join",Join(token=invite["token"]),2)
        self.assertEqual(self.call("agency_report",s["id"],2)["role"],"planner")
        with self.assertRaises(HTTPException):self.call("metrics",s["id"],2)
        p=self.call("agency_propose",s["id"],AgencyPlan(title="New content",objective="Improve useful landing pages"),2)
        with self.assertRaises(HTTPException):self.call("agency_review",p["id"],Review(decision="approved"),2)
        self.call("agency_review",p["id"],Review(decision="approved"),1)
        self.call("agency_revoke",s["id"],2,1)
        with self.assertRaises(HTTPException):self.call("agency_report",s["id"],2)

    def test_growth_workflow_review(self):
        s=self.call("register",SiteInput(name="Growth",url="https://growth.example.org"),1)
        w=self.call("growth_create",GrowRequest(site_id=s["id"]),1)
        row=self.call("growth_workflows",s["id"],1)[0]
        self.assertEqual(row["origin"],"local")
        with self.assertRaises(HTTPException):self.call("growth_review",w["id"],GrowthReview(decision="approved",expected_hash="0"*64),1)
        self.call("growth_review",w["id"],GrowthReview(decision="approved",expected_hash=row["hash"]),1)
        self.assertIn(b"not published",self.call("growth_export",w["id"],1).body)
        with self.assertRaises(HTTPException):self.call("growth_create",GrowRequest(site_id=s["id"],mode="ai",authorized=False),1)

    def test_stored_google_pull(self):
        s=self.call("register",SiteInput(name="Google",url="https://google.example.org"),1)
        self.call("signup",Registration(name="Other",email="other@example.org",password="long-password-123"))
        item=StoredGooglePull(site_id=s["id"],provider="GA4",start="2026-01-01",end="2026-01-02",authorized=True)
        async def inline(fn,*args):return fn(*args)
        with patch("ztin.sync.configured",return_value=True),patch("ztin.sync.credential",return_value="fixture-token"),patch("ztin.sync.request_report",return_value=[("sessions","observed",69,"2026-01-01","2026-01-02","Mock GA4")]) as report,patch("ztin.sync.run_in_threadpool",inline):
            with self.assertRaises(HTTPException) as denied:self.call("stored_google_pull",item,2)
            self.assertEqual(denied.exception.status_code,404)
            report.assert_not_called()
            first=self.call("stored_google_pull",item,1)
            second=self.call("stored_google_pull",item,1)
            self.assertEqual((first["imported"],second["duplicates"]),(1,1))
            self.assertEqual(self.call("metrics",s["id"],1)[0]["value"],69)
            self.assertEqual(self.call("schedules",1),[])
        with patch("ztin.sync.configured",return_value=False):
            with self.assertRaises(HTTPException) as missing:self.call("stored_google_pull",item,1)
            self.assertEqual(missing.exception.status_code,503)

    def test_shared_google_credentials_are_allowlisted_and_account_scoped(self):
        source=self.call("register",SiteInput(name="Source",url="https://source.example.org"),1)
        target=self.call("register",SiteInput(name="Target",url="https://target.example.org"),1)
        unlisted=self.call("register",SiteInput(name="Unlisted",url="https://unlisted.example.org"),1)
        self.call("signup",Registration(name="Other",email="other@example.org",password="long-password-123"))
        other=self.call("register",SiteInput(name="Other",url="https://other.example.org"),2)
        cfg={"ZTIN_GOOGLE_SHARED_ACCOUNT_1_SOURCE_SITE_ID":str(source["id"]),
             "ZTIN_GOOGLE_SHARED_ACCOUNT_1_TARGET_SITE_IDS":f"{target['id']},{other['id']}",
             "ZTIN_GOOGLE_SHARED_ACCOUNT_2_SOURCE_SITE_ID":str(source["id"]),
             "ZTIN_GOOGLE_SHARED_ACCOUNT_2_TARGET_SITE_IDS":str(other["id"])}
        for provider in ("GA4","GSC"):
            for key in ("CLIENT_ID","CLIENT_SECRET","REFRESH_TOKEN"):
                cfg[f"ZTIN_SITE_{source['id']}_{provider}_{key}"]="fixture"
        async def inline(fn,*args):return fn(*args)
        with patch.dict(os.environ,cfg,clear=True):
            self.assertEqual(self.call("google_status",source["id"],1)[0]["mode"],"direct")
            self.assertEqual(self.call("google_status",target["id"],1)[0]["mode"],"shared")
            self.assertFalse(self.call("google_status",unlisted["id"],1)[0]["configured"])
            self.assertFalse(self.call("google_status",other["id"],2)[0]["configured"])
            with self.assertRaises(HTTPException):self.call("google_status",source["id"],2)
            self.call("schedule",ScheduleInput(site_id=target["id"],provider="GA4",interval_hours=24,authorized=True),1)
            self.assertTrue(self.call("schedules",1)[0]["configured"])
            record=[("sessions","observed",4,"2026-01-01","2026-01-02","Mock")]
            with patch("ztin.sync.httpx.Client"),patch("ztin.sync.credential",return_value="fixture-token") as token,patch("ztin.sync.request_report",return_value=record) as report,patch("ztin.sync.run_in_threadpool",inline):
                self.call("stored_google_pull",StoredGooglePull(site_id=target["id"],provider="GA4",authorized=True,start="2026-01-01",end="2026-01-02"),1)
                self.assertEqual(token.call_args.args[1],source["id"])
                self.assertEqual(report.call_args.args[2],"https://target.example.org")
                self.assertTrue(self.app.state.sync_tick())
                self.assertEqual(token.call_args.args[1],source["id"])
                self.assertEqual(self.call("metrics",target["id"],1)[0]["value"],4)
                self.assertEqual(self.call("metrics",source["id"],1),[])
            self.assertFalse(self.call("google_status",target["id"],1)[0]["mode"]=="direct")
            with patch.dict(os.environ,{"ZTIN_GOOGLE_SHARED_ACCOUNT_1_TARGET_SITE_IDS":""}):
                self.assertFalse(self.call("google_status",target["id"],1)[0]["configured"])

    def test_stored_google_pull_dates(self):
        today=date(2026,12,26)
        def item(**values):
            return StoredGooglePull(site_id=1,provider=values.pop("provider","GA4"),authorized=values.pop("authorized",True),**values)
        self.assertEqual(google_pull_period(item(),today),(date(2026,12,25),date(2026,12,25)))
        self.assertEqual(google_pull_period(item(provider="Search Console"),today),(date(2026,12,23),date(2026,12,23)))
        for x in (item(authorized=False),item(provider="Ahrefs"),item(start="2026-01-01"),item(start="2026-12-26",end="2026-12-26"),item(start="2024-01-01",end="2026-12-20"),item(start="2026-12-20",end="2026-12-19")):
            with self.assertRaises(HTTPException):google_pull_period(x,today)

    def test_realtime_provider(self):
        calls=[]
        def handler(request):
            body=json.loads(request.content);calls.append(body)
            self.assertTrue(str(request.url).endswith('/properties/123:runRealtimeReport'))
            self.assertNotIn('dimensionFilter',body)
            ds=[d['name'] for d in body['dimensions']];ms=[m['name'] for m in body['metrics']]
            labels,values=([],['3','8','5']) if not ds else (['UAE','Dubai'],['2']) if ds==['country','city'] else (['04'],['2'])
            return httpx.Response(200,json={'dimensionHeaders':[{'name':x} for x in ds], 'metricHeaders':[{'name':x} for x in ms], 'rowCount':1,'rows':[{'dimensionValues':[{'value':x} for x in labels],'metricValues':[{'value':x} for x in values]}]})
        with httpx.Client(transport=httpx.MockTransport(handler)) as client:
            report=ga4_realtime(client,'fixture',{'ga4_property':'123'})
        self.assertEqual(len(calls),3);self.assertEqual(report['scope'],'property');self.assertEqual(report['totals']['activeUsers'],3)
        self.assertEqual(report['geography'][0]['city'],'Dubai');self.assertEqual(report['minutes'],[{'minute':4,'events':2}])
        for code in (403,429,500):
            with httpx.Client(transport=httpx.MockTransport(lambda r:httpx.Response(code))) as client:
                with self.assertRaises(HTTPException):ga4_realtime(client,'fixture',{'ga4_property':'123'})
        with httpx.Client(transport=httpx.MockTransport(lambda r:httpx.Response(200,json={'rowCount':1,'rows':[]}))) as client:
            with self.assertRaises(HTTPException):ga4_realtime(client,'fixture',{'ga4_property':'123'})

    def test_realtime_authorization_throttle_and_no_observations(self):
        s=self.call('register',SiteInput(name='Realtime',url='https://realtime.example.org'),1)
        self.call('signup',Registration(name='Other',email='other@example.org',password='long-password-123'))
        item=RealtimeInput(site_id=s['id'],authorized=True)
        async def inline(fn,*args):return fn(*args)
        with patch('ztin.sync.configured',return_value=True),patch('ztin.sync.credential',return_value='fixture'),patch('ztin.sync.ga4_realtime',return_value={'scope':'property'}) as pull,patch('ztin.sync.run_in_threadpool',inline):
            with self.assertRaises(HTTPException):self.call('realtime_pull',RealtimeInput(site_id=s['id'],authorized=False),1)
            with self.assertRaises(HTTPException):self.call('realtime_pull',item,2)
            pull.assert_not_called()
            self.assertEqual(self.call('realtime_pull',item,1)['report']['scope'],'property')
            with self.assertRaises(HTTPException) as throttle:self.call('realtime_pull',item,1)
            self.assertEqual(throttle.exception.status_code,429)
        self.assertEqual(self.call('metrics',s['id'],1),[])

    def test_seo_provider(self):
        calls=[]
        def handler(request):
            body=json.loads(request.content);calls.append(body)
            self.assertIn('/sites/https%3A%2F%2Fseo.example.org%2F/searchAnalytics/query',str(request.url))
            self.assertEqual(request.headers['Authorization'],'Bearer fixture')
            self.assertEqual(body['dataState'],'final');self.assertEqual(body['type'],'web')
            dim=body.get('dimensions',[])
            keys=['investment'] if dim==['query'] else ['https://seo.example.org/'] if dim==['page'] else []
            return httpx.Response(200,json={'rows':[{'keys':keys,'clicks':2,'impressions':20,'ctr':0.1,'position':5.5}]})
        profile={'search_property':'https://seo.example.org/'}
        with httpx.Client(transport=httpx.MockTransport(handler)) as client:
            report=seo_snapshot(client,'fixture','https://seo.example.org',profile,date(2026,1,1),date(2026,1,2))
            self.assertEqual(report['totals']['clicks'],2);self.assertEqual(report['queries'][0]['label'],'investment')
            self.assertEqual(report['pages'][0]['position'],5.5);self.assertEqual(len(calls),3)
            with self.assertRaises(HTTPException):seo_snapshot(client,'fixture','https://other.example.org',profile,date(2026,1,1),date(2026,1,2))
        with httpx.Client(transport=httpx.MockTransport(lambda r:httpx.Response(200,json={'rows':[{'clicks':3,'impressions':2,'ctr':1.5,'position':1}]}))) as client:
            with self.assertRaises(HTTPException):seo_snapshot(client,'fixture','https://seo.example.org',profile,date(2026,1,1),date(2026,1,2))

    def test_seo_authorization_and_isolation(self):
        s=self.call('register',SiteInput(name='SEO',url='https://seo.example.org'),1)
        self.call('signup',Registration(name='Other',email='other@example.org',password='long-password-123'))
        async def inline(fn,*args):return fn(*args)
        def item(authorized):return AdvancedInput(site_id=s['id'],authorized=authorized,start='2026-01-01',end='2026-01-02')
        with patch('ztin.sync.validate_window'),patch('ztin.sync.period',return_value=(date(2026,1,1),date(2026,1,3))),patch('ztin.sync.configured',return_value=True),patch('ztin.sync.credential',return_value='fixture'),patch('ztin.sync.seo_snapshot',return_value={'source':'Search Console API'}) as pull,patch('ztin.sync.run_in_threadpool',inline):
            with self.assertRaises(HTTPException):self.call('seo_pull',item(True),2)
            pull.assert_not_called()
            self.assertEqual(self.call('seo_pull',item(True),1)['report']['source'],'Search Console API')
        with self.assertRaises(HTTPException):self.call('seo_pull',item(False),1)
        self.assertEqual(self.call('metrics',s['id'],1),[])

    def test_portfolio_intelligence_exact_period_and_account_scope(self):
        a=self.call('register',SiteInput(name='Alpha',url='https://alpha.example.org'),1)
        b=self.call('register',SiteInput(name='Beta',url='https://beta.example.org'),1)
        self.call('signup',Registration(name='Other',email='other@example.org',password='long-password-123'))
        self.call('register',SiteInput(name='Other',url='https://other.example.org'),2)
        self.call('demo',1)
        self.call('site_profile',a['id'],SiteProfile(ga4_property='123',search_property='https://alpha.example.org/'),1)
        self.call('site_profile',b['id'],SiteProfile(ga4_property='456'),1)
        st,en=date(2026,1,1),date(2026,1,2)
        item=lambda site:AdvancedInput(site_id=site['id'],start=st,end=en,authorized=True)
        async def inline(fn,*args):return fn(*args)
        ga={'property_id':'123','hostname':'alpha.example.org','totals':{'sessions':12,'engagementRate':0.5},'comparison':{'totals':{'sessions':6}}}
        seo={'totals':{'clicks':0,'impressions':32,'ctr':0,'position':13},'queries':[{'label':'private query'}]}
        with patch('ztin.sync.validate_window'),patch('ztin.sync.period',return_value=(st,en)),patch('ztin.sync.configured',return_value=True),patch('ztin.sync.credential',return_value='fixture-secret'),patch('ztin.sync.ga4_snapshot',return_value=ga),patch('ztin.sync.seo_snapshot',return_value=seo),patch('ztin.sync.run_in_threadpool',inline):
            self.call('advanced_pull',item(a),1)
            self.call('seo_pull',item(a),1)
            self.call('advanced_pull',item(b),1) # mismatched property/hostname must not compare
            result=self.call('portfolio_intelligence',st,en,1)
            self.assertEqual(len(result['sites']),2)
            alpha,beta=result['sites'];self.assertEqual(alpha['ga4']['sessions'],12);self.assertEqual(alpha['ga4']['session_change'],1)
            self.assertEqual(alpha['search']['clicks'],0);self.assertIsNone(beta['ga4']);self.assertIsNone(beta['search'])
            self.assertNotIn('private query',str(result));self.assertNotIn('fixture-secret',str(result))
            other=self.call('portfolio_intelligence',st,en,2);self.assertEqual([r['name'] for r in other['sites']],['Other'])
            different=self.call('portfolio_intelligence',st,date(2026,1,3),1);self.assertIsNone(different['sites'][0]['ga4']);self.assertIsNone(different['sites'][0]['search'])
            self.call('site_profile',a['id'],SiteProfile(ga4_property='999',search_property='https://other.example.org/'),1)
            changed=self.call('portfolio_intelligence',st,en,1);self.assertIsNone(changed['sites'][0]['ga4']);self.assertIsNone(changed['sites'][0]['search'])

    def test_portfolio_intelligence_320_sites(self):
        batch=BulkSites(csv_text='name,url\n'+'\n'.join(f'Site {i},https://site{i}.example.org' for i in range(320)))
        self.assertEqual(self.call('bulk_sites',batch,1)['added'],320)
        with patch.dict(os.environ,{},clear=True):
            rows=self.call('portfolio_intelligence',date(2026,1,1),date(2026,1,2),1)['sites']
        self.assertEqual(len(rows),320)
        self.assertTrue(all(r['ga4'] is None and r['search'] is None for r in rows))

    def test_sync_opt_in_and_periods(self):
        s=self.call("register",SiteInput(name="Sync",url="https://sync.example.org"),1)
        item=ScheduleInput(site_id=s["id"],provider="Ahrefs",interval_hours=24,authorized=True)
        with patch.dict(os.environ,{},clear=True):
            with self.assertRaises(HTTPException):self.call("schedule",item,1)
        with patch.dict(os.environ,{f"ZTIN_SITE_{s['id']}_AHREFS_API_KEY":"fixture-key"}):
            self.assertTrue(self.call("schedule",item,1)["enabled"])
            job=self.call("schedules",1)[0]
            self.assertTrue(job["configured"])
            with patch("ztin.sync.credential",return_value="fixture-key"),patch("ztin.sync.request_report",return_value=[("estimated_organic_visits","estimate",25,"2026-12-24","2026-12-24","Mock provider report")]):
                self.assertTrue(self.app.state.sync_tick())
                self.assertFalse(self.app.state.sync_tick())
            self.assertEqual(self.call("metrics",s["id"],1)[0]["value"],25)
            self.call("stop_sync",job["id"],1)
            self.assertEqual(self.call("schedules",1)[0]["enabled"],0)
        self.assertEqual(period("Similarweb",date(2026,12,25)),(date(2026,11,1),date(2026,11,30)))

    def test_sandbox_billing_signatures(self):
        secret="whsec_fixture"
        stamp=int(time.time())
        def sign(obj):
            raw=json.dumps(obj).encode()
            sig=hmac.new(secret.encode(),str(stamp).encode()+b"."+raw,hashlib.sha256).hexdigest()
            return raw,f"t={stamp},v1={sig}"
        payload={"id":"evt_test_1","livemode":False}
        raw,sig=sign(payload)
        self.assertEqual(signed_event(raw,sig,secret,stamp)["id"],payload["id"])
        with self.assertRaises(HTTPException):signed_event(raw+b" ",sig,secret,stamp)
        raw,sig=sign({"id":"evt_live_1","livemode":True})
        with self.assertRaises(HTTPException):signed_event(raw,sig,secret,stamp)
        self.assertFalse(self.call("billing_status",1)["real_charges"])

    def test_sandbox_checkout_and_webhook_replay(self):
        cfg={"ZTIN_STRIPE_KEY":"sk_test_fixture","ZTIN_STRIPE_PRICE_ID":"price_fixture","ZTIN_STRIPE_WEBHOOK_SECRET":"whsec_fixture"}
        async def inline(fn,*args):return fn(*args)
        with patch.dict(os.environ,cfg),patch("ztin.billing.run_in_threadpool",inline),patch("ztin.billing.stripe_request",return_value={"id":"cs_test_fixture","url":"https://checkout.stripe.com/c/pay/fixture","livemode":False}):
            self.assertEqual(self.call("checkout",1)["mode"],"test")
            stamp=int(time.time())
            body=json.dumps({"id":"evt_fixture","type":"checkout.session.completed","livemode":False,"created":stamp,"data":{"object":{"id":"cs_test_fixture","mode":"subscription","payment_status":"paid","customer":"cus_fixture","subscription":"sub_fixture"}}}).encode()
            sig=hmac.new(b"whsec_fixture",str(stamp).encode()+b"."+body,hashlib.sha256).hexdigest()
            def request():
                async def receive():return {"type":"http.request","body":body,"more_body":False}
                return Request({"type":"http","headers":[(b"stripe-signature",f"t={stamp},v1={sig}".encode())]},receive)
            self.assertTrue(self.call("webhook",request())["received"])
            self.assertTrue(self.call("webhook",request())["duplicate"])
            self.assertEqual(self.call("billing_status",1)["status"],"test_checkout_completed")

    def test_ai_output_validation(self):
        plan={"actions":[{"channel":"Content","action":"Review useful page content against available search evidence.","success_metric":"Actual search clicks","evidence":"No baseline report yet"}]}
        body={"output":[{"type":"message","content":[{"type":"output_text","text":json.dumps(plan)}]}]}
        client=httpx.Client(transport=httpx.MockTransport(lambda r:httpx.Response(200,json=body)))
        with patch.dict(os.environ,{"ZTIN_OPENAI_API_KEY":"fixture-not-real","ZTIN_OPENAI_MODEL":"fixture-model"}),patch("ztin.growth.httpx.Client",return_value=client):
            self.assertEqual(llm_plan([]).actions[0].channel,"Content")


if __name__ == "__main__":
    unittest.main()


