from __future__ import annotations

import hashlib
import json
import os
import secrets
import hmac
import time
import sqlite3
from contextlib import contextmanager, asynccontextmanager
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit, urlencode
from .seo_registry import install as install_seo_registry
from .seo_crawler import install as install_seo_crawler
from .seo_diagnostics import install as install_seo_diagnostics
from .seo_remediation import install as install_seo_remediation
from .seo_monitoring import install as install_seo_monitoring
from .seo_learning import install as install_seo_learning
from .seo_agents import install as install_seo_agents
from .seo_control import install as install_seo_control
from .seo_worker import install as install_seo_worker
from .seo_repair_intelligence import install as install_seo_repair_intelligence
from .seo_staging import install as install_seo_staging
from .enterprise import install as install_enterprise
from .providers import install as install_providers
from .security import install as install_security, login_mfa, recovery_reset
from .sync import install as install_sync
from .qa import install as install_qa
from .qa_analytics import install as install_qa_analytics
from .browser_sessions import install as install_browser_sessions
from .qa_observability import install as install_qa_observability
from .website_monitor import install as install_website_monitor
from .website_portfolio import install as install_website_portfolio
from .warehouse import install as install_warehouse
from .browser_journeys import install as install_journeys
from .social import install as install_social
from .agency import install as install_agency
from .billing import install as install_billing
from .growth import install as install_growth
from .organic_pilot import install as install_organic_pilot
from .growth_command import install as install_growth_command, portfolio as report_portfolio
from .performance_reports import install as install_performance_reports
from .growth_intelligence import install as install_growth_intelligence, inventory as assistant_inventory, evaluate as assistant_evaluate, periods as assistant_periods, report_period as assistant_period
from .growth_command import observation as assistant_observation
from .growth_assistant import install as install_growth_assistant
from .portfolio_onboarding import install as install_portfolio_onboarding

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse, Response, RedirectResponse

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
CREATE TABLE IF NOT EXISTS accounts(id INTEGER PRIMARY KEY, name TEXT NOT NULL, email TEXT UNIQUE NOT NULL, password_hash TEXT NOT NULL, recovery_hash TEXT NOT NULL, role TEXT NOT NULL DEFAULT 'member', disabled INTEGER NOT NULL DEFAULT 0, created TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sessions(token_hash TEXT PRIMARY KEY, account_id INTEGER NOT NULL REFERENCES accounts(id), expires INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS login_attempts(email TEXT NOT NULL, attempted INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS sites(id INTEGER PRIMARY KEY, account_id INTEGER NOT NULL REFERENCES accounts(id), name TEXT NOT NULL, url TEXT NOT NULL, demo INTEGER NOT NULL DEFAULT 0, created TEXT NOT NULL, UNIQUE(account_id,url));
CREATE TABLE IF NOT EXISTS metrics(id INTEGER PRIMARY KEY, site_id INTEGER NOT NULL REFERENCES sites(id), source TEXT NOT NULL, metric TEXT NOT NULL, kind TEXT NOT NULL, value REAL NOT NULL CHECK(value>=0), start TEXT NOT NULL, end TEXT NOT NULL, evidence TEXT NOT NULL, created TEXT NOT NULL, UNIQUE(site_id,source,metric,start,end));
CREATE TABLE IF NOT EXISTS opportunities(id INTEGER PRIMARY KEY, site_id INTEGER NOT NULL REFERENCES sites(id), title TEXT NOT NULL, score REAL NOT NULL, evidence TEXT NOT NULL, recommendation TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'draft', hash TEXT NOT NULL, created TEXT NOT NULL, UNIQUE(site_id,hash));
CREATE TABLE IF NOT EXISTS activity(id INTEGER PRIMARY KEY, account_id INTEGER NOT NULL REFERENCES accounts(id), action TEXT NOT NULL, detail TEXT NOT NULL, created TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS campaigns(id INTEGER PRIMARY KEY, site_id INTEGER NOT NULL REFERENCES sites(id), name TEXT NOT NULL, channel TEXT NOT NULL, objective TEXT NOT NULL, start TEXT NOT NULL, end TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'planned', created TEXT NOT NULL);
"""

CHANNELS = {"Organic search", "Local search", "Organic social", "Earned referrals", "Opt-in email", "Paid search", "Paid social", "Content and AI discovery", "Website QA", "Website test visits"}
COOKIE = "ztin_session"
SESSION_SECONDS = 8 * 3600

def hash_password(password, salt=None):
    salt = salt or secrets.token_hex(16)
    value = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), 310000).hex()
    return salt + ":" + value

def password_matches(password, stored):
    return hmac.compare_digest(hash_password(password, stored.split(":",1)[0]), stored)

def token_hash(value):
    return hashlib.sha256(value.encode()).hexdigest()

class Credentials(BaseModel):
    email: str = Field(min_length=5,max_length=254)
    password: str = Field(min_length=12,max_length=128)
    otp: str = Field(default="",max_length=6)

    @field_validator("email")
    @classmethod
    def valid_email(cls,value):
        value=value.strip().lower()
        if value.count("@") != 1 or any(c.isspace() for c in value) or not all(value.split("@")) or "." not in value.split("@")[1]:
            raise ValueError("Enter a valid email address")
        return value

class Registration(Credentials):
    name: str = Field(min_length=1,max_length=100)

class Recovery(Credentials):
    recovery_code: str = Field(min_length=30,max_length=150)

class PasswordChange(BaseModel):
    current_password: str = Field(min_length=12,max_length=128)
    new_password: str = Field(min_length=12,max_length=128)

class CampaignInput(BaseModel):
    site_id: int = Field(gt=0)
    name: str = Field(min_length=1,max_length=120)
    channel: str
    objective: str = Field(min_length=1,max_length=500)
    start: date
    end: date
    audience: str = Field(default="",max_length=500)
    budget: float = Field(default=0,ge=0,le=1e8,allow_inf_nan=False)
    currency: str = Field(default="AED",pattern="^(AED|USD|EUR)$")
    target: int = Field(default=0,ge=0,le=100000000)
    utm_source: str = Field(default="",max_length=100)
    utm_medium: str = Field(default="",max_length=100)
    utm_campaign: str = Field(default="",max_length=100)
    @model_validator(mode="after")
    def validate_campaign(self):
        if self.channel not in CHANNELS or self.start>self.end:
            raise ValueError("Select an allowed audience channel and valid date range")
        return self

class CampaignStatus(BaseModel):
    status: str

class AccountStatus(BaseModel):
    disabled: bool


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
    path = Path(db_path or os.environ.get("ZTIN_DB", "data/ztin-v03.db"))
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
        existing=c.execute("PRAGMA table_info(sites)").fetchall()
        if existing and "account_id" not in {row["name"] for row in existing}:
            raise RuntimeError("Legacy database detected. Use a new ZTIN_DB path; original data is retained.")
        c.executescript(SCHEMA)

    def log(c, user_id, action, detail):
        c.execute("INSERT INTO activity(account_id,action,detail,created) VALUES(?,?,?,?)", (user_id,action, detail, now()))

    def site(c, site_id, user_id):
        row = c.execute("SELECT * FROM sites WHERE id=? AND account_id=?", (site_id,user_id)).fetchone()
        if not row:
            raise HTTPException(404, "Site not found")
        return row

    @asynccontextmanager
    async def lifespan(application):
        await application.state.sync_startup()
        await application.state.qa_startup()
        await application.state.social_startup()
        await application.state.browser_qa_startup()
        await application.state.website_monitor_startup()
        await application.state.journey_startup()
        await application.state.performance_reports_startup()
        await application.state.seo_crawler_startup()
        await application.state.seo_worker_startup()
        try:
            yield
        finally:
            await application.state.seo_worker_shutdown()
            await application.state.seo_crawler_shutdown()
            await application.state.performance_reports_shutdown()
            await application.state.journey_shutdown()
            await application.state.website_monitor_shutdown()
            await application.state.browser_qa_shutdown()
            await application.state.social_shutdown()
            await application.state.qa_shutdown()
            await application.state.sync_shutdown()

    app = FastAPI(title="Zenith Traffic Intelligence Nexus", version="0.8.0",lifespan=lifespan)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request:Request,exc:RequestValidationError):
        # Do not echo field values (which may include secrets) in validation responses.
        return JSONResponse({"detail":[{"loc":e["loc"],"msg":e["msg"],"type":e["type"]} for e in exc.errors()]},status_code=422)

    def account_for_token(token):
        if not token:
            return None
        with db() as c:
            return c.execute("SELECT a.* FROM accounts a JOIN sessions s ON a.id=s.account_id WHERE s.token_hash=? AND s.expires>? AND a.disabled=0",(token_hash(token),int(time.time()))).fetchone()

    async def require_user(request:Request):
        account=account_for_token(request.cookies.get(COOKIE))
        if not account:
            raise HTTPException(401,"Sign in to continue")
        return account["id"]

    def session_response(c,user_id,**extra):
        token=secrets.token_urlsafe(32)
        c.execute("DELETE FROM sessions WHERE expires<=?",(int(time.time()),))
        c.execute("INSERT INTO sessions VALUES(?,?,?)",(token_hash(token),user_id,int(time.time())+SESSION_SECONDS))
        result=JSONResponse({"authenticated":True,**extra})
        result.set_cookie(COOKIE,token,httponly=True,samesite="strict",secure=os.environ.get("ZTIN_HTTPS_COOKIE")=="1",max_age=SESSION_SECONDS,path="/")
        result.headers["Cache-Control"]="no-store"
        return result

    @app.post("/api/auth/signup",status_code=201)
    async def signup(item:Registration):
        recovery=secrets.token_urlsafe(32)
        with db() as c:
            c.execute("BEGIN IMMEDIATE")
            role="admin" if not c.execute("SELECT 1 FROM accounts LIMIT 1").fetchone() else "member"
            try:
                user_id=c.execute("INSERT INTO accounts(name,email,password_hash,recovery_hash,role,created) VALUES(?,?,?,?,?,?)",(item.name.strip(),item.email,hash_password(item.password),token_hash(recovery),role,now())).lastrowid
            except sqlite3.IntegrityError:
                raise HTTPException(409,"Account cannot be registered with that email")
            log(c,user_id,"account.registered","Free local workspace created")
            result=session_response(c,user_id,recovery_code=recovery)
            result.status_code=201
            return result

    @app.post("/api/auth/login")
    async def login(item:Credentials):
        with db() as c:
            stamp=int(time.time())
            c.execute("DELETE FROM login_attempts WHERE attempted<?",(stamp-900,))
            count=c.execute("SELECT COUNT(*) FROM login_attempts WHERE email=?",(item.email,)).fetchone()[0]
            if count>=8:
                raise HTTPException(429,"Too many attempts; wait 15 minutes")
            account=c.execute("SELECT * FROM accounts WHERE email=?",(item.email,)).fetchone()
            valid=password_matches(item.password,account["password_hash"]) if account else password_matches(item.password,hash_password("invalid-account-password"))
            if not account or not valid or account["disabled"] or not login_mfa(c,account["id"],item.otp):
                c.execute("INSERT INTO login_attempts VALUES(?,?)",(item.email,stamp))
                c.commit()
                raise HTTPException(401,"Invalid credentials or authenticator code")
            c.execute("DELETE FROM login_attempts WHERE email=?",(item.email,))
            log(c,account["id"],"account.login","Session started")
            return session_response(c,account["id"])

    @app.post("/api/auth/logout")
    async def logout(request:Request):
        token=request.cookies.get(COOKIE)
        if token:
            with db() as c:
                c.execute("DELETE FROM sessions WHERE token_hash=?",(token_hash(token),))
        result=JSONResponse({"authenticated":False})
        result.delete_cookie(COOKIE,path="/")
        return result

    @app.post("/api/auth/recover")
    async def recover(item:Recovery):
        with db() as c:
            c.execute("BEGIN IMMEDIATE")
            account=c.execute("SELECT * FROM accounts WHERE email=? AND disabled=0",(item.email,)).fetchone()
            if not account or not hmac.compare_digest(account["recovery_hash"],token_hash(item.recovery_code)):
                raise HTTPException(401,"Invalid recovery details")
            recovery=secrets.token_urlsafe(32)
            c.execute("UPDATE accounts SET password_hash=?,recovery_hash=? WHERE id=?",(hash_password(item.password),token_hash(recovery),account["id"]))
            c.execute("DELETE FROM sessions WHERE account_id=?",(account["id"],))
            recovery_reset(c,account["id"])
            log(c,account["id"],"account.recovered","Sessions revoked; recovery code rotated")
            return session_response(c,account["id"],recovery_code=recovery)

    @app.get("/api/account")
    async def profile(user_id:int=Depends(require_user)):
        with db() as c:
            account=c.execute("SELECT id,name,email,role,created FROM accounts WHERE id=?",(user_id,)).fetchone()
            return {**dict(account),"plan":"Free local preview","billing_enabled":False}

    @app.post("/api/account/password")
    async def change_password(item:PasswordChange,user_id:int=Depends(require_user)):
        with db() as c:
            account=c.execute("SELECT password_hash FROM accounts WHERE id=?",(user_id,)).fetchone()
            if not password_matches(item.current_password,account["password_hash"]):
                raise HTTPException(401,"Current password does not match")
            c.execute("UPDATE accounts SET password_hash=? WHERE id=?",(hash_password(item.new_password),user_id))
            c.execute("DELETE FROM sessions WHERE account_id=?",(user_id,))
            log(c,user_id,"account.password_changed","Previous sessions revoked")
            return session_response(c,user_id)

    @app.post("/api/account/signout-all")
    async def signout_all(user_id:int=Depends(require_user)):
        with db() as c:
            c.execute("DELETE FROM sessions WHERE account_id=?",(user_id,))
            log(c,user_id,"account.sessions_revoked","All sessions revoked")
        response=JSONResponse({"authenticated":False})
        response.delete_cookie(COOKIE,path="/")
        return response

    @app.middleware("http")
    async def local_write_guard(request: Request, call_next):
        # Development UI is a single-user local service, not an authenticated public app.
        if request.method not in {"GET", "HEAD", "OPTIONS"}:
            origin = request.headers.get("origin")
            host = request.headers.get("host", "")
            if origin and urlsplit(origin).netloc != host:
                return JSONResponse({"detail": "Cross-origin writes are not allowed"}, status_code=403)
        response=await call_next(request)
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"]="no-store"
        response.headers["X-Content-Type-Options"]="nosniff"
        return response

    @app.get("/api/health")
    async def health():
        return {"status": "ok", "mode": "local MVP", "live_integrations": False}

    @app.get("/api/sources")
    async def sources():
        return MAPPING

    @app.get("/api/sites")
    async def sites(user_id:int=Depends(require_user)):
        with db() as c:
            return [dict(row) for row in c.execute("SELECT * FROM sites WHERE account_id=? ORDER BY id",(user_id,))]

    @app.post("/api/sites", status_code=201)
    async def register(item: SiteInput,user_id:int=Depends(require_user)):
        with db() as c:
            try:
                row_id = c.execute("INSERT INTO sites(account_id,name,url,created) VALUES(?,?,?,?)", (user_id,item.name, item.url, now())).lastrowid
            except sqlite3.IntegrityError:
                raise HTTPException(409, "Website already registered")
            log(c,user_id, "site.registered", item.name)
            return dict(site(c, row_id,user_id))

    @app.get("/api/sites/{site_id}/metrics")
    async def metrics(site_id: int,user_id:int=Depends(require_user)):
        with db() as c:
            site(c, site_id,user_id)
            return [dict(r) for r in c.execute("SELECT * FROM metrics WHERE site_id=? ORDER BY end DESC,id DESC", (site_id,))]

    @app.post("/api/metrics", status_code=201)
    async def import_metric(item: MetricInput,user_id:int=Depends(require_user)):
        with db() as c:
            current = site(c, item.site_id,user_id)
            if current["demo"]:
                raise HTTPException(409, "Demo sites are read-only; register a real site for imports")
            kind = MAPPING[item.source][item.metric]
            values = (item.site_id, item.source, item.metric, kind, item.value, str(item.start), str(item.end), item.evidence, now())
            try:
                row_id = c.execute("INSERT INTO metrics(site_id,source,metric,kind,value,start,end,evidence,created) VALUES(?,?,?,?,?,?,?,?,?)", values).lastrowid
            except sqlite3.IntegrityError:
                raise HTTPException(409, "Observation already exists for this exact period")
            log(c,user_id, "metric.imported", f"{item.source}: {item.metric} ({kind})")
            return dict(c.execute("SELECT * FROM metrics WHERE id=?", (row_id,)).fetchone())

    @app.post("/api/demo")
    async def demo(user_id:int=Depends(require_user)):
        with db() as c:
            existing = c.execute("SELECT * FROM sites WHERE url='https://example.com' AND account_id=?",(user_id,)).fetchone()
            if existing:
                if not existing["demo"]:
                    raise HTTPException(409, "Example domain is already registered")
                return dict(existing)
            row_id = c.execute("INSERT INTO sites(account_id,name,url,demo,created) VALUES(?,?,?,1,?)", (user_id,"Illustrative demo", "https://example.com", now())).lastrowid
            for source, metric, value in [("GA4", "sessions", 920), ("GA4", "conversions", 21), ("Search Console", "impressions", 12600), ("Search Console", "clicks", 235), ("Ahrefs", "estimated_organic_visits", 310), ("Similarweb", "estimated_visits", 1050), ("QA", "test_requests", 84)]:
                c.execute("INSERT INTO metrics(site_id,source,metric,kind,value,start,end,evidence,created) VALUES(?,?,?,?,?,?,?,?,?)", (row_id, source, metric, MAPPING[source][metric], value, "2026-12-01", "2026-12-24", "Illustrative fixture; not actual traffic", now()))
            log(c,user_id, "demo.loaded", "Illustrative fixture only")
            return dict(site(c, row_id,user_id))

    @app.get("/api/sites/{site_id}/opportunities")
    async def opportunities(site_id: int,user_id:int=Depends(require_user)):
        with db() as c:
            site(c, site_id,user_id)
            return [dict(r) for r in c.execute("SELECT * FROM opportunities WHERE site_id=? ORDER BY score DESC,id DESC", (site_id,))]

    @app.post("/api/sites/{site_id}/analyze")
    async def analyze(site_id: int,user_id:int=Depends(require_user)):
        with db() as c:
            site(c, site_id,user_id)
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
            log(c,user_id, "analysis.completed", f"Site {site_id}: rule-based recommendations, not an AI prediction")
            return [dict(r) for r in c.execute("SELECT * FROM opportunities WHERE site_id=? ORDER BY score DESC,id DESC", (site_id,))]

    @app.post("/api/opportunities/{op_id}/decision")
    async def decide(op_id: int, item: Decision,user_id:int=Depends(require_user)):
        states = {"approve": "approved", "reject": "rejected"}
        if item.decision not in states:
            raise HTTPException(422, "Expected approve or reject")
        with db() as c:
            row = c.execute("SELECT o.* FROM opportunities o JOIN sites s ON s.id=o.site_id WHERE o.id=? AND s.account_id=?", (op_id,user_id)).fetchone()
            if not row:
                raise HTTPException(404, "Opportunity not found")
            if row["hash"] != item.expected_hash or row["status"] != "draft":
                raise HTTPException(409, "Stale or already decided proposal")
            changed = c.execute("UPDATE opportunities SET status=? WHERE id=? AND status='draft' AND hash=?", (states[item.decision], op_id, item.expected_hash)).rowcount
            if changed != 1:
                raise HTTPException(409, "Proposal changed")
            log(c,user_id, "opportunity." + states[item.decision], row["title"])
            return {"status": states[item.decision]}

    @app.get("/api/opportunities/{op_id}/export")
    async def export_plan(op_id: int,user_id:int=Depends(require_user)):
        with db() as c:
            row = c.execute("SELECT o.* FROM opportunities o JOIN sites s ON s.id=o.site_id WHERE o.id=? AND s.account_id=?", (op_id,user_id)).fetchone()
            if not row:
                raise HTTPException(404, "Opportunity not found")
            if row["status"] != "approved":
                raise HTTPException(409, "Approve the recommendation first")
            s = site(c, row["site_id"],user_id)
            data = {"site": s["url"], "demo": bool(s["demo"]), "title": row["title"], "evidence": row["evidence"], "recommendation": row["recommendation"], "approval_hash": row["hash"], "status": "approved for offline review; not published"}
            return JSONResponse(data, headers={"Content-Disposition": f"attachment; filename=ztin-plan-{op_id}.json"})

    @app.get("/api/activity")
    async def activity(user_id:int=Depends(require_user)):
        with db() as c:
            return [dict(r) for r in c.execute("SELECT * FROM activity WHERE account_id=? ORDER BY id DESC LIMIT 100",(user_id,))]

    @app.get("/api/campaigns")
    async def campaigns(user_id:int=Depends(require_user)):
        with db() as c:
            return [dict(r) for r in c.execute("SELECT c.*,s.name AS site_name,d.audience,d.budget,d.currency,d.target,d.utm_url FROM campaigns c JOIN sites s ON c.site_id=s.id LEFT JOIN campaign_details d ON d.campaign_id=c.id WHERE s.account_id=? ORDER BY c.id DESC",(user_id,))]

    @app.post("/api/campaigns",status_code=201)
    async def create_campaign(item:CampaignInput,user_id:int=Depends(require_user)):
        with db() as c:
            s=site(c,item.site_id,user_id)
            if s["demo"]:
                raise HTTPException(409,"Register a website to create a planning campaign")
            row_id=c.execute("INSERT INTO campaigns(site_id,name,channel,objective,start,end,created) VALUES(?,?,?,?,?,?,?)",(item.site_id,item.name,item.channel,item.objective,str(item.start),str(item.end),now())).lastrowid
            if any((item.utm_source,item.utm_medium,item.utm_campaign)) and not all((item.utm_source,item.utm_medium,item.utm_campaign)):
                raise HTTPException(422,"Supply all three UTM fields or leave them empty")
            tracking=s["url"]+"/?"+urlencode({"utm_source":item.utm_source,"utm_medium":item.utm_medium,"utm_campaign":item.utm_campaign}) if item.utm_source else ""
            c.execute("INSERT INTO campaign_details VALUES(?,?,?,?,?,?)",(row_id,item.audience,item.budget,item.currency,item.target,tracking))
            log(c,user_id,"campaign.planned",item.name)
            return dict(c.execute("SELECT * FROM campaigns WHERE id=?",(row_id,)).fetchone())

    @app.post("/api/campaigns/{campaign_id}/status")
    async def campaign_status(campaign_id:int,item:CampaignStatus,user_id:int=Depends(require_user)):
        allowed={"planned":{"in_progress","cancelled"},"in_progress":{"paused","completed","cancelled"},"paused":{"in_progress","cancelled"},"completed":set(),"cancelled":set()}
        with db() as c:
            row=c.execute("SELECT c.* FROM campaigns c JOIN sites s ON c.site_id=s.id WHERE c.id=? AND s.account_id=?",(campaign_id,user_id)).fetchone()
            if not row:
                raise HTTPException(404,"Campaign not found")
            if item.status not in allowed[row["status"]]:
                raise HTTPException(409,"Invalid campaign planning transition")
            changed=c.execute("UPDATE campaigns SET status=? WHERE id=? AND status=?",(item.status,campaign_id,row["status"])).rowcount
            if changed!=1:
                raise HTTPException(409,"Campaign changed; refresh")
            log(c,user_id,"campaign."+item.status,row["name"])
            return {"status":item.status,"delivery":"Manual planning only; no external campaign executed"}

    @app.get("/api/sites/{site_id}/report")
    async def report(site_id:int,user_id:int=Depends(require_user)):
        with db() as c:
            s=site(c,site_id,user_id)
            data={"website":s["url"],"name":s["name"],"demo":bool(s["demo"]),"ownership_verified":False,"generated":now(),"measurement_note":"Imported observations, not independently validated. No synthetic QA values are counted as organic traffic.","metrics":[dict(r) for r in c.execute("SELECT * FROM metrics WHERE site_id=? ORDER BY end DESC",(site_id,))],"campaign_plans":[dict(r) for r in c.execute("SELECT c.*,d.audience,d.budget,d.currency,d.target,d.utm_url FROM campaigns c LEFT JOIN campaign_details d ON c.id=d.campaign_id WHERE c.site_id=?",(site_id,))],"recommendations":[dict(r) for r in c.execute("SELECT * FROM opportunities WHERE site_id=?",(site_id,))]}
            return JSONResponse(data,headers={"Content-Disposition":f"attachment; filename=ztin-report-{site_id}.json"})

    @app.get("/api/integrations")
    async def integrations(user_id:int=Depends(require_user)):
        return [{"name":name,"status":"on_demand","mode":"Authorized one-time read-only API pull or manual import","ownership_verified":False} for name in ["GA4","Search Console","Ahrefs","Similarweb"]]

    def admin_only(c,user_id):
        if c.execute("SELECT role FROM accounts WHERE id=?",(user_id,)).fetchone()[0]!="admin":
            raise HTTPException(403,"Administrator access required")

    @app.get("/api/admin/accounts")
    async def admin_accounts(user_id:int=Depends(require_user)):
        with db() as c:
            admin_only(c,user_id)
            return [dict(r) for r in c.execute("SELECT a.id,a.name,a.email,a.role,a.disabled,a.created,(SELECT COUNT(*) FROM sites s WHERE s.account_id=a.id) site_count FROM accounts a ORDER BY a.id")]

    @app.post("/api/admin/accounts/{account_id}/status")
    async def admin_status(account_id:int,item:AccountStatus,user_id:int=Depends(require_user)):
        with db() as c:
            admin_only(c,user_id)
            target=c.execute("SELECT role FROM accounts WHERE id=?",(account_id,)).fetchone()
            if not target:
                raise HTTPException(404,"Account not found")
            if account_id==user_id or target["role"]=="admin":
                raise HTTPException(409,"Administrator cannot be disabled")
            c.execute("UPDATE accounts SET disabled=? WHERE id=?",(int(item.disabled),account_id))
            if item.disabled:
                c.execute("DELETE FROM sessions WHERE account_id=?",(account_id,))
            log(c,user_id,"admin.account_status",f"Account {account_id}: {'disabled' if item.disabled else 'enabled'}")
            return {"disabled":item.disabled}

    @app.get("/", include_in_schema=False)
    async def landing():
        return HTMLResponse((STATIC / "landing.html").read_text(encoding="utf-8-sig"))

    @app.get("/login",include_in_schema=False)
    @app.get("/signup",include_in_schema=False)
    @app.get("/recover",include_in_schema=False)
    async def auth_page():
        return HTMLResponse((STATIC / "auth.html").read_text(encoding="utf-8-sig"),headers={"Cache-Control":"no-store"})

    @app.get("/portal",include_in_schema=False)
    async def portal(request:Request):
        if not account_for_token(request.cookies.get(COOKIE)):
            return RedirectResponse("/login",status_code=303)
        return HTMLResponse((STATIC / "index.html").read_text(encoding="utf-8-sig"),headers={"Cache-Control":"no-store"})

    @app.get("/static/{filename}", include_in_schema=False)
    async def static_file(filename: str):
        media = {"style.css": "text/css", "app.js": "application/javascript", "marketing.css":"text/css", "auth.js":"application/javascript", "portal.js":"application/javascript", "marketing.js":"application/javascript", "enterprise.js":"application/javascript", "enterprise.css":"text/css", "refresh.css":"text/css", "refresh.js":"application/javascript", "operations.js":"application/javascript", "analytics.js":"application/javascript", "world-map-data.js":"application/javascript", "analytics.css":"text/css", "campaigns.css":"text/css", "qa-lab.js":"application/javascript", "qa-observability.js":"application/javascript", "qa-observability.css":"text/css", "qa-monitor.js":"application/javascript", "qa-monitor.css":"text/css", "website-portfolio.js":"application/javascript", "website-portfolio.css":"text/css", "analytics-sync.js":"application/javascript", "analytics-warehouse.js":"application/javascript", "browser-journeys.js":"application/javascript","portfolio-onboarding.js":"application/javascript","growth-intelligence.js":"application/javascript","growth-command.js":"application/javascript","growth-command.css":"text/css","growth-assistant.js":"application/javascript","performance-reports.js":"application/javascript","seo-staging.js":"application/javascript","seo-repair-intelligence.js":"application/javascript","seo-worker.js":"application/javascript", "seo-control.js":"application/javascript", "seo-agents.js":"application/javascript", "seo-learning.js":"application/javascript", "seo-monitoring.js":"application/javascript","seo-remediation.js":"application/javascript","seo-diagnostics.js":"application/javascript","seo-crawler.js":"application/javascript","seo-registry.js":"application/javascript","lead-intelligence.js":"application/javascript","organic-campaigns.js":"application/javascript","organic-pilots.js":"application/javascript","organic-pilots.css":"text/css", "hero-city.jpg":"image/jpeg", "growth-studio.jpg":"image/jpeg"}
        if filename not in media:
            raise HTTPException(404, "File not found")
        if media[filename] == "image/jpeg":
            return Response((STATIC / filename).read_bytes(), media_type=media[filename], headers={"Cache-Control":"public, max-age=3600"})
        return Response((STATIC / filename).read_text(encoding="utf-8-sig"), media_type=media[filename], headers={"Cache-Control":"no-store"})
    install_enterprise(app,db,site,log,require_user,now,SiteInput)
    install_providers(app,db,site,log,require_user,now)
    install_security(app,db,log,require_user,password_matches,now)
    install_sync(app,db,site,log,require_user,now)
    install_agency(app,db,site,log,require_user,now)
    install_billing(app,db,log,require_user,now)
    install_growth(app,db,site,log,require_user,now)
    install_organic_pilot(app,db,site,log,require_user,now)
    install_qa(app,db,log,require_user,now)
    install_qa_analytics(app,db,log,require_user)
    install_browser_sessions(app,db,log,require_user)
    install_qa_observability(app,db,require_user)
    install_website_monitor(app,db,log,require_user)
    install_website_portfolio(app,db,log,require_user,now)
    install_warehouse(app,db,log,require_user,now)
    install_growth_command(app,db,require_user)
    install_performance_reports(app,db,require_user,report_portfolio,now)
    install_growth_intelligence(app,db,require_user)
    install_growth_assistant(app,db,require_user,assistant_inventory,assistant_evaluate,assistant_periods,assistant_period,assistant_observation)
    install_portfolio_onboarding(app,db,log,require_user,now)
    install_seo_registry(app,db,site,log,require_user,now)
    install_seo_crawler(app,db,log,require_user)
    install_seo_diagnostics(app,db,log,require_user)
    install_seo_remediation(app,db,log,require_user)
    install_seo_monitoring(app,db,log,require_user)
    install_seo_learning(app,db,log,require_user)
    install_seo_agents(app,db,log,require_user)
    install_seo_control(app,db,log,require_user)
    install_seo_worker(app,db,log,require_user)
    install_seo_repair_intelligence(app,db,log,require_user)
    install_seo_staging(app,db,log,require_user)
    install_journeys(app,db,log,require_user)
    install_social(app,db,log,require_user,now)
    return app


app = create_app()





