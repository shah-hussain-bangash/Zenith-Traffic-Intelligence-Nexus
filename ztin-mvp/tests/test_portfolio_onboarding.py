import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
from ztin.app import create_app


class PortfolioOnboardingTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.app=create_app(Path(tmp.name)/"test.db")
        self.c=await self.account("mapping@example.org")
        self.other=await self.account("other@example.org")
        self.path="/api/portfolio-onboarding/mapping"

    async def account(self,email):
        c=httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app),base_url="http://127.0.0.1")
        self.addAsyncCleanup(c.aclose)
        r=await c.post("/api/auth/signup",json={"name":"Operator","email":email,"password":"long-password-123"})
        self.assertEqual(r.status_code,201)
        return c

    def csv(self,*rows):
        return "name,url,ga4_property,search_property\n"+"\n".join(rows)+"\n"

    async def preview(self,csv):
        r=await self.c.post(self.path,json={"csv_text":csv})
        self.assertEqual(r.status_code,200,r.text)
        return r.json()

    async def apply(self,csv,token,authorized=True,client=None):
        return await (client or self.c).post(self.path,json={"csv_text":csv,"confirm":True,"authorized":authorized,"preview_token":token})

    async def test_bulk_mapping_320_and_isolation(self):
        csv=self.csv(*(f"Site {i},https://site{i}.example.org,{100000+i},sc-domain:site{i}.example.org" for i in range(320)))
        p=await self.preview(csv)
        self.assertEqual(p["summary"]["new"],320)
        self.assertEqual((await self.c.get("/api/portfolio-onboarding")).json()["summary"]["sites"],0)
        self.assertEqual((await self.apply(csv,p["preview_token"],False)).status_code,403)
        self.assertEqual((await self.apply(csv,p["preview_token"],client=self.other)).status_code,409)
        r=await self.apply(csv,p["preview_token"])
        self.assertEqual(r.status_code,200,r.text)
        self.assertEqual(r.json()["added"],320)
        d=(await self.c.get("/api/portfolio-onboarding")).json()
        self.assertEqual(d["summary"]["sites"],320)
        self.assertEqual(d["summary"]["mapped"],320)
        self.assertEqual(d["summary"]["weekly"],0)
        self.assertEqual((await self.other.get("/api/portfolio-onboarding")).json()["summary"]["sites"],0)
        self.assertEqual((await self.apply(csv,p["preview_token"])).status_code,409)
        again=await self.preview(csv)
        self.assertEqual(again["summary"]["unchanged"],320)
        self.assertEqual((await self.apply(csv,again["preview_token"])).json()["added"],0)

    async def test_fill_conflict_preserves_client_and_reference(self):
        r=await self.c.post("/api/sites",json={"name":"Existing","url":"https://example.org"})
        sid=r.json()["id"]
        await self.c.post(f"/api/portfolio/{sid}/profile",json={"client":"Client A","ga4_property":"123456"})
        csv=self.csv("New label,https://example.org,,sc-domain:example.org")
        p=await self.preview(csv);self.assertEqual(p["summary"]["fill"],1)
        self.assertEqual((await self.apply(csv,p["preview_token"])).json()["filled"],1)
        data=next(s for s in (await self.c.get("/api/portfolio")).json() if s["id"]==sid)
        self.assertEqual((data["name"],data["client"],data["ga4_property"],data["search_property"]),("Existing","Client A","123456","sc-domain:example.org"))
        csv=self.csv("Existing,https://example.org,999999,","Another,https://another.org,222,")
        p=await self.preview(csv);self.assertEqual(p["summary"]["conflict"],1)
        self.assertEqual((await self.apply(csv,p["preview_token"])).status_code,422)
        self.assertEqual((await self.c.get("/api/portfolio-onboarding")).json()["summary"]["sites"],1)
        self.assertEqual((await self.apply(self.csv("Other,https://other.org,333,"),p["preview_token"])).status_code,409)

    async def test_invalid_qa_mismatch_and_duplicate(self):
        with patch.dict(os.environ,{"ZTIN_QA_GA4_PROPERTY_ID":"571680327"}):
            csv=self.csv("QA,https://qa.example.org,571680327,","Mismatch,https://abc.org,,sc-domain:wrong.org",
                "One,https://test.org,123,","Duplicate,https://test.org/,123,","Bad,https://test.org/path,444,")
            p=await self.preview(csv)
            self.assertEqual(p["summary"]["invalid"],4)
            self.assertEqual((await self.apply(csv,p["preview_token"])).status_code,422)
            self.assertEqual((await self.c.get("/api/portfolio-onboarding")).json()["summary"]["sites"],0)

    async def test_auth_local_and_static(self):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app),base_url="http://127.0.0.1") as c:
            r=await c.get("/portfolio-onboarding")
            self.assertEqual(r.status_code,303);self.assertEqual(r.headers["location"],"/login?next=portfolio-onboarding")
            self.assertEqual((await c.get("/api/portfolio-onboarding")).status_code,401)
        self.assertEqual((await self.c.get("/portfolio-onboarding")).status_code,200)
        self.assertEqual((await self.c.get("/static/portfolio-onboarding.js")).status_code,200)
        self.assertEqual((await self.c.get("/api/portfolio-onboarding/template")).text,"name,url,ga4_property,search_property\n")
        self.assertEqual((await self.c.post(self.path,headers={"Origin":"https://other.org"},json={"csv_text":self.csv("A,https://a.org,,")})).status_code,403)
