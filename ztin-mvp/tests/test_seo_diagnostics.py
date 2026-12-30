"""Offline diagnostics acceptance with stored synthetic crawl observations."""
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
import httpx
from fixture_db import fixture_connection
from ztin.app import create_app
from ztin.seo_diagnostics import assess, AIDraft

GOOD={"title_count":1,"title_characters":20,"meta_description_count":1,"h1_count":1,"canonical_count":1,"missing_alt_attribute":0,"meta_robots_noindex":False}
BAD={**GOOD,"title_count":0,"title_characters":0,"meta_robots_noindex":True,"missing_alt_attribute":2}

class Rules(unittest.TestCase):
    def test_metadata_and_unknown(self):
        o=dict(path="/",state="ok",http_status=200,mime="text/html",complete=1,fields=json.dumps(BAD))
        results={a[0]:a[1] for a in assess(o)}
        self.assertEqual({k for k,v in results.items() if v=="flagged"},{"title_missing","alt_missing","noindex"})
        o["complete"]=0;results={a[0]:a[1] for a in assess(o)}
        self.assertEqual(results["title_missing"],"unknown");self.assertEqual(results["collection"],"flagged")
        o.update(complete=1,fields=json.dumps({"title_count":True}))
        self.assertEqual({a[0]:a[1] for a in assess(o)}["title_missing"],"unknown")
    def test_http_and_redirect(self):
        o=dict(path="/",state="http_error",http_status=503,mime="text/html",complete=0,fields="{}")
        r={a[0]:a[1:3] for a in assess(o)}
        self.assertEqual(r["http_availability"],("flagged","critical"))
        self.assertEqual(r["noindex"][0],"unknown")
        o.update(state="redirect",http_status=301)
        self.assertEqual({a[0]:a[1] for a in assess(o)}["redirect"],"flagged")

class Diagnostics(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)/"diag.db";self.app=create_app(self.path)
        self.owner=await self.account("owner@example.org");self.other=await self.account("other@example.org")
        self.sid=(await self.owner.post("/api/sites",json={"name":"Fixture","url":"https://example.org"})).json()["id"]
        with fixture_connection(self.path) as c:self.uid=c.execute("SELECT account_id FROM sites WHERE id=?",(self.sid,)).fetchone()[0]
        self.policy={"targets":[{"site_id":self.sid,"version":0,"url":"https://example.org"}],"platform":"wordpress","cadence_hours":24,"checks":["technical"],"priority":"normal","valid_days":90,"evidence_reference":"fixture approval","authorized":True}
        r=await self.owner.post("/api/seo-registry/policy",json=self.policy);self.assertEqual(r.status_code,200,r.text)
    async def account(self,email,app=None,login=False):
        c=httpx.AsyncClient(transport=httpx.ASGITransport(app=app or self.app),base_url="http://127.0.0.1:8001");self.addAsyncCleanup(c.aclose)
        r=await c.post("/api/auth/"+("login" if login else "signup"),json={"email":email,"password":"diag-test-password",**({} if login else {"name":"Fixture"})})
        self.assertEqual(r.status_code,200 if login else 201,r.text);return c
    def seed(self,fields=BAD,complete=1,state="completed",path="/"):
        now=int(time.time())
        with fixture_connection(self.path) as c:
            j=c.execute("INSERT INTO seo_crawl_jobs(site_id,account_id,host,url,policy_version,state,created,expires,finished) VALUES(?,?,?,?,?,?,?,?,?)",(self.sid,self.uid,"example.org","https://example.org",1,state,now,now+3600,now)).lastrowid
            c.execute("INSERT INTO seo_crawl_observations(job_id,path,state,http_status,mime,bytes,complete,sha256,fields,created) VALUES(?,?,?,?,?,?,?,?,?,?)",(j,path,"ok" if complete else "truncated",200,"text/html",100,complete,"a"*64,json.dumps(fields),now))
        return j
    async def analyze(self,j):
        r=await self.owner.post(f"/api/seo-diagnostics/jobs/{j}/analyze",json={});self.assertEqual(r.status_code,200,r.text);return r.json()
    async def detail(self,j,client=None):
        r=await (client or self.owner).get(f"/api/seo-diagnostics/jobs/{j}");self.assertEqual(r.status_code,200,r.text);return r.json()
    async def test_history_backfill_restart_and_isolation(self):
        a=self.seed();self.assertTrue((await self.analyze(a))["created"]);self.assertFalse((await self.analyze(a))["created"])
        b=self.seed({},0,"partial");await self.analyze(b)
        d=await self.detail(b);self.assertEqual(next(f for f in d["findings"] if f["code"]=="title_missing")["change"],"not_assessed")
        c=self.seed(GOOD);await self.analyze(c)
        d=await self.detail(c);self.assertEqual(next(f for f in d["findings"] if f["code"]=="title_missing")["result"],"clear")
        x=self.seed();await self.analyze(x);y=self.seed(GOOD);await self.analyze(y)
        self.assertEqual(next(f for f in (await self.detail(y))["findings"] if f["code"]=="title_missing")["change"],"reobserved_clear")
        self.assertEqual((await self.other.get(f"/api/seo-diagnostics/jobs/{a}")).status_code,404)
        self.assertEqual((await self.other.post(f"/api/seo-diagnostics/jobs/{a}/analyze",json={})).status_code,404)
        restored=await self.account("owner@example.org",create_app(self.path),True)
        self.assertEqual(len((await self.detail(a,restored))["findings"]),len((await self.detail(a))["findings"]))
    async def test_proposal_exact_hash_and_revocation(self):
        j=self.seed();await self.analyze(j);f=next(f for f in (await self.detail(j))["findings"] if f["code"]=="title_missing")
        path=f"/api/seo-diagnostics/findings/{f['id']}/proposals"
        self.assertEqual((await self.other.post(path,json={})).status_code,404)
        r=await self.owner.post(path,json={});self.assertEqual(r.status_code,201,r.text);p=r.json()
        review=f"/api/seo-diagnostics/proposals/{p['id']}/review"
        self.assertEqual((await self.owner.post(review,json={"decision":"approved","expected_hash":"b"*64})).status_code,409)
        self.assertEqual((await self.other.post(review,json={"decision":"approved","expected_hash":p["hash"]})).status_code,404)
        r=await self.owner.post(review,json={"decision":"approved","expected_hash":p["hash"]});self.assertEqual(r.status_code,200,r.text);self.assertIn("none",r.json()["execution"])
        self.assertEqual((await self.owner.post(review,json={"decision":"approved","expected_hash":p["hash"]})).status_code,409)
        p=(await self.owner.post(path,json={})).json()
        self.seed(GOOD)
        self.assertEqual((await self.owner.post(f"/api/seo-diagnostics/proposals/{p['id']}/review",json={"decision":"approved","expected_hash":p["hash"]})).status_code,409)
        self.assertEqual((await self.owner.post(path,json={})).status_code,409)
    async def test_ai_consent_and_mocked_draft(self):
        j=self.seed();await self.analyze(j);f=next(f for f in (await self.detail(j))["findings"] if f["code"]=="noindex")
        path=f"/api/seo-diagnostics/findings/{f['id']}/proposals"
        with patch("ztin.seo_diagnostics.ai_draft",return_value={"recommendation":"Confirm intended indexing directive","validation":"Review the static directive","caveat":"May be intentional"}) as ai:
            self.assertEqual((await self.owner.post(path,json={"mode":"ai","consent":False})).status_code,422);ai.assert_not_called()
            self.assertEqual((await self.owner.post(path,json={"mode":"ai","consent":True})).status_code,201);ai.assert_called_once()
        r=await self.owner.post("/api/seo-registry/revoke",json={"targets":[{**self.policy["targets"][0],"version":1}],"confirm":True});self.assertEqual(r.status_code,200)
        self.assertEqual((await self.owner.post(path,json={})).status_code,409)
    async def test_local_page_and_scope(self):
        self.assertEqual((await self.owner.get("/seo-diagnostics")).status_code,200)
        self.assertEqual((await self.owner.get("/static/seo-diagnostics.js")).status_code,200)
        self.assertEqual((await self.owner.get("/api/seo-diagnostics",headers={"Origin":"https://outside.example"})).status_code,403)
        self.assertEqual((await self.other.get("/api/seo-diagnostics",params={"site_id":self.sid})).status_code,404)
