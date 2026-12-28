"use strict";
const $ = id => document.getElementById(id);
let data = null, page = 0, selected = null, preview = null, busy = false;
const pageSize = 25;
const label = x => String(x || "—").replaceAll("_", " ");
const when = x => x ? new Date(typeof x === "number" ? x * 1000 : x).toLocaleString() : "—";
const node = (tag, value, cls) => {
  const el = document.createElement(tag);
  if (value !== undefined) el.textContent = value;
  if (cls) el.className = cls;
  return el;
};
function tag(value, cls) { return node("span", label(value), "tag " + (cls || "")); }
function cell(row, content) {
  const td = node("td");
  td.append(content instanceof Node ? content : document.createTextNode(String(content ?? "—")));
  row.append(td);
}
function empty(target, count, message) {
  const tr = node("tr"), td = node("td", message, "empty"); td.colSpan = count; tr.append(td); target.append(tr);
}
async function request(path, payload) {
  const r = await fetch(path, {cache:"no-store", ...(payload === undefined ? {} : {method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(payload)})});
  if (!r.ok) {
    const e = await r.json().catch(() => ({}));
    throw new Error(typeof e.detail === "string" ? e.detail : "Request failed ("+r.status+")");
  }
  return r.json();
}
function dropdown(id, values) {
  const field = $(id), old = field.value;
  field.replaceChildren(node("option", id === "project" ? "All projects" : "All categories"));
  field.firstChild.value = "";
  for (const v of [...new Set(values)].filter(Boolean).sort()) {
    const o = node("option", v); o.value = v; field.append(o);
  }
  if ([...field.options].some(o => o.value === old)) field.value = old;
}
function directory() {
  if (!data) return;
  const q = $("search").value.trim().toLowerCase();
  const rows = data.sites.filter(s => (!q || [s.name,s.url,s.client,s.project,s.category].some(v => v.toLowerCase().includes(q))) &&
    (!$("project").value || s.project === $("project").value) && (!$("category").value || s.category === $("category").value) &&
    (!$("priority").value || s.priority === $("priority").value));
  const pages = Math.max(1, Math.ceil(rows.length/pageSize)); page = Math.min(page,pages-1);
  const body = $("directory"); body.replaceChildren();
  $("directoryNote").textContent = rows.length+" of "+data.sites.length+" websites · ordered by issue priority";
  $("pageInfo").textContent = "Page "+(page+1)+" of "+pages;
  $("prev").disabled = page===0; $("next").disabled = page>=pages-1;
  if (!rows.length) empty(body,7,"No matching websites. Import a CSV to get started.");
  for (const s of rows.slice(page*pageSize,(page+1)*pageSize)) {
    const tr = node("tr"), name = node("div");
    name.append(node("span",s.name,"site-name"),node("span",s.url,"site-url")); cell(tr,name);
    cell(tr,[s.project,s.category].filter(Boolean).join(" / ") || "Unclassified"); cell(tr,tag(s.priority,s.priority));
    cell(tr,s.latest_check ? label(s.latest_check.result) : s.allowed ? "Not sampled" : "Not allowlisted");
    for (const p of ["GA4","Search Console"]) {
      const state = s.providers[p].state; cell(tr, tag(state,state==="saved_report"?"good": "setup"));
    }
    const button = node("button","View","secondary"); button.addEventListener("click",()=>showDetail(s.id,true)); cell(tr,button); body.append(tr);
  }
}
function showDetail(id, scroll=false) {
  const s = data?.sites.find(x=>x.id===id); if (!s) { $("detail").hidden=true; selected=null; return; }
  selected=id; $("detail").hidden=false; $("detailName").textContent=s.name; $("detailUrl").textContent=s.url;
  $("editProject").value=s.project; $("editCategory").value=s.category; $("detailStatus").textContent="";
  $("siteExport").href="/api/website-portfolio/export?site_id="+id; $("monitorExport").href="/api/website-monitor/export?site_id="+id;
  $("issues").replaceChildren();
  if(!s.alerts.length) $("issues").append(node("p","No outstanding issues in saved evidence.","empty"));
  for(const issue of s.alerts) $("issues").append(node("p",issue.message,"notice "+issue.severity));
  const e=$("evidence"); e.replaceChildren();
  const pair=(k,v)=>e.append(node("dt",k),node("dd",v));
  pair("Client",s.client||"—"); pair("Allowlisted",s.allowed?"Yes":"No"); pair("Latest plan",s.plan?label(s.plan.state):"None");
  const c=s.latest_check; pair("Last sample",when(c?.started)); pair("HTTP",c?.status_code??"—"); pair("Response to headers",c?.latency_ms==null?"—":c.latency_ms+" ms"); pair("TLS",label(c?.tls_state)); pair("Recorded TLS expiry",when(c?.certificate_expires));
  for(const p of ["GA4","Search Console"]) {
    const v=s.providers[p]; pair(p+" reference",v.reference||"Not saved"); pair(p+" credentials",v.credentials_configured?"Configured, not a live probe":"Not configured");
    pair(p+" matching report",when(v.last_matching_report)); pair(p+" last sync",v.sync?.last_status||"None"); pair(p+" sync time",when(v.sync?.last_run));
  }
  if(scroll) $("detail").scrollIntoView({behavior:"smooth"});
}
async function refresh() {
  $("refresh").disabled=true;
  try {
    data=await request("/api/website-portfolio");
    const s=data.summary;
    $("total").textContent=s.total; $("allowlisted").textContent=s.allowlisted+" allowlisted · monitor "+(data.monitor_enabled?"enabled":"disabled");
    $("attention").textContent=s.critical+s.attention; $("critical").textContent=s.critical+" critical · "+s.setup+" setup needed";
    $("sampled").textContent=s.sampled; $("healthy").textContent=s.healthy+" with no outstanding recorded issues";
    $("google").textContent=s.ga4_reports+" / "+s.search_reports; $("googleNote").textContent="GA4 / Search Console sites with matching saved reports";
    dropdown("project",data.sites.map(s=>s.project)); dropdown("category",data.sites.map(s=>s.category));
    directory(); if(selected!==null) showDetail(selected);
    $("status").textContent="Local inventory snapshot · "+when(data.generated_at);
  } catch(e) { $("status").textContent=e.message; } finally { $("refresh").disabled=false; }
}
function invalidate() { preview=null; $("previewArea").hidden=true; $("consent").checked=false; $("commit").disabled=true; $("importStatus").textContent=""; }
$("csv").addEventListener("input",invalidate);
$("file").addEventListener("change",async()=>{
  invalidate(); const f=$("file").files[0]; if(!f)return;
  if(f.size>1000000){$("importStatus").textContent="File is too large. Use CSV batches of at most 500 rows.";return;}
  try {$("csv").value=await f.text();invalidate();}catch(e){$("importStatus").textContent="Unable to read CSV";}
});
$("preview").addEventListener("click",async()=>{
  if(busy)return; busy=true; invalidate(); $("preview").disabled=true;
  const content=$("csv").value;
  try {
    const r=await request("/api/website-portfolio/import",{csv_text:content,confirm:false});
    if(content!==$("csv").value)return;
    preview={content,result:r}; $("previewArea").hidden=false; $("previewRows").replaceChildren();
    for(const x of r.rows) {
      const tr=node("tr");cell(tr,x.line);cell(tr,x.url?x.name+" · "+x.url:"—");cell(tr,[x.project,x.category].filter(Boolean).join(" / ")||"—");
      cell(tr,x.error||tag(x.status,x.status==="new"?"good":x.status==="invalid"?"critical":"setup"));$("previewRows").append(tr);
    }
    $("importStatus").textContent=r.new+" new · "+r.duplicate+" duplicates · "+r.invalid+" invalid";
  }catch(e){$("importStatus").textContent=e.message;}finally{busy=false;$("preview").disabled=false;}
});
$("consent").addEventListener("change",()=>{$("commit").disabled=!preview||!$("consent").checked||preview.result.invalid>0||preview.result.new===0;});
$("commit").addEventListener("click",async()=>{
  if(busy||!preview||!$("consent").checked||preview.content!==$("csv").value)return;
  busy=true;$("commit").disabled=true;$("preview").disabled=true;$("csv").disabled=true;$("file").disabled=true;
  try {const r=await request("/api/website-portfolio/import",{csv_text:preview.content,confirm:true});invalidate();
    $("importStatus").textContent=r.added+" websites added · "+r.duplicate+" duplicates skipped. No checks scheduled.";await refresh();
  }catch(e){invalidate();$("importStatus").textContent=e.message+" · Preview again.";}finally{busy=false;$("preview").disabled=false;$("csv").disabled=false;$("file").disabled=false;}
});
$("save").addEventListener("click",async()=>{
  const id=selected;if(id===null)return;$("save").disabled=true;
  try {await request("/api/website-portfolio/"+id+"/classification",{project:$("editProject").value,category:$("editCategory").value});await refresh();if(selected===id)$("detailStatus").textContent="Labels saved.";}
  catch(e){$("detailStatus").textContent=e.message;}finally{$("save").disabled=false;}
});
for(const id of ["search","project","category","priority"]) $(id).addEventListener(id==="search"?"input":"change",()=>{page=0;directory();});
$("prev").addEventListener("click",()=>{page--;directory();});$("next").addEventListener("click",()=>{page++;directory();});
$("refresh").addEventListener("click",refresh);refresh();
