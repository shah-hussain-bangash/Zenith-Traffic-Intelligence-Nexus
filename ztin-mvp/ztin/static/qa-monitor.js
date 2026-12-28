"use strict";
(()=>{
  const el=id=>document.getElementById(id),node=(tag,text,cls)=>{const n=document.createElement(tag);if(text!==undefined)n.textContent=text;if(cls)n.className=cls;return n;};
  const fmt=s=>s==null?"—":String(s).replaceAll("_"," "),when=t=>t==null?"—":new Date(t*1000).toLocaleString(),ms=t=>t==null?"—":Math.round(t).toLocaleString()+" ms";
  const success=new Set(["ok","html_sampled"]),active=new Set(["scheduled","paused"]);
  let data=null,busy=false,selection=new Set();
  function alertFor(r){return r&&r.result!=="running"&&(!success.has(r.result)||r.tls_state!=="verified"||(r.certificate_expires!=null&&r.certificate_expires-data.generated_at<=30*86400));}
  function outline(r){if(!r||r.mode!=="outline")return "Not tested";return [r.desktop,r.mobile].map(x=>!x?"—":x.state==="rendered"?(x.overflow?"overflow":"fits"):fmt(x.state)).join(" / ");}
  function badge(s){return node("span",fmt(s),"tag "+(success.has(s)||s==="completed"?"good":s&&s!=="running"&&s!=="scheduled"&&s!=="paused"?"warn":""));}
  async function request(path,options){const response=await fetch(path,{cache:"no-store",...options});const body=await response.json();if(!response.ok)throw Error(typeof body.detail==="string"?body.detail:"Request failed");return body;}
  function controls(){el("selected").textContent=selection.size+" selected";el("create").disabled=busy||!data?.enabled||!selection.size||!el("consent").checked||(el("mode").value==="outline"&&!data.outline_enabled);}
  function planList(){
    if(!data)return;const list=el("sites"),filter=el("search").value.toLowerCase().trim(),jobs=new Map(data.jobs.map(j=>[j.site_id,j]));list.replaceChildren();
    data.sites.filter(s=>(s.name+" "+s.url).toLowerCase().includes(filter)).forEach(s=>{
      const blocked=!s.allowed||active.has(jobs.get(s.id)?.state);
      const option=node("label",undefined,"site-option"+(blocked?" disabled":"")),check=node("input"),text=node("span");
      check.type="checkbox";check.checked=selection.has(s.id);check.disabled=blocked||(!check.checked&&selection.size>=data.batch_limit);
      text.append(node("strong",s.name),node("small",s.url+(blocked?(s.allowed?" · plan active":" · not allowlisted"):"")));
      check.addEventListener("change",()=>{if(check.checked)selection.add(s.id);else selection.delete(s.id);el("consent").checked=false;planList();controls();});
      option.append(check,text);list.append(option);
    });if(!list.childElementCount)list.append(node("p","No matching registered websites.","empty"));
  }
  function table(id,rows,n,render){const target=el(id);target.replaceChildren();if(!rows.length){const tr=node("tr"),td=node("td","No recorded checks or plans.","empty");td.colSpan=n;tr.append(td);target.append(tr);return;}rows.forEach(row=>{const tr=node("tr");render(row).forEach(value=>{const td=node("td");if(value instanceof Node)td.append(value);else td.textContent=value;tr.append(td);});target.append(tr);});}
  function render(){
    const jobs=new Map(data.jobs.map(j=>[j.site_id,j])),checks=new Map(data.latest.map(k=>[k.site_id,k]));
    selection=new Set([...selection].filter(id=>data.sites.some(s=>s.id===id&&s.allowed)&&!active.has(jobs.get(id)?.state)));
    el("siteCount").textContent=data.sites.length;el("eligible").textContent=data.sites.filter(s=>s.allowed).length+" allowlisted HTTPS roots";
    el("active").textContent=data.jobs.filter(j=>active.has(j.state)).length;el("healthy").textContent=data.latest.filter(x=>success.has(x.result)&&!alertFor(x)).length;
    const alerts=data.latest.filter(alertFor);el("attention").textContent=alerts.length;
    el("config").textContent=data.enabled?"Monitoring enabled. Select eligible sites and explicitly authorize the plan.":"Monitoring disabled. Set ZTIN_WEBSITE_MONITOR=1 in the local configuration and recreate Docker.";
    el("mode").querySelector('option[value="outline"]').disabled=!data.outline_enabled;
    if(!data.outline_enabled&&el("mode").value==="outline")el("mode").value="head";
    planList();controls();
    const list=el("alerts");list.replaceChildren();if(!alerts.length)list.append(node("p","No alerts in recorded latest checks.","empty"));
    alerts.forEach(x=>{const reasons=[];if(!success.has(x.result))reasons.push(fmt(x.result));if(x.tls_state!=="verified")reasons.push("TLS "+fmt(x.tls_state));if(x.certificate_expires!=null&&x.certificate_expires-data.generated_at<=30*86400)reasons.push("certificate expires within 30 days");list.append(node("p",x.site_name+" · "+reasons.join(" · "),"notice"));});
    table("overview",data.sites.filter(s=>jobs.has(s.id)||checks.has(s.id)),10,s=>{
      const j=jobs.get(s.id),r=checks.get(s.id),actions=node("div");
      if(j&&active.has(j.state)){(j.state==="scheduled"?["pause","stop"]:["resume","stop"]).forEach(action=>{const b=node("button",action);b.type="button";b.disabled=busy;b.addEventListener("click",async()=>{await perform(()=>request("/api/website-monitor/schedules/"+j.id+"/control",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({action})}));});actions.append(b);});}
      const exportLink=node("a","Evidence JSON");exportLink.href="/api/website-monitor/export?site_id="+s.id;actions.append(exportLink);
      return [s.name,j?badge(j.state):"—",j?j.attempts+"/"+j.max_runs:"—",j?.state==="scheduled"?when(j.next_run):"—",r?badge(r.result):"—",fmt(r?.status_code),ms(r?.latency_ms),when(r?.certificate_expires),outline(r),actions];
    });
    table("history",data.history,9,r=>[r.site_name,when(r.started),fmt(r.mode),badge(r.result),fmt(r.status_code),ms(r.latency_ms),fmt(r.tls_state),when(r.certificate_expires),outline(r)]);
    el("historyNote").textContent="Showing "+data.history.length+" of "+data.history_total+" checks from the last 30 days (up to "+data.history_limit+"). Local timezone.";
    el("data").hidden=false;
  }
  async function refresh(){if(busy)return;busy=true;el("refresh").disabled=true;controls();try{data=await request("/api/website-monitor");el("status").textContent="Local snapshot "+when(data.generated_at);render();}catch(e){el("status").textContent=e.message;el("data").hidden=true;}finally{busy=false;el("refresh").disabled=false;controls();if(data&&!el("data").hidden)render();}}
  async function perform(action){if(busy)return;busy=true;controls();try{await action();el("consent").checked=false;selection.clear();}catch(e){el("status").textContent=e.message;busy=false;controls();return;}busy=false;await refresh();}
  el("search").addEventListener("input",planList);el("clear").addEventListener("click",()=>{selection.clear();el("consent").checked=false;planList();controls();});el("consent").addEventListener("change",controls);el("mode").addEventListener("change",()=>{el("consent").checked=false;controls();});
  ["interval","attempts"].forEach(id=>el(id).addEventListener("change",()=>{el("consent").checked=false;controls();}));
  el("create").addEventListener("click",()=>perform(()=>request("/api/website-monitor/schedules",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({authorized:el("consent").checked,site_ids:[...selection],mode:el("mode").value,interval_minutes:Number(el("interval").value),attempts:Number(el("attempts").value)})})));
  el("refresh").addEventListener("click",refresh);setInterval(()=>{if(!document.hidden)refresh();},30000);refresh();
})();
