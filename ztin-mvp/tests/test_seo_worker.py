"""V6.9 background assessment worker: fixture-only tests."""
import asyncio
import time
import unittest
from unittest.mock import patch
from fixture_db import fixture_connection
from ztin.app import create_app
import test_seo_control as control


class Worker(unittest.IsolatedAsyncioTestCase):
    asyncSetUp=control.Control.asyncSetUp
    account=control.Control.account
    proposal=control.Control.proposal
    source=control.Control.source
    enqueue=control.Control.enqueue
    create=control.Control.create
    decide=control.Control.decide
    next=control.Control.next
    detail=control.Control.detail

    async def ready(self,delay=0):
        await self.proposal(approved=False)
        t=await self.create(delay=delay)
        self.assertEqual((await self.decide(t)).status_code,200)
        return t

    async def enable(self,revision=0,retry=False,client=None):
        return await (client or self.owner).post("/api/seo-worker/enable",json={
            "expected_revision":revision,"duration_hours":1,"auto_retry":retry,"confirm":True})

    async def status(self,client=None):
        r=await (client or self.owner).get("/api/seo-worker")
        self.assertEqual(r.status_code,200,r.text)
        return r.json()

    def tick(self):
        return self.app.state.seo_worker_tick()

    async def test_gates_isolation_and_restart(self):
        t=await self.ready()
        with patch.dict("os.environ",{"ZTIN_SEO_CONTROL_WORKER":"0"}):
            self.assertEqual((await self.enable()).status_code,409)
            self.assertEqual(self.tick()["state"],"disabled")
        with patch.dict("os.environ",{"ZTIN_SEO_CONTROL_WORKER":"1"}):
            self.assertEqual(self.tick()["state"],"idle")
            self.assertEqual((await self.enable()).status_code,200)
            self.assertEqual((await self.enable()).status_code,409)
            with patch("ztin.seo_worker.time.time",return_value=time.time()+31):
                restored=create_app(self.path)
                self.assertEqual(restored.state.seo_worker_tick()["state"],"completed")
                self.assertEqual(self.tick()["state"],"throttled")
            self.assertEqual((await self.detail(t))["task"]["state"],"completed")
            self.assertEqual((await self.status())["daily"],{"completed":1})
            self.assertEqual((await self.status(self.other))["dispatches"],[])

    async def test_pause_expiry_and_due(self):
        t=await self.ready(delay=10)
        start=time.time()
        with patch.dict("os.environ",{"ZTIN_SEO_CONTROL_WORKER":"1"}):
            self.assertEqual((await self.enable()).status_code,200)
            self.assertEqual(self.tick()["state"],"idle")
            r=await self.owner.post("/api/seo-worker/pause",json={"expected_revision":1,"confirm":True})
            self.assertEqual(r.status_code,200)
            with patch("ztin.seo_worker.time.time",return_value=start+601):
                self.assertEqual(self.tick()["state"],"idle")
                self.assertEqual((await self.enable(2)).status_code,200)
            with patch("ztin.seo_worker.time.time",return_value=start+4300):
                self.assertEqual(self.tick()["state"],"idle")
                self.assertFalse((await self.status())["consent_active"])
                self.assertEqual((await self.enable(3)).status_code,200)
            with patch("ztin.seo_worker.time.time",return_value=start+4331):
                self.assertEqual(self.tick()["state"],"completed")
            self.assertEqual((await self.detail(t))["task"]["attempts"],1)

    async def test_retry_backoff(self):
        t=await self.ready()
        with patch.dict("os.environ",{"ZTIN_SEO_CONTROL_WORKER":"1"}):
            self.assertEqual((await self.enable(retry=True)).status_code,200)
            with patch("ztin.seo_control.current",side_effect=RuntimeError("fixture failure")):
                self.assertEqual(self.tick()["state"],"failed")
                due=(await self.status())["dispatches"][0]["retry_due"]
                with patch("ztin.seo_worker.time.time",return_value=due-30):
                    self.assertEqual(self.tick()["state"],"idle")
                with patch("ztin.seo_worker.time.time",return_value=due):
                    self.assertEqual(self.tick()["state"],"failed")
                    due=(await self.status())["dispatches"][0]["retry_due"]
            with patch("ztin.seo_worker.time.time",return_value=due):
                self.assertEqual(self.tick()["state"],"completed")
                self.assertEqual((await self.detail(t))["task"]["attempts"],3)

    async def test_manual_failure_not_retried(self):
        t=await self.ready()
        with patch("ztin.seo_control.current",side_effect=RuntimeError("fixture failure")):
            self.assertEqual((await self.next())["state"],"failed")
        with patch.dict("os.environ",{"ZTIN_SEO_CONTROL_WORKER":"1"}):
            self.assertEqual((await self.enable(retry=True)).status_code,200)
            self.assertEqual(self.tick()["state"],"idle")
            self.assertEqual((await self.detail(t))["task"]["attempts"],1)

    async def test_transaction_rollback_and_concurrent_tick(self):
        t=await self.ready()
        with patch.dict("os.environ",{"ZTIN_SEO_CONTROL_WORKER":"1"}):
            self.assertEqual((await self.enable()).status_code,200)
            with patch.object(self.app.state,"seo_control_execute_row",side_effect=RuntimeError("fixture crash")):
                with self.assertRaises(RuntimeError): self.tick()
            self.assertIsNone((await self.status())["heartbeat"])
            self.assertEqual((await self.detail(t))["task"]["state"],"queued")
            results=await asyncio.gather(asyncio.to_thread(self.tick),asyncio.to_thread(self.tick))
            self.assertEqual(sorted(r["state"] for r in results),["completed","throttled"])

    async def test_budgets(self):
        t=await self.ready()
        with patch.dict("os.environ",{"ZTIN_SEO_CONTROL_WORKER":"1"}):
            self.assertEqual((await self.enable()).status_code,200)
            stamp=int(time.time())
            with fixture_connection(self.path) as c:
                c.executemany("INSERT INTO seo_worker_dispatches(account_id,task_id,task_revision,outcome,attempts,created) VALUES(?,?,1,'completed',1,?)",[(self.uid,t["id"],stamp)]*20)
            self.assertEqual(self.tick()["state"],"idle")
            with fixture_connection(self.path) as c:
                c.executemany("INSERT INTO seo_worker_dispatches(account_id,task_id,task_revision,outcome,attempts,created) VALUES(?,?,1,'completed',1,?)",[(self.uid,t["id"],stamp)]*80)
            with patch("ztin.seo_worker.time.time",return_value=stamp+31):
                self.assertEqual(self.tick()["state"],"global_budget")
            self.assertEqual((await self.detail(t))["task"]["state"],"queued")

    async def test_background_lifecycle_and_page(self):
        await self.ready()
        self.assertEqual((await self.owner.get("/seo-worker")).status_code,200)
        self.assertEqual((await self.owner.get("/static/seo-worker.js")).status_code,200)
        self.assertEqual((await self.owner.get("/api/seo-worker",headers={"Origin":"https://outside.example"})).status_code,403)
        with patch.dict("os.environ",{"ZTIN_SEO_CONTROL_WORKER":"1"}):
            self.assertEqual((await self.enable()).status_code,200)
            await self.app.state.seo_worker_startup()
            try:
                for _ in range(60):
                    if (await self.status())["daily"].get("completed"):break
                    await asyncio.sleep(.05)
                self.assertEqual((await self.status())["daily"],{"completed":1})
            finally:
                await self.app.state.seo_worker_shutdown()
