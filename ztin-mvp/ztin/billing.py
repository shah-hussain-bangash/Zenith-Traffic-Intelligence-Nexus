"""Stripe Checkout sandbox only. No live charges or card data in ZTIN."""
import hashlib
import hmac
import json
import os
import secrets
import time
from urllib.parse import urlsplit
import httpx
from fastapi import Depends, HTTPException, Request
from starlette.concurrency import run_in_threadpool

def configured():
    return bool(os.getenv("ZTIN_STRIPE_KEY","").startswith(("sk_test_","rk_test_")) and os.getenv("ZTIN_STRIPE_PRICE_ID","").startswith("price_") and os.getenv("ZTIN_STRIPE_WEBHOOK_SECRET","").startswith("whsec_"))

def signed_event(raw,signature,secret,stamp=None):
    try:
        pairs=[x.split("=",1) for x in signature.split(",")]
        ts=int(next(v for k,v in pairs if k=="t"))
        now=int(time.time() if stamp is None else stamp)
        if abs(now-ts)>300:raise ValueError()
        expected=hmac.new(secret.encode(),str(ts).encode()+b"."+raw,hashlib.sha256).hexdigest()
        if not any(k=="v1" and hmac.compare_digest(expected,v) for k,v in pairs):raise ValueError()
        data=json.loads(raw)
        if data.get("livemode") is not False or not isinstance(data.get("id"),str):raise ValueError()
        return data
    except Exception:raise HTTPException(400,"Invalid test webhook signature or payload") from None

def stripe_request(method,path,values=None,idempotency=None):
    if not configured():raise HTTPException(503,"Stripe test key, price, and webhook secret must be configured")
    headers={"Authorization":"Bearer "+os.environ["ZTIN_STRIPE_KEY"]}
    if idempotency:headers["Idempotency-Key"]=idempotency
    try:
        with httpx.Client(timeout=20,follow_redirects=False,trust_env=False) as client:
            r=client.request(method,"https://api.stripe.com/v1/"+path,headers=headers,data=values)
            if not r.is_success:raise ValueError()
            d=r.json()
            if d.get("livemode") is not False and path!="billing_portal/sessions":raise ValueError()
            return d
    except Exception:raise HTTPException(502,"Stripe test request failed; check sandbox configuration") from None

def trusted_url(value,host):
    u=urlsplit(value)
    if u.scheme!="https" or u.hostname!=host or u.username or u.password:raise HTTPException(502,"Unexpected Stripe destination")
    return value

def install(app,db,log,require_user,now):
    with db() as c:c.executescript("""
    CREATE TABLE IF NOT EXISTS billing_checkout(session_id TEXT PRIMARY KEY,account_id INTEGER NOT NULL REFERENCES accounts(id),url TEXT NOT NULL,status TEXT NOT NULL,created INTEGER NOT NULL,customer_id TEXT,subscription_id TEXT);
    CREATE TABLE IF NOT EXISTS billing_events(event_id TEXT PRIMARY KEY,created TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS billing_subscriptions(account_id INTEGER PRIMARY KEY REFERENCES accounts(id),subscription_id TEXT UNIQUE NOT NULL,status TEXT NOT NULL,customer_id TEXT NOT NULL,updated TEXT NOT NULL,event_created INTEGER NOT NULL DEFAULT 0);
    """)
    @app.get("/api/billing")
    async def billing_status(user_id:int=Depends(require_user)):
        with db() as c:
            r=c.execute("SELECT status,updated FROM billing_subscriptions WHERE account_id=?",(user_id,)).fetchone()
            return {"mode":"test","configured":configured(),"status":r["status"] if r else "free","updated":r["updated"] if r else None,"real_charges":False}

    @app.post("/api/billing/checkout")
    async def checkout(user_id:int=Depends(require_user)):
        if not configured():raise HTTPException(503,"Stripe test mode needs operator configuration")
        with db() as c:
            existing=c.execute("SELECT url FROM billing_checkout WHERE account_id=? AND status='pending' AND created>? ORDER BY created DESC LIMIT 1",(user_id,int(time.time())-1800)).fetchone()
            if existing:return {"url":trusted_url(existing["url"],"checkout.stripe.com"),"mode":"test"}
            sub=c.execute("SELECT status FROM billing_subscriptions WHERE account_id=?",(user_id,)).fetchone()
            if sub and sub["status"] not in {"canceled","incomplete_expired"}:raise HTTPException(409,"Test subscription already exists; manage or cancel it first")
        base=os.getenv("ZTIN_BILLING_RETURN_ORIGIN","http://127.0.0.1:8001").rstrip("/")
        if base not in {"http://127.0.0.1:8001","http://localhost:8001"}:raise HTTPException(503,"Sandbox return origin must be localhost port 8001")
        fields={"mode":"subscription","line_items[0][price]":os.environ["ZTIN_STRIPE_PRICE_ID"],"line_items[0][quantity]":"1","success_url":base+"/portal#commercial","cancel_url":base+"/portal#commercial","client_reference_id":str(user_id)}
        key=f"ztin-test-{user_id}-{int(time.time())//1800}"
        result=await run_in_threadpool(stripe_request,"POST","checkout/sessions",fields,key)
        url=trusted_url(result["url"],"checkout.stripe.com")
        if not result["id"].startswith("cs_test_"):raise HTTPException(502,"Unexpected non-test checkout")
        with db() as c:
            c.execute("INSERT OR IGNORE INTO billing_checkout(session_id,account_id,url,status,created) VALUES(?,?,?,?,?)",(result["id"],user_id,url,"pending",int(time.time())))
            log(c,user_id,"billing.test_checkout","Stripe sandbox session created")
        return {"url":url,"mode":"test"}

    def process_event(event):
        kind=event.get("type")
        obj=event.get("data",{}).get("object",{})
        event_created=int(event.get("created",0))
        with db() as c:
            c.execute("BEGIN IMMEDIATE")
            if c.execute("SELECT 1 FROM billing_events WHERE event_id=?",(event["id"],)).fetchone():return {"duplicate":True}
            if kind in {"checkout.session.completed","checkout.session.async_payment_succeeded"}:
                session=c.execute("SELECT * FROM billing_checkout WHERE session_id=?",(obj.get("id"),)).fetchone()
                if session and obj.get("mode")=="subscription" and obj.get("payment_status") in {"paid","no_payment_required"} and isinstance(obj.get("subscription"),str) and isinstance(obj.get("customer"),str):
                    c.execute("UPDATE billing_checkout SET status='completed',subscription_id=?,customer_id=? WHERE session_id=?",(obj["subscription"],obj["customer"],session["session_id"]))
                    c.execute("INSERT INTO billing_subscriptions VALUES(?,?,?,?,?,?) ON CONFLICT(account_id) DO UPDATE SET subscription_id=excluded.subscription_id,status=excluded.status,customer_id=excluded.customer_id,updated=excluded.updated,event_created=excluded.event_created WHERE billing_subscriptions.event_created<=excluded.event_created",(session["account_id"],obj["subscription"],"test_checkout_completed",obj["customer"],now(),event_created))
                    log(c,session["account_id"],"billing.test_completed","Verified sandbox checkout event")
            elif kind in {"customer.subscription.updated","customer.subscription.deleted","customer.subscription.created"}:
                sub=c.execute("SELECT * FROM billing_subscriptions WHERE subscription_id=?",(obj.get("id"),)).fetchone()
                status=obj.get("status")
                if sub and obj.get("customer")==sub["customer_id"] and status in {"active","trialing","past_due","unpaid","canceled","incomplete","incomplete_expired","paused"}:
                    c.execute("UPDATE billing_subscriptions SET status=?,updated=?,event_created=? WHERE subscription_id=? AND event_created<=?",(status,now(),event_created,obj["id"],event_created))
            c.execute("INSERT INTO billing_events VALUES(?,?)",(event["id"],now()))
        return {"received":True}

    @app.post("/api/billing/webhook")
    async def webhook(request:Request):
        if not configured():raise HTTPException(503,"Sandbox webhook not configured")
        raw=await request.body()
        if len(raw)>1000000:raise HTTPException(413,"Webhook too large")
        return process_event(signed_event(raw,request.headers.get("stripe-signature",""),os.environ["ZTIN_STRIPE_WEBHOOK_SECRET"]))

    @app.post("/api/billing/manage")
    async def billing_manage(user_id:int=Depends(require_user)):
        with db() as c:
            row=c.execute("SELECT customer_id FROM billing_subscriptions WHERE account_id=?",(user_id,)).fetchone()
            if not row:raise HTTPException(404,"No test subscription")
        data=await run_in_threadpool(stripe_request,"POST","billing_portal/sessions",{"customer":row["customer_id"],"return_url":"http://127.0.0.1:8001/portal#commercial"})
        return {"url":trusted_url(data["url"],"billing.stripe.com"),"mode":"test"}
