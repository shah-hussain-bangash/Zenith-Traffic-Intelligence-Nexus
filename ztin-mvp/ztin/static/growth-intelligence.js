"use strict";
const $=id=>document.getElementById(id),fmt=new Intl.NumberFormat();
const labels={decline:"Click decline",opportunity:"Query opportunity",setup:"Setup",evidence:"Missing evidence",monitor:"Monitor"};
const reviewLabels={review:"Review suggested",no_flags:"No flags",missing_evidence:"Missing evidence"};
const flagLabels={session_spike:"Session spike",search_clicks_not_increasing:"Search clicks not increasing",zero_search_clicks:"Zero observed search clicks"};
let rows=[],page=0,reportEnd="",detailGeneration=0,recommendationReport=null;
function cell(tr,value){const td=document.createElement("td");td.textContent=value;tr.append(td);return td;}
function number(n){return n===null||n===undefined?"—":fmt.format(n);}
function change(n){return n===null?"—":(n>0?"+":"")+fmt.format(n);}
function percent(n){return n===null||n===undefined?"—":(n*100).toFixed(2)+"%";}
function metric(observation,key){return observation.state==="ready"?number(observation.values[key]):observation.state.replaceAll("_"," ");}
function showQueue(){
 const q=$("search").value.trim().toLowerCase(),filter=$("filter").value;
 const filtered=rows.filter(r=>(!filter||r.priority===filter)&&(!q||(r.name+" "+r.url).toLowerCase().includes(q)));
 const pages=Math.max(1,Math.ceil(filtered.length/25));page=Math.max(0,Math.min(page,pages-1));$("queue").replaceChildren();
 for(const r of filtered.slice(page*25,page*25+25)){
  const tr=document.createElement("tr");const name=cell(tr,r.name),domain=document.createElement("small");domain.textContent=r.url;name.append(domain);
  cell(tr,labels[r.priority]);cell(tr,r.evidence_score+"%");cell(tr,metric(r.current,"clicks"));cell(tr,change(r.click_change));cell(tr,metric(r.ga4,"sessions"));
  const review=r.traffic_review;cell(tr,reviewLabels[review.state]+(review.flags.length?" · "+review.flags.map(f=>flagLabels[f]).join("; "):""));
  cell(tr,r.seo_recommendation_state==="ready"?number(r.seo_recommendation_count):"Missing evidence");cell(tr,r.action);
  const b=document.createElement("button");b.type="button";b.textContent="View evidence";b.addEventListener("click",()=>loadDetails(r));cell(tr,"").append(b);$("queue").append(tr);
 }
 $("empty").hidden=filtered.length>0;$("page").textContent=filtered.length?((page*25+1)+"–"+Math.min(filtered.length,(page+1)*25)+" of "+filtered.length):"0 websites";$("prev").disabled=page===0;$("next").disabled=page>=pages-1;
}
async function get(url){const r=await fetch(url,{cache:"no-store"});if(r.status===401){location.assign("/login?next=growth-intelligence");throw Error("Sign in required.");}if(!r.ok)throw Error("Report unavailable ("+r.status+").");return r.json();}
async function load(){
 $("load").disabled=true;$("report").hidden=true;$("status").textContent="Loading weekly report…";$("period-label").textContent="";detailGeneration++;$("detail").hidden=true;$("detail-title").textContent="Keyword performance";$("detail-status").textContent="Select a website from the queue.";
 try{
  const d=await get("/api/growth-intelligence?"+new URLSearchParams({end:$("end").value}));const p=d.period,s=d.summary;reportEnd=p.end;rows=d.sites;page=0;
  $("period-label").textContent=p.start+" – "+p.end+" · Previous: "+p.previous_start+" – "+p.previous_end;
  for(const [id,n] of [["count",s.websites],["complete",s.complete_evidence],["decline",s.priorities.decline],["opportunity",s.priorities.opportunity]])$(id).textContent=number(n);
  showQueue();$("report").hidden=false;$("status").textContent=rows.length?"Weekly evidence loaded. "+number(s.traffic_review_count)+" site(s) flagged for traffic review. "+number(s.seo_recommendation_count)+" SEO review recommendations.":"No registered websites. Add authorized websites in the portfolio.";
 }catch(e){$("status").textContent=e.message;}finally{$("load").disabled=false;}
}
function showRecommendations(){
 if(!recommendationReport)return;
 const priority=$("recommendation-filter").value,dimension=$("recommendation-dimension").value;
 const items=recommendationReport.items.filter(r=>(!priority||r.priority===priority)&&(!dimension||r.dimension===dimension));
 $("recommendations").replaceChildren();
 $("recommendation-status").textContent=recommendationReport.state!=="ready"?"Current matched SEO detail unavailable.":items.length+" of "+recommendationReport.items.length+" review recommendations.";
 $("recommendation-note").textContent=recommendationReport.note;
 for(const r of items){const tr=document.createElement("tr");cell(tr,r.priority);cell(tr,r.dimension+" · "+r.label);cell(tr,number(r.current.clicks)+" (change "+change(r.click_change)+")");cell(tr,number(r.current.impressions));cell(tr,percent(r.current.ctr));cell(tr,number(r.current.position));cell(tr,r.reason+" "+r.action);$("recommendations").append(tr);}
}
async function loadDetails(row){
 const generation=++detailGeneration;$("detail-title").textContent="Keyword performance · "+row.name;$("detail-status").textContent="Loading query detail…";$("detail").hidden=true;
 try{
  const d=await get("/api/growth-intelligence/site/"+row.id+"?"+new URLSearchParams({end:reportEnd}));if(generation!==detailGeneration)return;
  const s=d.site;$("coverage").textContent="Evidence coverage: "+s.evidence_score+"% · Current query detail: "+(s.detail_retrieved.current||"Unavailable")+" · Previous: "+(s.detail_retrieved.previous||"Unavailable");
  const review=s.traffic_review;$("traffic-review").textContent=reviewLabels[review.state]+" · GA4 sessions: "+number(review.previous_sessions)+" → "+number(review.current_sessions)+" · Search clicks: "+number(review.previous_clicks)+" → "+number(review.current_clicks)+(review.flags.length?" · "+review.flags.map(f=>flagLabels[f]).join("; "):"")+(review.complete?"":" · Incomplete comparison evidence");$("traffic-note").textContent=review.note;
  recommendationReport=s.seo_recommendations;$("recommendation-filter").value="";$("recommendation-dimension").value="";showRecommendations();
  $("keywords").replaceChildren();for(const r of s.keywords){const tr=document.createElement("tr"),a=r.current,b=r.previous;cell(tr,r.keyword);cell(tr,number(a?.clicks));cell(tr,number(b?.clicks));cell(tr,change(r.click_change));cell(tr,number(a?.impressions));cell(tr,percent(a?.ctr));cell(tr,percent(b?.ctr));cell(tr,change(r.position_improvement));cell(tr,r.recommendation||"—");$("keywords").append(tr);}
  $("detail").hidden=false;$("detail-status").textContent=s.keywords.length?s.keywords.length+" observed distinct queries in the bounded samples.":"No query rows available for these periods.";
  $("detail-title").scrollIntoView({block:"start"});
 }catch(e){if(generation===detailGeneration)$("detail-status").textContent=e.message;}
}
$("recommendation-filter").addEventListener("change",showRecommendations);$("recommendation-dimension").addEventListener("change",showRecommendations);
const now=Date.now();$("end").max=new Date(now-86400000).toISOString().slice(0,10);$("end").value=new Date(now-3*86400000).toISOString().slice(0,10);
const requestedEnd=new URLSearchParams(location.search).get("end");if(requestedEnd&&/^\d{4}-\d{2}-\d{2}$/.test(requestedEnd)&&requestedEnd<=$("end").max&&requestedEnd>="2001-01-14"){$("end").value=requestedEnd;if(!$("end").value)$("end").value=new Date(now-3*86400000).toISOString().slice(0,10);}
$("period").addEventListener("submit",e=>{e.preventDefault();load();});$("search").addEventListener("input",()=>{page=0;showQueue();});$("filter").addEventListener("change",()=>{page=0;showQueue();});$("prev").addEventListener("click",()=>{page--;showQueue();});$("next").addEventListener("click",()=>{page++;showQueue();});load();
