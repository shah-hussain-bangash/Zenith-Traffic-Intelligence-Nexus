from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response

from pydantic import BaseModel, Field, field_validator, model_validator


STATIC = Path(__file__).parent / "static"
MAPPING = {
    "GA4": {"sessions": "observed", "conversions": "observed"},
    "Search Console": {"clicks": "observed", "impressions": "observed"},
    "Ahrefs": {"estimated_organic_visits": "estimate"},
    "Similarweb": {"estimated_visits": "estimate"},
    "QA": {"test_requests": "synthetic", "latency_ms": "synthetic"},
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS sites(id INTEGER PRIMARY KEY, name TEXT NOT NULL, url TEXT UNIQUE NOT NULL, demo INTEGER NOT NULL DEFAULT 0, created TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS metrics(id INTEGER PRIMARY KEY, site_id INTEGER NOT NULL REFERENCES sites(id), source TEXT NOT NULL, metric TEXT NOT NULL, kind TEXT NOT NULL, value REAL NOT NULL CHECK(value>=0), start TEXT NOT NULL, end TEXT NOT NULL, evidence TEXT NOT NULL, created TEXT NOT NULL, UNIQUE(site_id,source,metric,start,end));
CREATE TABLE IF NOT EXISTS opportunities(id INTEGER PRIMARY KEY, site_id INTEGER NOT NULL REFERENCES sites(id), title TEXT NOT NULL, score REAL NOT NULL, evidence TEXT NOT NULL, recommendation TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'draft', hash TEXT NOT NULL, created TEXT NOT NULL, UNIQUE(site_id,hash));
CREATE TABLE IF NOT EXISTS activity(id INTEGER PRIMARY KEY, action TEXT NOT NULL, detail TEXT NOT NULL, created TEXT NOT NULL);
"""


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


class SiteInput(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    url: str = Field(min_length=8, max_length=500)

    @field_validator("url")
    @classmethod
    def validate_url(cls, value):
        p = urlsplit(value.strip())
        if p.scheme not in {"https", "http"} or not p.hostname or p.username or p.password or p.query or p.fragment or p.path not in {"", "/"}:
            raise ValueError("Use a website origin such as https://example.com")
        return f"{p.scheme}://{p.netloc.lower()}"


class MetricInput(BaseModel):
    site_id: int = Field(gt=0)
    source: str
    metric: str
    value: float = Field(ge=0, allow_inf_nan=False, le=1e12)
    start: date
    end: date
    evidence: str = Field(min_length=1, max_length=300)

    @model_validator(mode="after")
    def validate_metric(self):
        if self.metric not in MAPPING.get(self.source, {}):
            raise ValueError("Select a supported source and matching metric")
        if self.start > self.end:
            raise ValueError("Start date must not follow end date")
        return self


class Decision(BaseModel):
    decision: str
    expected_hash: str = Field(min_length=64, max_length=64)


def create_app(db_path: Path | str | None = None):
    path = Path(db_path or os.environ.get("ZTIN_DB", "data/ztin.db"))
    path.parent.mkdir(parents=True, exist_ok=True)

    @contextmanager
    def db():
        conn = sqlite3.connect(path, timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    with db() as c:
        c.executescript(SCHEMA)

    def log(c, action, detail):
        c.execute("INSERT INTO activity(action,detail,created) VALUES(?,?,?)", (action, detail, now()))

    def site(c, site_id):
        row = c.execute("SELECT * FROM sites WHERE id=?", (site_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Site not found")
        return row

    app = FastAPI(title="Zenith Traffic Intelligence Nexus", version="0.1.0")

    @app.middleware("http")
    async def local_write_guard(request: Request, call_next):
        # Development UI is a single-user local service, not an authenticated public app.
        if request.method not in {"GET", "HEAD", "OPTIONS"}:
            origin = request.headers.get("origin")
            host = request.headers.get("host", "")
            if origin and urlsplit(origin).netloc != host:
                return JSONResponse({"detail": "Cross-origin writes are not allowed"}, status_code=403)
        return await call_next(request)

    @app.get("/api/health")
    async def health():
        return {"status": "ok", "mode": "local MVP", "live_integrations": False}

    @app.get("/api/sources")
    async def sources():
        return MAPPING

    @app.get("/api/sites")
    async def sites():
        with db() as c:
            return [dict(row) for row in c.execute("SELECT * FROM sites ORDER BY id")]

    @app.post("/api/sites", status_code=201)
    async def register(item: SiteInput):
        with db() as c:
            try:
                row_id = c.execute("INSERT INTO sites(name,url,created) VALUES(?,?,?)", (item.name, item.url, now())).lastrowid
            except sqlite3.IntegrityError:
                raise HTTPException(409, "Website already registered")
            log(c, "site.registered", item.name)
            return dict(site(c, row_id))

    @app.get("/api/sites/{site_id}/metrics")
    async def metrics(site_id: int):
        with db() as c:
            site(c, site_id)
            return [dict(r) for r in c.execute("SELECT * FROM metrics WHERE site_id=? ORDER BY end DESC,id DESC", (site_id,))]

    @app.post("/api/metrics", status_code=201)
    async def import_metric(item: MetricInput):
        with db() as c:
            current = site(c, item.site_id)
            if current["demo"]:
                raise HTTPException(409, "Demo sites are read-only; register a real site for imports")
            kind = MAPPING[item.source][item.metric]
            values = (item.site_id, item.source, item.metric, kind, item.value, str(item.start), str(item.end), item.evidence, now())
            try:
                row_id = c.execute("INSERT INTO metrics(site_id,source,metric,kind,value,start,end,evidence,created) VALUES(?,?,?,?,?,?,?,?,?)", values).lastrowid
            except sqlite3.IntegrityError:
                raise HTTPException(409, "Observation already exists for this exact period")
            log(c, "metric.imported", f"{item.source}: {item.metric} ({kind})")
            return dict(c.execute("SELECT * FROM metrics WHERE id=?", (row_id,)).fetchone())

    @app.post("/api/demo")
    async def demo():
        with db() as c:
            existing = c.execute("SELECT * FROM sites WHERE url='https://example.com'").fetchone()
            if existing:
                if not existing["demo"]:
                    raise HTTPException(409, "Example domain is already registered")
                return dict(existing)
            row_id = c.execute("INSERT INTO sites(name,url,demo,created) VALUES(?,?,1,?)", ("Illustrative demo", "https://example.com", now())).lastrowid
            for source, metric, value in [("GA4", "sessions", 920), ("GA4", "conversions", 21), ("Search Console", "impressions", 12600), ("Search Console", "clicks", 235), ("Ahrefs", "estimated_organic_visits", 310), ("Similarweb", "estimated_visits", 1050), ("QA", "test_requests", 84)]:
                c.execute("INSERT INTO metrics(site_id,source,metric,kind,value,start,end,evidence,created) VALUES(?,?,?,?,?,?,?,?,?)", (row_id, source, metric, MAPPING[source][metric], value, "2026-12-01", "2026-12-24", "Illustrative fixture; not actual traffic", now()))
            log(c, "demo.loaded", "Illustrative fixture only")
            return dict(site(c, row_id))

    @app.get("/api/sites/{site_id}/opportunities")
    async def opportunities(site_id: int):
        with db() as c:
            site(c, site_id)
            return [dict(r) for r in c.execute("SELECT * FROM opportunities WHERE site_id=? ORDER BY score DESC,id DESC", (site_id,))]

    @app.post("/api/sites/{site_id}/analyze")
    async def analyze(site_id: int):
        with db() as c:
            site(c, site_id)
            pairs = c.execute("""SELECT i.start,i.end,i.value impressions,k.value clicks FROM metrics i JOIN metrics k ON i.site_id=k.site_id AND i.start=k.start AND i.end=k.end WHERE i.site_id=? AND i.source='Search Console' AND i.metric='impressions' AND k.source='Search Console' AND k.metric='clicks' ORDER BY i.end DESC LIMIT 1""", (site_id,)).fetchone()
            ideas = [("Establish technical SEO baseline", 65, "No crawl has been executed in this MVP.", "Review sitemap, canonicals, indexability, mobile performance and internal navigation manually or with an authorized audit tool.")]
            if pairs and pairs["impressions"] > 0 and pairs["clicks"] <= pairs["impressions"]:
                ctr = pairs["clicks"] / pairs["impressions"] * 100
                score = round(min(95, 55 + max(0, 5-ctr)*8), 1)
                ideas.append(("Review search snippet relevance", score, f"Imported Search Console {pairs['start']} to {pairs['end']}: {ctr:.2f}% CTR; no industry benchmark applied.", "Review high-impression queries and landing-page relevance; improve accurate titles and useful content after editorial review. Site-level CTR alone does not prove a defect."))
            else:
                ideas.append(("Collect a search visibility baseline", 80, "No valid matching clicks/impressions period available.", "Import authorized Search Console observations for matching date ranges before inferring opportunities."))
            for title, score, evidence, rec in ideas:
                h = digest([site_id,title,score,evidence,rec])
                c.execute("INSERT OR IGNORE INTO opportunities(site_id,title,score,evidence,recommendation,hash,created) VALUES(?,?,?,?,?,?,?)", (site_id,title,score,evidence,rec,h,now()))
            log(c, "analysis.completed", f"Site {site_id}: rule-based recommendations, not an AI prediction")
            return [dict(r) for r in c.execute("SELECT * FROM opportunities WHERE site_id=? ORDER BY score DESC,id DESC", (site_id,))]

    @app.post("/api/opportunities/{op_id}/decision")
    async def decide(op_id: int, item: Decision):
        states = {"approve": "approved", "reject": "rejected"}
        if item.decision not in states:
            raise HTTPException(422, "Expected approve or reject")
        with db() as c:
            row = c.execute("SELECT * FROM opportunities WHERE id=?", (op_id,)).fetchone()
            if not row:
                raise HTTPException(404, "Opportunity not found")
            if row["hash"] != item.expected_hash or row["status"] != "draft":
                raise HTTPException(409, "Stale or already decided proposal")
            changed = c.execute("UPDATE opportunities SET status=? WHERE id=? AND status='draft' AND hash=?", (states[item.decision], op_id, item.expected_hash)).rowcount
            if changed != 1:
                raise HTTPException(409, "Proposal changed")
            log(c, "opportunity." + states[item.decision], row["title"])
            return {"status": states[item.decision]}

    @app.get("/api/opportunities/{op_id}/export")
    async def export_plan(op_id: int):
        with db() as c:
            row = c.execute("SELECT * FROM opportunities WHERE id=?", (op_id,)).fetchone()
            if not row:
                raise HTTPException(404, "Opportunity not found")
            if row["status"] != "approved":
                raise HTTPException(409, "Approve the recommendation first")
            s = site(c, row["site_id"])
            data = {"site": s["url"], "demo": bool(s["demo"]), "title": row["title"], "evidence": row["evidence"], "recommendation": row["recommendation"], "approval_hash": row["hash"], "status": "approved for offline review; not published"}
            return JSONResponse(data, headers={"Content-Disposition": f"attachment; filename=ztin-plan-{op_id}.json"})

    @app.get("/api/activity")
    async def activity():
        with db() as c:
            return [dict(r) for r in c.execute("SELECT * FROM activity ORDER BY id DESC LIMIT 100")]

    @app.get("/", include_in_schema=False)
    async def landing():
        return HTMLResponse((STATIC / "index.html").read_text(encoding="utf-8"))

    @app.get("/static/{filename}", include_in_schema=False)
    async def static_file(filename: str):
        media = {"style.css": "text/css", "app.js": "application/javascript"}
        if filename not in media:
            raise HTTPException(404, "File not found")
        return Response((STATIC / filename).read_text(encoding="utf-8"), media_type=media[filename])
    return app


app = create_app()

