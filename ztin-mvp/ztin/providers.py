"""Explicit, one-shot read-only provider report retrieval. Credentials are not persisted."""
from calendar import monthrange
from datetime import date
from urllib.parse import quote, urlsplit
import math
import logging
import httpx
from fastapi import Depends, HTTPException
from pydantic import BaseModel, Field, SecretStr, model_validator
from starlette.concurrency import run_in_threadpool

# Similarweb uses a query-string API key. Suppress HTTPX request-line logs.
logging.getLogger("httpx").setLevel(logging.WARNING)

class PullInput(BaseModel):
    site_id: int = Field(gt=0)
    provider: str
    start: date
    end: date
    credential: SecretStr = Field(min_length=8,max_length=4096)
    authorized: bool
    daily: bool = False
    @model_validator(mode="after")
    def check(self):
        if self.provider not in {"GA4","Search Console","Ahrefs","Similarweb"} or not self.authorized:
            raise ValueError("Select a provider and confirm authorization and possible API charges")
        if self.daily and self.provider not in {"GA4","Search Console"}:
            raise ValueError("Daily reports are available only for Google")
        if self.start>self.end or (self.end-self.start).days>366:
            raise ValueError("Select a date range no longer than 366 days")
        if self.provider=="Ahrefs" and self.start!=self.end:
            raise ValueError("Ahrefs reports a monthly estimate as of one date; select the same start and end")
        if self.provider=="Similarweb" and (self.start.day!=1 or self.end.day!=monthrange(self.end.year,self.end.month)[1]):
            raise ValueError("Similarweb monthly estimates require complete calendar months")
        return self

def safe_count(value):
    if isinstance(value,bool) or value is None:
        raise ValueError("Missing report count")
    number=float(value)
    if not math.isfinite(number) or not 0<=number<=1e12:
        raise ValueError("Invalid report count")
    return number

def request_report(client,item,website,profile):
    """Return (metric, kind, value, start, end, evidence) tuples."""
    token=item.credential.get_secret_value()
    host=urlsplit(website).hostname
    if not host:
        raise HTTPException(422,"Invalid registered website")
    headers={"Authorization":"Bearer "+token,"Accept":"application/json"}
    st,en=str(item.start),str(item.end)
    def request(method,url,**kwargs):
        try:
            response=client.request(method,url,**kwargs)
            if response.status_code in (401,403): raise HTTPException(403,"Provider denied access; verify credentials and permissions")
            if response.status_code==429: raise HTTPException(429,"Provider API quota exceeded")
            if not response.is_success: raise HTTPException(502,"Provider request failed with status "+str(response.status_code))
            data=response.json()
            if not isinstance(data,dict): raise ValueError()
            return data
        except HTTPException:
            raise
        except Exception:
            # Never echo remote response, URL/query containing a key, or authorization header.
            raise HTTPException(502,"Provider request or response validation failed") from None
    def day_row(raw,compact,seen):
        if not isinstance(raw,str) or (compact and (len(raw)!=8 or not raw.isascii() or not raw.isdigit())) or (not compact and len(raw)!=10):
            raise ValueError("Invalid report date")
        day=date.fromisoformat(raw)
        if not item.start<=day<=item.end or day in seen:
            raise ValueError("Invalid or duplicate report date")
        seen.add(day)
        return str(day)
    try:
        if item.provider=="GA4":
            property_id=profile.get("ga4_property","")
            if not property_id or not property_id.isascii() or not property_id.isdigit():
                raise HTTPException(422,"Save your numeric GA4 property ID in Portfolio first")
            body={
                "dateRanges":[{"startDate":st,"endDate":en}],"metrics":[{"name":"sessions"}],
                "dimensionFilter":{"filter":{"fieldName":"hostName","stringFilter":{"matchType":"EXACT","value":host,"caseSensitive":False}}},
                "limit":"367" if item.daily else "1"}
            if item.daily:body["dimensions"]=[{"name":"date"}]
            data=request("POST",f"https://analyticsdata.googleapis.com/v1beta/properties/{property_id}:runReport",headers=headers,json=body)
            rows=data.get("rows",[])
            if item.daily:
                if int(data.get("rowCount",len(rows)))!=len(rows):raise ValueError("Incomplete daily response")
                seen=set(); result=[]
                for row in rows:
                    day=day_row(row["dimensionValues"][0]["value"],True,seen)
                    result.append(("sessions","observed",safe_count(row["metricValues"][0]["value"]),day,day,f"GA4 Data API; property {property_id}; hostname {host}; daily report"))
                return result
            if not rows:return []
            return [("sessions","observed",safe_count(rows[0]["metricValues"][0]["value"]),st,en,f"GA4 Data API; property {property_id}; hostname filter {host}; provider reported")]
        if item.provider=="Search Console":
            prop=profile.get("search_property","")
            if prop.startswith("sc-domain:"):
                if prop[10:].lower()!=host.lower(): raise HTTPException(422,"Domain property must exactly match registered hostname")
            elif prop.rstrip("/")!=website.rstrip("/"):
                raise HTTPException(422,"Save matching Search Console property in Portfolio")
            body={"startDate":st,"endDate":en,"type":"web","dataState":"final","rowLimit":367 if item.daily else 1}
            if item.daily:body["dimensions"]=["date"]
            data=request("POST","https://www.googleapis.com/webmasters/v3/sites/"+quote(prop,safe="")+"/searchAnalytics/query",headers=headers,json=body)
            rows=data.get("rows",[])
            if item.daily:
                seen=set(); result=[]
                for row in rows:
                    day=day_row(row["keys"][0],False,seen)
                    for m in ("clicks","impressions"):
                        result.append((m,"observed",safe_count(row[m]),day,day,f"Search Console API; {prop[:160]}; final daily web search data"))
                return result
            if not rows:return []
            return [(m,"observed",safe_count(rows[0][m]),st,en,f"Search Console API; {prop[:160]}; final web search data") for m in ["clicks","impressions"]]
        if item.provider=="Ahrefs":
            data=request("GET","https://api.ahrefs.com/v3/site-explorer/metrics",headers=headers,params={"target":website,"mode":"domain","date":en,"output":"json"})
            return [("estimated_organic_visits","estimate",safe_count(data["metrics"]["org_traffic"]),en,en,"Ahrefs Site Explorer API; estimated monthly organic visits as of snapshot date")]
        data=request("GET","https://api.similarweb.com/v1/website/"+quote(host.removeprefix("www."),safe="")+"/total-traffic-and-engagement/visits",
            params={"api_key":token,"start_date":st[:7],"end_date":en[:7],"country":"world","granularity":"monthly","main_domain_only":"true","format":"json","show_verified":"false"})
        if data.get("meta",{}).get("status")!="Success":raise ValueError()
        rows=[]
        for row in data.get("visits",[]):
            day=date.fromisoformat(row["date"])
            last=day.replace(day=monthrange(day.year,day.month)[1])
            if day.day!=1 or not item.start<=day<=last<=item.end:raise ValueError()
            rows.append(("estimated_visits","estimate",safe_count(row["visits"]),str(day),str(last),"Similarweb API; worldwide estimated monthly visits; main domain"))
        return rows
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(502,"Provider report was incomplete or invalid; no data imported") from None

def install(app,db,site,log,require_user,now,client_factory=None):
    factory=client_factory or (lambda: httpx.Client(timeout=20,follow_redirects=False,trust_env=False))
    with db() as c:
        c.execute("CREATE TABLE IF NOT EXISTS provider_pulls(id INTEGER PRIMARY KEY,site_id INTEGER NOT NULL REFERENCES sites(id), provider TEXT NOT NULL, imported INTEGER NOT NULL, created TEXT NOT NULL)")

    @app.get("/api/providers/{site_id}/history")
    async def provider_history(site_id:int,user_id:int=Depends(require_user)):
        with db() as c:
            site(c,site_id,user_id)
            return [dict(r) for r in c.execute("SELECT provider,imported,created FROM provider_pulls WHERE site_id=? ORDER BY id DESC LIMIT 50",(site_id,))]

    @app.post("/api/providers/pull")
    async def provider_pull(item:PullInput,user_id:int=Depends(require_user)):
        # Reading only; require explicit account authorization & user-owned site record.
        with db() as c:
            s=site(c,item.site_id,user_id)
            if s["demo"]:raise HTTPException(409,"Demo sites cannot connect to providers")
            url=s["url"]
            profile=c.execute("SELECT * FROM site_profiles WHERE site_id=?",(item.site_id,)).fetchone()
            profile=dict(profile) if profile else {}
        def pull():
            with factory() as client:
                return request_report(client,item,url,profile)
        observations=await run_in_threadpool(pull)
        with db() as c:
            site(c,item.site_id,user_id)
            added=0
            for metric,kind,value,start,end,evidence in observations:
                added+=c.execute("INSERT OR IGNORE INTO metrics(site_id,source,metric,kind,value,start,end,evidence,created) VALUES(?,?,?,?,?,?,?,?,?)",(item.site_id,item.provider,metric,kind,value,start,end,evidence[:300],now())).rowcount
            c.execute("INSERT INTO provider_pulls(site_id,provider,imported,created) VALUES(?,?,?,?)",(item.site_id,item.provider,added,now()))
            log(c,user_id,"provider.pulled",f"{item.provider}: {added} new observations")
        return {"imported":added,"duplicates":len(observations)-added,"provider":item.provider,"note":"Read-only provider report; no traffic created. Existing observations preserved."}
