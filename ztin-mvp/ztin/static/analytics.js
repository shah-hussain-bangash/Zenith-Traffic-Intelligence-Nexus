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
const groups=[["channels","advancedChannels"],["countries","advancedCountries"],["landing_pages","advancedLanding"],["sources","advancedSources"],["cities","advancedCities"],["browsers","advancedBrowsers"],["operating_systems","advancedOs"]];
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
function worldMap(detail){
    const box=q("advancedWorldMap"),list=q("advancedMapCountries"),info=q("advancedMapDetail"),maximum=q("advancedMapMax");
    box.replaceChildren();list.replaceChildren();maximum.textContent="";
    if(!detail){empty(box,"Retrieve a fresh audience report to show geographic data.");info.textContent="No country-code report available.";return}
    const rows=detail.rows,byCode=new Map(rows.map(r=>[r.segment.toUpperCase(),r.sessions])),peak=Math.max(0,...byCode.values());
    const names=new Intl.DisplayNames(["en"],{type:"region",fallback:"code"});
    const countryName=code=>/^[A-Z]{2}$/.test(code)?names.of(code):code;
    const show=(code,name)=>{const val=byCode.get(code);info.replaceChildren(node("span",name),node("strong",val===undefined?"Not reported":fmt(val)+" sessions"));for(const b of list.querySelectorAll("button"))b.setAttribute("aria-pressed",String(b.dataset.country===code))};
    const svg=document.createElementNS("http://www.w3.org/2000/svg","svg");svg.setAttribute("viewBox","0 0 360 145");svg.setAttribute("aria-label","Country sessions; select a reported country to see counts");
    const map=typeof ZTIN_WORLD_MAP!=="undefined"?ZTIN_WORLD_MAP:[];
    for(const [code,name,d] of map){
        const val=byCode.get(code),path=document.createElementNS(svg.namespaceURI,"path");path.setAttribute("d",d);path.setAttribute("fill",val===undefined?"#dce5ed":val===0?"#9dc5fa":"hsl(217 80% "+(70-38*Math.sqrt(val/Math.max(peak,1)))+"%)");path.setAttribute("fill-rule","evenodd");path.setAttribute("stroke","#fff");path.setAttribute("stroke-width",".28");
        const title=document.createElementNS(svg.namespaceURI,"title");title.textContent=name+": "+(val===undefined?"not reported":fmt(val)+" sessions");path.append(title);
        if(val!==undefined){path.setAttribute("tabindex","0");path.setAttribute("role","button");path.setAttribute("aria-label",title.textContent);path.classList.add("geo-active");path.onclick=()=>show(code,name);path.onfocus=()=>show(code,name);path.onmouseenter=()=>show(code,name);path.onkeydown=e=>{if(e.key==="Enter"||e.key===" "){e.preventDefault();show(code,name)}}}
        svg.append(path)
    }
    if(map.length)box.append(svg);else empty(box,"Map geometry unavailable; country counts are shown in the list.");
    if(!rows.length){info.textContent="No country rows returned.";return}
    maximum.textContent=fmt(peak);show(rows[0].segment.toUpperCase(),countryName(rows[0].segment.toUpperCase()));
    for(const row of rows){const code=row.segment.toUpperCase(),name=countryName(code),button=node("button",undefined,"geo-country secondary");button.type="button";button.dataset.country=code;button.setAttribute("aria-pressed",String(code===rows[0].segment.toUpperCase()));button.append(node("span",name),node("strong",fmt(row.sessions)));button.onclick=()=>show(code,name);list.append(button)}
    list.append(node("p","Showing "+rows.length+" of "+detail.row_count+" returned country rows. Unreported areas are not zero."+(detail.limited?" Provider or top-row limitations apply.":""),"footnote"));
}
const qualityValue=(t,key)=>!t?null:key==="avgEngagement"?(t.sessions>0?t.userEngagementDuration/t.sessions:null):key==="viewsPerSession"?(t.sessions>0?t.screenPageViews/t.sessions:null):t[key]??null;
const qualityFmt=(v,key)=>v===null||!Number.isFinite(v)?"-":key.endsWith("Rate")?fmt(v*100)+"%":key==="avgEngagement"?fmt(v)+" s":fmt(v);
function qualityRows(report){
    const box=q("qualityRows"),detail=report?.quality?.[q("qualityGroup").value];
    if(!detail||!detail.rows.length){empty(box,detail?"No segment rows returned.":"Retrieve a new audience report for acquisition quality.");return}
    const table=node("table",undefined,"quality-table"),thead=node("thead"),head=node("tr");
    for(const label of ["Segment","Sessions","Engaged","Engagement","Bounce","Avg. engagement"])head.append(node("th",label));thead.append(head);table.append(thead);
    const body=node("tbody");for(const row of detail.rows){const tr=node("tr"),label=node("td",row.segment);label.title=row.segment;tr.append(label);for(const key of ["sessions","engagedSessions","engagementRate","bounceRate","avgEngagement"]){const cell=node("td"),v=qualityValue(row,key);cell.append(node("span",qualityFmt(v,key)));if(key==="engagementRate"&&row.sessions>0&&v!==null){const track=node("div",undefined,"quality-meter"),fill=node("i");fill.style.width=(100*v)+"%";track.append(fill);cell.append(track)}tr.append(cell)}body.append(tr)}table.append(body);
    box.replaceChildren(table,node("p","Showing "+detail.rows.length+" of "+detail.row_count+" reported rows. Segments may overlap; do not sum their sessions to infer total visitors."+(detail.limited?" Google reported limitations or the row cap applies.":""),"footnote"));
}
function renderQuality(report){
    const kpis=q("qualityKpis"),compare=q("qualityComparison"),signals=q("qualitySignals"),period=q("qualityPeriod"),t=report?.totals;
    kpis.replaceChildren();period.textContent="";
    if(!t||!report.quality){empty(compare,"Retrieve a new audience report to compare periods.");empty(signals,"No quality report available yet.");qualityRows(null);return}
    for(const [key,label,color] of [["engagedSessions","Engaged sessions","teal"],["bounceRate","Bounce rate","gold"],["viewsPerSession","Views / session","blue"],["avgEngagement","Engagement / session","teal"]]){const card=node("article",undefined,"analytics-kpi "+color);card.append(node("span",label),node("strong",qualityFmt(qualityValue(t,key),key)),node("small",report.start+" - "+report.end));kpis.append(card)}
    const prev=report.comparison;period.textContent=prev?report.start+" - "+report.end+" vs "+prev.start+" - "+prev.end:"Previous period unavailable";
    compare.replaceChildren();
    for(const [key,label] of [["sessions","Sessions"],["activeUsers","Active users"],["engagementRate","Engagement rate"],["bounceRate","Bounce rate"],["avgEngagement","Avg. engagement"]]){
        const a=qualityValue(t,key),b=qualityValue(prev?.totals,key),row=node("div",undefined,"quality-compare-row"),left=node("div");left.append(node("span",label),node("small","Previous: "+qualityFmt(b,key)));const right=node("div");right.append(node("strong",qualityFmt(a,key)));
        if(a!==null&&b!==null&&!report.totals_limited&&!prev?.limited){const rate=key.endsWith("Rate"),delta=rate?(a-b)*100:b>0?(a-b)/b*100:null;right.append(node("small",delta===null?"No baseline":(delta>0?"+":"")+fmt(delta)+(rate?" pp":"%"),"quality-delta"))}else right.append(node("small","No comparable baseline"));row.append(left,right);compare.append(row)
    }
    signals.replaceChildren();
    const add=(label,description,kind)=>{const item=node("div",undefined,"quality-signal "+kind);item.append(node("strong",label),node("p",description));signals.append(item)};
    if(report.totals_limited)add("Reporting limitations","Google has flagged limitations for these totals. Verify data coverage before interpreting results.","muted");
    else if(t.sessions<20)add("Small sample",fmt(t.sessions)+" sessions. Avoid conclusions about audience quality until more data is available.","muted");
    else{if(t.engagementRate<0.2)add("Review low engagement","Engagement below 20% in a report with at least 20 sessions. Review landing pages and acquisition sources.","review");if(qualityValue(t,"avgEngagement")<5)add("Review short engagement","Under 5 seconds of average engagement per session with at least 20 sessions. Check tracking, page performance and acquisition sources.","review");if(!signals.children.length)add("No configured threshold triggered","This does not establish that visits are human or high quality.","muted")}
    add("Interpretation","ZTIN review thresholds: 20 sessions minimum; engagement below 20%; average engagement under 5 seconds. These are local heuristics, not Google fraud benchmarks.","muted");
    qualityRows(report);
}
q("qualityGroup").onchange=()=>qualityRows(snapshot);
function renderAdvanced(report){
    snapshot=report;
    q("advancedExport").disabled=!report;
    if(!report){
        q("advancedKpis").replaceChildren();
        for(const id of ["advancedDevices",...groups.map(g=>g[1])])empty(q(id),"Retrieve an audience report to populate this chart.");
        worldMap(null);
        renderQuality(null);
        return;
    }
    q("advancedKpis").replaceChildren(...kpis.map(([m,label,desc,color])=>{
        const card=node("article",undefined,"analytics-kpi "+color),top=node("div",undefined,"analytics-kpi-top");top.append(node("span",label),node("span","GA4","analytics-source-tag"));
        card.append(top,node("strong",display(value(report.totals,m),m)),node("p",desc),node("small",report.start+" – "+report.end));return card;
    }));
    for(const [key,id] of groups)bars(q(id),key.replaceAll("_"," "),report.breakdowns[key]);
    devices(report.breakdowns.devices);
    worldMap(report.breakdowns.country_codes);
    renderQuality(report);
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
    button.disabled=true;q("advancedStatus").textContent="Retrieving 13 read-only GA4 reports in three batches...";
    try{const data=await api("/api/sync/advanced",body);if(request===revision&&current?.id===id){show(data);notice("Audience report retrieved and saved.")}}
    catch(error){if(request===revision&&current?.id===id)q("advancedStatus").textContent=error.message;throw error}
    finally{if(request===revision)button.disabled=!current||Boolean(current.demo)}
});
q("advancedExport").onclick=()=>{
    if(!snapshot)return;
    const r=snapshot,rows=[["source","property_id","hostname","start","end","report","label","value","unit"]];
    const line=(group,label,value,unit)=>[r.source,r.property_id,r.hostname,r.start,r.end,group,label,value,unit];
    const unit=m=>m.endsWith("Rate")?"ratio":m==="userEngagementDuration"?"seconds":"count";
    if(r.totals)for(const [metric,v] of Object.entries(r.totals))rows.push(line("overview",metric,v,unit(metric)));
    for(const [key,detail] of Object.entries(r.breakdowns))for(const row of detail.rows)rows.push(line(key,row.segment,row.sessions,"sessions"));
    for(const [key,detail] of Object.entries(r.quality||{}))for(const row of detail.rows)for(const [metric,v] of Object.entries(row))if(metric!=="segment")rows.push(line("quality_"+key+"_"+metric,row.segment,v,unit(metric)));
    if(r.comparison?.totals)for(const [metric,v] of Object.entries(r.comparison.totals))rows.push([r.source,r.property_id,r.hostname,r.comparison.start,r.comparison.end,"prior_overview",metric,v,unit(metric)]);
    function csvCell(v){let x=String(v??"");if(/^[\s]*[=+@-]/.test(x))x="'"+x;return '"'+x.replaceAll('"','""')+'"'}
    const blob=new Blob([rows.map(row=>row.map(csvCell).join(",")).join("\r\n")],{type:"text/csv;charset=utf-8"});
    const link=node("a"),url=URL.createObjectURL(blob);link.href=url;link.download="ztin-ga4-audience-"+r.start+"-"+r.end+".csv";link.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
};
document.addEventListener("ztin-sites-updated",safe(async()=>{if(location.hash==="#measurement")await loadAdvanced()}));
window.addEventListener("hashchange",safe(async()=>{if(location.hash==="#measurement")await loadAdvanced()}));
if(location.hash==="#measurement")safe(loadAdvanced)();
})();
(()=> {
"use strict";
const q=id=>document.getElementById(id),el=(tag,text,cls)=>{const x=document.createElement(tag);if(text!==undefined)x.textContent=text;if(cls)x.className=cls;return x};
const form=q("realtimeForm"),auto=q("realtimeAuto"),button=form.querySelector("button"),consent=form.elements.authorized;
let selected=null,revision=0,busy=false,timer=null,lastAttempt=0;
const fmt=v=>Number(v).toLocaleString();
function stop(){if(timer!==null)clearInterval(timer);timer=null;auto.checked=false}
function state(s){q("realtimeState").textContent=s}
function clear(){q("realtimeKpis").replaceChildren();q("realtimeMinutes").textContent="Retrieve a report to see activity.";q("realtimeGeo").textContent="Retrieve a report to see locations."}
function reset(){
    const id=current?.id??null;if(id===selected)return;selected=id;revision++;busy=false;lastAttempt=0;stop();consent.checked=false;clear();state("Not retrieved");
    button.disabled=!id||Boolean(current?.demo);auto.disabled=button.disabled;q("realtimeStatus").textContent=id&&!current.demo?"No live request made yet.":"Select a registered non-demo website.";
}
function paint(data){
    const r=data.report;
    q("realtimeKpis").replaceChildren(...[["activeUsers","Active users","Property-wide users","blue"],["eventCount","Events","Recorded events","teal"],["screenPageViews","Views","Page and screen views","gold"]].map(([key,label,desc,color])=>{
        const card=el("article",undefined,"analytics-kpi "+color);card.append(el("span",label),el("strong",r.totals?fmt(r.totals[key]):"-"),el("p",desc),el("small","Last 30 minutes"));return card;
    }));
    const values=new Map(r.minutes.map(row=>[row.minute,row.events])),max=Math.max(1,...values.values()),chart=el("div",undefined,"realtime-bars");
    chart.setAttribute("role","list");chart.setAttribute("aria-label","Reported event counts by minutes ago");
    for(let m=29;m>=0;m--){const val=values.get(m),col=el("div",undefined,"realtime-minute"),slot=el("div",undefined,"realtime-slot"),bar=el("span",undefined,"realtime-bar"+(val===undefined?" missing":""));
        if(val!==undefined)bar.style.height=Math.max(val/max*100,1)+"%";slot.append(bar);col.title=m+" min ago: "+(val===undefined?"not reported":fmt(val)+" events");col.setAttribute("role","listitem");col.setAttribute("aria-label",col.title);col.append(slot,el("small",m===29?"29m":m%10===0?(m===0?"Now":m+"m"):""));chart.append(col)}
    q("realtimeMinutes").replaceChildren(chart,el("p",values.size+" reported minutes; gaps are not reported, not zero.","footnote"));
    const geo=q("realtimeGeo");geo.replaceChildren();
    const peak=Math.max(1,...r.geography.map(x=>x.active_users));
    for(const row of r.geography){const item=el("div",undefined,"advanced-bar-row"),head=el("div",undefined,"advanced-bar-head"),label=el("span",row.city+" / "+row.country),track=el("div",undefined,"analytics-hbar-track"),fill=el("span",undefined,"analytics-fill teal");label.title=label.textContent;head.append(label,el("strong",fmt(row.active_users)));fill.style.width=row.active_users/peak*100+"%";track.append(fill);item.append(head,track);geo.append(item)}
    if(!r.geography.length)geo.append(el("p","No location rows returned."));
    geo.append(el("p","Showing "+r.geography.length+" of "+r.geography_row_count+" location rows. Users may appear in more than one location; do not sum these counts.","footnote"));
    const stamp=new Date(data.retrieved);q("realtimeStatus").textContent="GA4 property "+r.property_id+" | Retrieved "+(Number.isNaN(stamp.getTime())?data.retrieved:stamp.toLocaleString())+" | "+(r.totals?"Reported counts.":"No total row returned.");state("Retrieved");
}
async function pull(){
    if(busy||!current||current.demo||!consent.checked||location.hash!=="#measurement")return;
    if(Date.now()-lastAttempt<60000){q("realtimeStatus").textContent="Wait one minute before another live request.";return}
    const id=current.id,rev=++revision;busy=true;lastAttempt=Date.now();button.disabled=true;state("Retrieving");q("realtimeStatus").textContent="Requesting property-wide activity from Google...";
    try{const data=await api("/api/sync/realtime",{site_id:id,authorized:true});if(rev===revision&&current?.id===id)paint(data)}
    catch(e){if(rev===revision&&current?.id===id){state("Request failed");q("realtimeStatus").textContent=e.message+" Previous values, if any, are stale.";stop()}}
    finally{if(rev===revision){busy=false;button.disabled=!current||Boolean(current.demo)}}
}
form.onsubmit=e=>{e.preventDefault();pull()};
auto.onchange=()=>{if(auto.checked){if(!consent.checked||!current||current.demo){stop();q("realtimeStatus").textContent="Authorize the property report first.";return}timer=setInterval(()=>{if(!document.hidden&&location.hash==="#measurement")pull()},300000);pull()}else stop()};
consent.onchange=()=>{if(!consent.checked){stop();revision++;busy=false;button.disabled=!current||Boolean(current.demo);state("Authorization cleared");clear();q("realtimeStatus").textContent="Authorize a new request to retrieve data."}};
document.addEventListener("ztin-sites-updated",reset);
window.addEventListener("hashchange",()=>{if(location.hash!=="#measurement"){stop();revision++;busy=false;clear();state("Not retrieved");q("realtimeStatus").textContent="Live reporting stopped.";button.disabled=!current||Boolean(current.demo)}else reset()});
reset();
})();
(()=> {
"use strict";
const q=id=>document.getElementById(id),el=(tag,text,cls)=>{const x=document.createElement(tag);if(text!==undefined)x.textContent=text;if(cls)x.className=cls;return x};
const form=q("seoForm"),button=form.querySelector("button"),fmt=v=>Number(v).toLocaleString(undefined,{maximumFractionDigits:2});
let report=null,selected=undefined,revision=0;
const date=offset=>{const t=new Date();t.setDate(t.getDate()+offset);return [t.getFullYear(),String(t.getMonth()+1).padStart(2,"0"),String(t.getDate()).padStart(2,"0")].join("-")};
form.elements.start.value=date(-30);form.elements.end.value=date(-3);
function chart(box,rows){
    box.replaceChildren();if(!rows.length){box.append(el("p","No rows returned for this period.","analytics-empty"));return}
    const metric=q("seoMetric").value,max=Math.max(1,...rows.map(r=>r[metric]));
    for(const r of rows){const item=el("div",undefined,"seo-row"),head=el("div",undefined,"seo-row-head"),label=el("span",r.label),track=el("div",undefined,"analytics-hbar-track"),fill=el("span",undefined,"analytics-fill teal");label.title=r.label;head.append(label,el("strong",fmt(r[metric])));fill.style.width=(r[metric]/max*100)+"%";track.append(fill);item.append(head,track,el("small",fmt(r.clicks)+" clicks · "+fmt(r.impressions)+" impressions · CTR "+(r.impressions?fmt(r.ctr*100)+"%":"—")+" · Avg. position "+(r.impressions?fmt(r.position):"—"),"seo-row-details"));box.append(item)}
}
function paint(){
    if(!report){q("seoKpis").replaceChildren();q("seoQueries").textContent="Retrieve a Search Console report.";q("seoPages").textContent="Retrieve a Search Console report.";return}
    const t=report.totals;q("seoKpis").replaceChildren(...[["clicks","Search clicks","blue"],["impressions","Impressions","teal"],["ctr","Click-through rate","gold"],["position","Average position","blue"]].map(([m,label,color])=>{
        const card=el("article",undefined,"analytics-kpi "+color),value=t&&(m!=="ctr"&&m!=="position"||t.impressions>0)?fmt(t[m]*(m==="ctr"?100:1))+(m==="ctr"?"%":""):"—";card.append(el("span",label),el("strong",value),el("small",report.start+" – "+report.end));return card
    }));
    chart(q("seoQueries"),report.queries);chart(q("seoPages"),report.pages);
}
function reset(){const id=current?.id??null;if(id===selected)return;selected=id;revision++;report=null;form.elements.authorized.checked=false;button.disabled=!id||Boolean(current?.demo);q("seoStatus").textContent=id&&!current.demo?"No search report retrieved yet.":"Select a registered website.";paint()}
q("seoMetric").onchange=paint;
form.onsubmit=async e=>{
    e.preventDefault();if(!current||current.demo)return;const id=current.id,rev=++revision;
    button.disabled=true;report=null;paint();q("seoStatus").textContent="Retrieving final web search totals, queries and pages...";
    try{const data=await api("/api/sync/seo",{site_id:id,start:form.elements.start.value,end:form.elements.end.value,authorized:form.elements.authorized.checked});if(rev!==revision||current?.id!==id)return;
        report=data.report;paint();q("seoStatus").textContent=report.property+" | "+report.start+" to "+report.end+" | Retrieved "+new Date(data.retrieved).toLocaleString()+(report.totals?"":" | No total row returned.")
    }catch(err){if(rev===revision&&current?.id===id)q("seoStatus").textContent=err.message}
    finally{if(rev===revision)button.disabled=!current||Boolean(current.demo)}
};
document.addEventListener("ztin-sites-updated",reset);reset();
})();
