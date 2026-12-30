"use strict";
const $=id=>document.getElementById(id),fmt=new Intl.NumberFormat(),limit=25;
let offset=0,total=0,selected=null,today="",generation=0;
function num(v){return v===null||v===undefined?"—":fmt.format(v);}
function textState(s){return s.replaceAll("_"," ");}
function shift(d,days){const t=new Date(d+"T00:00:00Z");if(Number.isNaN(t.getTime()))return "";t.setUTCDate(t.getUTCDate()+days);return t.toISOString().slice(0,10);}
function dates(){const n=Number($("days").value),b=$("baseline").value,s=$("start").value;$("dates").textContent=b&&s?"Baseline "+shift(b,1-n)+" to "+b+" · Campaign "+s+" to "+shift(s,n-1):"";}
async function request(path,body){const opt={cache:"no-store"};if(body!==undefined){opt.method="POST";opt.headers={"Content-Type":"application/json"};opt.body=JSON.stringify(body);}
 const r=await fetch(path,opt);if(r.status===401){location.assign("/login?next=organic-campaigns");throw Error("Sign in required.");}const d=await r.json();if(!r.ok)throw Error(typeof d.detail==="string"?d.detail:"Request could not be completed ("+r.status+").");return d;}
function cell(tr,v){const td=document.createElement("td");td.textContent=v;tr.append(td);return td;}
function outcome(c){const m=c.measurement;return m.state==="ready"?num(m.value)+" · "+(m.target_met?"Target met":"Target not met"):""+textState(m.state);}
async function load(){try{
 const data=await request("/api/organic-campaigns?"+new URLSearchParams({offset,limit}));total=data.total;const old=$("site").value;
 $("site").replaceChildren();for(const s of data.sites){const o=document.createElement("option");o.value=s.id;o.textContent=s.name+" · "+s.url+(s.reference?"":" · mapping required");$("site").append(o);}
 if(data.sites.some(s=>String(s.id)===old))$("site").value=old;
 today=data.today;$("start").min=today;$("baseline").max=shift(today,-1);if(!$("start").value)$("start").value=today;if(!$("baseline").value)$("baseline").value=shift(today,-3);
 $("create-submit").disabled=!data.sites.length;dates();$("rows").replaceChildren();for(const c of data.campaigns){const tr=document.createElement("tr");cell(tr,c.name+" · "+c.site_name);cell(tr,c.start+" to "+c.end);cell(tr,textState(c.state));cell(tr,num(c.baseline_value)+" "+c.metric);cell(tr,num(c.target));cell(tr,outcome(c));cell(tr,num(c.work_count));const b=document.createElement("button");b.type="button";b.textContent="View";b.addEventListener("click",()=>detail(c.id));cell(tr,"").append(b);$("rows").append(tr);}
 $("status").textContent=total?total+" campaign(s).":"No campaigns yet.";$("page").textContent=total?(offset+1)+"–"+Math.min(total,offset+limit)+" of "+total:"0 campaigns";$("prev").disabled=offset===0;$("next").disabled=offset+limit>=total;$("note").textContent=data.note;
 }catch(e){$("status").textContent=e.message;}}
async function detail(id){const g=++generation;selected=null;$("detail").hidden=true;try{const d=await request("/api/organic-campaigns/"+id);if(g!==generation)return;const c=d.campaign;selected=c.id;$("detail-title").textContent=c.name+" · "+c.site_name;$("detail-objective").textContent=c.channel.replaceAll("_"," ")+" · "+c.objective;$("detail-evidence").textContent="Scope: "+c.reference+" · Baseline "+c.baseline_start+" to "+c.baseline_end+" · "+num(c.baseline_value)+" "+c.metric+" · Retrieved "+c.baseline_retrieved;
 $("detail-result").textContent="Outcome: "+outcome(c)+(c.measurement.state==="ready"?" · Change "+num(c.measurement.delta)+" · Retrieved "+c.measurement.retrieved:"")+" · "+d.note;
 $("activate").hidden=c.state!=="draft"||today>c.start||c.measurement.state==="scope_changed";$("cancel").hidden=c.state==="cancelled"||(c.state==="active"&&today>c.end);$("work-form").hidden=c.measurement.state!=="in_progress";$("work").replaceChildren();for(const w of c.work){const li=document.createElement("li");li.textContent=w.created+" · "+w.evidence;$("work").append(li);}$("detail-status").textContent="";$("detail").hidden=false;$("detail").scrollIntoView({block:"start"});}catch(e){if(g===generation)$("status").textContent=e.message;}}
async function decide(action){if(!selected||!window.confirm(action==="activate"?"Confirm this reviewed plan? No traffic or publishing actions will be sent.":"Cancel this campaign?"))return;const id=selected;try{await request("/api/organic-campaigns/"+id+"/decision",{action,confirm:true});await load();await detail(id);}catch(e){$("detail-status").textContent=e.message;}}
let suggestion=null,suggestionSeq=0;
function invalidateSuggestion(){suggestion=null;suggestionSeq++;$("apply-suggestion").disabled=true;$("suggest").disabled=false;$("suggest-status").textContent="";$("suggest-tasks").replaceChildren();}
for(const id of ["site","start","days","baseline","uplift"])$(id).addEventListener("input",invalidateSuggestion);
$("suggest").addEventListener("click",async()=>{
 invalidateSuggestion();const seq=suggestionSeq;
 const uplift=$("uplift").valueAsNumber;
 if(!Number.isInteger(uplift)||uplift<0||uplift>50){$("suggest-status").textContent="Choose an integer goal from 0 to 50 percent.";return;}
 $("suggest").disabled=true;$("suggest-status").textContent="Reading archived evidence…";
 try{
  const d=await request("/api/organic-campaigns/recommendation?"+new URLSearchParams({site_id:$("site").value,start:$("start").value,days:$("days").value,baseline_end:$("baseline").value,uplift:String(uplift)}));
  if(seq!==suggestionSeq)return;
  if(d.state!=="ready"){$("suggest-status").textContent="Suggestion unavailable: "+textState(d.state)+". Synchronize and archive the exact baseline first.";return;}
  suggestion=d;
  $("suggest-status").textContent=textState(d.reason)+" · Baseline: "+num(d.current.clicks)+" clicks / "+num(d.current.impressions)+" impressions"+(d.previous?" · Prior: "+num(d.previous.clicks)+" clicks / "+num(d.previous.impressions)+" impressions":" · Comparison unavailable")+" · Goal: "+num(d.draft.target)+" "+d.draft.metric+(d.zero_baseline?" (zero baseline; review the goal manually)":"")+(d.target_capped?" (maximum permitted target)":"")+(d.overlapping_campaigns?" · "+d.overlapping_campaigns+" overlapping campaign(s); review before saving.":"");
  for(const task of d.checklist){const li=document.createElement("li");li.textContent=task;$("suggest-tasks").append(li);}
  $("apply-suggestion").disabled=false;
 }catch(e){if(seq===suggestionSeq)$("suggest-status").textContent=e.message;}finally{if(seq===suggestionSeq)$("suggest").disabled=false;}
});
$("apply-suggestion").addEventListener("click",()=>{
 if(!suggestion)return;
 for(const k of ["name","channel","metric","target","objective"])$(k).value=suggestion.draft[k];
 $("authorized").checked=false;
 $("suggest-status").textContent="Draft fields filled for review. Verify the goal and overlapping work, then approve and save. Baseline evidence is checked again on save.";
 $("apply-suggestion").disabled=true;
});
$("create").addEventListener("submit",async e=>{e.preventDefault();$("create-submit").disabled=true;try{const d=await request("/api/organic-campaigns",{site_id:Number($("site").value),name:$("name").value,channel:$("channel").value,objective:$("objective").value,metric:$("metric").value,start:$("start").value,days:Number($("days").value),baseline_end:$("baseline").value,target:Number($("target").value),authorized:$("authorized").checked});$("create-status").textContent="Draft saved.";offset=0;await load();await detail(d.id);}catch(e){$("create-status").textContent=e.message;}finally{$("create-submit").disabled=!$("site").options.length;}});
$("work-form").addEventListener("submit",async e=>{e.preventDefault();if(!selected)return;const id=selected;try{await request("/api/organic-campaigns/"+id+"/work",{evidence:$("work-evidence").value});$("work-evidence").value="";await load();await detail(id);}catch(e){$("detail-status").textContent=e.message;}});
$("activate").addEventListener("click",()=>decide("activate"));$("cancel").addEventListener("click",()=>decide("cancel"));
for(const k of ["days","start","baseline"])$(k).addEventListener("change",dates);
$("refresh").addEventListener("click",()=>{invalidateSuggestion();load();});$("prev").addEventListener("click",()=>{offset=Math.max(0,offset-limit);load();});$("next").addEventListener("click",()=>{offset+=limit;load();});load();

