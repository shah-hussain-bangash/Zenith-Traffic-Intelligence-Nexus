"""Bounded read-only GA4 performance snapshot; never persist OAuth credentials."""
from datetime import date, timedelta
from urllib.parse import urlsplit
from fastapi import HTTPException
from pydantic import BaseModel, Field
from .providers import safe_count

METRICS=("sessions","activeUsers","newUsers","screenPageViews","engagementRate","userEngagementDuration")
BREAKDOWNS=(("channels","sessionDefaultChannelGroup"),("countries","country"),("devices","deviceCategory"),("landing_pages","landingPage"))
LIMIT=12

class AdvancedInput(BaseModel):
    site_id:int=Field(gt=0)
    start:date
    end:date
    authorized:bool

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
    try:
        response=client.post(f"https://analyticsdata.googleapis.com/v1beta/properties/{prop}:batchRunReports",
                             headers={"Authorization":"Bearer "+token,"Accept":"application/json"},
                             json={"requests":requests})
        if response.status_code in (401,403):raise HTTPException(403,"Google denied report access; verify property permissions")
        if response.status_code==429:raise HTTPException(429,"Google API quota exceeded")
        if not response.is_success:raise HTTPException(502,"Google advanced report failed with status "+str(response.status_code))
        reports=response.json()["reports"]
        if len(reports)!=len(requests):raise ValueError("Incomplete batch")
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
                if values["engagementRate"]>1:raise ValueError("Invalid rate")
                return values,limited
            segments=[]; seen=set()
            for row in rows:
                if len(row["dimensionValues"])!=1 or len(row["metricValues"])!=1:raise ValueError("Invalid segment")
                name=row["dimensionValues"][0]["value"]
                if not isinstance(name,str) or not name or len(name)>1024 or name in seen:raise ValueError("Invalid segment label")
                seen.add(name)
                segments.append({"segment":name,"sessions":safe_count(row["metricValues"][0]["value"])})
            return {"rows":segments,"row_count":count,"limited":limited or count>len(rows)},limited
        totals,limited=parse(reports[0],METRICS)
        breakdowns={}
        for (key,dimension),report in zip(BREAKDOWNS,reports[1:]):
            breakdowns[key],_=parse(report,("sessions",),dimension)
        return {"property_id":prop,"hostname":host,"start":str(start),"end":str(end),"totals":totals,
                "totals_limited":limited,"breakdowns":breakdowns,"source":"GA4 Data API"}
    except HTTPException:raise
    except Exception:raise HTTPException(502,"Google advanced report was incomplete or invalid; no snapshot saved") from None
