"use strict";
const $=id=>document.getElementById(id);
let data=null,selection=new Set(),page=0,busy=false,capacity=null,capacitySeq=0;
const text=(tag,value,cls)=>{const x=document.createElement(tag);x.textContent=value;if(cls)x.className=cls;return x;};
const time=v=>v?new Date(v*1000).toLocaleString():"—";
const human=v=>String(v||"—").replaceAll("_"," ");
const tag=(v,cls)=>text("span",human(v),"tag "+(cls||""));
function cell(row,value){const c=document.createElement("td");c.append(value instanceof Node?value:document.createTextNode(String(value??"—")));row.append(c);}
function empty(body,n,msg){const tr=document.createElement("tr"),td=text("td",msg,"empty");td.colSpan=n;tr.append(td);body.append(tr);}
async function req(url,payload){const r=await fetch(url,{cache:"no-store",...(payload===undefined?{}:{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(payload)})});if(!r.ok){const e=await r.json().catch(()=>({}));throw Error(typeof e.detail==="string"?e.detail:"Request failed ("+r.status+")");}return r.json();}
function candidates(){return (data?.items||[]).filter(x=>x.provider===$("provider").value&&x.eligible&&(x.job?.state!=="scheduled"||x.job.expires<=data.generated_at));}
function selected(){ $("selected").textContent=selection.size+" selected";$("create").disabled=busy||!data?.enabled||!selection.size||!$("consent").checked; updateBatch(); }
function choices(){
 const valid=candidates(),ids=new Set(valid.map(x=>x.id));selection=new Set([...selection].filter(id=>ids.has(id)));
 const q=$("find").value.toLowerCase(),items=valid.filter(x=>(x.name+" "+x.url).toLowerCase().includes(q));
 const list=$("sites");list.replaceChildren();
 if(!items.length)list.append(text("p","No eligible websites. Register websites, save matching property references and configure credentials first.","empty"));
 for(const x of items){const l=document.createElement("label");l.className="site-option";const c=document.createElement("input");c.type="checkbox";c.checked=selection.has(x.id);c.disabled=!c.checked&&selection.size>=20;c.addEventListener("change",()=>{if(c.checked&&selection.size<20)selection.add(x.id);else selection.delete(x.id);$("consent").checked=false;choices();});const d=document.createElement("span");d.append(text("strong",x.name),text("small",x.url));l.append(c,d);list.append(l);}
 selected();
}
function directory(){
 if(!data)return;const q=$("search").value.toLowerCase(),provider=$("filterProvider").value,fresh=$("freshness").value;
 const rows=data.items.filter(x=>(!provider||x.provider===provider)&&(!fresh||x.freshness===fresh)&&(x.name+" "+x.url).toLowerCase().includes(q));
 const pages=Math.max(1,Math.ceil(rows.length/25));page=Math.min(page,pages-1);$("pageInfo").textContent="Page "+(page+1)+" of "+pages;
 $("directoryNote").textContent=rows.length+" of "+data.items.length+" website/provider records";$("prev").disabled=page===0;$("next").disabled=page>=pages-1;
 const body=$("directory");body.replaceChildren();if(!rows.length)empty(body,9,"No matching website/provider records.");
 for(const x of rows.slice(page*25,(page+1)*25)){const r=document.createElement("tr"),n=document.createElement("div"),j=x.job;
 n.append(text("strong",x.name,"site-name"),text("small",x.provider+" · "+x.url,"site-url"));cell(r,n);
 cell(r,(x.reference||"No reference")+" · "+(x.legacy?"Legacy enabled":x.eligible?"Eligible":x.configured?"Reference invalid":"Credentials missing"));
 cell(r,j?human(j.state)+" · "+j.cycles_done+"/"+j.max_cycles+" cycles":"None");cell(r,j?human(j.last_status)+" · "+j.tries+"/3 tries":"—");cell(r,j?.state==="scheduled"?time(j.next_run):"—");
 cell(r,x.latest?x.latest.start+" → "+x.latest.end+(x.latest.limited?" (limited)":""):"—");
 const f=document.createElement("div");f.append(tag(x.freshness,x.freshness==="current"?"good":"setup"),text("small","Target "+x.target_start+" → "+x.target_end,"site-url"));cell(r,f);
 const v=x.verification, proof=document.createElement("div");
 if(v){proof.append(tag(v.state,v.state==="matched"?"good":"setup"));
 if(v.attempt)proof.append(text("small","Last scoped attempt: "+human(v.attempt.result)+" · "+time(v.attempt.finished||v.attempt.started),"site-url"));
 if(v.source_retrieved)proof.append(text("small","Saved: "+v.source_retrieved,"site-url"));
 if(v.archive_id)proof.append(text("small","Warehouse #"+v.archive_id,"site-url"));
 for(const m of v.metrics)proof.append(text("small",m.name+": "+(m.source??"—")+" / "+(m.archive??"—"),"site-url"));
 }else proof.append(text("small","Unavailable"));cell(r,proof);
 if(j?.state==="scheduled"){const b=text("button","Stop","secondary");b.addEventListener("click",async()=>{b.disabled=true;try{await req("/api/portfolio-sync/plans/"+j.id+"/stop",{});await refresh();$("action").textContent="Plan stopped.";}catch(e){$("action").textContent=e.message;b.disabled=false;}});cell(r,b);}else cell(r,"—");body.append(r);}
 const h=$("history");h.replaceChildren();if(!data.history.length)empty(h,5,"No recorded attempts.");for(const a of data.history){const r=document.createElement("tr");for(const v of [a.site_name,a.provider,time(a.started),a.period_start+" → "+a.period_end,human(a.result)])cell(r,v);h.append(r);}
}
function updateBatch(){const batch=capacity?.providers[$("provider").value]?.next_batch||[];$("nextBatch").disabled=!capacity?.enabled||!batch.length||busy;}
async function loadCapacity(){
 const seq=++capacitySeq;capacity=null;updateBatch();$("capacityRefresh").disabled=true;
 $("capacityStatus").textContent="Loading portfolio capacity…";
 try{
  const result=await req("/api/portfolio-sync/capacity?days="+encodeURIComponent($("days").value));
  if(seq!==capacitySeq)return;
  capacity=result;const c=result.capacity;
  $("capSites").textContent=result.registered_sites;$("capRemaining").textContent=c.remaining_now;
  $("capDemand").textContent=c.additional_cycles;$("capDays").textContent=c.budget_days_without_retries;
  $("capacityStatus").textContent="Target window "+result.start+" → "+result.end+" · "+result.provider_targets+" website/provider pairs";
  $("capDetail").textContent=c.existing_worker_cycles+" outstanding worker cycles; "+c.attempts_used+" attempts in the past 24 hours; "+c.budget_days_with_max_attempts+" budget days if all outstanding and new cycles use maximum attempts. Access-denied targets need permission review. Existing schedules, retry delays and quotas may prevent completion.";
  const body=$("capacityRows");body.replaceChildren();
  for(const [provider,p] of Object.entries(result.providers)){const v=p.counts,r=document.createElement("tr");
   for(const item of [provider,v.configuration_required,v.legacy_schedule+" / "+v.active,v.access_denied,v.current+" / "+v.limited,v.needs_report,p.batches])cell(r,item);body.append(r);}
  updateBatch();
 }catch(e){if(seq===capacitySeq){$("capacityStatus").textContent=e.message;for(const id of ["capSites","capRemaining","capDemand","capDays"])$(id).textContent="—";$("capacityRows").replaceChildren();$("capDetail").textContent="";}}
 finally{if(seq===capacitySeq)$("capacityRefresh").disabled=false;}
}
$("nextBatch").addEventListener("click",()=>{
 if(!capacity||busy)return;
 const batch=capacity.providers[$("provider").value]?.next_batch||[];
 const available=new Set(candidates().map(x=>x.id));
 selection=new Set(batch.filter(x=>available.has(x.id)).map(x=>x.id));
 $("find").value="";$("cycles").value="1";$("consent").checked=false;choices();
 $("action").textContent=selection.size+" recommended websites selected. Review the selection before authorizing.";
});
$("capacityRefresh").addEventListener("click",loadCapacity);
async function refresh(){ $("refresh").disabled=true;try{data=await req("/api/portfolio-sync");$("eligible").textContent=data.items.filter(x=>x.eligible).length;$("active").textContent=data.items.filter(x=>x.job?.state==="scheduled").length;const current=data.items.filter(x=>x.freshness==="current").length;$("current").textContent=current;$("missing").textContent=data.items.length-current;
 $("config").textContent=data.enabled?"Worker enabled. Select eligible websites and explicitly authorize the plan.":"Worker disabled. Set ZTIN_PORTFOLIO_SYNC=1 in the local environment and recreate the service to enable new plans.";
 $("status").textContent="Local snapshot · "+time(data.generated_at);choices();directory();await loadCapacity();}catch(e){$("status").textContent=e.message;}finally{$("refresh").disabled=false;}}
$("provider").addEventListener("change",()=>{selection.clear();$("consent").checked=false;choices();updateBatch();});$("find").addEventListener("input",choices);$("clear").addEventListener("click",()=>{selection.clear();$("consent").checked=false;choices();});
$("days").addEventListener("change",loadCapacity);
for(const id of ["days","interval","cycles"])$(id).addEventListener("change",()=>{$("consent").checked=false;selected();});
$("consent").addEventListener("change",selected);
$("create").addEventListener("click",async()=>{if(busy||!$("consent").checked||!selection.size)return;busy=true;selected();try{const r=await req("/api/portfolio-sync/plans",{site_ids:[...selection],provider:$("provider").value,interval_hours:Number($("interval").value),days:Number($("days").value),cycles:Number($("cycles").value),authorized:true});selection.clear();$("consent").checked=false;$("action").textContent=r.job_ids.length+" plans scheduled; provider access is not yet verified.";await refresh();}catch(e){$("action").textContent=e.message;}finally{busy=false;selected();}});
for(const id of ["search","filterProvider","freshness"])$(id).addEventListener(id==="search"?"input":"change",()=>{page=0;directory();});
$("prev").addEventListener("click",()=>{page--;directory();});$("next").addEventListener("click",()=>{page++;directory();});$("refresh").addEventListener("click",refresh);refresh();

