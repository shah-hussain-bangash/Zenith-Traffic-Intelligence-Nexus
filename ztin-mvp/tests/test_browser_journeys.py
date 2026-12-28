import json
import os
import tempfile
import time
import threading
import unittest
from pathlib import Path
from unittest.mock import patch, MagicMock
from fastapi.testclient import TestClient
from ztin.app import create_app
from ztin import browser_journeys as j

class JourneyTests(unittest.TestCase):
    def setUp(self):
        d=tempfile.TemporaryDirectory();self.addCleanup(d.cleanup)
        self.path=Path(d.name)/"journeys.db"
        self.app=create_app(self.path)
        self.c=TestClient(self.app,base_url="http://127.0.0.1:8001")
        self.other=TestClient(self.app,base_url="http://127.0.0.1:8001")
        for i,c in enumerate((self.c,self.other)):
            self.addCleanup(c.close)
            self.assertEqual(c.post("/api/auth/signup",json={"name":"QA","email":f"journey{i}@example.org","password":"test-password-123"}).status_code,201)
        self.a=self.site(self.c,"one.example.org");self.b=self.site(self.c,"two.example.org");self.d=self.site(self.c,"three.example.org")
        self.bad=self.site(self.c,"production.example.org");self.foreign=self.site(self.other,"foreign.example.org")
        e=patch.dict(os.environ,{"ZTIN_BROWSER_JOURNEYS":"1","ZTIN_QA_BROWSER_SNAPSHOT":"1",
          "ZTIN_QA_ALLOWED_HOSTS":"one.example.org,two.example.org,three.example.org,production.example.org,foreign.example.org",
          "ZTIN_QA_STAGING_HOSTS":"one.example.org,two.example.org,three.example.org,foreign.example.org"});e.start();self.addCleanup(e.stop)
        clk=patch("ztin.browser_journeys.time.time",return_value=int(time.time()));self.clock=clk.start();self.addCleanup(clk.stop)
        self.run_original=j.run_journey
        mock=patch("ztin.browser_journeys.run_journey",return_value=("passed",15,[{"path":"/","state":"passed","checks":{"headings":True}}]));self.run=mock.start();self.addCleanup(mock.stop)
    def site(self,c,host):
        r=c.post("/api/sites",json={"name":host,"url":"https://"+host});self.assertEqual(r.status_code,201);return r.json()["id"]
    def create(self,ids,**kw):
        return self.c.post("/api/browser-journeys/plans",json={"site_ids":ids,"steps":[{"path":"/","min_headings":1},{"path":"/about","min_headings":1}],"viewport":"mobile","interval_minutes":120,"attempts":2,"authorized":True,**kw})
    def data(self,c=None):
        r=(c or self.c).get("/api/browser-journeys");self.assertEqual(r.status_code,200,r.text);return r.json()
    def tick(self):return self.app.state.journey_tick()
    def test_authorization_scope_validation(self):
        self.assertEqual(self.create([self.a],authorized=False).status_code,403)
        self.assertEqual(self.create([self.a,self.bad]).status_code,409)
        self.assertEqual(self.create([self.a,self.foreign]).status_code,404)
        self.assertEqual(self.create([self.a,self.a]).status_code,422)
        for path in ("//example.net","/../","/%2e%2e","/logout","/wp-admin","/foo?event=x","https://example.net/","/a#b"):
            self.assertEqual(self.create([self.a],steps=[{"path":path,"min_headings":1}]).status_code,422,path)
        self.assertEqual(self.create([self.a],interval_minutes=2).status_code,422)
        self.assertEqual(self.data()["plans"],[])
        self.assertEqual(self.c.get("/browser-journeys").status_code,200)
        self.assertEqual(self.c.get("/static/browser-journeys.js").status_code,200)
        self.assertEqual(self.c.get("/api/browser-journeys",headers={"Origin":"https://other.example.org"}).status_code,403)
        with TestClient(self.app,base_url="http://127.0.0.1:8001") as guest:self.assertEqual(guest.get("/browser-journeys").status_code,401)
    def test_schedule_controls_and_restart(self):
        r=self.create([self.a]);self.assertEqual(r.status_code,201,r.text);pid=r.json()["plan_ids"][0]
        self.assertEqual(self.other.post(f"/api/browser-journeys/plans/{pid}/control",json={"action":"stop"}).status_code,404)
        self.assertTrue(self.tick());self.assertFalse(self.tick())
        self.assertEqual(self.data()["runs"][0]["state"],"passed")
        self.assertEqual(self.data(self.other)["runs"],[])
        self.assertEqual(self.c.post(f"/api/browser-journeys/plans/{pid}/control",json={"action":"pause"}).status_code,200)
        self.clock.return_value+=7200;self.app=create_app(self.path);self.assertFalse(self.tick())
        self.assertEqual(self.c.post(f"/api/browser-journeys/plans/{pid}/control",json={"action":"resume"}).status_code,200)
        self.assertTrue(self.tick());self.assertEqual(self.data()["plans"][0]["state"],"completed")
        self.assertFalse(self.tick())
        self.assertIn("attachment",self.c.get("/api/browser-journeys/export").headers["Content-Disposition"])
    def test_parallel_claims_and_limit(self):
        self.assertEqual(self.create([self.a,self.b,self.d],attempts=1).status_code,201)
        entered=threading.Barrier(3);release=threading.Event();results=[]
        def run(*a):entered.wait(timeout=5);release.wait(timeout=5);return "passed",10,[]
        self.run.side_effect=run
        threads=[threading.Thread(target=lambda:results.append(self.tick())) for _ in range(2)]
        for t in threads:t.start()
        try:
            entered.wait(timeout=5)
            self.assertEqual(sum(r["state"]=="running" for r in self.data()["runs"]),2)
            self.assertFalse(self.tick())
            self.assertEqual(self.c.post("/api/browser-journeys/selftest",json={"authorized":True,"viewport":"desktop"}).status_code,429)
        finally:
            release.set()
            for t in threads:t.join(6)
        self.assertEqual(results,[True,True])
        self.run.side_effect=None
        self.assertTrue(self.tick());self.assertEqual(len(self.data()["runs"]),3)
    def test_revoked_allowlist_and_disabled_worker(self):
        self.assertEqual(self.create([self.a]).status_code,201)
        with patch.dict(os.environ,{"ZTIN_QA_STAGING_HOSTS":""}):
            self.assertFalse(self.tick());self.assertEqual(self.data()["plans"][0]["state"],"blocked")
        with patch.dict(os.environ,{"ZTIN_BROWSER_JOURNEYS":"0"}):
            self.assertEqual(self.create([self.b]).status_code,503)
        self.run.assert_not_called()
    def test_inert_render_configuration(self):
        from ztin.browser_snapshot import inert_document
        raw='<h1>Example</h1><script>fetch("https://tracker.invalid")</script><img src="https://tracker.invalid/pixel" onload="alert(1)"><a href="https://tracker.invalid">Link</a>'
        document,headings,links,blocks=inert_document(raw)
        self.assertEqual(headings,1);self.assertEqual(links,1)
        self.assertNotIn("tracker.invalid",document);self.assertNotIn("<script>",document);self.assertNotIn("onload",document)
        # Exercise the real journey orchestration with fake Playwright and HTTP; inspect browser options.
        pw=MagicMock();browser=pw.chromium.launch.return_value;ctx=browser.new_context.return_value;page=ctx.new_page.return_value
        page.evaluate.side_effect=[{"height":800,"width":390,"viewport":390},True,{"height":800,"width":390,"viewport":390},True]
        manager=MagicMock();manager.__enter__.return_value=pw
        with patch("playwright.sync_api.sync_playwright",return_value=manager),patch("ztin.browser_journeys.fetch_page",return_value=({"state":"sampled","http_status":200},raw)):
            original=self.run_original
            result,_,evidence=original("https://one.example.org","mobile",[{"path":"/","min_headings":1,"scroll":True},{"path":"/about","min_headings":1,"scroll":True}])
        self.assertEqual(result,"passed");self.assertEqual(len(evidence),2)
        self.assertTrue(pw.chromium.launch.call_args.kwargs["chromium_sandbox"])
        self.assertTrue(browser.new_context.call_args.kwargs["offline"])
        self.assertFalse(browser.new_context.call_args.kwargs["java_script_enabled"])
        ctx.route.assert_called_once()
        for call in page.set_content.call_args_list:self.assertNotIn("tracker.invalid",call.args[0])
    def test_identified_pinned_fetch_and_no_redirect(self):
        conn=MagicMock();response=conn.getresponse.return_value;response.status=302
        with patch("ztin.browser_journeys.qa.public_address",return_value="93.184.216.34"),patch("ztin.browser_journeys.http.client.HTTPSConnection",return_value=conn):
            evidence,body=j.fetch_page("https://one.example.org","/about")
            self.assertEqual(evidence["state"],"redirect");self.assertIsNone(body)
            conn.request.assert_called_once();self.assertEqual(conn.request.call_args.args,("GET","/about"))
            headers=conn.request.call_args.kwargs["headers"];self.assertEqual(headers["X-ZTIN-Synthetic-QA"],"1");self.assertNotIn("Cookie",headers)
        with patch("ztin.browser_journeys.qa.public_address",side_effect=ValueError),patch("ztin.browser_journeys.http.client.HTTPSConnection") as no_conn:
            self.assertIsNone(j.fetch_page("https://one.example.org","/")[1]);no_conn.assert_not_called()

    def test_selftest_authorization_budget_and_scope(self):
        url="/api/browser-journeys/selftest"
        self.assertEqual(self.c.post(url,json={"authorized":False,"viewport":"desktop"}).status_code,403)
        self.assertEqual(self.c.post(url,json={"authorized":True,"viewport":"desktop","url":"https://one.example.org"}).status_code,422)
        self.run.assert_not_called()
        with patch.dict(os.environ,{"ZTIN_QA_STAGING_HOSTS":""}),patch.object(j,"SELFTEST_DAILY_LIMIT",2):
            r=self.c.post(url,json={"authorized":True,"viewport":"mobile"})
            self.assertEqual(r.status_code,201,r.text)
            self.run.assert_called_once_with(None,"mobile",j.SELFTEST_STEPS)
            self.assertEqual(r.json()["state"],"passed")
            self.assertEqual(self.data()["selftests"][0]["id"],r.json()["id"])
            self.assertEqual(self.data(self.other)["selftests"],[])
            self.assertEqual(self.other.post(url,json={"authorized":True,"viewport":"desktop"}).status_code,429)
            self.clock.return_value+=121
            self.assertEqual(self.c.post(url,json={"authorized":True,"viewport":"desktop"}).status_code,201)
            self.clock.return_value+=121
            self.assertEqual(self.c.post(url,json={"authorized":True,"viewport":"desktop"}).status_code,429)
            self.assertEqual(len(self.c.get("/api/browser-journeys/export").json()["selftests"]),2)

    def test_selftest_real_pipeline_inert_and_failure_stage(self):
        pw=MagicMock();browser=pw.chromium.launch.return_value;ctx=browser.new_context.return_value;page=ctx.new_page.return_value
        manager=MagicMock();manager.__enter__.return_value=pw
        page.evaluate.side_effect=[{"height":800,"width":390,"viewport":390},True,{"height":2000,"width":390,"viewport":390},True]
        with patch("playwright.sync_api.sync_playwright",return_value=manager),patch("ztin.browser_journeys.fetch_page") as network:
            result,_,evidence=self.run_original(None,"mobile",j.SELFTEST_STEPS)
            self.assertEqual(result,"passed");self.assertEqual(len(evidence),2)
            self.assertTrue(all(r["source"]=="fixed_local_fixture" and r["render_ms"]>=0 and r["checks"]["scroll"] for r in evidence))
            self.assertEqual(evidence[1]["outline_height"],2000)
            network.assert_not_called()
            page.set_content.side_effect=RuntimeError("private internal exception")
            result,_,evidence=self.run_original(None,"mobile",j.SELFTEST_STEPS)
            self.assertEqual(result,"browser_render_error");self.assertEqual(evidence[0]["failure_stage"],"render")
            self.assertNotIn("private internal exception",json.dumps(evidence))
            network.assert_not_called()
            pw.chromium.launch.side_effect=RuntimeError("private path")
            result,_,evidence=self.run_original(None,"mobile",j.SELFTEST_STEPS)
            self.assertEqual(result,"browser_launch_error");self.assertEqual(evidence,[])

    @staticmethod
    def png(viewport="desktop",value=0):
        import struct,zlib
        from ztin.browser_sessions import VIEWPORTS
        w,h=VIEWPORTS[viewport]["width"],VIEWPORTS[viewport]["height"]
        def chunk(kind,data):
            return struct.pack(">I",len(data))+kind+data+struct.pack(">I",zlib.crc32(kind+data))
        return b"\x89PNG\r\n\x1a\n"+chunk(b"IHDR",struct.pack(">IIBBBBB",w,h,8,2,0,0,0))+chunk(b"IDAT",zlib.compress((b"\0"+bytes([value])*w*3)*h))+chunk(b"IEND",b"")

    def test_visual_capture_pipeline(self):
        png=self.png("mobile")
        self.assertIsNotNone(j.png_metadata(png,"mobile"))
        self.assertIsNone(j.png_metadata(png,"desktop"))
        self.assertIsNone(j.png_metadata(b"not png","mobile"))
        self.assertIsNone(j.png_metadata(png+b"x"*j.MAX_PNG_BYTES,"mobile"))
        pw=MagicMock();browser=pw.chromium.launch.return_value;ctx=browser.new_context.return_value;page=ctx.new_page.return_value
        manager=MagicMock();manager.__enter__.return_value=pw
        page.evaluate.side_effect=[{"height":800,"width":390,"viewport":390},True,None,{"height":2000,"width":390,"viewport":390},True,None]
        page.screenshot.return_value=png
        visuals={}
        with patch("playwright.sync_api.sync_playwright",return_value=manager),patch("ztin.browser_journeys.fetch_page") as network:
            state,_,evidence=self.run_original(None,"mobile",j.SELFTEST_STEPS,visuals)
            self.assertEqual(state,"passed")
            self.assertEqual(set(visuals),set(j.SELFTEST_PAGES))
            self.assertEqual(page.screenshot.call_count,2)
            self.assertFalse(page.screenshot.call_args.kwargs["full_page"])
            self.assertTrue(all(r["visual_state"]=="captured" for r in evidence))
            with self.assertRaises(ValueError):
                self.run_original("https://one.example.org","mobile",j.SELFTEST_STEPS,{})
            network.assert_not_called()

    def test_visual_baseline_isolation_comparison_and_retention(self):
        url="/api/browser-journeys/selftest"; baseline="/api/browser-journeys/visual/baseline"
        shade=0
        def run(target,viewport,steps,visual):
            self.assertIsNone(target)
            visual["/fixture/start"]=self.png(viewport,shade)
            visual["/fixture/detail"]=self.png(viewport)
            return "passed",20,[{"path":p,"state":"passed"} for p in j.SELFTEST_PAGES]
        self.run.side_effect=run
        def create(viewport="desktop"):
            response=self.c.post(url,json={"authorized":True,"viewport":viewport,"capture_visual":True})
            self.assertEqual(response.status_code,201,response.text)
            self.clock.return_value+=121
            return response.json()
        with patch.object(j,"VISUAL_HISTORY",1):
            first=create()
            rid=first["id"]; image=f"/api/browser-journeys/visual/{rid}/0"
            self.assertEqual(len(first["visuals"]),2)
            self.assertTrue(all(v["comparison"]=="no_baseline" for v in first["visuals"]))
            self.assertEqual(self.c.get(image).content,self.png())
            self.assertEqual(self.c.get(image).headers["content-type"],"image/png")
            self.assertEqual(self.c.get(image).headers["cache-control"],"no-store")
            self.assertEqual(self.other.get(image).status_code,404)
            self.assertEqual(self.c.post(baseline,json={"run_id":rid,"confirm":False}).status_code,403)
            self.assertEqual(self.other.post(baseline,json={"run_id":rid,"confirm":True}).status_code,404)
            self.assertEqual(self.c.post(baseline,json={"run_id":rid,"confirm":True}).status_code,200)
            shade=1
            second=create()
            result={v["path"]:v["comparison"] for v in second["visuals"]}
            self.assertEqual(result,{"/fixture/start":"changed","/fixture/detail":"matches"})
            third=create("mobile")
            self.assertTrue(all(v["comparison"]=="no_baseline" for v in third["visuals"]))
            self.assertEqual(self.c.get(image).status_code,200)
            self.assertEqual(self.c.get(f"/api/browser-journeys/visual/{second['id']}/0").status_code,404)
            self.assertEqual(self.data(self.other)["visual_baselines"],[])
            export=self.c.get("/api/browser-journeys/export").json()
            self.assertEqual(export["visual_baselines"][0]["run_id"],rid)
            self.assertTrue(all("png" not in v for r in export["selftests"] for v in r["visuals"]))
            self.assertIn("img-src 'self'",self.c.get("/browser-journeys").headers["content-security-policy"])
            self.assertEqual(self.c.post(baseline,json={"run_id":second["id"],"confirm":True}).status_code,409)
