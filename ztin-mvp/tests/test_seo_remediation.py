"""V6.4 fixture-only remediation; no external calls or production credentials."""
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
from fixture_db import fixture_connection
from ztin.app import create_app
from ztin.seo_remediation import policy

class Rehearsal(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)/"remediation.db";self.app=create_app(self.path)
        self.owner=await self.account("owner@example.org");self.other=await self.account("other@example.org")
        self.sid=(await self.owner.post("/api/sites",json={"name":"Fixture","url":"https://example.org"})).json()["id"]
        with fixture_connection(self.path) as c:self.uid=c.execute("SELECT account_id FROM sites WHERE id=?",(self.sid,)).fetchone()[0]
        self.policy={"targets":[{"site_id":self.sid,"version":0,"url":"https://example.org"}],"platform":"wordpress","cadence_hours":24,"checks":["technical"],"priority":"normal","valid_days":90,"evidence_reference":"fixture approval","authorized":True}
        r=await self.owner.post("/api/seo-registry/policy",json=self.policy);self.assertEqual(r.status_code,200,r.text)
    async def account(self,email,app=None,login=False):
        c=httpx.AsyncClient(transport=httpx.ASGITransport(app=app or self.app),base_url="http://127.0.0.1:8001");self.addAsyncCleanup(c.aclose)
        r=await c.post("/api/auth/"+("login" if login else "signup"),json={"email":email,"password":"remediation-test-password",**({} if login else {"name":"Fixture"})})
        self.assertEqual(r.status_code,200 if login else 201,r.text);return c
    async def proposal(self,code="title_missing",approved=True):
        now=int(time.time());fields={"title_count":0,"title_characters":0,"meta_description_count":0,"h1_count":0,"canonical_count":1,"missing_alt_attribute":0,"meta_robots_noindex":True}
        with fixture_connection(self.path) as c:
            j=c.execute("INSERT INTO seo_crawl_jobs(site_id,account_id,host,url,policy_version,state,created,expires,finished) VALUES(?,?,?,?,?,?,?,?,?)",(self.sid,self.uid,"example.org","https://example.org",1,"completed",now,now+3600,now)).lastrowid
            c.execute("INSERT INTO seo_crawl_observations(job_id,path,state,http_status,mime,bytes,complete,sha256,fields,created) VALUES(?,?,?,?,?,?,?,?,?,?)",(j,"/","ok",200,"text/html",100,1,"a"*64,json.dumps(fields),now))
        r=await self.owner.post(f"/api/seo-diagnostics/jobs/{j}/analyze",json={});self.assertEqual(r.status_code,200,r.text)
        r=await self.owner.get(f"/api/seo-diagnostics/jobs/{j}");f=next(f for f in r.json()["findings"] if f["code"]==code)
        r=await self.owner.post(f"/api/seo-diagnostics/findings/{f['id']}/proposals",json={});self.assertEqual(r.status_code,201,r.text);p=r.json()
        if approved:
            r=await self.owner.post(f"/api/seo-diagnostics/proposals/{p['id']}/review",json={"decision":"approved","expected_hash":p["hash"]});self.assertEqual(r.status_code,200,r.text)
        return p["id"]
    async def prepare(self,pid,replacement="Reviewed title",confirm=True,client=None):
        return await (client or self.owner).post(f"/api/seo-remediation/proposals/{pid}/prepare",json={"replacement":replacement,"confirm_fixture":confirm})
    async def draft(self,code="title_missing"):
        r=await self.prepare(await self.proposal(code));self.assertEqual(r.status_code,201,r.text);return r.json()
    async def review(self,p,decision="approved",h=None,client=None):
        return await (client or self.owner).post(f"/api/seo-remediation/plans/{p['id']}/review",json={"decision":decision,"expected_hash":h or p["hash"]})
    async def action(self,p,action="execute",h=None,confirm=True,client=None):
        return await (client or self.owner).post(f"/api/seo-remediation/plans/{p['id']}/{action}",json={"expected_hash":h or p["hash"],"confirm":confirm})
    async def detail(self,p,client=None):
        r=await (client or self.owner).get(f"/api/seo-remediation/plans/{p['id']}");self.assertEqual(r.status_code,200,r.text);return r.json()
    async def test_end_to_end_backup_validation_rollback_restart(self):
        p=await self.draft();self.assertEqual((await self.action(p)).status_code,409)
        self.assertEqual((await self.review(p,h="b"*64)).status_code,409)
        self.assertEqual((await self.review(p)).status_code,200)
        self.assertEqual((await self.action(p,confirm=False)).status_code,422)
        r=await self.action(p);self.assertEqual(r.status_code,200,r.text);self.assertEqual(r.json()["state"],"executed");self.assertFalse(r.json()["production_enabled"])
        d=await self.detail(p);self.assertEqual(json.loads(d["fixture"]["document"])["title"],"Reviewed title")
        self.assertEqual(json.loads(d["backup"]["document"])["title"],"")
        self.assertEqual([e["action"] for e in d["history"]],["prepared","approved","backup_created","validated"])
        self.assertEqual((await self.action(p)).status_code,409)
        restored=await self.account("owner@example.org",create_app(self.path),True)
        self.assertEqual((await self.action(p,"rollback",client=restored)).status_code,200)
        d=await self.detail(p,restored);self.assertEqual(d["fixture"]["document"],d["backup"]["document"])
        self.assertEqual(d["plan"]["state"],"rolled_back");self.assertEqual((await self.action(p,"rollback")).status_code,409)
    async def test_high_risk_and_unapproved_blocked(self):
        p=await self.proposal(approved=False);self.assertEqual((await self.prepare(p)).status_code,409)
        p=await self.proposal("noindex")
        self.assertEqual((await self.prepare(p)).status_code,409)
        self.assertFalse(policy("robots_policy")["rehearsal"])
        self.assertEqual(policy("description_missing")["risk"],"minor")
    async def test_isolation_duplicate_and_plaintext(self):
        p=await self.proposal();self.assertEqual((await self.prepare(p,client=self.other)).status_code,404)
        self.assertEqual((await self.prepare(p,replacement="<script>")).status_code,422)
        self.assertEqual((await self.prepare(p,confirm=False)).status_code,422)
        r=await self.prepare(p);self.assertEqual(r.status_code,201,r.text);plan=r.json()
        self.assertEqual((await self.prepare(p)).status_code,409)
        self.assertEqual((await self.review(plan,client=self.other)).status_code,404)
        self.assertEqual((await self.action(plan,client=self.other)).status_code,404)
        self.assertEqual((await self.other.get(f"/api/seo-remediation/plans/{plan['id']}")).status_code,404)
    async def test_stale_and_revoked(self):
        p=await self.draft();self.assertEqual((await self.review(p)).status_code,200)
        r=await self.owner.post("/api/seo-registry/revoke",json={"targets":[{**self.policy["targets"][0],"version":1}],"confirm":True});self.assertEqual(r.status_code,200)
        self.assertEqual((await self.action(p)).status_code,409)
    async def test_failed_postvalidation_restores_fixture(self):
        p=await self.draft();self.assertEqual((await self.review(p)).status_code,200)
        with patch("ztin.seo_remediation.verify_fixture",side_effect=[True,False]):
            r=await self.action(p);self.assertEqual(r.status_code,200,r.text);self.assertEqual(r.json()["state"],"failed")
        d=await self.detail(p);self.assertEqual(d["fixture"]["document"],d["backup"]["document"]);self.assertEqual(d["history"][-1]["action"],"validation_failed")
    async def test_tampered_fixture_and_rejected_plan(self):
        p=await self.draft();self.assertEqual((await self.review(p)).status_code,200)
        with fixture_connection(self.path) as c:c.execute("UPDATE seo_remediation_fixtures SET document='{}' WHERE plan_id=?",(p["id"],))
        self.assertEqual((await self.action(p)).status_code,409)
        p=await self.draft("description_missing");self.assertEqual((await self.review(p,"rejected")).status_code,200);self.assertEqual((await self.action(p)).status_code,409)
    async def test_chatgpt_sites_profile_and_newer_evidence(self):
        with fixture_connection(self.path) as c:c.execute("UPDATE seo_registry SET platform='chatgpt_sites' WHERE site_id=?",(self.sid,))
        p=await self.draft("heading_missing")
        d=await self.detail(p)
        self.assertEqual(d["plan"]["payload"]["platform"],"chatgpt_sites")
        self.assertEqual(d["plan"]["payload"]["field"],"h1")
        self.assertEqual((await self.review(p)).status_code,200)
        await self.proposal("title_missing")
        self.assertEqual((await self.action(p)).status_code,409)
    async def test_rollback_after_revocation_and_backup_tamper(self):
        p=await self.draft();self.assertEqual((await self.review(p)).status_code,200)
        self.assertEqual((await self.action(p)).status_code,200)
        r=await self.owner.post("/api/seo-registry/revoke",json={"targets":[{**self.policy["targets"][0],"version":1}],"confirm":True});self.assertEqual(r.status_code,200)
        with fixture_connection(self.path) as c:
            backup=c.execute("SELECT document FROM seo_remediation_backups WHERE plan_id=?",(p["id"],)).fetchone()[0]
            c.execute("UPDATE seo_remediation_backups SET document='{}' WHERE plan_id=?",(p["id"],))
        self.assertEqual((await self.action(p,"rollback")).status_code,409)
        with fixture_connection(self.path) as c:c.execute("UPDATE seo_remediation_backups SET document=? WHERE plan_id=?",(backup,p["id"]))
        self.assertEqual((await self.action(p,"rollback")).status_code,200)
    async def test_page_and_local_scope(self):
        self.assertEqual((await self.owner.get("/seo-remediation")).status_code,200)
        self.assertEqual((await self.owner.get("/static/seo-remediation.js")).status_code,200)
        self.assertEqual((await self.owner.get("/api/seo-remediation",headers={"Origin":"https://outside.example"})).status_code,403)
