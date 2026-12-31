"""V7.1 controlled repair of an operator-imported exact HTML snapshot, not live CMS."""
import html
import json
import time
import unicodedata
from html.parser import HTMLParser
from typing import Literal

from fastapi import Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, field_validator

from .browser_sessions import local_only
from .seo_monitoring import STATIC, CSP
from .seo_remediation import pack, digest, require
from .seo_repair_intelligence import source, snapshot
from .seo_crawler import EvidenceParser

MAX_BYTES=256*1024
FIELDS={"title_missing":("title",120),"description_missing":("description",300)}
NOTE="Local imported HTML artifact only. Exact crawl hash and separate diagnostic and quality approvals required. No CMS credentials, external requests, live publication or live rollback. WordPress exports are review artifacts, not a plugin or page import."

class Prepare(BaseModel):
    model_config=ConfigDict(extra="forbid")
    proposal_id:StrictInt=Field(gt=0)
    quality_hash:str=Field(pattern="^[a-f0-9]{64}$")
    source_html:str=Field(min_length=1,max_length=MAX_BYTES)
    replacement:str=Field(min_length=1,max_length=300)
    confirm_owned_copy:StrictBool
    @field_validator("replacement")
    @classmethod
    def plain(cls,v):
        if v!=v.strip() or any(unicodedata.category(x).startswith("C") or x in "<>" for x in v):raise ValueError("Use trimmed plain text")
        return v

class Action(BaseModel):
    model_config=ConfigDict(extra="forbid")
    expected_hash:str=Field(pattern="^[a-f0-9]{64}$")
    confirm:StrictBool

class Head(HTMLParser):
    """Deliberately conservative explicit head boundary; no DOM reserialization."""
    def __init__(self,raw):
        super().__init__(convert_charrefs=True)
        self.raw=raw;self.lines=[0];self.opens=0;self.closes=0;self.in_head=False;self.end=None;self.bad=False;self.titles=0;self.descriptions=0;self.body_seen=False;self.html_count=0;self.raw_tag=None
        for i,ch in enumerate(raw):
            if ch=="\n":self.lines.append(i+1)
    def handle_starttag(self,tag,attrs):
        if tag=="html":
            self.html_count+=1
        if tag=="body":
            if self.body_seen or self.in_head or self.closes!=1:self.bad=True
            self.body_seen=True
        if tag=="head":
            self.opens+=1
            if self.in_head or self.body_seen or self.closes or self.html_count!=1:self.bad=True
            self.in_head=True
        elif self.in_head:
            if self.raw_tag or tag not in ("title","meta","link","base","style","script"):self.bad=True
            if tag in ("title","script","style"):self.raw_tag=tag
        if tag=="title":self.titles+=1
        if tag=="meta":
            names=[v for k,v in attrs if k=="name"]
            if any((v or "").strip().lower()=="description" for v in names):self.descriptions+=1
            if len(names)>1:self.bad=True
    def handle_startendtag(self,tag,attrs):
        if tag in ("html","head","body","title","script","style"):self.bad=True
        self.handle_starttag(tag,attrs)
    def handle_data(self,data):
        if self.in_head and not self.raw_tag and data.strip():self.bad=True
    def handle_endtag(self,tag):
        if self.in_head and tag in ("title","script","style"):
            if self.raw_tag!=tag:self.bad=True
            self.raw_tag=None
        elif self.in_head and tag!="head":self.bad=True
        if tag=="head":
            self.closes+=1
            if not self.in_head or self.raw_tag:self.bad=True
            line,col=self.getpos();self.end=self.lines[line-1]+col
            if self.raw[self.end:self.end+7].lower()!="</head>":self.bad=True
            self.in_head=False

def patch_html(raw,field,replacement,host):
    require(len(raw.encode("utf-8"))<=MAX_BYTES and "\x00" not in raw,"Unsupported or oversized UTF-8 artifact",422)
    p=Head(raw)
    try:p.feed(raw);p.close()
    except Exception:raise HTTPException(422,"Unsupported HTML structure") from None
    require(not p.bad and not p.in_head and p.opens==p.closes==p.html_count==1 and p.body_seen and p.end is not None,"Explicit unambiguous HTML head and body required",422)
    require((field=="title" and p.titles==0) or (field=="description" and p.descriptions==0),"Only genuinely absent elements supported; existing or empty element requires manual review",422)
    escaped=html.escape(replacement,quote=True)
    insertion=f"<title>{escaped}</title>" if field=="title" else f'<meta name="description" content="{escaped}">'
    after=raw[:p.end]+insertion+raw[p.end:]
    require(len(after.encode("utf-8"))<=MAX_BYTES,"Patched artifact exceeds size limit",422)
    before_parser=EvidenceParser(host);before_parser.feed(raw);before_parser.close()
    after_parser=EvidenceParser(host);after_parser.feed(after);after_parser.close()
    before,observed=before_parser.result(),after_parser.result()
    expected=dict(before)
    if field=="title":expected.update(title_count=1,title_characters=len(replacement))
    else:expected["meta_description_count"]=1
    require(observed==expected,"Static post-validation failed",422)
    return after,insertion,before,observed

def install(app,db,log,require_user):
    with db() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS seo_staging_repairs(
          id INTEGER PRIMARY KEY,account_id INTEGER NOT NULL REFERENCES accounts(id),proposal_id INTEGER NOT NULL REFERENCES seo_repair_proposals(id),site_id INTEGER NOT NULL REFERENCES sites(id),
          payload TEXT NOT NULL,hash TEXT NOT NULL,original TEXT NOT NULL,candidate TEXT NOT NULL,current TEXT NOT NULL,state TEXT NOT NULL,created INTEGER NOT NULL,
          UNIQUE(account_id,proposal_id));
        CREATE TABLE IF NOT EXISTS seo_staging_events(
          id INTEGER PRIMARY KEY,repair_id INTEGER NOT NULL REFERENCES seo_staging_repairs(id),account_id INTEGER NOT NULL REFERENCES accounts(id),action TEXT NOT NULL,created INTEGER NOT NULL);
        CREATE INDEX IF NOT EXISTS seo_staging_scope ON seo_staging_repairs(account_id,id);
        """)
    def scoped(c,uid,pid,qhash):
        r=source(c,pid,uid);a=snapshot(c,r,uid)
        require(r["state"]=="approved" and r["reviewed_by"]==uid and a["eligible_for_planning_review"],"Current diagnostic approval required")
        require(a["rule"] in FIELDS,"Only missing title or description supported")
        raw=pack(a);require(digest(raw)==qhash,"Quality review scope changed")
        q=c.execute("SELECT * FROM seo_repair_quality_reviews WHERE account_id=? AND proposal_id=? AND snapshot_hash=? AND decision='approved_for_planning'",(uid,pid,qhash)).fetchone()
        require(q and q["snapshot"]==raw,"Exact current quality approval required")
        o=c.execute("SELECT o.sha256,o.bytes,o.mime,o.complete,o.http_status,j.host FROM seo_crawl_observations o JOIN seo_diagnostic_findings f ON f.observation_id=o.id JOIN seo_crawl_jobs j ON j.id=o.job_id WHERE f.id=?",(a["finding_id"],)).fetchone()
        require(o and o["sha256"] and o["complete"]==1 and o["mime"]=="text/html" and o["http_status"]==200,"Complete HTML source hash required")
        return a,o
    def owned(c,uid,rid):
        r=c.execute("SELECT x.* FROM seo_staging_repairs x JOIN sites s ON s.id=x.site_id WHERE x.id=? AND x.account_id=? AND s.account_id=? AND s.demo=0",(rid,uid,uid)).fetchone()
        if not r:raise HTTPException(404,"Staging repair not found")
        return r
    def exact(r,expected=None):
        require(digest(r["payload"])==r["hash"] and (expected is None or expected==r["hash"]),"Repair reference mismatch")
        p=json.loads(r["payload"])
        require(digest(r["original"])==p["before_hash"] and digest(r["candidate"])==p["after_hash"],"Artifact integrity failure")
        return p
    def event(c,uid,rid,action):
        c.execute("INSERT INTO seo_staging_events(repair_id,account_id,action,created) VALUES(?,?,?,?)",(rid,uid,action,int(time.time())))
        log(c,uid,"seo.staging."+action,str(rid))

    @app.get("/seo-staging",include_in_schema=False)
    async def seo_staging_page(request:Request):
        local_only(request)
        try:await require_user(request)
        except HTTPException as e:
            if e.status_code!=401:raise
            return RedirectResponse("/login?next=seo-staging",303,headers={"Cache-Control":"no-store"})
        return HTMLResponse((STATIC/"seo-staging.html").read_text(encoding="utf8"),headers={"Cache-Control":"no-store","Content-Security-Policy":CSP})

    @app.get("/api/seo-staging")
    async def seo_staging_list(request:Request,user_id:int=Depends(require_user),before:int=Query(2**63-1,gt=0,le=2**63-1)):
        local_only(request)
        with db() as c:
            rows=[dict(r) for r in c.execute("SELECT x.id,x.site_id,x.proposal_id,x.state,x.hash,x.created,s.name FROM seo_staging_repairs x JOIN sites s ON s.id=x.site_id WHERE x.account_id=? AND s.account_id=? AND s.demo=0 AND x.id<? ORDER BY x.id DESC LIMIT 31",(user_id,user_id,before))]
            qs=[dict(r) for r in c.execute("""SELECT q.proposal_id,q.snapshot_hash,s.name,f.path,f.code,o.sha256 source_hash,o.bytes source_bytes FROM seo_repair_quality_reviews q JOIN seo_repair_proposals p ON p.id=q.proposal_id JOIN seo_diagnostic_findings f ON f.id=p.finding_id JOIN seo_crawl_jobs j ON j.id=f.job_id JOIN seo_crawl_observations o ON o.id=f.observation_id AND o.job_id=j.id JOIN sites s ON s.id=j.site_id WHERE q.account_id=? AND p.account_id=? AND j.account_id=? AND s.account_id=? AND s.demo=0 AND q.decision='approved_for_planning' AND p.state='approved' AND f.code IN ('title_missing','description_missing') AND NOT EXISTS (SELECT 1 FROM seo_staging_repairs x WHERE x.account_id=q.account_id AND x.proposal_id=q.proposal_id) ORDER BY q.id DESC LIMIT 50""",(user_id,user_id,user_id,user_id))]
        return {"repairs":rows[:30],"next_before":rows[29]["id"] if len(rows)>30 else None,"candidates":qs,"note":NOTE,"production_enabled":False}

    @app.post("/api/seo-staging",status_code=201)
    async def seo_staging_prepare(item:Prepare,request:Request,user_id:int=Depends(require_user)):
        local_only(request);require(item.confirm_owned_copy,"Confirm authorized local source copy without secrets or personal data",422)
        with db() as c:
            c.execute("BEGIN IMMEDIATE");a,o=scoped(c,user_id,item.proposal_id,item.quality_hash)
            require(not c.execute("SELECT 1 FROM seo_staging_repairs WHERE account_id=? AND proposal_id=?",(user_id,item.proposal_id)).fetchone(),"Repair already created")
            raw=item.source_html
            require(len(raw.encode("utf-8"))==o["bytes"] and digest(raw)==o["sha256"],"Imported bytes do not match crawl evidence")
            field,limit=FIELDS[a["rule"]];require(len(item.replacement)<=limit,"Replacement exceeds field limit",422)
            after,insertion,before_fields,after_fields=patch_html(raw,field,item.replacement,o["host"])
            p={"proposal_id":item.proposal_id,"quality_hash":item.quality_hash,"site_id":a["site_id"],"url":a["url"],"path":a["path"],"platform":a["platform"],"field":field,"risk":a["risk"],"insertion":insertion,"before_hash":digest(raw),"after_hash":digest(after),"before_fields":before_fields,"after_fields":after_fields,"environment":"local_import_only"}
            payload=pack(p);h=digest(payload)
            rid=c.execute("INSERT INTO seo_staging_repairs(account_id,proposal_id,site_id,payload,hash,original,candidate,current,state,created) VALUES(?,?,?,?,?,?,?,?,?,?)",(user_id,item.proposal_id,a["site_id"],payload,h,raw,after,raw,"draft",int(time.time()))).lastrowid
            event(c,user_id,rid,"backup_verified")
        return {"id":rid,"hash":h,"state":"draft","production_enabled":False}

    @app.get("/api/seo-staging/{rid}")
    async def seo_staging_detail(rid:int,request:Request,user_id:int=Depends(require_user)):
        local_only(request)
        with db() as c:
            r=owned(c,user_id,rid);p=exact(r);events=[dict(e) for e in c.execute("SELECT action,created FROM seo_staging_events WHERE repair_id=? AND account_id=? ORDER BY id",(rid,user_id))]
            return {"id":rid,"hash":r["hash"],"state":r["state"],"plan":p,"history":events,"current_hash":digest(r["current"]),"production_enabled":False}

    @app.post("/api/seo-staging/{rid}/{action}")
    async def seo_staging_action(rid:int,action:Literal["approve","apply","rollback"],item:Action,request:Request,user_id:int=Depends(require_user)):
        local_only(request);require(item.confirm,"Confirm exact local artifact action",422)
        with db() as c:
            c.execute("BEGIN IMMEDIATE");r=owned(c,user_id,rid);p=exact(r,item.expected_hash)
            expected={"approve":"draft","apply":"approved","rollback":"applied"}[action]
            require(r["state"]==expected,"Action not available in current state")
            require(r["current"]==(r["candidate"] if action=="rollback" else r["original"]),"Current artifact changed; action refused")
            if action!="rollback":
                a,o=scoped(c,user_id,r["proposal_id"],p["quality_hash"])
                require(a["site_id"]==r["site_id"] and o["sha256"]==p["before_hash"],"Source scope changed")
            if action=="approve":state="approved";current=r["original"]
            elif action=="apply":state="applied";current=r["candidate"]
            else:state="rolled_back";current=r["original"]
            c.execute("UPDATE seo_staging_repairs SET state=?,current=? WHERE id=?",(state,current,rid))
            actual=c.execute("SELECT current FROM seo_staging_repairs WHERE id=?",(rid,)).fetchone()[0]
            require(actual==current and digest(actual)==(p["after_hash"] if state=="applied" else p["before_hash"]),"Post-validation failed; transaction rolled back")
            event(c,user_id,rid,action)
        return {"state":state,"production_enabled":False}

    @app.get("/api/seo-staging/{rid}/export/{kind}")
    async def seo_staging_export(rid:int,kind:Literal["backup","current"],request:Request,user_id:int=Depends(require_user)):
        local_only(request)
        with db() as c:
            r=owned(c,user_id,rid);p=exact(r)
            if kind=="current":
                require(r["state"] in ("applied","rolled_back"),"Approve and apply locally before exporting")
                value=r["current"];require(digest(value)==(p["after_hash"] if r["state"]=="applied" else p["before_hash"]),"Current artifact integrity failure")
            else:value=r["original"]
        return Response(value.encode("utf-8"),media_type="application/octet-stream",headers={"Content-Disposition":f'attachment; filename="ztin-{rid}-{kind}.html.txt"',"Content-Security-Policy":"default-src 'none'; sandbox","Cache-Control":"no-store","X-Content-Type-Options":"nosniff"})
