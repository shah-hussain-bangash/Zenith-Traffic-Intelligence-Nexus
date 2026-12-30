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


class WebsitePortfolioTests(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.path = Path(d.name) / "portfolio.db"
        self.app = create_app(self.path)
        self.client = TestClient(self.app, base_url="http://127.0.0.1:8001")
        self.other = TestClient(self.app, base_url="http://127.0.0.1:8001")
        for i, c in enumerate((self.client, self.other)):
            self.addCleanup(c.close)
            self.assertEqual(c.post("/api/auth/signup", json={"name":"Portfolio","email":f"portfolio{i}@example.org","password":"test-password-123"}).status_code,201)
        self.network = patch("ztin.website_monitor.diagnostic")
        self.probe = self.network.start()
        self.addCleanup(self.network.stop)
        self.google = patch("ztin.sync.credential")
        self.oauth = self.google.start()
        self.addCleanup(self.google.stop)

    def imp(self, text, confirm=False, client=None):
        return (client or self.client).post("/api/website-portfolio/import", json={"csv_text":text,"confirm":confirm})

    def snapshot(self, client=None):
        r = (client or self.client).get("/api/website-portfolio")
        self.assertEqual(r.status_code,200)
        return r.json()

    def register(self, url, client=None):
        r = (client or self.client).post("/api/sites", json={"name":"Site","url":url})
        self.assertEqual(r.status_code,201)
        return r.json()["id"]

    def test_320_sites_preview_import_and_repeat(self):
        text = "name,url,project,category,client\n"+"\n".join(f"Website {i},https://site{i}.example.org,Zenith,Property,Client" for i in range(320))
        p = self.imp(text).json()
        self.assertEqual((p["new"],p["added"],p["invalid"]),(320,0,0))
        self.assertEqual(self.snapshot()["summary"]["total"],0)
        self.assertEqual(self.imp(text,True).json()["added"],320)
        result = self.snapshot()
        self.assertEqual(result["summary"]["total"],320)
        self.assertEqual(result["summary"]["setup"],320)
        self.assertEqual(result["summary"]["sampled"],0)
        self.assertEqual(result["sites"][0]["project"],"Zenith")
        self.assertEqual(self.imp(text,True).json()["duplicate"],320)
        self.assertEqual(self.snapshot(self.other)["summary"]["total"],0)
        self.probe.assert_not_called()
        self.oauth.assert_not_called()
        with fixture_connection(self.path) as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM website_monitor_jobs").fetchone()[0],0)
            self.assertEqual(c.execute("SELECT COUNT(*) FROM sync_jobs").fetchone()[0],0)

    def test_invalid_atomic_and_limit(self):
        text = "name,url\nGood,https://good.example.org\nBad,https://bad.example.org/page"
        self.assertEqual(self.imp(text).json()["invalid"],1)
        self.assertEqual(self.imp(text,True).status_code,422)
        self.assertEqual(self.snapshot()["summary"]["total"],0)
        for url in ("https://127.0.0.1","https://user@a.example.org","https://a.example.org:8080","https://a.example.org?","https://a..example.org"):
            self.assertEqual(self.imp("name,url\nBad,"+url).json()["invalid"],1)
        self.assertEqual(self.imp("name,url\n"+"\n".join("A,https://a.example.org" for _ in range(501))).status_code,422)
        self.assertEqual(self.imp("name,url,url\nA,https://a.example.org,https://b.example.org").status_code,422)

    def test_duplicates_preserve_existing_and_www(self):
        sid = self.register("https://example.org:443")
        r = self.imp("name,url,project\nNew,https://EXAMPLE.org/,Overwrite\nWWW,https://www.example.org,New project\nWWW 2,https://www.example.org/,",True).json()
        self.assertEqual((r["added"],r["duplicate"]),(1,2))
        original = next(x for x in self.snapshot()["sites"] if x["id"]==sid)
        self.assertEqual((original["name"],original["project"]),("Site",""))

    def test_classification_export_and_local_boundary(self):
        sid = self.register("https://example.org")
        path = f"/api/website-portfolio/{sid}/classification"
        self.assertEqual(self.other.post(path,json={"project":"Unauthorized"}).status_code,404)
        self.assertEqual(self.client.post(path,json={"project":"Real estate","category":"Investment"}).status_code,200)
        self.assertEqual(self.snapshot()["sites"][0]["category"],"Investment")
        self.assertEqual(self.other.get(f"/api/website-portfolio/export?site_id={sid}").status_code,404)
        r = self.client.get(f"/api/website-portfolio/export?site_id={sid}")
        self.assertEqual(r.status_code,200)
        self.assertEqual(r.json()["sites"][0]["id"],sid)
        self.assertIn("attachment",r.headers["Content-Disposition"])
        self.assertEqual(self.client.get("/api/website-portfolio",headers={"Origin":"https://other.example.org"}).status_code,403)
        self.assertEqual(self.client.get("/website-portfolio").status_code,200)
        self.assertIn("default-src 'none'",self.client.get("/website-portfolio").headers["Content-Security-Policy"])
        self.assertEqual(self.client.get("/static/website-portfolio.js").status_code,200)
        self.assertEqual(self.client.get("/static/website-portfolio.css").status_code,200)
        self.assertEqual(self.client.get("/api/website-portfolio/template").text.strip(),"name,url,project,category,client")
        anonymous = TestClient(self.app,base_url="http://127.0.0.1:8001")
        self.addCleanup(anonymous.close)
        self.assertEqual(anonymous.get("/api/website-portfolio").status_code,401)

    def test_monitor_evidence_and_google_reference_match(self):
        sid = self.register("https://example.org")
        other = self.register("https://other.example.org")
        stamp = int(time.time())
        with fixture_connection(self.path) as c:
            c.execute("INSERT INTO site_profiles(site_id,ga4_property,search_property) VALUES(?,?,?)",(sid,"123","sc-domain:example.org"))
            c.execute("INSERT INTO advanced_ga4_reports(site_id,start,end,payload,created) VALUES(?,?,?,?,?)",
                      (sid,"2026-12-01","2026-12-02",json.dumps({"property_id":"456","hostname":"example.org","totals":{"sessions":1}}),"2026-12-03"))
            c.execute("INSERT INTO portfolio_search_reports VALUES(?,?,?,?,?,?)",(sid,"2026-12-01","2026-12-02","sc-domain:example.org","{}","2026-12-03"))
            job = c.execute("INSERT INTO website_monitor_jobs(site_id,host,url,mode,interval_minutes,max_runs,created,expires,next_run,state) VALUES(?,?,?,?,?,?,?,?,?,?)",
                            (sid,"example.org","https://example.org","head",60,1,stamp,stamp+86400,stamp,"completed")).lastrowid
            c.execute("INSERT INTO website_monitor_checks(job_id,host,started,finished,result,status_code,latency_ms,tls_state,certificate_expires) VALUES(?,?,?,?,?,?,?,?,?)",
                      (job,"example.org",stamp,stamp,"http_error",503,120,"verified",stamp+2*86400))
        with patch.dict(os.environ,{"ZTIN_QA_ALLOWED_HOSTS":"example.org","ZTIN_WEBSITE_MONITOR":"1",
                      f"ZTIN_SITE_{sid}_GA4_CLIENT_ID":"fixture",f"ZTIN_SITE_{sid}_GA4_CLIENT_SECRET":"fixture",f"ZTIN_SITE_{sid}_GA4_REFRESH_TOKEN":"fixture"}):
            r = self.snapshot()
            self.assertEqual(r["sites"][0]["id"],sid)
            self.assertEqual(r["sites"][0]["priority"],"critical")
            self.assertEqual(r["summary"]["sampled"],1)
            self.assertEqual(r["summary"]["ga4_reports"],0)
            self.assertEqual(r["summary"]["search_reports"],1)
            self.assertFalse(r["sites"][1]["allowed"])
            self.assertNotIn("fixture",json.dumps(r))
            self.assertIsNone(r["sites"][0]["providers"]["GA4"]["last_matching_report"])
            with fixture_connection(self.path) as c:
                c.execute("UPDATE advanced_ga4_reports SET payload=? WHERE site_id=?",
                          (json.dumps({"property_id":"123","hostname":"example.org","totals":{"sessions":4}}),sid))
            checked = self.snapshot()
            self.assertEqual(checked["summary"]["ga4_reports"],1)
            self.assertEqual(checked["sites"][0]["providers"]["GA4"]["state"],"saved_report")
        self.probe.assert_not_called()
        self.oauth.assert_not_called()


if __name__ == "__main__":
    unittest.main()

