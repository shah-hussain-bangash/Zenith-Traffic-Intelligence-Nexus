"""Agency site sharing: owner grants explicit per-site viewer/planner roles."""
import hashlib
import secrets
import time
from fastapi import Depends, HTTPException
from pydantic import BaseModel, Field

class Invite(BaseModel):
    site_id:int=Field(gt=0)
    email:str=Field(min_length=5,max_length=254)
    role:str

class Join(BaseModel):
    token:str=Field(min_length=20,max_length=120)

class AgencyPlan(BaseModel):
    title:str=Field(min_length=3,max_length=120)
    objective:str=Field(min_length=10,max_length=1000)

class Review(BaseModel):
    decision:str

def hash_token(token):
    return hashlib.sha256(token.encode()).hexdigest()

def install(app,db,site,log,require_user,now):
    with db() as c:c.executescript("""
    CREATE TABLE IF NOT EXISTS agency_invites(id INTEGER PRIMARY KEY,site_id INTEGER NOT NULL REFERENCES sites(id),email TEXT NOT NULL,role TEXT NOT NULL,token_hash TEXT UNIQUE NOT NULL,expires INTEGER NOT NULL,used INTEGER NOT NULL DEFAULT 0);
    CREATE TABLE IF NOT EXISTS agency_members(site_id INTEGER NOT NULL REFERENCES sites(id),account_id INTEGER NOT NULL REFERENCES accounts(id),role TEXT NOT NULL,created TEXT NOT NULL,PRIMARY KEY(site_id,account_id));
    CREATE TABLE IF NOT EXISTS agency_plans(id INTEGER PRIMARY KEY,site_id INTEGER NOT NULL REFERENCES sites(id),author_id INTEGER NOT NULL REFERENCES accounts(id),title TEXT NOT NULL,objective TEXT NOT NULL,status TEXT NOT NULL DEFAULT 'draft',created TEXT NOT NULL);
    """)
    def member(c,site_id,user_id,planner=False):
        row=c.execute("SELECT m.role,s.name,s.url FROM agency_members m JOIN sites s ON s.id=m.site_id JOIN accounts a ON a.id=s.account_id WHERE m.site_id=? AND m.account_id=? AND a.disabled=0",(site_id,user_id)).fetchone()
        if not row or planner and row["role"]!="planner":raise HTTPException(404,"Shared site or permission not found")
        return row

    @app.post("/api/agency/invite")
    async def agency_invite(item:Invite,user_id:int=Depends(require_user)):
        email=item.email.strip().lower()
        if item.role not in {"viewer","planner"} or email.count("@")!=1 or any(x.isspace() for x in email):
            raise HTTPException(422,"Choose viewer or planner and a valid email")
        token=secrets.token_urlsafe(32)
        with db() as c:
            if site(c,item.site_id,user_id)["demo"]:raise HTTPException(409,"Demo cannot be shared")
            owner=c.execute("SELECT email FROM accounts WHERE id=?",(user_id,)).fetchone()[0]
            if owner==email:raise HTTPException(409,"Cannot invite yourself")
            c.execute("INSERT INTO agency_invites(site_id,email,role,token_hash,expires) VALUES(?,?,?,?,?)",(item.site_id,email,item.role,hash_token(token),int(time.time())+86400))
            log(c,user_id,"agency.invited",str(item.site_id))
        return {"token":token,"expires_hours":24,"delivery":"Share privately with the intended signed-in account; no automatic email"}

    @app.post("/api/agency/join")
    async def agency_join(item:Join,user_id:int=Depends(require_user)):
        with db() as c:
            c.execute("BEGIN IMMEDIATE")
            email=c.execute("SELECT email FROM accounts WHERE id=?",(user_id,)).fetchone()[0]
            row=c.execute("SELECT i.*,s.account_id owner FROM agency_invites i JOIN sites s ON s.id=i.site_id WHERE i.token_hash=? AND i.used=0 AND i.expires>?",(hash_token(item.token),int(time.time()))).fetchone()
            if not row or row["email"]!=email or row["owner"]==user_id:raise HTTPException(404,"Invite not valid for this account")
            c.execute("UPDATE agency_invites SET used=1 WHERE id=?",(row["id"],))
            c.execute("INSERT INTO agency_members VALUES(?,?,?,?) ON CONFLICT(site_id,account_id) DO UPDATE SET role=excluded.role",(row["site_id"],user_id,row["role"],now()))
            log(c,row["owner"],"agency.joined",str(row["site_id"]))
        return {"site_id":row["site_id"],"role":row["role"]}

    @app.get("/api/agency")
    async def agency_overview(user_id:int=Depends(require_user)):
        with db() as c:
            return {"members":[dict(r) for r in c.execute("SELECT m.site_id,m.account_id,m.role,a.email,s.name FROM agency_members m JOIN sites s ON s.id=m.site_id JOIN accounts a ON a.id=m.account_id WHERE s.account_id=?",(user_id,))],
                    "shared":[dict(r) for r in c.execute("SELECT s.id,s.name,s.url,m.role FROM agency_members m JOIN sites s ON s.id=m.site_id JOIN accounts a ON a.id=s.account_id WHERE m.account_id=? AND a.disabled=0",(user_id,))],
                    "proposals":[dict(r) for r in c.execute("SELECT p.*,s.name FROM agency_plans p JOIN sites s ON s.id=p.site_id WHERE s.account_id=? OR (p.author_id=? AND EXISTS(SELECT 1 FROM agency_members m WHERE m.site_id=p.site_id AND m.account_id=?)) ORDER BY p.id DESC",(user_id,user_id,user_id))]}

    @app.get("/api/agency/sites/{site_id}/report")
    async def agency_report(site_id:int,user_id:int=Depends(require_user)):
        with db() as c:
            r=member(c,site_id,user_id)
            return {"site":r["url"],"name":r["name"],"role":r["role"],"observations":[dict(x) for x in c.execute("SELECT source,metric,kind,value,start,end FROM metrics WHERE site_id=? ORDER BY end DESC LIMIT 1000",(site_id,))]}

    @app.post("/api/agency/sites/{site_id}/proposals")
    async def agency_propose(site_id:int,item:AgencyPlan,user_id:int=Depends(require_user)):
        with db() as c:
            member(c,site_id,user_id,True)
            id=c.execute("INSERT INTO agency_plans(site_id,author_id,title,objective,created) VALUES(?,?,?,?,?)",(site_id,user_id,item.title,item.objective,now())).lastrowid
            log(c,user_id,"agency.proposed",str(id))
        return {"id":id,"status":"draft"}

    @app.post("/api/agency/proposals/{proposal_id}/review")
    async def agency_review(proposal_id:int,item:Review,user_id:int=Depends(require_user)):
        if item.decision not in {"approved","rejected"}:raise HTTPException(422,"Invalid review decision")
        with db() as c:
            if not c.execute("UPDATE agency_plans SET status=? WHERE id=? AND status='draft' AND site_id IN (SELECT id FROM sites WHERE account_id=?)",(item.decision,proposal_id,user_id)).rowcount:raise HTTPException(404,"Draft proposal not found")
            log(c,user_id,"agency.reviewed",str(proposal_id))
        return {"status":item.decision,"execution":"Manual; no external action"}

    @app.post("/api/agency/sites/{site_id}/members/{account_id}/revoke")
    async def agency_revoke(site_id:int,account_id:int,user_id:int=Depends(require_user)):
        with db() as c:
            site(c,site_id,user_id)
            if not c.execute("DELETE FROM agency_members WHERE site_id=? AND account_id=?",(site_id,account_id)).rowcount:raise HTTPException(404,"Membership not found")
            log(c,user_id,"agency.revoked",str(site_id))
        return {"revoked":True}
