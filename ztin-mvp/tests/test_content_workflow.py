import json
import sqlite3
from fixture_db import fixture_connection
import tempfile
import unittest
from pathlib import Path

import httpx
from ztin.app import create_app
from ztin.seo_intelligence import capture
from ztin.content_workflow import same_origin


class ContentWorkflowTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)/"test.db"
        self.app=create_app(self.path)
        self.client=await self.account("editor@example.org")
        self.other=await self.account("other@example.org")
        r=await self.client.post("/api/sites",json={"name":"Editorial site","url":"https://example.org"})
        self.assertEqual(r.status_code,201)
        self.sid=r.json()["id"]
        r=await self.client.post(f"/api/portfolio/{self.sid}/profile",json={"search_property":"sc-domain:example.org"})
        self.assertEqual(r.status_code,200)
        self.save_report("2026-11-01","2026-11-07",30,100)
        self.save_report("2026-11-08","2026-11-14",40,200)

    async def account(self,email):
        c=httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app),base_url="http://testserver")
        self.addAsyncCleanup(c.aclose)
        r=await c.post("/api/auth/signup",json={"name":"Editor","email":email,"password":"long-password-123"})
        self.assertEqual(r.status_code,201)
        return c

    def save_report(self,start,end,clicks,impressions):
        ref="sc-domain:example.org"
        data={"property":ref,"start":start,"end":end,"totals":{"clicks":clicks,"impressions":impressions},
              "queries":[{"label":"helpful query","clicks":1,"impressions":60}],
              "pages":[{"label":"https://example.org/guide","clicks":2,"impressions":80}]}
        created=end+"T12:00:00"
        with fixture_connection(self.path) as c:
            c.execute("INSERT INTO portfolio_search_reports(site_id,start,end,property,totals,created) VALUES(?,?,?,?,?,?)",
                      (self.sid,start,end,ref,json.dumps(data["totals"]),created))
            self.assertTrue(capture(c,self.sid,"https://example.org",ref,start,end,data,created))

    async def payload(self,dimension="page"):
        r=await self.client.get(f"/api/organic-pilots/seo/{self.sid}")
        row=next(x for x in r.json()["opportunities"] if x["dimension"]==dimension)
        return {"site_id":self.sid,"evidence_key":row["evidence_key"],"target_url":"https://example.org/guide",
            "title":"Helpful guide title","description":"Accurate description for an existing guide",
            "content_notes":"Review and improve the actual answers","internal_links":"Link from relevant existing pages",
            "channel":"owned_social","distribution":"Share a useful summary on our owned page","authorized":True}

    async def create(self):
        r=await self.client.post("/api/content-plans",json=await self.payload())
        self.assertEqual(r.status_code,201,r.text)
        return r.json()

    async def test_review_record_and_weekly_scope(self):
        d=await self.create()
        path=f"/api/content-plans/{d['id']}"
        h=d["payload_hash"]
        review={"expected_hash":h,"decision":"approved","authorized":True}
        self.assertEqual((await self.other.post(path+"/review",json=review)).status_code,404)
        self.assertEqual((await self.other.get(f"/api/content-plans/{self.sid}")).status_code,404)
        self.assertEqual((await self.client.post(path+"/review",json={**review,"expected_hash":"0"*64})).status_code,409)
        self.assertEqual((await self.client.post(path+"/review",json={**review,"authorized":False})).status_code,422)
        complete={"expected_hash":h,"evidence":"Manual revision evidence and approved owned post","authorized":True}
        self.assertEqual((await self.client.post(path+"/complete",json=complete)).status_code,409)
        self.assertEqual((await self.client.post(path+"/review",json=review)).status_code,200)
        self.assertEqual((await self.client.post(path+"/review",json=review)).status_code,409)
        self.assertEqual((await self.client.post(path+"/complete",json=complete)).status_code,200)
        self.assertEqual((await self.client.post(path+"/complete",json=complete)).status_code,409)
        data=(await self.client.get(f"/api/content-plans/{self.sid}")).json()
        self.assertEqual(data["plans"][0]["state"],"recorded")
        self.assertEqual(data["weekly"]["state"],"ready")
        self.assertEqual(data["weekly"]["clicks_delta"],10)
        self.assertEqual(data["weekly"]["impressions_delta"],100)

    async def test_stale_duplicate_and_page_validation(self):
        p=await self.payload()
        for url in ("https://other.example.org/guide","https://example.org/other","https://example.org:444/guide","https://example.org@other.org/guide"):
            self.assertEqual((await self.client.post("/api/content-plans",json={**p,"target_url":url})).status_code,422)
        self.assertEqual((await self.client.post("/api/content-plans",json={**p,"authorized":False})).status_code,422)
        self.assertEqual((await self.client.post("/api/content-plans",json={**p,"distribution":""})).status_code,422)
        q=await self.payload("query")
        self.assertEqual((await self.client.post("/api/content-plans",json={**q,"target_url":"https://example.org/other"})).status_code,201)
        d=await self.create()
        self.assertEqual((await self.client.post("/api/content-plans",json=p)).status_code,409)
        self.save_report("2026-11-15","2026-11-21",40,200)
        self.assertEqual((await self.client.post("/api/content-plans",json=p)).status_code,409)
        review={"expected_hash":d["payload_hash"],"decision":"approved","authorized":True}
        path=f"/api/content-plans/{d['id']}/review"
        self.assertEqual((await self.client.post(path,json=review)).status_code,409)
        self.assertEqual((await self.client.post(path,json={**review,"decision":"rejected"})).status_code,200)

    async def test_property_change_and_unauthenticated(self):
        await self.client.post(f"/api/portfolio/{self.sid}/profile",json={"search_property":"https://example.org/"})
        result=(await self.client.get(f"/api/content-plans/{self.sid}")).json()
        self.assertEqual(result["weekly"]["state"],"unavailable")
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app),base_url="http://testserver") as anon:
            self.assertEqual((await anon.get(f"/api/content-plans/{self.sid}")).status_code,401)
        self.assertFalse(same_origin("https://example.org","https://example.org\\@evil.org/"))
        self.assertTrue(same_origin("https://example.org","https://example.org:443/path"))
        self.assertFalse(same_origin("https://example.org","https://example.org:0/path"))
        self.assertFalse(same_origin("https://example.org","https://@example.org/path"))

