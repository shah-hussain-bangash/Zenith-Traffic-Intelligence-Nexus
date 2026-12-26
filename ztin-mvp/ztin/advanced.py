"""Bounded read-only GA4 performance snapshot; never persist OAuth credentials."""
from datetime import date, timedelta
from urllib.parse import urlsplit, quote
from fastapi import HTTPException
from pydantic import BaseModel, Field
from .providers import safe_count

METRICS=("sessions","activeUsers","newUsers","screenPageViews","engagementRate","userEngagementDuration","engagedSessions","bounceRate")
BREAKDOWNS=(("channels","sessionDefaultChannelGroup"),("countries","country"),("devices","deviceCategory"),("landing_pages","landingPage"),
            ("country_codes","countryId"),("cities","city"),("sources","sessionSourceMedium"),("browsers","browser"),("operating_systems","operatingSystem"))
LIMIT=12
QUALITY_METRICS=("sessions","engagedSessions","engagementRate","bounceRate","userEngagementDuration")
QUALITY_GROUPS=(("sources","sessionSourceMedium"),("channels","sessionDefaultChannelGroup"))

class AdvancedInput(BaseModel):
    site_id:int=Field(gt=0)
    start:date
    end:date
    authorized:bool

class RealtimeInput(BaseModel):
    site_id:int=Field(gt=0)
    authorized:bool

def seo_snapshot(client,token,website,profile,start,end):
    """Final web search data, with property totals and separate top query/page rows."""
    host=urlsplit(website).hostname
    prop=profile.get("search_property", "")
    if not host or not prop or (prop.startswith("sc-domain:") and prop[10:].lower()!=host.lower()) or (not prop.startswith("sc-domain:") and prop.rstrip("/")!=website.rstrip("/")):
        raise HTTPException(422,"Save a matching Search Console property first")
    def read(dimension=None):
        body={"startDate":str(start),"endDate":str(end),"type":"web","dataState":"final","rowLimit":20 if dimension else 1}
        if dimension:body["dimensions"]=[dimension]
        response=client.post("https://www.googleapis.com/webmasters/v3/sites/"+quote(prop,safe="")+"/searchAnalytics/query",headers={"Authorization":"Bearer "+token},json=body)
        if response.status_code in (401,403):raise HTTPException(403,"Search Console denied access; verify property and permissions")
        if response.status_code==429:raise HTTPException(429,"Search Console quota exceeded")
        if not response.is_success:raise HTTPException(502,"Search Console report failed ("+str(response.status_code)+")")
        rows=response.json().get("rows",[])
        if not isinstance(rows,list) or len(rows)>body["rowLimit"]:raise ValueError("Unexpected row count")
        parsed=[];seen=set()
        for row in rows:
            keys=row.get("keys",[])
            if len(keys)!=(1 if dimension else 0):raise ValueError("Unexpected dimension")
            label=keys[0] if dimension else "Property total"
            if not isinstance(label,str) or not label or len(label)>4096 or label in seen:raise ValueError("Invalid row")
            seen.add(label)
            values={m:safe_count(row[m]) for m in ("clicks","impressions","ctr","position")}
            if values["ctr"]>1 or values["clicks"]>values["impressions"]:raise ValueError("Invalid search metrics")
            parsed.append({"label":label,**values})
        return parsed
    try:
        totals=read();queries=read("query");pages=read("page")
        return {"property":prop,"start":str(start),"end":str(end),"source":"Search Console API","totals":totals[0] if totals else None,"queries":queries,"pages":pages,"limit":20}
    except HTTPException:raise
    except Exception:raise HTTPException(502,"Search Console SEO response was incomplete or invalid") from None

def ga4_realtime(client,token,profile):
    """Property-wide only: the realtime API does not support hostName filtering."""
    prop=profile.get("ga4_property", "")
    if not prop or not prop.isascii() or not prop.isdigit():
        raise HTTPException(422,"Save a valid GA4 property reference first")
    def read(dimensions,metrics,limit):
        body={"metrics":[{"name":m} for m in metrics],"dimensions":[{"name":d} for d in dimensions],
              "minuteRanges":[{"startMinutesAgo":29,"endMinutesAgo":0}],"limit":str(limit)}
        if dimensions==("country","city"):
            body["orderBys"]=[{"metric":{"metricName":"activeUsers"},"desc":True}]
        r=client.post(f"https://analyticsdata.googleapis.com/v1beta/properties/{prop}:runRealtimeReport",headers={"Authorization":"Bearer "+token},json=body)
        if r.status_code in (401,403):raise HTTPException(403,"Google denied realtime report access")
        if r.status_code==429:raise HTTPException(429,"Google realtime quota exceeded")
        if not r.is_success:raise HTTPException(502,"Google realtime report failed ("+str(r.status_code)+")")
        data=r.json();rows=data.get("rows",[]);count=data.get("rowCount",len(rows))
        if not isinstance(count,int) or count<len(rows) or len(rows)>limit or (count and not rows):raise ValueError("Invalid row count")
        if rows and ([h["name"] for h in data.get("metricHeaders",[])]!=list(metrics) or [h["name"] for h in data.get("dimensionHeaders",[])]!=list(dimensions)):raise ValueError("Unexpected headers")
        result=[];seen=set()
        for row in rows:
            labels=tuple(x["value"] for x in row.get("dimensionValues",[]))
            vals=row["metricValues"]
            if len(labels)!=len(dimensions) or len(vals)!=len(metrics) or labels in seen or any(not isinstance(x,str) or not x or len(x)>256 for x in labels):raise ValueError("Invalid rows")
            seen.add(labels)
            values={m:safe_count(v["value"]) for m,v in zip(metrics,vals)}
            if any(not v.is_integer() for v in values.values()):raise ValueError("Expected counts")
            result.append((labels,values))
        return result,count
    try:
        totals,count=read((),("activeUsers","eventCount","screenPageViews"),1)
        if count>1:raise ValueError("Unexpected total rows")
        geography,count=read(("country","city"),("activeUsers",),20)
        trend,trend_count=read(("minutesAgo",),("eventCount",),30)
        minutes=[]
        if trend_count!=len(trend):raise ValueError("Incomplete minute report")
        for labels,values in trend:
            minute=int(labels[0])
            if not 0<=minute<=29 or any(x["minute"]==minute for x in minutes):raise ValueError("Invalid minute")
            minutes.append({"minute":minute,"events":values["eventCount"]})
        return {"property_id":prop,"scope":"property","window_minutes":30,"totals":totals[0][1] if totals else None,
                "geography":[{"country":labels[0],"city":labels[1],"active_users":v["activeUsers"]} for labels,v in geography],
                "geography_row_count":count,"minutes":minutes,"source":"GA4 Realtime Data API"}
    except HTTPException:raise
    except Exception:raise HTTPException(502,"Google realtime response was incomplete or invalid") from None

def validate_window(item,today=None):
    if not item.authorized or item.start>item.end or (item.end-item.start).days>90 or item.end>(today or date.today())-timedelta(days=1):
        raise HTTPException(422,"Authorize the report and choose up to 91 calendar days ending no later than yesterday")

def ga4_snapshot(client,token,website,profile,start,end):
    host=urlsplit(website).hostname
    prop=profile.get("ga4_property","")
    if not host or not prop or not prop.isascii() or not prop.isdigit():
        raise HTTPException(422,"Save a valid GA4 property reference first")
    base={"dateRanges":[{"startDate":str(start),"endDate":str(end)}],
          "dimensionFilter":{"filter":{"fieldName":"hostName","stringFilter":{"matchType":"EXACT","value":host,"caseSensitive":False}}}}
    requests=[{**base,"metrics":[{"name":m} for m in METRICS],"limit":"1"}]
    for _,dimension in BREAKDOWNS:
        requests.append({**base,"dimensions":[{"name":dimension}],"metrics":[{"name":"sessions"}],
                         "orderBys":[{"metric":{"metricName":"sessions"},"desc":True}],"limit":str(LIMIT)})
    for _,dimension in QUALITY_GROUPS:
        requests.append({**base,"dimensions":[{"name":dimension}],"metrics":[{"name":m} for m in QUALITY_METRICS],
                         "orderBys":[{"metric":{"metricName":"sessions"},"desc":True}],"limit":str(LIMIT)})
    try:
        prior_end=start-timedelta(days=1);prior_start=start-timedelta(days=(end-start).days+1)
    except OverflowError:raise HTTPException(422,"Choose a more recent reporting period") from None
    requests.append({**base,"dateRanges":[{"startDate":str(prior_start),"endDate":str(prior_end)}],"metrics":[{"name":m} for m in METRICS],"limit":"1"})
    try:
        reports=[]
        # GA4 permits at most five reports per batch. Keep snapshots atomic.
        for offset in range(0,len(requests),5):
            batch=requests[offset:offset+5]
            response=client.post(f"https://analyticsdata.googleapis.com/v1beta/properties/{prop}:batchRunReports",
                                 headers={"Authorization":"Bearer "+token,"Accept":"application/json"},
                                 json={"requests":batch})
            if response.status_code in (401,403):raise HTTPException(403,"Google denied report access; verify property permissions")
            if response.status_code==429:raise HTTPException(429,"Google API quota exceeded")
            if not response.is_success:raise HTTPException(502,"Google advanced report failed with status "+str(response.status_code))
            part=response.json()["reports"]
            if len(part)!=len(batch):raise ValueError("Incomplete batch")
            reports.extend(part)
        def parse(report,metrics,dimension=None):
            rows=report.get("rows",[])
            count=report.get("rowCount",len(rows))
            if not isinstance(count,int) or count<len(rows) or len(rows)> (LIMIT if dimension else 1):
                raise ValueError("Invalid row count")
            if rows and [h["name"] for h in report.get("metricHeaders",[])]!=list(metrics):
                raise ValueError("Unexpected metrics")
            if rows and dimension and [h["name"] for h in report.get("dimensionHeaders",[])]!=[dimension]:
                raise ValueError("Unexpected dimension")
            meta=report.get("metadata",{})
            limited=bool(meta.get("subjectToThresholding") or meta.get("dataLossFromOtherRow") or meta.get("samplingMetadatas"))
            if not dimension:
                if not rows and count:return None,True
                if not rows:return None,limited
                if count!=1 or len(rows[0]["metricValues"])!=len(metrics):raise ValueError("Invalid totals")
                values={m:safe_count(v["value"]) for m,v in zip(metrics,rows[0]["metricValues"])}
                if any(values.get(m,0)>1 for m in ("engagementRate","bounceRate")):raise ValueError("Invalid rate")
                return values,limited
            segments=[]; seen=set()
            for row in rows:
                if len(row["dimensionValues"])!=1 or len(row["metricValues"])!=len(metrics):raise ValueError("Invalid segment")
                name=row["dimensionValues"][0]["value"]
                if not isinstance(name,str) or not name or len(name)>1024 or name in seen:raise ValueError("Invalid segment label")
                seen.add(name)
                values={m:safe_count(v["value"]) for m,v in zip(metrics,row["metricValues"])}
                if any(values.get(m,0)>1 for m in ("engagementRate","bounceRate")):raise ValueError("Invalid rate")
                segments.append({"segment":name,**values})
            return {"rows":segments,"row_count":count,"limited":limited or count>len(rows)},limited
        totals,limited=parse(reports[0],METRICS)
        breakdowns={}
        for (key,dimension),report in zip(BREAKDOWNS,reports[1:]):
            breakdowns[key],_=parse(report,("sessions",),dimension)
        quality={}
        for (key,dimension),report in zip(QUALITY_GROUPS,reports[len(BREAKDOWNS)+1:]):
            quality[key],_=parse(report,QUALITY_METRICS,dimension)
        previous,previous_limited=parse(reports[-1],METRICS)
        return {"property_id":prop,"hostname":host,"start":str(start),"end":str(end),"totals":totals,
                "totals_limited":limited,"breakdowns":breakdowns,"quality":quality,
                "comparison":{"start":str(prior_start),"end":str(prior_end),"totals":previous,"limited":previous_limited},"source":"GA4 Data API"}
    except HTTPException:raise
    except Exception:raise HTTPException(502,"Google advanced report was incomplete or invalid; no snapshot saved") from None
