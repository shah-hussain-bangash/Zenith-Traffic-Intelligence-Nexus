"use strict";
const $=id=>document.getElementById(id), fmt=new Intl.NumberFormat();
const labels={decline:"Click decline",opportunity:"SEO opportunity",evidence_needed:"Evidence needed",monitor:"Monitor"};
const states={setup_required:"Set up",missing:"Missing",limited:"Limited",incomplete:"Incomplete"};
let sites=[], page=0;
function cell(row,value){const td=document.createElement("td");td.textContent=value;row.append(td);return td;}
function value(obs,key){return obs.state==="ready"?fmt.format(obs.values[key]):states[obs.state]||"Unavailable";}
function delta(v){return v===null?"—":(v>0?"+":"")+fmt.format(v);}
function pair(provider,key){return value(provider.previous,key)+" → "+value(provider.current,key);}
function evidenceMatch(s,f){
  if(f==="both")return s.search_direction!=="unavailable"&&s.ga4_direction!=="unavailable";
  if(f==="search-missing")return s.search_direction==="unavailable";
  if(f==="ga4-missing")return s.ga4_direction==="unavailable";
  if(f==="traffic")return s.weekly_review?.traffic_state==="review";
  if(f==="seo")return (s.weekly_review?.seo_count||0)>0;
  return true;
}
function sortValue(s,key){
  if(key==="clicks")return s.search.current.values?.clicks??null;
  if(key==="sessions")return s.ga4.current.values?.sessions??null;
  if(key==="click-change")return s.search.delta?.clicks??null;
  if(key==="session-change")return s.ga4.delta?.sessions??null;
  return null;
}
function sortRows(rows,key){
  if(!key)return rows;
  return rows.sort((a,b)=>{
    if(key==="name")return a.name.localeCompare(b.name)||a.id-b.id;
    const x=sortValue(a,key),y=sortValue(b,key);
    if(x===null&&y!==null)return 1;if(y===null&&x!==null)return -1;
    return (x===null?0:(key.endsWith("-change")?x-y:y-x))||a.name.localeCompare(b.name)||a.id-b.id;
  });
}
function showComparisons(c){
  $("comparison-grid").replaceChildren();
  for(const [key,label] of [["search","Search Console clicks"],["ga4","GA4 sessions"]]){
    const panel=document.createElement("article"),title=document.createElement("h3");title.textContent=label;panel.append(title);
    const metrics=document.createElement("div");metrics.className="comparison-metrics";
    for(const [k,l] of [["paired","Comparable"],["increased","Increased"],["decreased","Decreased"],["unchanged","Unchanged"],["unavailable","Unavailable"]]){
      const box=document.createElement("div"),n=document.createElement("strong"),caption=document.createElement("span");
      n.textContent=fmt.format(c[key][k]);caption.textContent=l;box.append(n,caption);metrics.append(box);
    }
    panel.append(metrics);const note=document.createElement("p"),s=c[key].current_states;note.className="hint";
    note.textContent="Current coverage: "+Object.entries(s).map(([k,n])=>(states[k]||"Ready")+" "+fmt.format(n)).join(" · ");panel.append(note);$("comparison-grid").append(panel);
  }
  $("paired-status").textContent=fmt.format(c.both_paired)+" website(s) have comparable evidence from both providers.";
}
function render(){
  const q=$("search").value.trim().toLowerCase(), f=$("filter").value;
  const filtered=sortRows(sites.filter(s=>(!f||s.priority===f)&&(!q||(s.name+" "+s.url).toLowerCase().includes(q))&&evidenceMatch(s,$("evidence-filter").value)),$("sort").value);
  const pages=Math.max(1,Math.ceil(filtered.length/25));page=Math.min(Math.max(0,page),pages-1);
  $("rows").replaceChildren();
  for(const s of filtered.slice(page*25,page*25+25)){
    const row=document.createElement("tr"), name=cell(row,s.name), url=document.createElement("small");
    url.textContent=s.url;name.append(url);
    const tag=document.createElement("span");tag.className="tag "+(s.priority==="decline"||s.priority==="evidence_needed"?"warn":s.priority==="opportunity"?"good":"");tag.textContent=labels[s.priority];cell(row,"").append(tag);
    cell(row,pair(s.search,"clicks"));cell(row,delta(s.search.delta===null?null:s.search.delta.clicks));
    cell(row,value(s.search.current,"impressions"));cell(row,pair(s.ga4,"sessions"));cell(row,delta(s.ga4.delta?.sessions??null));
    cell(row,s.weekly_review?.seo_count==null?"Unavailable":fmt.format(s.weekly_review.seo_count));cell(row,s.weekly_review?({review:"Review suggested",no_flags:"No flags",missing_evidence:"Missing evidence"}[s.weekly_review.traffic_state]):"Weekly only");
    cell(row,s.seo_opportunities===null?"Unavailable":fmt.format(s.seo_opportunities));
    cell(row,[s.editorial.draft,s.editorial.approved,s.editorial.recorded].map(n=>fmt.format(n)).join(" / "));
    cell(row,fmt.format(s.pilots));$("rows").append(row);
  }
  $("empty").hidden=filtered.length!==0;$("page").textContent=filtered.length?((page*25+1)+"–"+Math.min(filtered.length,(page+1)*25)+" of "+filtered.length):"0 websites";
  $("prev").disabled=page===0;$("next").disabled=page>=pages-1;
}
async function load(){
  $("refresh").disabled=true;$("data").hidden=true;$("status").textContent="Loading archived report…";$("range").textContent="";
  try{
    const response=await fetch("/api/growth-command?"+new URLSearchParams({end:$("end").value,days:$("days").value}),{cache:"no-store"});
    if(response.status===401){location.assign("/login?next=growth-command");return;}
    if(!response.ok)throw Error("Unable to load comparison ("+response.status+").");
    const result=await response.json(), sum=result.summary;
    $("range").textContent=result.period.start+" to "+result.period.end+" · Previous: "+result.period.previous_start+" to "+result.period.previous_end;
    for(const k of ["websites","search_ready","ga4_ready","declining"])$(k.replaceAll("_","-")).textContent=fmt.format(sum[k]);
    showComparisons(sum.comparisons);$("weekly-status").textContent=sum.weekly_seo_sites===null?"Weekly reviews require a seven-day report.":fmt.format(sum.weekly_seo_sites)+" website(s) with SEO recommendations · "+fmt.format(sum.weekly_traffic_review_sites)+" website(s) flagged for traffic review.";
    $("weekly-link").href="/growth-intelligence?end="+encodeURIComponent(result.period.end);
    $("work-counts").replaceChildren();
    for(const [k,l] of [["drafts","Draft plans"],["approved","Approved plans"],["recorded","Recorded completions"],["pilots","Organic pilots"]]){
      const box=document.createElement("div"), n=document.createElement("strong"), label=document.createElement("span");
      n.textContent=fmt.format(sum[k]);label.textContent=l;box.append(n,label);$("work-counts").append(box);
    }
    sites=result.sites;page=0;render();$("data").hidden=false;$("status").textContent=sites.length?"Archived evidence loaded.":"No registered websites yet. Use the website portfolio to get started.";
  }catch(e){$("status").textContent=e.message;}finally{$("refresh").disabled=false;}
}
const now=new Date();$("end").max=new Date(now.getTime()-86400000).toISOString().slice(0,10);$("end").value=new Date(now.getTime()-3*86400000).toISOString().slice(0,10);
$("period").addEventListener("submit",e=>{e.preventDefault();load();});$("search").addEventListener("input",()=>{page=0;render();});$("filter").addEventListener("change",()=>{page=0;render();});$("evidence-filter").addEventListener("change",()=>{page=0;render();});$("sort").addEventListener("change",()=>{page=0;render();});$("prev").addEventListener("click",()=>{page--;render();});$("next").addEventListener("click",()=>{page++;render();});load();
