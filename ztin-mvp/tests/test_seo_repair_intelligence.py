"""V7.0 local quality review, including mocked AI proposal origin."""
import json
import unittest
from unittest.mock import patch
from fixture_db import fixture_connection
import test_seo_remediation as rehearsal
from ztin.seo_remediation import digest,pack
from ztin.app import create_app

class Quality(unittest.IsolatedAsyncioTestCase):
    asyncSetUp=rehearsal.Rehearsal.asyncSetUp
    account=rehearsal.Rehearsal.account
    proposal=rehearsal.Rehearsal.proposal

    async def preview(self,pid,client=None):
        return await (client or self.owner).get(f"/api/seo-repair-intelligence/proposals/{pid}")

    async def decision(self,pid,h,decision="approved_for_planning",client=None,confirm=True):
        return await (client or self.owner).post(f"/api/seo-repair-intelligence/proposals/{pid}/review",json={"expected_hash":h,"decision":decision,"confirm":confirm})

    async def test_local_review_history_restart_no_execution(self):
        pid=await self.proposal(approved=False)
        r=await self.preview(pid);self.assertEqual(r.status_code,200,r.text);d=r.json();a=d["assessment"]
        self.assertTrue(a["eligible_for_planning_review"]);self.assertEqual(a["risk"],"major");self.assertEqual(a["mode"],"local");self.assertTrue(a["rehearsal_available"])
        self.assertEqual((await self.decision(pid,"0"*64)).status_code,409)
        self.assertEqual((await self.decision(pid,d["hash"],confirm=False)).status_code,422)
        r=await self.decision(pid,d["hash"]);self.assertEqual(r.status_code,201,r.text);rid=r.json()["id"]
        self.assertEqual((await self.decision(pid,d["hash"])).status_code,409)
        restored=await self.account("owner@example.org",create_app(self.path),True)
        r=await restored.get(f"/api/seo-repair-intelligence/reviews/{rid}");self.assertEqual(r.status_code,200,r.text)
        self.assertEqual(r.json()["assessment"],a)
        with fixture_connection(self.path) as c:
            self.assertEqual(c.execute("SELECT state FROM seo_repair_proposals WHERE id=?",(pid,)).fetchone()[0],"draft")
            self.assertEqual(c.execute("SELECT count(*) FROM seo_remediation_plans").fetchone()[0],0)

    async def test_account_isolation(self):
        pid=await self.proposal(approved=False);d=(await self.preview(pid)).json()
        self.assertEqual((await self.preview(pid,self.other)).status_code,404)
        self.assertEqual((await self.decision(pid,d["hash"],client=self.other)).status_code,404)
        r=await self.decision(pid,d["hash"]);self.assertEqual(r.status_code,201,r.text)
        self.assertEqual((await self.other.get("/api/seo-repair-intelligence")).json()["reviews"],[])
        self.assertEqual((await self.other.get(f"/api/seo-repair-intelligence/reviews/{r.json()['id']}")).status_code,404)

    async def test_new_evidence_invalidates_review(self):
        pid=await self.proposal(approved=False);d=(await self.preview(pid)).json()
        await self.proposal(approved=False)
        self.assertEqual((await self.decision(pid,d["hash"])).status_code,409)
        d=(await self.preview(pid)).json();self.assertFalse(d["assessment"]["checks"]["latest_evidence"])
        self.assertEqual((await self.decision(pid,d["hash"])).status_code,409)
        self.assertEqual((await self.decision(pid,d["hash"],"needs_revision")).status_code,201)

    async def test_observation_changed(self):
        pid=await self.proposal(approved=False);d=(await self.preview(pid)).json()
        with fixture_connection(self.path) as c:
            c.execute("UPDATE seo_crawl_observations SET fields=?",(json.dumps({"title_count":1,"title_characters":14}),))
        self.assertEqual((await self.decision(pid,d["hash"])).status_code,409)
        d=(await self.preview(pid)).json()
        self.assertFalse(d["assessment"]["checks"]["source_matches_observation"])
        self.assertEqual((await self.decision(pid,d["hash"])).status_code,409)

    async def test_ai_draft_from_existing_consent_workflow(self):
        original=await self.proposal(approved=False)
        with fixture_connection(self.path) as c:fid=c.execute("SELECT finding_id FROM seo_repair_proposals WHERE id=?",(original,)).fetchone()[0]
        draft={"recommendation":"Review the intended title with the site owner.","validation":"Confirm one descriptive title in the authorized sample.","caveat":"The static sample may miss rendering."}
        with patch("ztin.seo_diagnostics.ai_draft",return_value=draft) as model:
            path=f"/api/seo-diagnostics/findings/{fid}/proposals"
            self.assertEqual((await self.owner.post(path,json={"mode":"ai","consent":False})).status_code,422)
            model.assert_not_called()
            r=await self.owner.post(path,json={"mode":"ai","consent":True});self.assertEqual(r.status_code,201,r.text);model.assert_called_once()
        pid=r.json()["id"];d=(await self.preview(pid)).json()
        self.assertEqual(d["assessment"]["mode"],"ai");self.assertEqual(d["assessment"]["draft"],draft)
        self.assertTrue(d["assessment"]["eligible_for_planning_review"])
        self.assertEqual((await self.decision(pid,d["hash"])).status_code,201)

    async def test_bad_ai_structure_and_tampered_hash(self):
        pid=await self.proposal(approved=False)
        with fixture_connection(self.path) as c:
            doc=json.loads(c.execute("SELECT payload FROM seo_repair_proposals WHERE id=?",(pid,)).fetchone()[0])
            doc["mode"]="ai";doc["draft"]["recommendation"]="<script>bad content</script>";raw=pack(doc)
            c.execute("UPDATE seo_repair_proposals SET payload=?,hash=? WHERE id=?",(raw,digest(raw),pid))
        d=(await self.preview(pid)).json();self.assertFalse(d["assessment"]["checks"]["draft_structure"]);self.assertIsNone(d["assessment"]["draft"])
        self.assertEqual((await self.decision(pid,d["hash"])).status_code,409)
        with fixture_connection(self.path) as c:c.execute("UPDATE seo_repair_proposals SET hash=? WHERE id=?",("0"*64,pid))
        self.assertEqual((await self.preview(pid)).status_code,409)

    async def test_high_risk_manual_planning_only(self):
        pid=await self.proposal(code="noindex",approved=False);d=(await self.preview(pid)).json()
        self.assertEqual(d["assessment"]["risk"],"high");self.assertFalse(d["assessment"]["rehearsal_available"])
        self.assertEqual((await self.decision(pid,d["hash"])).status_code,201)
        self.assertFalse((await self.preview(pid)).json()["production_enabled"])

    async def test_page_and_local_only(self):
        self.assertEqual((await self.owner.get("/seo-repair-intelligence")).status_code,200)
        self.assertEqual((await self.owner.get("/static/seo-repair-intelligence.js")).status_code,200)
        self.assertEqual((await self.owner.get("/api/seo-repair-intelligence",headers={"Origin":"https://outside.example"})).status_code,403)
