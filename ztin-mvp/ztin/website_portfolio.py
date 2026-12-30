"""Local portfolio inventory and evidence; never schedules probes or calls providers."""
import csv
import io
import ipaddress
import json
import re
import time
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from . import browser_sessions, qa, website_monitor, sync

STATIC = Path(__file__).parent / "static"
LIMIT = 500
DAY = 86400
FIELDS = ("name", "url", "project", "category", "client")
PRIORITIES = ("critical", "attention", "setup", "healthy")


class ImportInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    csv_text: str = Field(min_length=1, max_length=250000)
    confirm: StrictBool = False


class Classification(BaseModel):
    model_config = ConfigDict(extra="forbid")
    project: str = Field(default="", max_length=120)
    category: str = Field(default="", max_length=120)


def clean(value, required=False):
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        raise ValueError("Control characters are not allowed")
    value = value.strip()
    if len(value) > 120 or (required and not value):
        raise ValueError("Names must contain 1–120 characters; labels up to 120")
    return value


def origin(value):
    """Canonical HTTP(S) DNS root, preserving www versus apex as distinct sites."""
    value = value.strip()
    if any(ord(ch) <= 32 or ord(ch) == 127 for ch in value) or any(ch in value for ch in "\\?#"):
        raise ValueError("Use a clean HTTP(S) website root")
    p = urlsplit(value)
    host = p.hostname or ""
    if (p.scheme not in ("http", "https") or p.username is not None or p.password is not None
            or p.path not in ("", "/") or p.port not in (None, 443 if p.scheme == "https" else 80)):
        raise ValueError("Use an HTTP(S) root without credentials, paths or custom ports")
    host = host.encode("idna").decode("ascii").lower()
    if len(host) > 253 or "." not in host or any(not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label) for label in host.split(".")):
        raise ValueError("Use a valid DNS hostname")
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return f"{p.scheme}://{host}"
    raise ValueError("IP addresses are not supported")


def parse_csv(value):
    """Bounded, strict CSV; invalid rows produce safe line-specific messages."""
    try:
        reader = csv.DictReader(io.StringIO(value.lstrip("\ufeff")), strict=True)
        fields = reader.fieldnames or []
        if len(set(fields)) != len(fields) or not {"name", "url"} <= set(fields) or not set(fields) <= set(FIELDS):
            raise HTTPException(422, "CSV requires name,url; optional columns: project,category,client")
        rows = []
        for row in reader:
            if len(rows) >= LIMIT:
                raise HTTPException(422, f"Maximum {LIMIT} rows per import")
            line = reader.line_num
            try:
                if None in row or any(v is None for v in row.values()):
                    raise ValueError("Incorrect number of columns")
                rows.append({"line": line, "name": clean(row["name"], True), "url": origin(row["url"]),
                             **{k: clean(row.get(k, "")) for k in ("project", "category", "client")}})
            except (ValueError, UnicodeError):
                rows.append({"line": line, "error": "Invalid name, website root, label or column count"})
        if not rows:
            raise HTTPException(422, "Include at least one website row")
        return rows
    except csv.Error:
        raise HTTPException(422, "Invalid CSV format") from None


def import_preview(c, user_id, parsed):
    existing = set()
    for row in c.execute("SELECT url FROM sites WHERE account_id=?", (user_id,)):
        try:
            existing.add(origin(row["url"]))
        except (ValueError, UnicodeError):
            existing.add(row["url"])
    seen = set(existing)
    results = []
    for item in parsed:
        row = dict(item)
        if "error" in row:
            row["status"] = "invalid"
        elif row["url"] in seen:
            row["status"] = "duplicate"
        else:
            row["status"] = "new"
            seen.add(row["url"])
        results.append(row)
    return {"rows": results, **{k: sum(r["status"] == k for r in results) for k in ("new", "duplicate", "invalid")}}


def provider_state(c, s, provider, job):
    ref = s["ga4_property" if provider == "GA4" else "search_property"]
    source = sync.credential_source(c, s["id"], provider)
    configured = sync.configured(source, provider)
    last_report = None
    if ref and provider == "GA4":
        # Only a saved report for the currently selected property and hostname qualifies.
        for row in c.execute("SELECT payload,created FROM advanced_ga4_reports WHERE site_id=? ORDER BY created DESC,id DESC", (s["id"],)):
            try:
                report = json.loads(row["payload"])
                if report.get("property_id") == ref and report.get("hostname") == urlsplit(s["url"]).hostname and report.get("totals") is not None:
                    last_report = row["created"]
                    break
            except (ValueError, AttributeError):
                continue
    elif ref:
        for row in c.execute("SELECT created,totals FROM portfolio_search_reports WHERE site_id=? AND property=? ORDER BY created DESC", (s["id"], ref)):
            try:
                if isinstance(json.loads(row["totals"]), dict):
                    last_report = row["created"]
                    break
            except (ValueError, TypeError):
                continue
    state = ("missing_reference" if not ref else "credentials_missing" if not configured
             else "saved_report" if last_report else "configured_unverified")
    rich = c.execute("SELECT state,last_status,next_run,cycles_done,max_cycles FROM portfolio_sync_jobs WHERE site_id=? AND provider=? ORDER BY id DESC LIMIT 1",(s["id"],provider)).fetchone()
    return {"reference": ref, "credentials_configured": configured, "state": state,
            "portfolio_sync":dict(rich) if rich else None,
            "last_matching_report": last_report, "sync": {k: job[k] for k in ("enabled", "last_status", "last_run")} if job else None}


def classify(s, check, plan, providers, stamp):
    alerts = []
    if check:
        result = check["result"]
        if result == "running":
            alerts.append(("attention", "Check in progress; previous health not inferred"))
        elif result not in ("ok", "html_sampled"):
            alerts.append(("critical" if result in ("http_error", "tls_error", "network_error", "dns_blocked") else "attention",
                           "Latest diagnostic: " + result.replace("_", " ")))
        expires = check["certificate_expires"]
        if expires is not None and expires <= stamp + 30 * DAY:
            alerts.append(("critical" if expires <= stamp + 7 * DAY else "attention", "Recorded TLS certificate expires within 30 days"))
        if check["started"] < stamp - 7 * DAY:
            alerts.append(("attention", "Latest sample is older than 7 days"))
    else:
        alerts.append(("setup", "No monitoring sample recorded"))
    if not s["allowed"]:
        alerts.append(("setup", "Not eligible for HTTPS monitoring"))
    if plan and plan["state"] == "blocked":
        alerts.append(("attention", "Latest monitoring plan blocked"))
    for name, provider in providers.items():
        if provider["state"] in ("missing_reference", "credentials_missing", "configured_unverified"):
            alerts.append(("setup", name + ": " + provider["state"].replace("_", " ")))
        rich = provider["portfolio_sync"]
        if rich and rich["last_status"] in ("configuration_changed","access_denied","quota","temporary_error","interrupted"):
            alerts.append(("attention", name + ": portfolio sync " + rich["last_status"].replace("_"," ")))
        sync_job = provider["sync"]
        if sync_job and sync_job["last_run"] and not sync_job["last_status"].startswith(("success:", "pending")):
            alerts.append(("attention", name + ": last saved sync did not succeed"))
    priority = min((x[0] for x in alerts), key=PRIORITIES.index, default="healthy")
    return priority, [{"severity": p, "message": msg} for p, msg in alerts]


def install(app, db, log, require_user, now):
    with db() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS portfolio_classifications(
            site_id INTEGER PRIMARY KEY REFERENCES sites(id), project TEXT NOT NULL DEFAULT '',
            category TEXT NOT NULL DEFAULT '')""")

    def snapshot(c, user_id, site_id=None):
        stamp = int(time.time())
        sites = c.execute("""SELECT s.id,s.name,s.url,s.created,COALESCE(p.client,'') client,
             COALESCE(p.ga4_property,'') ga4_property,COALESCE(p.search_property,'') search_property,
             COALESCE(t.project,'') project,COALESCE(t.category,'') category
             FROM sites s LEFT JOIN site_profiles p ON p.site_id=s.id
             LEFT JOIN portfolio_classifications t ON t.site_id=s.id
             WHERE s.account_id=? AND s.demo=0 AND (? IS NULL OR s.id=?) ORDER BY s.name,s.id""",
             (user_id, site_id, site_id)).fetchall()
        if site_id is not None and not sites:
            raise HTTPException(404, "Website not found")
        jobs = {(r["site_id"], r["provider"]): dict(r) for r in c.execute(
            """SELECT j.* FROM sync_jobs j JOIN sites s ON s.id=j.site_id
               WHERE s.account_id=? AND j.provider IN ('GA4','Search Console')""", (user_id,))}
        entries = []
        for row in sites:
            s = dict(row)
            s["allowed"] = bool(qa.allowed_host(s["url"]))
            plan = c.execute("SELECT id,state,next_run,expires FROM website_monitor_jobs WHERE site_id=? ORDER BY id DESC LIMIT 1", (s["id"],)).fetchone()
            check = c.execute("""SELECT k.id,k.started,k.finished,k.result,k.status_code,k.latency_ms,k.tls_state,k.certificate_expires
               FROM website_monitor_checks k JOIN website_monitor_jobs j ON j.id=k.job_id
               WHERE j.site_id=? ORDER BY k.id DESC LIMIT 1""", (s["id"],)).fetchone()
            providers = {p: provider_state(c, s, p, jobs.get((s["id"], p))) for p in ("GA4", "Search Console")}
            priority, alerts = classify(s, check, plan, providers, stamp)
            s.update(plan=dict(plan) if plan else None, latest_check=dict(check) if check else None,
                     providers=providers, priority=priority, alerts=alerts)
            entries.append(s)
        entries.sort(key=lambda s: (PRIORITIES.index(s["priority"]), s["name"].casefold(), s["id"]))
        return {"generated_at": stamp, "monitor_enabled": website_monitor.enabled(), "sites": entries,
                "summary": {"total": len(entries), "allowlisted": sum(s["allowed"] for s in entries),
                            "sampled": sum(s["latest_check"] is not None for s in entries),
                            **{p: sum(s["priority"] == p for s in entries) for p in PRIORITIES},
                            "ga4_reports": sum(s["providers"]["GA4"]["last_matching_report"] is not None for s in entries),
                            "search_reports": sum(s["providers"]["Search Console"]["last_matching_report"] is not None for s in entries)}}

    @app.get("/website-portfolio", include_in_schema=False)
    async def website_portfolio_page(request: Request, user_id: int = Depends(require_user)):
        browser_sessions.local_only(request)
        return HTMLResponse((STATIC / "website-portfolio.html").read_text(encoding="utf-8"),
                            headers={**website_monitor.HEADERS, "Content-Security-Policy": website_monitor.CSP})

    @app.get("/api/website-portfolio")
    async def overview(request: Request, user_id: int = Depends(require_user)):
        browser_sessions.local_only(request)
        with db() as c:
            c.execute("BEGIN")
            return JSONResponse(snapshot(c, user_id), headers=website_monitor.HEADERS)

    @app.get("/api/website-portfolio/export")
    async def export(request: Request, site_id: int | None = None, user_id: int = Depends(require_user)):
        browser_sessions.local_only(request)
        with db() as c:
            c.execute("BEGIN")
            return JSONResponse(snapshot(c, user_id, site_id), headers={**website_monitor.HEADERS,
                "Content-Disposition": 'attachment; filename="ztin-website-portfolio.json"'})

    @app.get("/api/website-portfolio/template")
    async def template(request: Request, user_id: int = Depends(require_user)):
        browser_sessions.local_only(request)
        return Response("name,url,project,category,client\n", media_type="text/csv",
                        headers={**website_monitor.HEADERS, "Content-Disposition": 'attachment; filename="ztin-website-import.csv"'})

    @app.post("/api/website-portfolio/import")
    async def import_sites(item: ImportInput, request: Request, user_id: int = Depends(require_user)):
        browser_sessions.local_only(request)
        parsed = parse_csv(item.csv_text)
        with db() as c:
            c.execute("BEGIN IMMEDIATE" if item.confirm else "BEGIN")
            result = import_preview(c, user_id, parsed)
            if not item.confirm:
                return {**result, "added": 0}
            if result["invalid"]:
                raise HTTPException(422, "Fix invalid rows before importing; no websites added")
            added = 0
            for row in result["rows"]:
                if row["status"] != "new":
                    continue
                sid = c.execute("INSERT INTO sites(account_id,name,url,created) VALUES(?,?,?,?)",
                                (user_id, row["name"], row["url"], now())).lastrowid
                c.execute("INSERT INTO portfolio_classifications VALUES(?,?,?)", (sid, row["project"], row["category"]))
                c.execute("INSERT INTO site_profiles(site_id,client) VALUES(?,?)", (sid, row["client"]))
                added += 1
            log(c, user_id, "website_portfolio.imported", f"{added} sites; {result['duplicate']} skipped")
            return {**result, "added": added}

    @app.post("/api/website-portfolio/{site_id}/classification")
    async def classify_site(site_id: int, item: Classification, request: Request, user_id: int = Depends(require_user)):
        browser_sessions.local_only(request)
        try:
            project, category = clean(item.project), clean(item.category)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        with db() as c:
            if not c.execute("SELECT 1 FROM sites WHERE id=? AND account_id=? AND demo=0", (site_id, user_id)).fetchone():
                raise HTTPException(404, "Website not found")
            c.execute("""INSERT INTO portfolio_classifications VALUES(?,?,?) ON CONFLICT(site_id)
                         DO UPDATE SET project=excluded.project,category=excluded.category""", (site_id, project, category))
            log(c, user_id, "website_portfolio.classified", str(site_id))
        return {"saved": True}
