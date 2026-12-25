"""Account-scoped, additive local growth operations. No external traffic delivery."""
from datetime import date
import csv
import hashlib
import io
import secrets
import json
from fastapi import Depends, HTTPException, Header
from fastapi.responses import Response
from pydantic import BaseModel, Field, model_validator

SCHEMA = """
CREATE TABLE IF NOT EXISTS site_profiles(site_id INTEGER PRIMARY KEY REFERENCES sites(id), client TEXT NOT NULL DEFAULT '', ga4_property TEXT NOT NULL DEFAULT '', search_property TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS audience_rows(id INTEGER PRIMARY KEY, site_id INTEGER NOT NULL REFERENCES sites(id), source TEXT NOT NULL, metric TEXT NOT NULL, dimension TEXT NOT NULL, segment TEXT NOT NULL, day TEXT NOT NULL, value REAL NOT NULL CHECK(value>=0), evidence TEXT NOT NULL, UNIQUE(site_id,source,metric,dimension,segment,day));
CREATE TABLE IF NOT EXISTS support_tickets(id INTEGER PRIMARY KEY, account_id INTEGER NOT NULL REFERENCES accounts(id), subject TEXT NOT NULL, message TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'open', created TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS api_keys(id INTEGER PRIMARY KEY, account_id INTEGER NOT NULL REFERENCES accounts(id), site_id INTEGER NOT NULL REFERENCES sites(id), name TEXT NOT NULL, token_hash TEXT UNIQUE NOT NULL, prefix TEXT NOT NULL, created TEXT NOT NULL, revoked INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS campaign_details(campaign_id INTEGER PRIMARY KEY REFERENCES campaigns(id), audience TEXT NOT NULL, budget REAL NOT NULL, currency TEXT NOT NULL, target INTEGER NOT NULL, utm_url TEXT NOT NULL);
"""

class BulkSites(BaseModel):
    csv_text: str = Field(min_length=1,max_length=150000)

class SiteProfile(BaseModel):
    client: str = Field(default="",max_length=120)
    ga4_property: str = Field(default="",max_length=30,pattern=r"^([0-9]+)?$")
    search_property: str = Field(default="",max_length=500)

class AudienceImport(BaseModel):
    site_id: int = Field(gt=0)
    csv_text: str = Field(min_length=1,max_length=200000)
    evidence: str = Field(min_length=1,max_length=300)
    source: str
    metric: str
    dimension: str
    @model_validator(mode="after")
    def validate_pair(self):
        allowed={"GA4":({"sessions","conversions"},{"country","city","device","channel","landing_page","daily"}),
                 "Search Console":({"clicks","impressions"},{"query","country","device","landing_page","daily"})}
        if self.source not in allowed or self.metric not in allowed[self.source][0] or self.dimension not in allowed[self.source][1]:
            raise ValueError("Invalid source, metric or dimension")
        return self

class TicketInput(BaseModel):
    subject: str = Field(min_length=3,max_length=120)
    message: str = Field(min_length=5,max_length=2000)

class KeyInput(BaseModel):
    site_id: int = Field(gt=0)
    name: str = Field(min_length=1,max_length=80)

def csv_rows(value,columns,limit):
    reader=csv.DictReader(io.StringIO(value.lstrip("\ufeff")))
    if reader.fieldnames != columns:
        raise HTTPException(422,"Expected CSV header: "+",".join(columns))
    rows=list(reader)
    if not 1<=len(rows)<=limit or any(None in r or any(v is None for v in r.values()) for r in rows):
        raise HTTPException(422,f"Provide 1 to {limit} valid CSV rows")
    return rows

def install(app,db,site,log,require_user,now,SiteInput):
    with db() as c:
        c.executescript(SCHEMA)

    @app.post("/api/portfolio/import")
    async def bulk_sites(item:BulkSites,user_id:int=Depends(require_user)):
        rows=csv_rows(item.csv_text,["name","url"],500)
        try:
            parsed=[SiteInput(**r) for r in rows]
        except ValueError:
            raise HTTPException(422,"CSV contains an invalid website name or origin")
        added=0
        with db() as c:
            for r in parsed:
                added+=c.execute("INSERT OR IGNORE INTO sites(account_id,name,url,created) VALUES(?,?,?,?)",(user_id,r.name,r.url,now())).rowcount
            log(c,user_id,"portfolio.imported",f"{added} new sites; {len(parsed)-added} duplicates")
        return {"added":added,"duplicates":len(parsed)-added}

    @app.get("/api/portfolio")
    async def portfolio(user_id:int=Depends(require_user)):
        with db() as c:
            return [dict(r) for r in c.execute("""SELECT s.id,s.name,s.url,s.demo,COALESCE(p.client,'') client,
            COALESCE(p.ga4_property,'') ga4_property,COALESCE(p.search_property,'') search_property,
            (SELECT COUNT(*) FROM metrics m WHERE m.site_id=s.id) observations,
            (SELECT COUNT(*) FROM campaigns a WHERE a.site_id=s.id) campaigns
            FROM sites s LEFT JOIN site_profiles p ON p.site_id=s.id WHERE s.account_id=? ORDER BY s.name""",(user_id,))]

    @app.post("/api/portfolio/{site_id}/profile")
    async def site_profile(site_id:int,item:SiteProfile,user_id:int=Depends(require_user)):
        with db() as c:
            s=site(c,site_id,user_id)
            if s["demo"]: raise HTTPException(409,"Demo is read-only")
            c.execute("INSERT INTO site_profiles VALUES(?,?,?,?) ON CONFLICT(site_id) DO UPDATE SET client=excluded.client,ga4_property=excluded.ga4_property,search_property=excluded.search_property",(site_id,item.client,item.ga4_property,item.search_property))
            log(c,user_id,"site.profile_updated",str(site_id))
        return {"saved":True,"connection":"Manual reference only; not verified or connected"}

    @app.post("/api/audience/import")
    async def audience_import(item:AudienceImport,user_id:int=Depends(require_user)):
        rows=csv_rows(item.csv_text,["date","segment","value"],2000)
        parsed=[]
        try:
            for r in rows:
                day=date.fromisoformat(r["date"])
                value=float(r["value"])
                segment=r["segment"].strip()
                if not 0<=value<=1e12 or not value.is_integer() or not 1<=len(segment)<=500 or (item.dimension=="daily" and segment!="all"):
                    raise ValueError()
                parsed.append((str(day),segment,value))
        except (ValueError,OverflowError):
            raise HTTPException(422,"Invalid date, segment or nonnegative whole count")
        with db() as c:
            if site(c,item.site_id,user_id)["demo"]:
                raise HTTPException(409,"Cannot mix imported and illustrative data")
            added=0
            for day,segment,value in parsed:
                added+=c.execute("INSERT OR IGNORE INTO audience_rows(site_id,source,metric,dimension,segment,day,value,evidence) VALUES(?,?,?,?,?,?,?,?)",(item.site_id,item.source,item.metric,item.dimension,segment,day,value,item.evidence)).rowcount
            log(c,user_id,"audience.imported",f"{added} rows of {item.source} {item.dimension}")
        return {"added":added,"duplicates":len(parsed)-added}

    @app.get("/api/audience/{site_id}")
    async def audience(site_id:int,source:str="GA4",metric:str="sessions",dimension:str="daily",start:date=date(2000,1,1),end:date=date(2100,1,1),user_id:int=Depends(require_user)):
        if start>end: raise HTTPException(422,"Invalid date range")
        with db() as c:
            s=site(c,site_id,user_id)
            rows=[dict(r) for r in c.execute("SELECT day,segment,value,evidence FROM audience_rows WHERE site_id=? AND source=? AND metric=? AND dimension=? AND day BETWEEN ? AND ? ORDER BY day,segment LIMIT 2001",(site_id,source,metric,dimension,str(start),str(end)))]
            if len(rows)>2000: raise HTTPException(422,"Narrow the date range")
            if s["demo"] and source=="GA4" and metric=="sessions" and dimension=="daily":
                rows=[{"day":f"2026-12-{i:02}","segment":"all","value":v,"evidence":"Illustrative demo, not actual sessions"} for i,v in enumerate([19,26,20,33,25,29,38,31,25,33,35,40,31,36,49,52,38,45,54,58,38,49,53,63],1) if str(start)<=f"2026-12-{i:02}"<=str(end)]
            return {"source":source,"metric":metric,"dimension":dimension,"demo":bool(s["demo"]),"rows":rows,"provenance":"Illustrative fixture" if s["demo"] else "User-imported report; not independently verified"}

    @app.get("/api/audience/{site_id}/csv")
    async def audience_csv(site_id:int,source:str="GA4",metric:str="sessions",dimension:str="daily",start:date=date(2000,1,1),end:date=date(2100,1,1),user_id:int=Depends(require_user)):
        result=await audience(site_id,source,metric,dimension,start,end,user_id)
        out=io.StringIO()
        writer=csv.writer(out)
        writer.writerow(["date","segment","value","evidence","provenance"])
        def safe(value):
            return "'"+value if value.lstrip().startswith(("=","+","-","@","\t","\r")) else value
        for r in result["rows"]:
            writer.writerow([r["day"],safe(r["segment"]),r["value"],safe(r["evidence"]),result["provenance"]])
        return Response(out.getvalue(),media_type="text/csv",headers={"Content-Disposition":"attachment; filename=ztin-audience.csv"})

    @app.get("/api/usage")
    async def usage(user_id:int=Depends(require_user)):
        with db() as c:
            totals={k:c.execute(sql,(user_id,)).fetchone()[0] for k,sql in {
                "websites":"SELECT COUNT(*) FROM sites WHERE account_id=?",
                "observations":"SELECT COUNT(*) FROM metrics m JOIN sites s ON s.id=m.site_id WHERE s.account_id=?",
                "audience_rows":"SELECT COUNT(*) FROM audience_rows m JOIN sites s ON s.id=m.site_id WHERE s.account_id=?",
                "plans":"SELECT COUNT(*) FROM campaigns a JOIN sites s ON s.id=a.site_id WHERE s.account_id=?",
                "tickets":"SELECT COUNT(*) FROM support_tickets WHERE account_id=? AND status='open'"
            }.items()}
        return {"plan":"Free local workspace","billing_enabled":False,**totals}

    @app.get("/api/support")
    async def tickets(user_id:int=Depends(require_user)):
        with db() as c:
            return [dict(r) for r in c.execute("SELECT id,subject,message,status,created FROM support_tickets WHERE account_id=? ORDER BY id DESC",(user_id,))]

    @app.post("/api/support",status_code=201)
    async def create_ticket(item:TicketInput,user_id:int=Depends(require_user)):
        with db() as c:
            id=c.execute("INSERT INTO support_tickets(account_id,subject,message,created) VALUES(?,?,?,?)",(user_id,item.subject,item.message,now())).lastrowid
            log(c,user_id,"support.created",str(id))
        return {"id":id,"status":"open","delivery":"Local record; not sent to a support team"}

    @app.post("/api/support/{ticket_id}/close")
    async def close_ticket(ticket_id:int,user_id:int=Depends(require_user)):
        with db() as c:
            if not c.execute("UPDATE support_tickets SET status='closed' WHERE id=? AND account_id=? AND status='open'",(ticket_id,user_id)).rowcount:
                raise HTTPException(404,"Open ticket not found")
            log(c,user_id,"support.closed",str(ticket_id))
        return {"status":"closed"}

    @app.get("/api/developer/keys")
    async def keys(user_id:int=Depends(require_user)):
        with db() as c:
            return [dict(r) for r in c.execute("SELECT id,site_id,name,prefix,created,revoked FROM api_keys WHERE account_id=? ORDER BY id DESC",(user_id,))]

    @app.post("/api/developer/keys",status_code=201)
    async def create_key(item:KeyInput,user_id:int=Depends(require_user)):
        token="ztin_"+secrets.token_urlsafe(32)
        with db() as c:
            if site(c,item.site_id,user_id)["demo"]: raise HTTPException(409,"Select a non-demo website")
            if c.execute("SELECT COUNT(*) FROM api_keys WHERE account_id=? AND revoked=0",(user_id,)).fetchone()[0]>=10: raise HTTPException(409,"Revoke an existing key first")
            id=c.execute("INSERT INTO api_keys(account_id,site_id,name,token_hash,prefix,created) VALUES(?,?,?,?,?,?)",(user_id,item.site_id,item.name,hashlib.sha256(token.encode()).hexdigest(),token[:13],now())).lastrowid
            log(c,user_id,"api_key.created",str(id))
        return {"id":id,"token":token,"scope":"Read-only site observations; keep private"}

    @app.post("/api/developer/keys/{key_id}/revoke")
    async def revoke_key(key_id:int,user_id:int=Depends(require_user)):
        with db() as c:
            if not c.execute("UPDATE api_keys SET revoked=1 WHERE id=? AND account_id=? AND revoked=0",(key_id,user_id)).rowcount: raise HTTPException(404,"Active key not found")
            log(c,user_id,"api_key.revoked",str(key_id))
        return {"revoked":True}

    @app.get("/api/developer/observations")
    async def key_observations(authorization:str=Header(default="")):
        if not authorization.startswith("Bearer "): raise HTTPException(401,"Bearer key required")
        hashvalue=hashlib.sha256(authorization[7:].encode()).hexdigest()
        with db() as c:
            key=c.execute("SELECT k.site_id FROM api_keys k JOIN accounts a ON a.id=k.account_id JOIN sites s ON s.id=k.site_id AND s.account_id=k.account_id WHERE k.token_hash=? AND k.revoked=0 AND a.disabled=0",(hashvalue,)).fetchone()
            if not key: raise HTTPException(401,"Invalid key")
            return {"site_id":key["site_id"],"observations":[dict(r) for r in c.execute("SELECT source,metric,kind,value,start,end,evidence FROM metrics WHERE site_id=? ORDER BY end DESC LIMIT 1000",(key["site_id"],))]}
