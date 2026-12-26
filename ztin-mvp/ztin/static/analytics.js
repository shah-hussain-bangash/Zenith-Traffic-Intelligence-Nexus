(()=> {
"use strict";
const q=id=>document.getElementById(id);
const node=(tag,text,cls)=>{const e=document.createElement(tag);if(text!==undefined)e.textContent=text;if(cls)e.className=cls;return e};
const fmt=v=>Number(v).toLocaleString(undefined,{maximumFractionDigits:2});
const dayMs=86400000;
const dateOf=s=>new Date(s+"T00:00:00Z");
const iso=d=>new Date(d).toISOString().slice(0,10);
const short=s=>dateOf(s).toLocaleDateString(undefined,{month:"short",day:"numeric",timeZone:"UTC"});
const period=r=>r.start===r.end?r.start:r.start+" – "+r.end;
const specs=[["GA4","sessions","Sessions","Visits reported by GA4","blue"],["Search Console","clicks","Search clicks","Google Search clicks","teal"],["Search Console","impressions","Search impressions","Google Search impressions","gold"]];
const order=(a,b)=>b.end.localeCompare(a.end)||a.start.localeCompare(b.start);
function getRows(){
    const rows=allMetrics.filter(r=>typeof r.start==="string"&&typeof r.end==="string"&&Number.isFinite(Number(r.value)));
    const last=rows.map(r=>r.end).sort().at(-1);
    const days=Number(q("analyticsRange").value);
    const first=last&&days?iso(dateOf(last).getTime()-(days-1)*dayMs):null;
    const filtered=rows.filter(r=>!first||r.start>=first);
    q("analyticsCoverage").textContent=last?(first?"Entire saved periods from "+first+" through "+last:"All saved periods · latest report "+last)+" · "+filtered.length+" records":"No saved reports yet.";
    return filtered;
}
function measured(rows,source,metric){return rows.filter(r=>r.kind==="observed"&&r.source===source&&r.metric===metric).sort(order)}
function kpis(rows){
    q("analyticsKpis").replaceChildren(...specs.map(([source,metric,title,description,color])=>{
        const r=measured(rows,source,metric)[0],card=node("article",undefined,"analytics-kpi "+color);
        const top=node("div",undefined,"analytics-kpi-top");top.append(node("span",title),node("span",source==="GA4"?"GA4":"GSC","analytics-source-tag"));
        card.append(top,node("strong",r?fmt(r.value):"—"),node("p",description),node("small",r?"Latest period · "+period(r):"No measured report for this window"));
        return card;
    }));
}
function selectedMetric(rows){const metric=q("analyticsChartMetric").value;const spec=specs.find(s=>s[1]===metric)||specs[0];return {spec,rows:measured(rows,spec[0],spec[1])}}
function empty(el,msg){el.replaceChildren(node("div",msg,"analytics-empty"))}
function dailyChart(rows){
    const {spec,rows:values}=selectedMetric(rows),box=q("analyticsDaily");
    const daily=values.filter(r=>r.start===r.end);
    if(!daily.length){empty(box,"No daily "+spec[2].toLowerCase()+" reports yet. Retrieve a daily Google report below to populate this chart.");return}
    const last=daily[0].end,earliest=daily.at(-1).start;
    const first=iso(Math.max(dateOf(earliest).getTime(),dateOf(last).getTime()-59*dayMs));
    const map=new Map(daily.filter(r=>r.start>=first).map(r=>[r.start,Number(r.value)]));
    const max=Math.max(1,...map.values());
    const scale=node("div",undefined,"analytics-y-axis");[1,.75,.5,.25,0].forEach(v=>scale.append(node("small",fmt(max*v))));
    const bars=node("div",undefined,"analytics-bars");bars.setAttribute("role","list");bars.setAttribute("aria-label",spec[2]+" by date");
    let count=0;
    for(let ms=dateOf(first).getTime();ms<=dateOf(last).getTime();ms+=dayMs){
        const date=iso(ms),value=map.get(date),col=node("div",undefined,"analytics-day");col.setAttribute("role","listitem");
        const label=short(date)+": "+(value===undefined?"not reported":fmt(value));
        col.title=label;col.setAttribute("aria-label",label);
        const slot=node("div",undefined,"analytics-day-slot");
        const bar=node("div",undefined,"analytics-day-bar "+spec[4]+(value===undefined?" missing":value===0?" zero":""));
        if(value!==undefined)bar.style.height=(value/max*100)+"%";
        slot.append(bar);col.append(slot,node("small",count%5===0||date===last?short(date):""));bars.append(col);count++;
    }
    const plot=node("div",undefined,"analytics-plot");plot.append(scale,bars);
    box.replaceChildren(plot,node("p",first+" – "+last+" · "+map.size+" reported dates · gaps are unreported, not zero.","footnote"));
}
function periodBars(rows){
    const {spec,rows:values}=selectedMetric(rows),box=q("analyticsPeriods");
    const list=values.filter(r=>r.start!==r.end).slice(0,6);
    if(!list.length){empty(box,"No multi-day reports in this window. Daily data appears in the chart above.");return}
    const max=Math.max(1,...list.map(r=>Number(r.value)));
    box.replaceChildren(...list.map(r=>{
        const item=node("div",undefined,"analytics-hbar");
        const header=node("div",undefined,"analytics-hbar-head");header.append(node("span",period(r)),node("strong",fmt(r.value)));
        const track=node("div",undefined,"analytics-hbar-track"),fill=node("span",undefined,"analytics-fill "+spec[4]);fill.style.width=(Number(r.value)/max*100)+"%";track.append(fill);
        item.append(header,track);return item;
    }));
}
function visibility(rows){
    const box=q("analyticsVisibility"),clicks=measured(rows,"Search Console","clicks"),impressions=measured(rows,"Search Console","impressions");
    const click=clicks.find(c=>impressions.some(i=>i.start===c.start&&i.end===c.end)),impression=click&&impressions.find(i=>i.start===click.start&&i.end===click.end);
    if(!click||!impression){empty(box,"Matching click and impression reports are needed to calculate search visibility.");return}
    const big=node("div",undefined,"analytics-ctr");
    const rate=Number(impression.value)>0?Number(click.value)/Number(impression.value)*100:null;
    big.append(node("small","CLICK-THROUGH RATE"),node("strong",rate===null?"—":fmt(rate)+"%"),node("small",rate===null?"No impressions reported":period(click)));
    const stats=node("div",undefined,"analytics-visibility-pair");
    for(const [label,row] of [["Impressions",impression],["Clicks",click]]){const item=node("div");item.append(node("span",label),node("strong",fmt(row.value)));stats.append(item)}
    box.replaceChildren(big,stats,node("p","Reporting period: "+period(click),"footnote"));
}
function sources(rows){
    const box=q("analyticsSources"),list=["GA4","Search Console","Ahrefs","Similarweb"].map(source=>[source,rows.filter(r=>r.source===source&&r.kind!=="synthetic").length]);
    const max=Math.max(1,...list.map(r=>r[1]));box.replaceChildren(...list.map(([name,count])=>{
        const item=node("div",undefined,"analytics-hbar"),head=node("div",undefined,"analytics-hbar-head");head.append(node("span",name),node("strong",String(count)+" records"));
        const track=node("div",undefined,"analytics-hbar-track"),fill=node("span",undefined,"analytics-fill "+(name==="GA4"?"blue":name==="Search Console"?"teal":"gold"));fill.style.width=count/max*100+"%";track.append(fill);item.append(head,track);return item;
    }));
}
function render(){
    const rows=getRows();
    q("analyticsWebsite").textContent=current?(current.name+" · "+current.url+(current.demo?" · Illustrative demo":" · Saved provider reports")):"Select a website to view its performance.";
    kpis(rows);dailyChart(rows);visibility(rows);periodBars(rows);sources(rows);
    q("analyticsDailyForm").querySelector("button").disabled=!current||Boolean(current.demo);
}
q("analyticsRange").onchange=render;q("analyticsChartMetric").onchange=render;
q("analyticsRefresh").onclick=safe(async()=>{await loadSite();notice("Saved analytics refreshed.")});
q("analyticsDailyForm").onsubmit=safe(async e=>{
    e.preventDefault();if(!current||current.demo)throw Error("Select a registered non-demo website");
    const form=e.target,siteId=current.id,body=Object.fromEntries(new FormData(form));body.site_id=siteId;body.daily=true;body.authorized=form.elements.authorized.checked;
    const button=form.querySelector("button");button.disabled=true;q("analyticsDailyResult").textContent="Retrieving daily data...";
    try{const r=await api("/api/sync/google-pull",body);if(current?.id===siteId){q("analyticsDailyResult").textContent=r.provider+": "+r.imported+" new daily observations, "+r.duplicates+" existing; "+r.start+" to "+r.end+"."+(r.returned===0?" No daily rows returned.":"");await loadSite();notice("Daily report request completed.")}}
    catch(err){q("analyticsDailyResult").textContent=err.message;throw err}
    finally{button.disabled=!current||Boolean(current.demo)}
});
document.addEventListener("ztin-metrics-rendered",render);window.addEventListener("hashchange",()=>{if(location.hash==="#measurement")render()});render();
})();