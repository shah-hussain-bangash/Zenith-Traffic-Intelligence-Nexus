"""Free organic growth pilots: operator-verified work and observed analytics only."""
import json
import sqlite3
from datetime import date
from pathlib import Path

from fastapi import Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import BaseModel, ConfigDict, Field, StrictBool
from . import content_workflow, organic_campaigns
from .growth_command import observation

STATIC = Path(__file__).parent / "static"
TASKS = {
    "search": ("Search opportunity review", "Review Search Console queries and select useful content opportunities."),
    "technical": ("Technical SEO review", "Check canonical URLs, sitemap, indexability and mobile usability; review fixes before publishing."),
    "content": ("Content improvement", "Improve one relevant page with accurate, useful answers; publish through the approved website workflow."),
    "links": ("Internal linking", "Add relevant links from existing content after editorial review."),
    "distribution": ("Organic distribution", "Share the improved page through an owned channel or earned referral; no unsolicited messages."),
}
METRICS = (("Search Console", "clicks"), ("Search Console", "impressions"), ("GA4", "sessions"))


class PilotInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    site_id: int = Field(gt=0)
    name: str = Field(min_length=1, max_length=120)
    authorized: StrictBool


class TaskInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    evidence: str = Field(min_length=5, max_length=500)


def latest_baseline(c, site_id):
    result = []
    for source, metric in METRICS:
        r = c.execute(
            "SELECT id,source,metric,value,start,end,evidence FROM metrics WHERE site_id=? AND source=? AND metric=? AND kind='observed' ORDER BY end DESC,id DESC LIMIT 1",
            (site_id, source, metric),
        ).fetchone()
        if r:
            result.append(dict(r))
    return result


def comparable(c, site_id, baseline):
    duration = (date.fromisoformat(baseline["end"]) - date.fromisoformat(baseline["start"])).days
    r = c.execute(
        """SELECT id,source,metric,value,start,end,evidence FROM metrics
           WHERE site_id=? AND source=? AND metric=? AND kind='observed'
             AND start>? AND julianday(end)-julianday(start)=?
           ORDER BY end DESC,id DESC LIMIT 1""",
        (site_id, baseline["source"], baseline["metric"], baseline["end"], duration),
    ).fetchone()
    if not r:
        return None
    followup = dict(r)
    return {"observation": followup, "delta": followup["value"] - baseline["value"]}


def install(app, db, site, log, require_user, now):
    with db() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS organic_pilots(
            id INTEGER PRIMARY KEY, site_id INTEGER NOT NULL REFERENCES sites(id),
            name TEXT NOT NULL, baseline TEXT NOT NULL, created TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS organic_pilot_tasks(
            pilot_id INTEGER NOT NULL REFERENCES organic_pilots(id),
            task TEXT NOT NULL, evidence TEXT NOT NULL, completed TEXT NOT NULL,
            PRIMARY KEY(pilot_id,task)
        );
        """)

    content_workflow.install(app, db, site, log, require_user, now)
    organic_campaigns.install(app, db, site, log, require_user, now, observation)

    @app.get("/organic-pilots", include_in_schema=False)
    async def organic_pilot_page(request: Request):
        try:
            await require_user(request)
        except HTTPException as exc:
            if exc.status_code != 401:
                raise
            return RedirectResponse("/login?next=organic-pilots", status_code=303,
                                    headers={"Cache-Control": "no-store"})
        return HTMLResponse((STATIC / "organic-pilots.html").read_text(encoding="utf-8"),
                            headers={"Cache-Control": "no-store", "Content-Security-Policy":
                                     "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"})

    @app.get("/api/organic-pilots")
    async def list_pilots(user_id: int = Depends(require_user)):
        with db() as c:
            sites = [dict(r) for r in c.execute("SELECT id,name,url FROM sites WHERE account_id=? AND demo=0 ORDER BY name,id", (user_id,))]
            for entry in sites:
                entry["baseline"] = latest_baseline(c, entry["id"])
            pilots = []
            for row in c.execute("""SELECT p.*,s.name AS site_name,s.url FROM organic_pilots p
                                    JOIN sites s ON s.id=p.site_id WHERE s.account_id=? ORDER BY p.id DESC LIMIT 100""", (user_id,)):
                pilot = dict(row)
                baseline = json.loads(pilot.pop("baseline"))
                done = {r["task"]: dict(r) for r in c.execute("SELECT task,evidence,completed FROM organic_pilot_tasks WHERE pilot_id=?", (row["id"],))}
                pilot["tasks"] = [{"key": key, "title": title, "instruction": instruction, "completion": done.get(key)}
                                  for key, (title, instruction) in TASKS.items()]
                pilot["measurements"] = [{"baseline": b, "followup": comparable(c, row["site_id"], b)} for b in baseline]
                pilots.append(pilot)
            return {"sites": sites, "pilots": pilots,
                    "measurement_note": "Imported observations only; GA4 sessions are all-channel, not proven organic or human. No synthetic or estimated metrics. Comparison is descriptive, not causal."}

    @app.get("/api/organic-pilots/seo/{site_id}")
    async def seo_opportunities(site_id: int, user_id: int = Depends(require_user)):
        with db() as c:
            selected = site(c, site_id, user_id)
            if selected["demo"]:
                raise HTTPException(409, "Demo websites are not eligible for SEO recommendations")
            return content_workflow.current(c, selected)[1]

    @app.post("/api/organic-pilots", status_code=201)
    async def organic_pilot_create(item: PilotInput, user_id: int = Depends(require_user)):
        if not item.authorized:
            raise HTTPException(422, "Confirm authorization for this website")
        with db() as c:
            s = site(c, item.site_id, user_id)
            if s["demo"]:
                raise HTTPException(409, "Register a real website for an organic pilot")
            baseline = latest_baseline(c, item.site_id)
            if not baseline:
                raise HTTPException(409, "Import an observed GA4 or Search Console baseline before creating a pilot")
            pilot_id = c.execute("INSERT INTO organic_pilots(site_id,name,baseline,created) VALUES(?,?,?,?)",
                                 (item.site_id, item.name, json.dumps(baseline), now())).lastrowid
            log(c, user_id, "organic.pilot_created", str(pilot_id))
            return {"id": pilot_id, "status": "created", "execution": "Human-reviewed action tracker; no traffic or publishing requests"}

    @app.post("/api/organic-pilots/{pilot_id}/tasks/{task}/complete")
    async def organic_pilot_complete(pilot_id: int, task: str, item: TaskInput, user_id: int = Depends(require_user)):
        with db() as c:
            row = c.execute("SELECT p.id FROM organic_pilots p JOIN sites s ON s.id=p.site_id WHERE p.id=? AND s.account_id=?", (pilot_id, user_id)).fetchone()
            if not row:
                raise HTTPException(404, "Pilot not found")
            if task not in TASKS:
                raise HTTPException(404, "Task not found")
            try:
                c.execute("INSERT INTO organic_pilot_tasks VALUES(?,?,?,?)", (pilot_id, task, item.evidence, now()))
            except sqlite3.IntegrityError:
                raise HTTPException(409, "Task already recorded") from None
            log(c, user_id, "organic.task_recorded", f"{pilot_id}:{task}")
            return {"status": "recorded", "verification": "Operator supplied evidence; not independently verified"}
