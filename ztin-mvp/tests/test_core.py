"""Direct route/business workflow tests, without sockets or ASGI test threads."""
import tempfile
import unittest
from pathlib import Path

from fastapi import HTTPException
from pydantic import ValidationError
from ztin.app import create_app, SiteInput, MetricInput, Decision


class CoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.app = create_app(Path(self.tmp.name) / "test.db")
        self.route = {r.endpoint.__name__: r.endpoint for r in self.app.routes if hasattr(r, "endpoint")}

    def tearDown(self):
        self.tmp.cleanup()

    def call(self, name, *args):
        coro = self.route[name](*args)
        try:
            coro.send(None)
        except StopIteration as stop:
            return stop.value
        finally:
            coro.close()
        self.fail("Unexpected async suspension in local core route")

    def test_demo_to_export(self):
        s = self.call("demo")
        self.assertEqual(s["id"], self.call("demo")["id"])
        self.assertEqual({m["kind"] for m in self.call("metrics", s["id"])}, {"observed", "estimate", "synthetic"})
        ops = self.call("analyze", s["id"])
        self.assertEqual(len(ops), 2)
        self.assertEqual(len(self.call("analyze", s["id"])), 2)
        op = ops[0]
        with self.assertRaises(HTTPException):
            self.call("export_plan", op["id"])
        with self.assertRaises(HTTPException):
            self.call("decide", op["id"], Decision(decision="approve", expected_hash="0"*64))
        self.call("decide", op["id"], Decision(decision="approve", expected_hash=op["hash"]))
        self.assertIn(b"not published", self.call("export_plan", op["id"]).body)
        with self.assertRaises(HTTPException):
            self.call("decide", op["id"], Decision(decision="reject", expected_hash=op["hash"]))

    def test_registry_and_metric_validation(self):
        s = self.call("register", SiteInput(name="Test site", url="https://example.org"))
        payload = dict(site_id=s["id"], source="GA4", metric="sessions", value=20, start="2026-12-01", end="2026-12-02", evidence="Manual sample")
        self.assertEqual(self.call("import_metric", MetricInput(**payload))["kind"], "observed")
        with self.assertRaises(HTTPException):
            self.call("import_metric", MetricInput(**payload))
        with self.assertRaises(ValidationError):
            MetricInput(**{**payload, "source":"Ahrefs"})
        with self.assertRaises(ValidationError):
            MetricInput(**{**payload, "start":"2026-12-03"})
        with self.assertRaises(ValidationError):
            SiteInput(name="Bad", url="https://user:secret@example.org")

    def test_activity_and_assets(self):
        self.assertEqual(self.call("health")["status"], "ok")
        self.assertIn(b"Zenith Traffic Intelligence Nexus", self.call("landing").body)
        self.assertIn(b"fetch", self.call("static_file", "app.js").body)
        self.call("demo")
        self.assertEqual(self.call("activity")[0]["action"], "demo.loaded")


if __name__ == "__main__":
    unittest.main()

