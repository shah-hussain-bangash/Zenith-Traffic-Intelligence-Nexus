import csv
import io
import sqlite3
import tempfile
import unittest
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from unittest.mock import patch

import httpx
from fastapi import FastAPI, HTTPException, Request
from ztin.performance_reports import install, due_end, run_pending, csv_report


class ReportTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)/"test.db";self.today=date(2026,12,30)
        self.addCleanup(patch.stopall)
        patch("ztin.performance_reports.utc_today",side_effect=lambda:self.today).start()
        with self.db() as c:
            c.executescript("""CREATE TABLE accounts(id INTEGER PRIMARY KEY,disabled INTEGER);
                CREATE TABLE sites(id INTEGER PRIMARY KEY,account_id INTEGER,demo INTEGER);
                INSERT INTO accounts VALUES(1,0),(2,0),(3,1);
                INSERT INTO sites VALUES(1,1,0),(2,2,0);""")
        self.app=FastAPI()
        async def user(request:Request):
            if "x-user" not in request.headers:raise HTTPException(401)
            return int(request.headers["x-user"])
        install(self.app,self.db,user,self.portfolio,self.now)
        self.client=httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app),base_url="http://test",headers={"x-user":"1"})
        self.other=httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app),base_url="http://test",headers={"x-user":"2"})
        self.anon=httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app),base_url="http://test")
        for c in (self.client,self.other,self.anon):self.addAsyncCleanup(c.aclose)
        self.value=0

    @contextmanager
    def db(self):
        c=sqlite3.connect(self.path);c.row_factory=sqlite3.Row
        try:
            with c:yield c
        finally:c.close()

    def now(self):return str(self.today)+"T00:00:00Z"

    def portfolio(self,c,uid,end,days):
        search={"current":{"state":"ready","values":{"clicks":self.value}},"previous":{"state":"missing","values":None},"delta":None}
        ga={"current":{"state":"limited","values":None},"previous":{"state":"missing","values":None},"delta":None}
        sites=[{"name":"=1+2","url":"https://example.org","search":search,"ga4":ga,"priority":"evidence_needed","weekly_review":None}]
        return {"period":{"start":str(end),"end":str(end),"previous_start":"2026-12-20","previous_end":"2026-12-20"},
                "summary":{"websites":len(sites),"search_ready":1,"ga4_ready":0,"declining":0},"sites":sites}

    async def generate(self,days=7,end="2026-12-27"):
        return await self.client.post("/api/performance-reports",json={"days":days,"end":end})

    async def schedule(self,days=7,enabled=True,confirm=True):
        return await self.client.post("/api/performance-reports/schedule",json={"days":days,"enabled":enabled,"confirm":confirm})

    async def test_snapshot_csv_and_account_scope(self):
        r=await self.generate();self.assertEqual(r.status_code,201,r.text)
        path="/api/performance-reports/"+str(r.json()["id"])
        self.value=99
        p=(await self.client.get(path)).json()["payload"]
        self.assertEqual(p["sites"][0]["search"]["current"]["values"]["clicks"],0)
        response=await self.client.get(path+"/csv")
        self.assertEqual(response.status_code,200)
        rows=list(csv.reader(io.StringIO(response.text)))
        self.assertEqual(rows[1][0],"'=1+2")
        self.assertEqual(rows[1][8],"0")
        self.assertEqual(rows[1][9],"")
        self.assertEqual(rows[1][13],"")
        self.assertEqual((await self.other.get(path)).status_code,404)
        self.assertEqual((await self.other.get(path+"/csv")).status_code,404)
        self.assertEqual((await self.other.delete(path)).status_code,404)
        self.assertEqual((await self.anon.get(path)).status_code,401)
        self.assertEqual((await self.client.delete(path)).status_code,200)
        self.assertEqual((await self.client.get(path)).status_code,404)

    async def test_scheduled_idempotency_and_latest_only(self):
        self.assertEqual((await self.schedule(confirm=False)).status_code,422)
        self.assertEqual((await self.schedule()).status_code,200)
        self.assertEqual(run_pending(self.db,self.portfolio,self.now,self.today),1)
        self.assertEqual(run_pending(self.db,self.portfolio,self.now,self.today),0)
        d=(await self.client.get("/api/performance-reports")).json()
        self.assertEqual(d["reports"][0]["end"],"2026-12-27")
        self.assertEqual(d["reports"][0]["source"],"scheduled")
        self.today=date(2027,1,20)
        self.assertEqual(run_pending(self.db,self.portfolio,self.now,self.today),1)
        d=(await self.client.get("/api/performance-reports")).json()
        self.assertEqual(d["total"],2)
        self.assertEqual(d["reports"][0]["end"],"2027-01-17")
        await self.schedule(enabled=False)
        self.today=date(2027,1,27)
        self.assertEqual(run_pending(self.db,self.portfolio,self.now,self.today),0)

    async def test_disabled_account_schedule(self):
        with self.db() as c:c.execute("INSERT INTO performance_report_schedules VALUES(3,1,1,NULL,NULL,'enabled')")
        self.assertEqual(run_pending(self.db,self.portfolio,self.now,self.today),0)

    async def test_date_and_capacity(self):
        self.assertEqual((await self.generate(end="2026-12-30")).status_code,422)
        self.assertEqual((await self.generate(days=2)).status_code,422)
        with patch("ztin.performance_reports.MAX_SNAPSHOTS",1):
            self.assertEqual((await self.generate()).status_code,201)
            self.assertEqual((await self.generate()).status_code,409)
            await self.schedule(1)
            self.assertEqual(run_pending(self.db,self.portfolio,self.now,self.today),1)
            d=(await self.client.get("/api/performance-reports")).json()
            self.assertEqual(d["schedules"][0]["status"],"blocked")
            self.assertIsNone(d["schedules"][0]["last_end"])

    async def test_due_dates(self):
        self.assertEqual(due_end(self.today,1),date(2026,12,27))
        self.assertEqual(due_end(date(2027,1,1),7),date(2026,12,27))

    async def test_schedule_delete_does_not_repeat_period(self):
        await self.schedule(1)
        run_pending(self.db,self.portfolio,self.now,self.today)
        d=(await self.client.get("/api/performance-reports")).json()
        await self.client.delete("/api/performance-reports/"+str(d["reports"][0]["id"]))
        self.assertEqual(run_pending(self.db,self.portfolio,self.now,self.today),0)

    async def test_worker_starts_and_stops(self):
        await self.app.state.performance_reports_startup()
        await self.app.state.performance_reports_shutdown()
        await self.app.state.performance_reports_startup()
        await self.app.state.performance_reports_shutdown()
