"use strict";
const $=id=>document.getElementById(id);
let token="", rows=[],page=0,importBusy=false;
const labels={reference_needed:"Reference needed",credentials_needed:"Credentials needed",legacy_schedule:"Existing legacy schedule",scheduled:"Scheduled",ready_to_schedule:"Ready to schedule"};
function cell(tr,value){const td=document.createElement("td");td.textContent=value;tr.append(td);return td;}
function toggle(){ $("apply").disabled=!token||!$("authorized").checked||importBusy;$("preview").disabled=importBusy;}
function reset(){token="";$("preview-area").hidden=true;$("authorized").checked=false;toggle();}
async function api(url,options){const r=await fetch(url,{cache:"no-store",...options});if(r.status===401){location.assign("/login?next=portfolio-onboarding");throw Error("Sign in required.");}if(!r.ok){let detail="Request unavailable ("+r.status+").";try{const d=await r.json();if(typeof d.detail==="string")detail=d.detail;}catch{}throw Error(detail);}return r.json();}
function render(){
 const q=$("search").value.trim().toLowerCase(), filtered=rows.filter(r=>(r.name+" "+r.url).toLowerCase().includes(q));const n=Math.max(1,Math.ceil(filtered.length/25));page=Math.min(Math.max(0,page),n-1);$("readiness").replaceChildren();
 for(const r of filtered.slice(page*25,page*25+25)){const tr=document.createElement("tr");cell(tr,r.name+" · "+r.url+" · ID "+r.id);for(const p of [r.ga4,r.search])cell(tr,(p.reference||"—")+" · "+labels[p.state]);for(const p of [r.ga4,r.search])cell(tr,p.weekly_evidence.replaceAll("_"," "));$("readiness").append(tr);}
 $("empty").hidden=filtered.length!==0;$("page").textContent=filtered.length?((page*25+1)+"–"+Math.min(filtered.length,(page+1)*25)+" of "+filtered.length):"0 websites";$("prev").disabled=page===0;$("next").disabled=page>=n-1;
}
async function load(){
 $("refresh").disabled=true;
 try{const d=await api("/api/portfolio-onboarding");rows=d.sites;page=0;for(const k of ["sites","mapped","credentials","weekly"])$(k).textContent=d.summary[k];$("scope").textContent="Exact weekly evidence: "+d.period.start+" – "+d.period.end+" · Worker "+(d.sync_enabled?"enabled":"disabled");render();$("status").textContent=rows.length?"Portfolio readiness loaded.":"No registered websites. Import your first authorized website.";}catch(e){$("status").textContent=e.message;}finally{$("refresh").disabled=false;}
}
async function preview(){
 reset();importBusy=true;toggle();const text=$("csv").value;
 try{const d=await api("/api/portfolio-onboarding/mapping",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({csv_text:text})});if($("csv").value!==text)return;$("preview-rows").replaceChildren();for(const r of d.rows){const tr=document.createElement("tr");cell(tr,r.line);cell(tr,r.url||"—");cell(tr,r.ga4_property||"—");cell(tr,r.search_property||"—");cell(tr,r.status+(r.reason?" · "+r.reason:""));$("preview-rows").append(tr);}$("preview-area").hidden=false;$("import-status").textContent=Object.entries(d.summary).map(([k,v])=>k+": "+v).join(" · ");if(!d.summary.invalid&&!d.summary.conflict)token=d.preview_token;}catch(e){$("import-status").textContent=e.message;}finally{importBusy=false;toggle();}
}
async function apply(){
 if(!token||!$("authorized").checked)return;importBusy=true;toggle();$("csv").disabled=true;$("file").disabled=true;
 try{const d=await api("/api/portfolio-onboarding/mapping",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({csv_text:$("csv").value,confirm:true,authorized:true,preview_token:token})});reset();$("import-status").textContent="Added "+d.added+" websites; filled "+d.filled+" profiles; "+d.unchanged+" unchanged. No provider access verified.";await load();}catch(e){reset();$("import-status").textContent=e.message;}finally{importBusy=false;$("csv").disabled=false;$("file").disabled=false;toggle();}
}
$("file").addEventListener("change",async()=>{const f=$("file").files[0];if(!f)return;reset();if(f.size>300000){$("import-status").textContent="CSV too large.";return;}try{$("csv").value=await f.text();reset();}catch{$("import-status").textContent="Unable to read CSV.";}});$("csv").addEventListener("input",reset);$("authorized").addEventListener("change",toggle);$("preview").addEventListener("click",preview);$("apply").addEventListener("click",apply);$("refresh").addEventListener("click",load);$("search").addEventListener("input",()=>{page=0;render();});$("prev").addEventListener("click",()=>{page--;render();});$("next").addEventListener("click",()=>{page++;render();});load();
