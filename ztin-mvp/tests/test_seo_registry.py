"""Owner-attested registry acceptance using isolated local data, not live websites."""
import tempfile
import unittest
from pathlib import Path
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import httpx
from fixture_db import fixture_connection
from ztin.app import create_app


class RegistryTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)/"registry.db"
        self.app=create_app(self.path)
        self.owner=await self.account("owner@example.org")
        self.other=await self.account("other@example.org")
        self.sid=(await self.owner.post("/api/sites",json={"name":"Website","url":"https://example.org"})).json()["id"]
        self.other_id=(await self.other.post("/api/sites",json={"name":"Other","url":"https://other.example.org"})).json()["id"]
        self.payload={"targets":[{"site_id":self.sid,"version":0,"url":"https://example.org"}],"platform":"wordpress",
                      "cadence_hours":24,"checks":["technical","content"],"priority":"normal","valid_days":90,
                      "evidence_reference":"owner-approval-01","authorized":True}

    async def account(self,email,app=None,login=False):
        client=httpx.AsyncClient(transport=httpx.ASGITransport(app=app or self.app),base_url="http://127.0.0.1:8001")
        self.addAsyncCleanup(client.aclose)
        body={"email":email,"password":"registry-test-password"}
        if not login:body["name"]="Registry test"
        result=await client.post("/api/auth/"+("login" if login else "signup"),json=body)
        self.assertEqual(result.status_code,200 if login else 201,result.text)
        return client

    async def inventory(self,client=None):
        result=await (client or self.owner).get("/api/seo-registry")
        self.assertEqual(result.status_code,200,result.text)
        return result.json()

    async def test_attest_expiry_revocation_history_and_restart(self):
        d=await self.inventory()
        self.assertFalse(d["worker_enabled"])
        self.assertFalse(d["write_enabled"])
        self.assertEqual(len(d["agents"]),18)
        self.assertEqual(d["summary"]["not_enrolled"],1)
        r=await self.owner.post("/api/seo-registry/policy",json=self.payload)
        self.assertEqual(r.status_code,200,r.text)
        self.assertEqual((await self.inventory())["sites"][0]["state"],"attested_read_only")
        self.assertEqual((await self.owner.post("/api/seo-registry/policy",json=self.payload)).status_code,409)
        with patch("ztin.seo_registry.clock",return_value=datetime.now(timezone.utc)+timedelta(days=91)):
            self.assertEqual((await self.inventory())["sites"][0]["state"],"expired")
        self.assertEqual((await self.other.get("/api/seo-registry/history",params={"site_id":self.sid})).status_code,404)
        target={**self.payload["targets"][0],"version":1}
        self.assertEqual((await self.owner.post("/api/seo-registry/revoke",json={"targets":[target],"confirm":False})).status_code,422)
        r=await self.owner.post("/api/seo-registry/revoke",json={"targets":[target],"confirm":True})
        self.assertEqual(r.status_code,200,r.text)
        restored=create_app(self.path)
        owner=await self.account("owner@example.org",app=restored,login=True)
        self.assertEqual((await self.inventory(owner))["sites"][0]["state"],"revoked")
        d=(await owner.get("/api/seo-registry/history",params={"site_id":self.sid,"limit":1})).json()
        self.assertEqual(d["history"][0]["action"],"revoke")
        d=(await owner.get("/api/seo-registry/history",params={"site_id":self.sid,"before":d["next_before"]})).json()
        self.assertEqual(d["history"][0]["action"],"attest")

    async def test_batch_atomic_isolation_and_stale_scope(self):
        for change,status in (({"authorized":False},422),({"targets":[self.payload["targets"][0],{"site_id":self.other_id,"version":0,"url":"https://other.example.org"}]},404),
                              ({"targets":[self.payload["targets"][0]]*2},422),({"targets":[{**self.payload["targets"][0],"url":"https://www.example.org"}]},409),
                              ({"checks":["technical","technical"]},422),({"write_enabled":True},422)):
            r=await self.owner.post("/api/seo-registry/policy",json={**self.payload,**change})
            self.assertEqual(r.status_code,status,r.text)
        self.assertEqual((await self.inventory())["summary"]["not_enrolled"],1)
        r=await self.owner.post("/api/seo-registry/policy",json=self.payload)
        self.assertEqual(r.status_code,200,r.text)
        with fixture_connection(self.path) as c:
            c.execute("UPDATE sites SET url='https://www.example.org' WHERE id=?",(self.sid,))
        self.assertEqual((await self.inventory())["sites"][0]["state"],"scope_changed")
        self.assertEqual((await self.inventory(self.other))["summary"]["not_enrolled"],1)

    async def test_320_site_batch(self):
        with fixture_connection(self.path) as c:
            uid=c.execute("SELECT account_id FROM sites WHERE id=?",(self.sid,)).fetchone()[0]
            c.executemany("INSERT INTO sites(account_id,name,url,demo,created) VALUES(?,?,?,0,'fixture')",
                          [(uid,f"Site {i}",f"https://site{i}.example.org") for i in range(319)])
        d=await self.inventory()
        self.assertEqual(len(d["sites"]),320)
        targets=[{"site_id":s["id"],"version":s["version"],"url":s["url"]} for s in d["sites"]]
        r=await self.owner.post("/api/seo-registry/policy",json={**self.payload,"targets":targets})
        self.assertEqual(r.status_code,200,r.text)
        self.assertEqual(r.json()["updated"],320)
        self.assertEqual((await self.inventory())["summary"]["attested_read_only"],320)

    async def test_demo_and_cross_origin(self):
        with fixture_connection(self.path) as c:
            c.execute("UPDATE sites SET demo=1 WHERE id=?",(self.sid,))
        self.assertEqual((await self.inventory())["sites"],[])
        self.assertEqual((await self.owner.post("/api/seo-registry/policy",json=self.payload)).status_code,409)
        self.assertEqual((await self.owner.get("/api/seo-registry",headers={"Origin":"https://untrusted.example"})).status_code,403)
