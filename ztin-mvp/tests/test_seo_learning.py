"""V6.6 evidence-only learning; all data synthetic."""
import json
import sqlite3
import unittest
import time
from fixture_db import fixture_connection
from ztin.app import create_app
from ztin.seo_diagnostics import capture,digest
import test_seo_remediation as rehearsal


class Learning(unittest.IsolatedAsyncioTestCase):
    asyncSetUp=rehearsal.Rehearsal.asyncSetUp
    account=rehearsal.Rehearsal.account
    proposal=rehearsal.Rehearsal.proposal
    prepare=rehearsal.Rehearsal.prepare
    review=rehearsal.Rehearsal.review
    action=rehearsal.Rehearsal.action

    async def report(self,client=None,**params):
        r=await (client or self.owner).get("/api/seo-learning",params=params)
        self.assertEqual(r.status_code,200,r.text)
        return r.json()

    def sample(self,pid,flagged=False,policy=1,version=None,path="/",state="completed",started=True):
        with fixture_connection(self.path) as c:
            p=c.execute("SELECT reviewed FROM seo_repair_proposals WHERE id=?",(pid,)).fetchone()
            stamp=max(p[0]+10,c.execute("SELECT coalesce(max(finished),0)+10 FROM seo_crawl_jobs").fetchone()[0])
            j=c.execute("INSERT INTO seo_crawl_jobs(site_id,account_id,host,url,policy_version,state,created,expires,started,finished) VALUES(?,?,?,?,?,?,?,?,?,?)",(self.sid,self.uid,"example.org","https://example.org",policy,state,stamp,stamp+3600,stamp if started else None,stamp+1)).lastrowid
            if state=="completed":
                fields={"title_count":0 if flagged else 1,"title_characters":0 if flagged else 25}
                c.execute("INSERT INTO seo_crawl_observations(job_id,path,state,http_status,mime,bytes,complete,sha256,fields,created) VALUES(?,?,?,?,?,?,?,?,?,?)",(j,path,"ok",200,"text/html",100,1,"b"*64,json.dumps(fields),stamp))
                c.row_factory=sqlite3.Row
                capture(c,j)
                if version:c.execute("UPDATE seo_diagnostic_runs SET rule_version=? WHERE job_id=?",(version,j))
            return j

    async def feedback(self,pid,rating="helpful",client=None,hash=None):
        with fixture_connection(self.path) as c:
            h=c.execute("SELECT hash FROM seo_repair_proposals WHERE id=?",(pid,)).fetchone()[0]
        return await (client or self.owner).post(f"/api/seo-learning/proposals/{pid}/feedback",json={"expected_hash":hash or h,"rating":rating})

    async def test_no_evidence_and_reviewed_followup_regression(self):
        d=await self.report()
        self.assertEqual(d["cases"],[]);self.assertEqual(len(d["knowledge"]),14)
        p=await self.proposal()
        self.assertEqual((await self.report())["cases"][0]["outcome"],"awaiting_followup")
        first=self.sample(p)
        d=(await self.report())["cases"][0]
        self.assertEqual((d["outcome"],d["grade"],d["latest_job_id"]),("reobserved_clear","comparable_sample",first))
        self.assertFalse(d["regression"])
        self.sample(p,flagged=True)
        d=(await self.report())["cases"][0]
        self.assertEqual(d["outcome"],"still_flagged");self.assertTrue(d["regression"])
        self.sample(p,state="error")
        d=(await self.report())["cases"][0]
        self.assertEqual(d["outcome"],"inconclusive");self.assertFalse(d["regression"])

    async def test_missing_path_and_version_and_policy(self):
        p=await self.proposal()
        self.sample(p)
        for kwargs in ({"path":"/other"},{"version":"different"},{"policy":2},{"started":False}):
            self.sample(p,**kwargs)
            d=(await self.report())["cases"][0]
            self.assertEqual(d["outcome"],"inconclusive");self.assertIsNone(d["after"])

    async def test_feedback_immutable_isolation_and_restart(self):
        p=await self.proposal()
        self.assertEqual((await self.feedback(p,client=self.other)).status_code,404)
        self.assertEqual((await self.feedback(p,hash="0"*64)).status_code,409)
        self.assertEqual((await self.feedback(p)).status_code,201)
        self.assertEqual((await self.feedback(p,"not_helpful")).status_code,409)
        self.assertEqual((await self.report(self.other))["cases"],[])
        self.assertEqual((await self.other.get("/api/seo-learning",params={"site_id":self.sid})).status_code,404)
        restored=await self.account("owner@example.org",create_app(self.path),True)
        self.assertEqual((await self.report(restored))["cases"][0]["feedback"]["rating"],"helpful")

    async def test_draft_rejected_and_separate_rehearsal(self):
        p=await self.proposal(approved=False)
        self.assertEqual((await self.feedback(p)).status_code,409)
        self.assertEqual((await self.report())["cases"][0]["outcome"],"not_reviewed")
        with fixture_connection(self.path) as c:h=c.execute("SELECT hash FROM seo_repair_proposals WHERE id=?",(p,)).fetchone()[0]
        self.assertEqual((await self.owner.post(f"/api/seo-diagnostics/proposals/{p}/review",json={"decision":"rejected","expected_hash":h})).status_code,200)
        self.assertEqual((await self.report())["cases"][0]["outcome"],"rejected")
        self.assertEqual((await self.feedback(p,"needs_revision")).status_code,201)
        p=await self.proposal()
        r=await self.prepare(p);self.assertEqual(r.status_code,201,r.text);plan=r.json()
        self.assertEqual((await self.review(plan)).status_code,200)
        self.assertEqual((await self.action(plan)).status_code,200)
        d=(await self.report())["cases"][0]
        self.assertEqual(d["rehearsal"],"executed");self.assertEqual(d["outcome"],"awaiting_followup")

    async def test_hash_scope_and_group_pagination(self):
        p=await self.proposal()
        p2=await self.proposal()
        with fixture_connection(self.path) as c:
            doc=json.loads(c.execute("SELECT payload FROM seo_repair_proposals WHERE id=?",(p2,)).fetchone()[0]);doc["mode"]="ai"
            payload=json.dumps(doc,sort_keys=True,separators=(",",":"))
            c.execute("UPDATE seo_repair_proposals SET payload=?,hash=? WHERE id=?",(payload,digest(payload),p2))
        d=await self.report(limit=1)
        self.assertEqual(d["groups"][1]["cases"],1);self.assertEqual(d["next_before"],p2)
        d=await self.report(limit=1,before=p2);self.assertEqual(d["cases"][0]["id"],p)
        with fixture_connection(self.path) as c:c.execute("UPDATE seo_repair_proposals SET payload='{}' WHERE id=?",(p2,))
        self.assertEqual((await self.report())["cases"][0]["outcome"],"invalid_source")
        self.assertEqual((await self.feedback(p2)).status_code,409)
        with fixture_connection(self.path) as c:c.execute("UPDATE sites SET url='https://changed.example' WHERE id=?",(self.sid,))
        self.assertEqual((await self.report())["cases"],[])

    async def test_page_and_local_only(self):
        self.assertEqual((await self.owner.get("/seo-learning")).status_code,200)
        self.assertEqual((await self.owner.get("/static/seo-learning.js")).status_code,200)
        self.assertEqual((await self.owner.get("/api/seo-learning",headers={"Origin":"https://outside.example"})).status_code,403)
        self.assertEqual((await self.owner.get("/api/seo-learning",params={"limit":101})).status_code,422)
