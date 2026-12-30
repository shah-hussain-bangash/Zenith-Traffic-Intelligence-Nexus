"""V6.7 orchestration tests: only local synthetic evidence."""
import json
import unittest
from fixture_db import fixture_connection
from ztin.app import create_app
from ztin.seo_agents import ROLES
import test_seo_remediation as rehearsal


class Agents(unittest.IsolatedAsyncioTestCase):
    asyncSetUp=rehearsal.Rehearsal.asyncSetUp
    account=rehearsal.Rehearsal.account
    proposal=rehearsal.Rehearsal.proposal

    async def preview(self,ids=None,client=None):
        return await (client or self.owner).post("/api/seo-agents/preview",json={"site_ids":ids if ids is not None else [self.sid]})

    async def record(self,h,ids=None,client=None,confirm=True):
        return await (client or self.owner).post("/api/seo-agents/runs",json={"site_ids":ids if ids is not None else [self.sid],"expected_hash":h,"confirm":confirm})

    async def snapshot(self):
        r=await self.preview();self.assertEqual(r.status_code,200,r.text);return r.json()

    def steps(self,d):
        return {s["role"]:s for s in d["payload"]["sites"][0]["steps"]}

    async def test_waiting_then_scoped_specialists_and_dependencies(self):
        d=await self.snapshot();s=self.steps(d)
        self.assertEqual(tuple(s),ROLES);self.assertEqual(s["supervisor"]["status"],"waiting_evidence")
        # Add synthetic current crawl via existing fixture helper; technical is the only attested category.
        await self.proposal("title_missing",approved=False)
        d=await self.snapshot();s=self.steps(d)
        self.assertEqual(s["technical"]["status"],"assessed")
        self.assertEqual(s["content"]["status"],"out_of_scope")
        self.assertEqual(s["indexing"]["status"],"out_of_scope")
        self.assertEqual(s["internal_links"]["status"],"out_of_scope")
        self.assertNotIn("title_missing",[t["rule"] for t in s["remediation"]["tasks"]])
        self.assertEqual(s["qa"]["depends_on"],["remediation"])
        self.assertFalse(d["payload"]["production_enabled"])

    async def test_all_scoped_roles_priority_and_link_counts(self):
        # Expand the isolated fixture scope while retaining its job version.
        with fixture_connection(self.path) as c:c.execute("UPDATE seo_registry SET checks=? WHERE site_id=?",(json.dumps(["technical","content","indexing"]),self.sid))
        await self.proposal("title_missing",approved=False)
        with fixture_connection(self.path) as c:
            o=c.execute("SELECT id,fields FROM seo_crawl_observations ORDER BY id DESC LIMIT 1").fetchone()
            fields=json.loads(o[1]);fields["eligible_same_origin_links"]=7
            c.execute("UPDATE seo_crawl_observations SET fields=? WHERE id=?",(json.dumps(fields),o[0]))
        d=await self.snapshot();s=self.steps(d)
        self.assertEqual(s["content"]["status"],"assessed")
        self.assertEqual(s["indexing"]["status"],"assessed")
        self.assertEqual(s["internal_links"]["observations"][0]["eligible_links"],7)
        self.assertIn("noindex",[t["rule"] for t in s["remediation"]["tasks"]])
        self.assertIn("title_missing",[t["rule"] for t in s["remediation"]["tasks"]])
        self.assertTrue(next(t for t in s["remediation"]["tasks"] if t["rule"]=="title_missing")["rehearsal_supported"])
        self.assertEqual(next(t for t in s["remediation"]["tasks"] if t["rule"]=="title_missing")["existing_proposal"]["state"],"draft")
        self.assertFalse(next(t for t in s["remediation"]["tasks"] if t["rule"]=="noindex")["rehearsal_supported"])

    async def test_record_idempotence_restart_and_no_side_effect(self):
        d=await self.snapshot();h=d["hash"]
        self.assertEqual((await self.record(h,confirm=False)).status_code,422)
        self.assertEqual((await self.record("0"*64)).status_code,409)
        first=await self.record(h);self.assertEqual(first.status_code,201,first.text);rid=first.json()["id"]
        again=await self.record(h);self.assertTrue(again.json()["duplicate"]);self.assertEqual(again.json()["id"],rid)
        with fixture_connection(self.path) as c:
            for table in ("seo_crawl_jobs","seo_repair_proposals","seo_remediation_plans"):
                self.assertEqual(c.execute("SELECT count(*) FROM "+table).fetchone()[0],0)
            self.assertEqual(c.execute("SELECT count(*) FROM seo_agent_runs").fetchone()[0],1)
        restored=await self.account("owner@example.org",create_app(self.path),True)
        r=await restored.get(f"/api/seo-agents/runs/{rid}");self.assertEqual(r.status_code,200);self.assertTrue(r.json()["historical"])
        self.assertEqual(r.json()["payload"],d["payload"])

    async def test_stale_preview_and_revocation(self):
        d=await self.snapshot()
        await self.proposal("title_missing",approved=False)
        self.assertEqual((await self.record(d["hash"])).status_code,409)
        d=await self.snapshot()
        r=await self.owner.post("/api/seo-registry/revoke",json={"targets":[{**self.policy["targets"][0],"version":1}],"confirm":True})
        self.assertEqual(r.status_code,200,r.text)
        self.assertEqual((await self.record(d["hash"])).status_code,409)
        s=self.steps(await self.snapshot());self.assertEqual(s["governance"]["status"],"blocked")
        self.assertTrue(all(x["status"]=="blocked" for x in s.values()))

    async def test_newer_failed_job_no_fallback_and_rule_version(self):
        await self.proposal("title_missing",approved=False)
        with fixture_connection(self.path) as c:
            c.execute("UPDATE seo_diagnostic_runs SET rule_version='old'")
        self.assertEqual(self.steps(await self.snapshot())["supervisor"]["status"],"waiting_evidence")
        with fixture_connection(self.path) as c:
            c.execute("UPDATE seo_diagnostic_runs SET rule_version='6.3.1'")
            c.execute("""INSERT INTO seo_crawl_jobs(site_id,account_id,host,url,policy_version,state,created,expires,finished)
              VALUES(?,?,?,?,?,?,?,?,?)""",(self.sid,self.uid,"example.org","https://example.org",1,"error",100,200,101))
        self.assertEqual(self.steps(await self.snapshot())["supervisor"]["status"],"waiting_evidence")

    async def test_isolation_bounds_and_integrity(self):
        d=await self.snapshot();r=await self.record(d["hash"]);rid=r.json()["id"]
        self.assertEqual((await self.preview(client=self.other)).status_code,404)
        self.assertEqual((await self.record(d["hash"],client=self.other)).status_code,404)
        self.assertEqual((await self.other.get(f"/api/seo-agents/runs/{rid}")).status_code,404)
        self.assertEqual((await self.other.get("/api/seo-agents")).json()["history"],[])
        for ids in ([self.sid,self.sid],[0],[True],list(range(1,22))):
            self.assertEqual((await self.preview(ids=ids)).status_code,422)
        with fixture_connection(self.path) as c:c.execute("UPDATE seo_agent_runs SET payload='{}' WHERE id=?",(rid,))
        self.assertEqual((await self.owner.get(f"/api/seo-agents/runs/{rid}")).status_code,409)
        self.assertEqual((await self.record(d["hash"])).status_code,409)

    async def test_portfolio_batch_320_inventory(self):
        with fixture_connection(self.path) as c:
            for i in range(319):
                c.execute("INSERT INTO sites(account_id,name,url,demo,created) VALUES(?,?,?,0,'2026-12-30T00:00:00Z')",(self.uid,f"Fixture {i}",f"https://fixture-{i}.example.org"))
        result=(await self.owner.get("/api/seo-agents")).json()
        self.assertEqual(len(result["sites"]),320)
        ids=[s["id"] for s in result["sites"][:20]]
        r=await self.preview(ids);self.assertEqual(r.status_code,200,r.text)
        self.assertEqual(len(r.json()["payload"]["sites"]),20)
        r2=await self.preview(ids[::-1]);self.assertEqual(r.json()["hash"],r2.json()["hash"])

    async def test_page_and_local_only(self):
        self.assertEqual((await self.owner.get("/seo-agents")).status_code,200)
        self.assertEqual((await self.owner.get("/static/seo-agents.js")).status_code,200)
        self.assertEqual((await self.owner.get("/api/seo-agents",headers={"Origin":"https://outside.example"})).status_code,403)
