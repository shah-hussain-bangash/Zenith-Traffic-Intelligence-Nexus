import tempfile
import unittest
import os
from pathlib import Path

from fastapi.testclient import TestClient
from ztin.app import create_app


@unittest.skipUnless(os.environ.get("ZTIN_HTTP_TESTS") == "1", "Enable explicitly on a host allowing HTTP test harness")
class WorkflowTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.client = TestClient(create_app(Path(self.tmp.name) / "test.db"))
        response=self.client.post("/api/auth/signup",json={"name":"Owner","email":"owner@example.org","password":"long-password-123"})
        self.assertEqual(response.status_code,201)

    def tearDown(self):
        self.client.close()
        self.tmp.cleanup()

    def test_complete_demo_workflow(self):
        self.assertEqual(self.client.get("/").status_code, 200)
        s = self.client.post("/api/demo", json={}).json()
        self.assertTrue(s["demo"])
        self.assertEqual(self.client.post("/api/demo", json={}).json()["id"], s["id"])
        metrics = self.client.get(f"/api/sites/{s['id']}/metrics").json()
        self.assertEqual({m["kind"] for m in metrics}, {"observed", "estimate", "synthetic"})
        ops = self.client.post(f"/api/sites/{s['id']}/analyze", json={}).json()
        self.assertEqual(len(ops), 2)
        op = ops[0]
        self.assertEqual(self.client.get(f"/api/opportunities/{op['id']}/export").status_code, 409)
        self.assertEqual(self.client.post(f"/api/opportunities/{op['id']}/decision", json={"decision":"approve","expected_hash":"0"*64}).status_code, 409)
        self.assertEqual(self.client.post(f"/api/opportunities/{op['id']}/decision", json={"decision":"approve","expected_hash":op["hash"]}).status_code, 200)
        export = self.client.get(f"/api/opportunities/{op['id']}/export")
        self.assertIn("not published", export.json()["status"])
        self.assertEqual(self.client.post(f"/api/opportunities/{op['id']}/decision", json={"decision":"reject","expected_hash":op["hash"]}).status_code, 409)

    def test_import_validates_sources_and_periods(self):
        s = self.client.post("/api/sites", json={"name":"Test","url":"https://example.org"}).json()
        item = {"site_id":s["id"],"source":"GA4","metric":"sessions","value":20,"start":"2026-12-01","end":"2026-12-02","evidence":"Manual test"}
        self.assertEqual(self.client.post("/api/metrics", json=item).status_code, 201)
        self.assertEqual(self.client.post("/api/metrics", json=item).status_code, 409)
        self.assertEqual(self.client.post("/api/metrics", json={**item,"source":"Ahrefs"}).status_code, 422)
        self.assertEqual(self.client.post("/api/metrics", json={**item,"start":"2026-12-03"}).status_code, 422)
        self.assertEqual(self.client.post("/api/metrics", json={**item,"site_id":9999}).status_code, 404)
        self.assertEqual(self.client.post("/api/sites", json={"name":"Bad","url":"https://user:secret@example.org"}).status_code, 422)

    def test_cross_origin_and_activity(self):
        self.assertEqual(self.client.post("/api/demo", json={}, headers={"Origin":"https://other.example"}).status_code, 403)
        self.client.post("/api/demo", json={})
        self.assertEqual(self.client.get("/api/activity").json()[0]["action"], "demo.loaded")


if __name__ == "__main__":
    unittest.main()
