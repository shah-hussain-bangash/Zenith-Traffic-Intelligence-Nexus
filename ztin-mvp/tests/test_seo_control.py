"""V6.8 local task scheduler and owner review using synthetic evidence."""
import unittest
import asyncio
from unittest.mock import patch
from fixture_db import fixture_connection
from ztin.app import create_app
import test_seo_remediation as rehearsal


class Control(unittest.IsolatedAsyncioTestCase):
    asyncSetUp=rehearsal.Rehearsal.asyncSetUp
    account=rehearsal.Rehearsal.account
    proposal=rehearsal.Rehearsal.proposal

    async def source(self,ids=None):
        ids=ids or [self.sid]
        r=await self.owner.post("/api/seo-agents/preview",json={"site_ids":ids});self.assertEqual(r.status_code,200,r.text)
        p=r.json()
        r=await self.owner.post("/api/seo-agents/runs",json={"site_ids":ids,"expected_hash":p["hash"],"confirm":True});self.assertEqual(r.status_code,201,r.text)
        return r.json()

    async def enqueue(self,source=None,site=None,priority="normal",delay=0,client=None,confirm=True):
        source=source or await self.source()
        return await (client or self.owner).post("/api/seo-control/tasks",json={"run_id":source["id"],"site_id":site or self.sid,"expected_run_hash":source["hash"],"priority":priority,"delay_minutes":delay,"confirm":confirm})

    async def create(self,**kw):
        r=await self.enqueue(**kw);self.assertEqual(r.status_code,201,r.text);return r.json()

    async def decide(self,t,action="approve",client=None,**kw):
        return await (client or self.owner).post(f"/api/seo-control/tasks/{t['id']}/decision",json={"expected_hash":t["hash"],"expected_revision":t["revision"],"action":action,"confirm":True,**kw})

    async def next(self,client=None,confirm=True):
        r=await (client or self.owner).post("/api/seo-control/run-next",json={"confirm":confirm})
        self.assertEqual(r.status_code,200,r.text);return r.json()

    async def detail(self,t,client=None):
        r=await (client or self.owner).get(f"/api/seo-control/tasks/{t['id']}");self.assertEqual(r.status_code,200,r.text);return r.json()

    async def test_approval_execution_history_and_no_repair(self):
        await self.proposal(approved=False)
        source=await self.source();t=await self.create(source=source)
        self.assertEqual((await self.next())["state"],"no_due_task")
        self.assertEqual((await self.enqueue(source)).status_code,409)
        self.assertEqual((await self.decide(t,expected_hash="0"*64)).status_code,409)
        self.assertEqual((await self.decide(t,confirm=False)).status_code,422)
        r=await self.decide(t);self.assertEqual(r.status_code,200,r.text)
        self.assertEqual((await self.decide(t)).status_code,409)
        d=await self.next();self.assertEqual(d["state"],"completed");self.assertEqual(d["attempts"],1)
        self.assertEqual(d["result_run_id"],source["id"])
        self.assertEqual((await self.next())["state"],"no_due_task")
        restored=await self.account("owner@example.org",create_app(self.path),True)
        d=await self.detail(t,restored)
        self.assertEqual([e["action"] for e in d["history"]],["created","approve","completed"])
        with fixture_connection(self.path) as c:
            self.assertEqual(c.execute("SELECT count(*) FROM seo_crawl_jobs").fetchone()[0],1)
            self.assertEqual(c.execute("SELECT count(*) FROM seo_repair_proposals").fetchone()[0],1)
            self.assertEqual(c.execute("SELECT count(*) FROM seo_remediation_plans").fetchone()[0],0)

    async def test_due_cancel_and_reject(self):
        await self.proposal(approved=False)
        t=await self.create(delay=60);r=await self.decide(t);self.assertEqual(r.status_code,200)
        self.assertEqual((await self.next())["state"],"no_due_task")
        t["revision"]=r.json()["revision"];self.assertEqual((await self.decide(t,"cancel")).json()["state"],"cancelled")
        t=await self.create();self.assertEqual((await self.decide(t,"reject")).json()["state"],"rejected")
        self.assertEqual((await self.next())["state"],"no_due_task")

    async def test_revoke_after_approval_blocks(self):
        await self.proposal(approved=False)
        t=await self.create();self.assertEqual((await self.decide(t)).status_code,200)
        r=await self.owner.post("/api/seo-registry/revoke",json={"targets":[{**self.policy["targets"][0],"version":1}],"confirm":True});self.assertEqual(r.status_code,200,r.text)
        self.assertEqual((await self.next())["state"],"blocked")
        self.assertEqual((await self.detail(t))["task"]["attempts"],0)

    async def test_retry_budget_and_exact_revision(self):
        await self.proposal(approved=False)
        t=await self.create();r=await self.decide(t);self.assertEqual(r.status_code,200)
        for i in range(1,4):
            with patch("ztin.seo_control.current",side_effect=RuntimeError("fixture failure")):
                d=await self.next();self.assertEqual(d["state"],"failed");self.assertEqual(d["attempts"],i)
            current=(await self.detail(t))["task"];t["revision"]=current["revision"]
            r=await self.decide(t,"retry")
            if i<3:self.assertEqual(r.status_code,200,r.text)
            else:self.assertEqual(r.status_code,409)
        self.assertEqual((await self.next())["state"],"no_due_task")

    async def test_account_isolation_and_source_integrity(self):
        await self.proposal(approved=False)
        source=await self.source();t=await self.create(source=source)
        self.assertEqual((await self.enqueue(source,client=self.other)).status_code,404)
        self.assertEqual((await self.decide(t,client=self.other)).status_code,404)
        self.assertEqual((await self.other.get(f"/api/seo-control/tasks/{t['id']}")).status_code,404)
        self.assertEqual((await self.next(self.other))["state"],"no_due_task")
        self.assertEqual((await self.other.get("/api/seo-control")).json()["tasks"],[])
        self.assertEqual((await self.decide(t)).status_code,200)
        with fixture_connection(self.path) as c:c.execute("UPDATE seo_agent_runs SET payload='{}' WHERE id=?",(source["id"],))
        self.assertEqual((await self.next())["state"],"blocked")

    async def test_stale_source_and_pending_review(self):
        source=await self.source();self.assertEqual((await self.enqueue(source)).status_code,409)
        await self.proposal(approved=False);source=await self.source()
        self.assertEqual((await self.enqueue(source,confirm=False)).status_code,422)
        t=await self.create(source=source)
        await self.proposal(approved=False)
        self.assertEqual((await self.decide(t)).status_code,409)
        self.assertEqual((await self.decide(t,"cancel")).status_code,200)

    async def test_priority_selection_two_sites(self):
        original=self.sid
        await self.proposal(approved=False)
        first=await self.source();low=await self.create(source=first,priority="normal");self.assertEqual((await self.decide(low)).status_code,200)
        # Separate registry row and observation; same fixture URL is unique, so use a separate host.
        with fixture_connection(self.path) as c:
            sid=c.execute("INSERT INTO sites(account_id,name,url,demo,created) VALUES(?,?,?,0,?)",(self.uid,"Second","https://second.example.org","2026-12-30")).lastrowid
            c.execute("""INSERT INTO seo_registry SELECT ?,?, ?,platform,cadence_hours,checks,priority,status,version,evidence_reference,attested_by,attested_at,expires,updated FROM seo_registry WHERE site_id=?""",(sid,"https://second.example.org","https://second.example.org",original))
            j=c.execute("SELECT id,created,expires,finished FROM seo_crawl_jobs WHERE site_id=?",(original,)).fetchone()
            jid=c.execute("INSERT INTO seo_crawl_jobs(site_id,account_id,host,url,policy_version,state,created,expires,finished) VALUES(?,?,?,?,?,?,?,?,?)",(sid,self.uid,"second.example.org","https://second.example.org",1,"completed",j[1],j[2],j[3])).lastrowid
            c.execute("""INSERT INTO seo_crawl_observations(job_id,path,state,http_status,mime,bytes,complete,sha256,fields,created)
                SELECT ?,path,state,http_status,mime,bytes,complete,sha256,fields,created FROM seo_crawl_observations WHERE job_id=?""",(jid,j[0]))
        self.assertEqual((await self.owner.post(f"/api/seo-diagnostics/jobs/{jid}/analyze",json={})).status_code,200)
        high=await self.create(source=await self.source([sid]),site=sid,priority="critical")
        self.assertEqual((await self.decide(high)).status_code,200)
        self.assertEqual((await self.next())["id"],high["id"]);self.assertEqual((await self.next())["id"],low["id"])

    async def test_simultaneous_run_next_and_tampered_approval(self):
        await self.proposal(approved=False)
        t=await self.create();self.assertEqual((await self.decide(t)).status_code,200)
        results=await asyncio.gather(self.next(),self.next())
        self.assertEqual(sorted(d["state"] for d in results),["completed","no_due_task"])
        t=await self.create();self.assertEqual((await self.decide(t)).status_code,200)
        with fixture_connection(self.path) as c:
            c.execute("UPDATE seo_control_tasks SET approved_hash=? WHERE id=?",("0"*64,t["id"]))
        self.assertEqual((await self.next())["state"],"blocked")

    async def test_page_static_and_local_only(self):
        self.assertEqual((await self.owner.get("/seo-control")).status_code,200)
        self.assertEqual((await self.owner.get("/static/seo-control.js")).status_code,200)
        self.assertEqual((await self.owner.get("/api/seo-control",headers={"Origin":"https://outside.example"})).status_code,403)
        self.assertEqual((await self.owner.post("/api/seo-control/run-next",json={"confirm":False})).status_code,422)
