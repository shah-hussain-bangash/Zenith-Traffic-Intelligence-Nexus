"""Offline crawler acceptance: no actual HTTP destinations are contacted."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import httpx
from ztin.app import create_app
from ztin import seo_crawler as crawler

def response(body=b"",status=200,mime="text/html",state="ok"):
    return dict(body=body,status=status,mime=mime,state=state,complete=state=="ok")

class CrawlerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        env=patch.dict(os.environ,{"ZTIN_SEO_CRAWLER":"1","ZTIN_SEO_CRAWLER_ALLOWED_HOSTS":"example.org,other.example.org"})
        env.start();self.addCleanup(env.stop)
        self.app=create_app(Path(self.tmp.name)/"crawl.db")
        self.owner=await self.account("owner@example.org")
        self.other=await self.account("other@example.org")
        self.sid=(await self.owner.post("/api/sites",json={"name":"Fixture","url":"https://example.org"})).json()["id"]
        self.policy={"targets":[{"site_id":self.sid,"version":0,"url":"https://example.org"}],"platform":"wordpress",
            "cadence_hours":24,"checks":["technical"],"priority":"normal","valid_days":90,"evidence_reference":"fixture approval","authorized":True}
        self.payload={"targets":[{"site_id":self.sid,"version":1}],"authorized":True}
    async def account(self,email):
        c=httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app),base_url="http://127.0.0.1:8001")
        self.addAsyncCleanup(c.aclose)
        r=await c.post("/api/auth/signup",json={"name":"Fixture","email":email,"password":"crawl-test-password"})
        self.assertEqual(r.status_code,201,r.text)
        return c
    async def attest(self):
        r=await self.owner.post("/api/seo-registry/policy",json=self.policy);self.assertEqual(r.status_code,200,r.text)
    async def queue(self,p=None):
        return await self.owner.post("/api/seo-crawler/jobs",json=p or self.payload)
    async def job(self):
        r=await self.queue();self.assertEqual(r.status_code,201,r.text);return r.json()["job_ids"][0]
    async def detail(self,j):
        r=await self.owner.get(f"/api/seo-crawler/jobs/{j}");self.assertEqual(r.status_code,200,r.text);return r.json()
    async def test_persisted_evidence_scope_and_cooldown(self):
        await self.attest();j=await self.job()
        self.assertEqual((await self.queue()).status_code,409)
        html=b'<title>Example</title><h1>Test</h1><img src="x"><meta name="robots" content="noindex"><a href="/private">No</a><a href="/about">About</a><a href="https://outside.example/">Out</a>'
        with patch("ztin.seo_crawler.fetch",side_effect=[response(b"User-agent: *\nDisallow: /private",mime="text/plain"),response(html),response(b"<title>About</title>")]) as f,patch("ztin.seo_crawler.time.sleep"):
            self.assertTrue(self.app.state.seo_crawler_tick())
            self.assertEqual([x.args for x in f.call_args_list],[("example.org","/robots.txt"),("example.org","/"),("example.org","/about")])
        d=await self.detail(j)
        self.assertEqual(d["job"]["state"],"completed")
        diagnostics=(await self.owner.get(f"/api/seo-diagnostics/jobs/{j}")).json()
        self.assertIsNotNone(diagnostics["run"])
        self.assertTrue(any(f["code"]=="noindex" and f["result"]=="flagged" for f in diagnostics["findings"]))
        self.assertEqual(len(d["observations"]),3)
        self.assertTrue(d["observations"][1]["fields"]["meta_robots_noindex"])
        self.assertEqual(d["observations"][1]["fields"]["missing_alt_attribute"],1)
        self.assertEqual(len(d["observations"][1]["sha256"]),64)
        self.assertEqual((await self.queue()).status_code,409)
        self.assertEqual((await self.other.get(f"/api/seo-crawler/jobs/{j}")).status_code,404)
    async def test_authorization_and_disabled(self):
        self.assertEqual((await self.queue()).status_code,409)
        await self.attest()
        self.assertEqual((await self.queue({**self.payload,"authorized":False})).status_code,403)
        self.assertEqual((await self.queue({**self.payload,"targets":[{"site_id":self.sid,"version":2}]})).status_code,409)
        self.assertEqual((await self.other.post("/api/seo-crawler/jobs",json=self.payload)).status_code,409)
        with patch.dict(os.environ,{"ZTIN_SEO_CRAWLER":"0"}):
            self.assertEqual((await self.queue()).status_code,503)
        with patch.dict(os.environ,{"ZTIN_SEO_CRAWLER_ALLOWED_HOSTS":"other.example.org"}):
            self.assertEqual((await self.queue()).status_code,409)
        self.assertEqual((await self.owner.get("/api/seo-crawler",headers={"Origin":"https://outside.example"})).status_code,403)
    async def test_revoke_blocks_queued_job(self):
        await self.attest();j=await self.job()
        r=await self.owner.post("/api/seo-registry/revoke",json={"targets":[{**self.policy["targets"][0],"version":1}],"confirm":True})
        self.assertEqual(r.status_code,200,r.text)
        with patch("ztin.seo_crawler.fetch") as f:
            self.assertTrue(self.app.state.seo_crawler_tick());f.assert_not_called()
        self.assertEqual((await self.detail(j))["job"]["state"],"blocked")
    async def test_cancel_and_robots(self):
        await self.attest();j=await self.job()
        self.assertEqual((await self.owner.post(f"/api/seo-crawler/jobs/{j}/cancel",json={"confirm":True})).status_code,200)
        self.assertEqual((await self.detail(j))["job"]["state"],"cancelled")
        j=await self.job()
        with patch("ztin.seo_crawler.fetch",return_value=response(b"User-agent: *\nDisallow: /",mime="text/plain")) as f:
            self.assertTrue(self.app.state.seo_crawler_tick());f.assert_called_once_with("example.org","/robots.txt")
        self.assertEqual((await self.detail(j))["job"]["state"],"robots_blocked")

class ScopeTests(unittest.TestCase):
    def test_safe_paths(self):
        for p in ["//outside.example/a","/a/../b","/a?q=1","/a#b","/wp-admin","/checkout","/%2f","https://outside.example/a","https://user@example.org/a","/a\\b","relative"]:
            self.assertIsNone(crawler.safe_path(p,"example.org"),p)
        self.assertEqual(crawler.safe_path("https://example.org/about","example.org"),"/about")
    def test_robots_and_scope_change(self):
        for body in (b"User-agent: *\nCrawl-delay: 5",b"Disallow: /a*b*c",b"Disallow: /%2F"):
            self.assertNotEqual(crawler.robots_rules(response(body))[0],"parsed")
        self.assertEqual(crawler.robots_rules(response(status=404,state="http_error"))[0],"absent")
        with patch("ztin.seo_crawler.fetch",return_value=response(b"User-agent: *",mime="text/plain")) as f,patch("ztin.seo_crawler.time.sleep"):
            allowed=iter([True,False])
            self.assertEqual(crawler.collect("example.org",lambda:next(allowed),lambda *args:None),"blocked")
            f.assert_called_once()
