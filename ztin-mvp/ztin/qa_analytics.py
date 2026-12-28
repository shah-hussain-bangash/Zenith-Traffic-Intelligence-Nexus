"""Opt-in, local-only browser analytics diagnostics; no production traffic integration."""
import os
import re
import time
from pathlib import Path
from typing import Literal

from fastapi import Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel, StrictBool

STATIC = Path(__file__).parent / "static"
INTERVAL = 300
LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}


class QAAnalyticsAuthorization(BaseModel):
    authorized: StrictBool
    property_id: str
    measurement_id: str
    mode: Literal["diagnostic", "page_view"] = "diagnostic"


def install(app, db, log, require_user):
    with db() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS qa_analytics_attempts(
            id INTEGER PRIMARY KEY, account_id INTEGER NOT NULL REFERENCES accounts(id),
            property_id TEXT NOT NULL, measurement_id TEXT NOT NULL, authorized_at INTEGER NOT NULL)""")

    def local(request):
        if request.url.hostname not in LOCAL_HOSTS:
            raise HTTPException(403, "Local QA lab only")
        if request.headers.get("origin") and request.headers["origin"] != str(request.base_url).rstrip("/"):
            raise HTTPException(403, "Same-origin QA lab only")

    def configuration(c, user_id):
        property_id = os.getenv("ZTIN_QA_GA4_PROPERTY_ID", "")
        measurement_id = os.getenv("ZTIN_QA_GA4_MEASUREMENT_ID", "")
        if (os.getenv("ZTIN_QA_GA4_ENABLED") != "1" or
                os.getenv("ZTIN_QA_GA4_ACCOUNT_ID") != str(user_id) or
                not re.fullmatch(r"[1-9][0-9]{1,19}", property_id) or
                not re.fullmatch(r"G-[A-Z0-9]{5,20}", measurement_id)):
            return {"enabled": False, "reason": "Dedicated QA property is not configured for this account."}
        if c.execute("SELECT 1 FROM site_profiles WHERE LTRIM(ga4_property,'0')=?", (property_id,)).fetchone():
            return {"enabled": False, "reason": "Property is registered in the website portfolio. Use a separate QA property."}
        return {"enabled": True, "property_id": property_id, "measurement_id": measurement_id, "page_view_enabled": os.getenv("ZTIN_QA_GA4_PAGEVIEW_ENABLED") == "1"}

    @app.get("/qa-lab", include_in_schema=False)
    async def qa_lab(request: Request, user_id: int = Depends(require_user)):
        local(request)
        return HTMLResponse((STATIC / "qa-lab.html").read_text(encoding="utf-8-sig"), headers={
            "Cache-Control": "no-store", "Referrer-Policy": "no-referrer",
            "Content-Security-Policy": "default-src 'none'; script-src 'self' https://www.googletagmanager.com; style-src 'self' 'unsafe-inline'; connect-src 'self' https://*.google-analytics.com https://*.analytics.google.com https://*.googletagmanager.com; img-src 'self' https://*.google-analytics.com https://*.googletagmanager.com; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
        })

    @app.get("/api/qa-analytics/status")
    async def qa_analytics_status(request: Request, user_id: int = Depends(require_user)):
        local(request)
        with db() as c:
            config = configuration(c, user_id)
        return JSONResponse(config, headers={"Cache-Control": "no-store"})

    @app.post("/api/qa-analytics/authorize")
    async def qa_analytics_authorize(item: QAAnalyticsAuthorization, request: Request, user_id: int = Depends(require_user)):
        local(request)
        if not item.authorized:
            raise HTTPException(403, "Explicit QA authorization required")
        with db() as c:
            c.execute("BEGIN IMMEDIATE")
            config = configuration(c, user_id)
            if not config["enabled"]:
                raise HTTPException(403, config["reason"])
            if item.mode == "page_view" and not config["page_view_enabled"]:
                raise HTTPException(403, "Enable the dedicated QA page-view diagnostic first")
            if (item.property_id, item.measurement_id) != (config["property_id"], config["measurement_id"]):
                raise HTTPException(409, "QA configuration changed. Reload and review.")
            stamp = int(time.time())
            latest = c.execute("SELECT MAX(authorized_at) FROM qa_analytics_attempts WHERE account_id=?", (user_id,)).fetchone()[0]
            if latest is not None and stamp - latest < INTERVAL:
                raise HTTPException(429, "Wait five minutes before authorizing another QA test.")
            c.execute("INSERT INTO qa_analytics_attempts(account_id,property_id,measurement_id,authorized_at) VALUES(?,?,?,?)",
                      (user_id, item.property_id, item.measurement_id, stamp))
            log(c, user_id, "qa.analytics_authorized", "Dedicated local QA property: " + item.property_id + " / " + item.mode)
        return JSONResponse({**config, "mode": item.mode}, headers={"Cache-Control": "no-store"})

