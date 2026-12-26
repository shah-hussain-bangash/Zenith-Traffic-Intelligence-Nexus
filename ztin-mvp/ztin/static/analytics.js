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
(()=> {
"use strict";
const q=id=>document.getElementById(id),node=(tag,text,cls)=>{const x=document.createElement(tag);if(text!==undefined)x.textContent=text;if(cls)x.className=cls;return x};
const fmt=v=>Number(v).toLocaleString(undefined,{maximumFractionDigits:2});
const groups=[["channels","advancedChannels"],["countries","advancedCountries"],["landing_pages","advancedLanding"]];
const colors=["#2563eb","#0d9488","#d4af37","#7c3aed","#64748b","#db2777"];
const kpis=[["activeUsers","Active users","Users active during the reporting period","blue"],["newUsers","New users","First-time users reported by GA4","teal"],["screenPageViews","Views","Page and screen views","gold"],["sessions","Sessions","GA4 sessions","blue"],["engagementRate","Engagement rate","Engaged sessions as a share of sessions","teal"],["avgEngagement","Avg. engagement / session","Engagement duration per session","gold"]];
let snapshot=null,revision=0;
const form=q("advancedForm");
function localDay(offset){const d=new Date();d.setDate(d.getDate()+offset);return [d.getFullYear(),String(d.getMonth()+1).padStart(2,"0"),String(d.getDate()).padStart(2,"0")].join("-")}
form.elements.start.value=localDay(-30);form.elements.end.value=localDay(-1);
function empty(box,text){box.replaceChildren(node("div",text,"analytics-empty"))}
function value(t,metric){return metric==="avgEngagement"?(t?.sessions>0?t.userEngagementDuration/t.sessions:null):t?.[metric]??null}
function display(v,metric){return v===null?"—":metric==="engagementRate"?fmt(v*100)+"%":metric==="avgEngagement"?fmt(v)+" s":fmt(v)}
function bars(box,group,detail){
    if(!detail||!detail.rows.length){empty(box,"No "+group+" rows returned for this report.");return}
    const max=Math.max(1,...detail.rows.map(r=>r.sessions));
    box.replaceChildren(...detail.rows.map(r=>{
        const item=node("div",undefined,"advanced-bar-row"),head=node("div",undefined,"advanced-bar-head"),label=node("span",r.segment);label.title=r.segment;head.append(label,node("strong",fmt(r.sessions)));
        const track=node("div",undefined,"analytics-hbar-track"),fill=node("span",undefined,"analytics-fill "+(group==="countries"?"teal":group==="landing pages"?"gold":"blue"));fill.style.width=(r.sessions/max*100)+"%";track.append(fill);item.append(head,track);return item
    }),node("p","Showing "+detail.rows.length+" of "+detail.row_count+" reported rows"+(detail.limited?" · provider limitations or top-row limit apply.":"."),"footnote"));
}
function devices(detail){
    const box=q("advancedDevices"),rows=detail?.rows||[],total=rows.reduce((sum,r)=>sum+r.sessions,0);
    if(!rows.length){empty(box,"No device rows returned for this report.");return}
    if(total<=0){bars(box,"device",detail);return}
    const layout=node("div",undefined,"advanced-device-layout"),donut=node("div",undefined,"advanced-donut");
    let extent=0;const slices=rows.map((r,i)=>{const from=extent;extent+=r.sessions/total*100;return colors[i%colors.length]+" "+from+"% "+extent+"%"});
    donut.style.background="conic-gradient("+slices.join(",")+")";donut.setAttribute("role","img");donut.setAttribute("aria-label","Sessions by returned device category");
    const middle=node("div",undefined,"advanced-donut-middle");middle.append(node("strong",fmt(total)),node("small","Reported sessions"));donut.append(middle);
    const legend=node("div",undefined,"advanced-device-legend");
    rows.forEach((r,i)=>{const line=node("div",undefined,"advanced-legend-row"),dot=node("span",undefined,"advanced-dot");dot.style.background=colors[i%colors.length];line.append(dot,node("span",r.segment),node("strong",fmt(r.sessions/total*100)+"%"),node("small",fmt(r.sessions)));legend.append(line)});
    layout.append(donut,legend);box.replaceChildren(layout,node("p","Percentages are shares of returned device sessions."+ (detail.limited?" Provider limitations or top-row limit apply.":""),"footnote"));
}
function renderAdvanced(report){
    snapshot=report;
    q("advancedExport").disabled=!report;
    if(!report){
        q("advancedKpis").replaceChildren();
        for(const id of ["advancedChannels","advancedDevices","advancedCountries","advancedLanding"])empty(q(id),"Retrieve an audience report to populate this chart.");
        return;
    }
    q("advancedKpis").replaceChildren(...kpis.map(([m,label,desc,color])=>{
        const card=node("article",undefined,"analytics-kpi "+color),top=node("div",undefined,"analytics-kpi-top");top.append(node("span",label),node("span","GA4","analytics-source-tag"));
        card.append(top,node("strong",display(value(report.totals,m),m)),node("p",desc),node("small",report.start+" – "+report.end));return card;
    }));
    for(const [key,id] of groups)bars(q(id),key.replaceAll("_"," "),report.breakdowns[key]);
    devices(report.breakdowns.devices);
}
function show(data){renderAdvanced(data.report);q("advancedStatus").textContent=data.report?"GA4 · "+data.report.start+" to "+data.report.end+" · "+data.report.hostname+(data.report.totals_limited?" · Google reported data limitations.":""):"No audience report saved for this website."}
async function loadAdvanced(){
    const id=current?.id,request=++revision;
    renderAdvanced(null);form.querySelector("button").disabled=!id||Boolean(current?.demo);
    if(!id||current.demo){q("advancedStatus").textContent="Select a registered website.";return}
    q("advancedStatus").textContent="Loading saved audience report...";
    const data=await api("/api/sync/advanced/"+id);
    if(request===revision&&current?.id===id)show(data);
}
form.onsubmit=safe(async e=>{
    e.preventDefault();if(!current||current.demo)throw Error("Select a registered website");
    const id=current.id,request=++revision,button=form.querySelector("button"),body=Object.fromEntries(new FormData(form));body.site_id=id;body.authorized=form.elements.authorized.checked;
    button.disabled=true;q("advancedStatus").textContent="Retrieving five read-only GA4 reports...";
    try{const data=await api("/api/sync/advanced",body);if(request===revision&&current?.id===id){show(data);notice("Audience report retrieved and saved.")}}
    catch(error){if(request===revision&&current?.id===id)q("advancedStatus").textContent=error.message;throw error}
    finally{if(request===revision)button.disabled=!current||Boolean(current.demo)}
});
q("advancedExport").onclick=()=>{
    if(!snapshot)return;
    const r=snapshot,rows=[["source","property_id","hostname","start","end","report","label","value","unit"]];
    const line=(group,label,value,unit)=>[r.source,r.property_id,r.hostname,r.start,r.end,group,label,value,unit];
    if(r.totals)for(const [metric,v] of Object.entries(r.totals))rows.push(line("overview",metric,v,metric==="engagementRate"?"ratio":metric==="userEngagementDuration"?"seconds":"count"));
    for(const [key,detail] of Object.entries(r.breakdowns))for(const row of detail.rows)rows.push(line(key,row.segment,row.sessions,"sessions"));
    function csvCell(v){let x=String(v??"");if(/^[\s]*[=+@-]/.test(x))x="'"+x;return '"'+x.replaceAll('"','""')+'"'}
    const blob=new Blob([rows.map(row=>row.map(csvCell).join(",")).join("\r\n")],{type:"text/csv;charset=utf-8"});
    const link=node("a"),url=URL.createObjectURL(blob);link.href=url;link.download="ztin-ga4-audience-"+r.start+"-"+r.end+".csv";link.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
};
document.addEventListener("ztin-sites-updated",safe(async()=>{if(location.hash==="#measurement")await loadAdvanced()}));
window.addEventListener("hashchange",safe(async()=>{if(location.hash==="#measurement")await loadAdvanced()}));
if(location.hash==="#measurement")safe(loadAdvanced)();
})();
