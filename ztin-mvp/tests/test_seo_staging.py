"""V7.1 byte-preserving local source import, approval, export and restoration."""
import json
import unittest
from fixture_db import fixture_connection
from ztin.app import create_app
from ztin.seo_crawler import EvidenceParser
from ztin.seo_remediation import digest
from ztin.seo_staging import patch_html
from fastapi import HTTPException
import test_seo_remediation as rehearsal

RAW='<!doctype html>\r\n<html lang="en"><head><meta charset="utf-8"></head><body><h1>Dubai – test</h1></body></html>\r\n'

class Staging(unittest.IsolatedAsyncioTestCase):
    asyncSetUp=rehearsal.Rehearsal.asyncSetUp
    account=rehearsal.Rehearsal.account
    proposal=rehearsal.Rehearsal.proposal
    async def ready(self,code="title_missing"):
        pid=await self.proposal(code=code,approved=True)
        parser=EvidenceParser("example.org");parser.feed(RAW);parser.close()
        with fixture_connection(self.path) as c:
            # Fixture source bytes are injected into the observation before the quality review.
            c.execute("UPDATE seo_crawl_observations SET sha256=?,bytes=?,fields=?",(digest(RAW),len(RAW.encode()),json.dumps(parser.result())))
        r=await self.owner.get(f"/api/seo-repair-intelligence/proposals/{pid}");self.assertEqual(r.status_code,200,r.text)
        h=r.json()["hash"];r=await self.owner.post(f"/api/seo-repair-intelligence/proposals/{pid}/review",json={"expected_hash":h,"decision":"approved_for_planning","confirm":True});self.assertEqual(r.status_code,201,r.text)
        return {"proposal_id":pid,"quality_hash":h,"source_html":RAW,"replacement":"Dubai & property","confirm_owned_copy":True}
    async def prepare(self,body,client=None):
        return await (client or self.owner).post("/api/seo-staging",json=body)
    async def action(self,p,action,client=None,**changes):
        return await (client or self.owner).post(f"/api/seo-staging/{p['id']}/{action}",json={"expected_hash":p["hash"],"confirm":True,**changes})
    async def test_full_workflow_exact_export_and_restoration(self):
        body=await self.ready();listing=await self.owner.get("/api/seo-staging");self.assertEqual(listing.status_code,200,listing.text);self.assertEqual(listing.json()["candidates"][0]["source_hash"],digest(RAW));r=await self.prepare(body);self.assertEqual(r.status_code,201,r.text);p=r.json()
        self.assertEqual((await self.action(p,"apply")).status_code,409)
        self.assertEqual((await self.action(p,"approve",expected_hash="0"*64)).status_code,409)
        self.assertEqual((await self.action(p,"approve")).status_code,200)
        self.assertEqual((await self.action(p,"apply",confirm=False)).status_code,422)
        self.assertEqual((await self.action(p,"apply")).json()["state"],"applied")
        base=f"/api/seo-staging/{p['id']}"
        r=await self.owner.get(base+"/export/current");self.assertEqual(r.status_code,200,r.text)
        self.assertEqual(r.content,RAW.replace("</head>","<title>Dubai &amp; property</title></head>").encode())
        self.assertIn("attachment",r.headers["content-disposition"])
        self.assertEqual((await self.owner.get(base+"/export/backup")).content,RAW.encode())
        restored=await self.account("owner@example.org",create_app(self.path),True)
        self.assertEqual((await self.action(p,"rollback",restored)).json()["state"],"rolled_back")
        self.assertEqual((await restored.get(base+"/export/current")).content,RAW.encode())
        self.assertEqual([x["action"] for x in (await restored.get(base)).json()["history"]],["backup_verified","approve","apply","rollback"])
    async def test_description_patch_and_duplicate(self):
        body=await self.ready("description_missing");r=await self.prepare(body);self.assertEqual(r.status_code,201,r.text);p=r.json()
        self.assertEqual((await self.prepare(body)).status_code,409)
        self.assertEqual((await self.action(p,"approve")).status_code,200)
        self.assertEqual((await self.action(p,"apply")).status_code,200)
        r=await self.owner.get(f"/api/seo-staging/{p['id']}/export/current")
        self.assertEqual(r.content,RAW.replace("</head>",'<meta name="description" content="Dubai &amp; property"></head>').encode())
    async def test_hash_mismatch_consent_and_isolation(self):
        body=await self.ready()
        self.assertEqual((await self.prepare({**body,"source_html":RAW+" "})).status_code,409)
        self.assertEqual((await self.prepare({**body,"confirm_owned_copy":False})).status_code,422)
        self.assertEqual((await self.prepare(body,self.other)).status_code,404)
        r=await self.prepare(body);self.assertEqual(r.status_code,201,r.text);p=r.json()
        self.assertEqual((await self.action(p,"approve",self.other)).status_code,404)
        self.assertEqual((await self.other.get(f"/api/seo-staging/{p['id']}/export/backup")).status_code,404)
    async def test_new_crawl_blocks_apply(self):
        r=await self.prepare(await self.ready());self.assertEqual(r.status_code,201,r.text);p=r.json()
        self.assertEqual((await self.action(p,"approve")).status_code,200)
        await self.proposal()
        self.assertEqual((await self.action(p,"apply")).status_code,409)
    async def test_tampered_backup_and_current(self):
        r=await self.prepare(await self.ready());self.assertEqual(r.status_code,201,r.text);p=r.json()
        self.assertEqual((await self.action(p,"approve")).status_code,200)
        with fixture_connection(self.path) as c:c.execute("UPDATE seo_staging_repairs SET current='tampered'")
        self.assertEqual((await self.action(p,"apply")).status_code,409)
        with fixture_connection(self.path) as c:c.execute("UPDATE seo_staging_repairs SET original='tampered'")
        self.assertEqual((await self.owner.get(f"/api/seo-staging/{p['id']}/export/backup")).status_code,409)
    async def test_page_and_local_origin(self):
        self.assertEqual((await self.owner.get("/seo-staging")).status_code,200)
        self.assertEqual((await self.owner.get("/static/seo-staging.js")).status_code,200)
        self.assertEqual((await self.owner.get("/api/seo-staging",headers={"Origin":"https://outside.example"})).status_code,403)

class Parser(unittest.TestCase):
    def test_refuses_existing_duplicate_or_ambiguous_elements(self):
        for raw in [RAW.replace("</head>","<title></title></head>"),RAW.replace("</head>","<template></template></head>"),RAW.replace("</head>","</head></head>"),RAW.replace("<head>","<head/>"),RAW.replace("</head>","text</head>")]:
            with self.assertRaises(HTTPException):patch_html(raw,"title","Test title","example.org")
