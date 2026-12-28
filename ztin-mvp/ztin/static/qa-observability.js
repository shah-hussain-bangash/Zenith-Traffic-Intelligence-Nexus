"use strict";
(() => {
  const el=id=>document.getElementById(id);
  const node=(tag,text,cls)=>{const n=document.createElement(tag);if(text!==undefined)n.textContent=text;if(cls)n.className=cls;return n;};
  const label=value=>value==null?"—":String(value).replaceAll("_"," ");
  const utc=value=>value==null?"—":new Date(value*1000).toISOString().replace("T"," ").slice(0,19);
  const ms=value=>value==null?"—":Math.round(value).toLocaleString()+" ms";
  const count=value=>value==null?"—":Number(value).toLocaleString();
  const tag=value=>node("span",label(value),"tag "+(["passed","observed","completed","read_succeeded"].includes(value)?"good":
    ["not_observed","duplicate_observed","blocked","exhausted","expired","browser_error","interrupted","failed","read_error","http_rejected","validation_failed"].includes(value)?"warn":""));
  function table(id,rows,columns,render){
    const b=el(id);b.replaceChildren();
    if(!rows.length){const tr=node("tr"),td=node("td","No records in this period.","empty");td.colSpan=columns;tr.append(td);b.append(tr);return;}
    rows.forEach(row=>{const tr=node("tr");render(row).forEach(value=>{const td=node("td");if(value instanceof Node)td.append(value);else td.textContent=value;tr.append(td);});b.append(tr);});
  }
  function counts(id,data){
    const target=el(id);target.replaceChildren();
    if(!Object.keys(data).length)target.append(node("p","No records in this period.","empty"));
    Object.entries(data).sort((a,b)=>b[1]-a[1]||a[0].localeCompare(b[0])).forEach(([key,n])=>{
      const row=node("div",undefined,"count");row.append(node("span",label(key)),node("strong",count(n)));target.append(row);
    });
  }
  function detailsNote(id,shown,total,note=""){el(id).textContent="Showing "+shown+" of "+total+" records in this period. "+note;}
  function render(d){
    const s=d.summary,c=d.connection,r=d.receipt_states;
    el("attempts").textContent=count(s.attempts);el("rate").textContent=s.pass_rate==null?"—":s.pass_rate+"%";
    el("outcomes").textContent=s.passed+" passed · "+s.failed+" failed · "+s.running+" running";
    el("duration").textContent=ms(s.average_ms);
    el("receipts").textContent=count((r.observed||0)+(r.duplicate_observed||0));
    el("receiptSub").textContent=(r.observed||0)+" single · "+(r.duplicate_observed||0)+" duplicate";
    const trend=el("trend");trend.replaceChildren();
    const max=Math.max(1,...d.daily.map(x=>x.attempts));
    d.daily.forEach(x=>{
      const row=node("div",undefined,"trend-row"),track=node("div",undefined,"track");
      track.setAttribute("aria-label",x.passed+" passed, "+x.failed+" failed, "+x.running+" running");
      [["pass",x.passed],["fail",x.failed],["running",x.running]].forEach(([cls,n])=>{const bar=node("span",undefined,"bar "+cls);bar.style.width=(100*n/max)+"%";track.append(bar);});
      row.append(node("span",x.day),track,node("span",x.attempts+" tests · "+ms(x.average_ms),"trend-count"));trend.append(row);
    });
    const health=el("health");health.className="health "+(c.health==="read_succeeded"?"good":c.health==="read_error"?"warn":"");health.textContent=label(c.health);
    const conn=el("connection");conn.replaceChildren();
    [["QA property",c.property_id||"Not configured"],["Measurement ID",c.measurement_id||"—"],["Read-only OAuth",c.oauth_configured?"Configured":"Not configured"],["Auto reconciliation",c.auto_enabled?"Enabled":"Disabled"],["Summary telemetry",c.summary_enabled?"Enabled":"Disabled"],["Browser QA",c.browser_enabled?"Enabled":"Disabled"],["Scheduler",c.scheduler_enabled?"Enabled":"Disabled"],["Last lookup",utc(c.last_check_at)],["Lookup outcome",label(c.last_check_state)]].forEach(([k,v])=>conn.append(node("dt",k),node("dd",v)));
    counts("receiptStates",r);counts("autoStates",d.automatic_states);counts("delivery",d.delivery_states);counts("schedules",d.schedule_states);
    const alerts=el("alerts");alerts.replaceChildren();
    if(!d.alerts.length)alerts.append(node("p","No alerts in the selected evidence.","empty"));
    d.alerts.forEach(a=>alerts.append(node("p",a.count+" · "+a.message,"notice "+a.level)));
    table("viewports",d.viewports,5,x=>[label(x.viewport),count(x.attempts),count(x.passed),count(x.failed),ms(x.average_ms)]);
    table("reports",d.reports,7,x=>["#"+x.schedule_id,tag(x.delivery_state),x.report_ref||"Legacy / absent",
      x.receipt_kind==="legacy_aggregate_only"?"Aggregate only":x.receipt_kind==="not_submitted"?"Not submitted":node("span",label(x.verification_state||"unchecked")+(x.observed_count==null?"":" · "+x.observed_count)),
      label(x.auto_state||"not started")+" · "+x.auto_attempts+"/"+d.auto_attempt_limit,utc(x.verified_at),
      d.connection.auto_enabled&&(!x.auto_state||x.auto_state==="waiting"||x.auto_state==="checking")?utc(x.auto_next_at):"—"]);
    table("checks",d.receipt_checks,5,x=>["#"+x.schedule_id,utc(x.started),label(x.mode),tag(x.state),count(x.observed_count)]);
    table("sessions",d.sessions,6,x=>["#"+x.id,utc(x.started),label(x.viewport),x.schedule_id?"#"+x.schedule_id:"Manual",tag(x.state),ms(x.elapsed_ms)]);
    detailsNote("reportsNote",d.reports.length,d.detail_totals.reports,"Delivery acceptance is not receipt confirmation.");
    detailsNote("checksNote",d.receipt_checks.length,d.detail_totals.receipt_checks,d.history_note);
    detailsNote("sessionsNote",d.sessions.length,d.detail_totals.sessions);
    el("status").textContent="Snapshot "+utc(d.generated_at)+" UTC · "+d.period.days+" calendar day(s).";
    el("data").hidden=false;
  }
  let busy=false;
  async function refresh(){
    if(busy)return;
    busy=true;const days=el("days").value;el("refresh").disabled=true;el("days").disabled=true;el("export").setAttribute("aria-disabled","true");el("status").textContent="Refreshing local evidence…";
    try{
      const response=await fetch("/api/browser-qa/observability?days="+encodeURIComponent(days),{cache:"no-store",credentials:"same-origin"});
      if(response.status===401)throw new Error("Sign in from the local portal, then reload this dashboard.");
      if(!response.ok)throw new Error("Could not load QA evidence ("+response.status+").");
      render(await response.json());
      el("export").href="/api/browser-qa/observability/export?days="+encodeURIComponent(days);
      el("export").removeAttribute("aria-disabled");
    }catch(error){el("data").hidden=true;el("status").textContent=error.message;}
    finally{busy=false;el("refresh").disabled=false;el("days").disabled=false;}
  }
  el("export").addEventListener("click",event=>{if(el("export").getAttribute("aria-disabled")==="true")event.preventDefault();});
  el("refresh").addEventListener("click",refresh);el("days").addEventListener("change",refresh);
  // Poll only the local read-only snapshot; no browser tests or analytics requests.
  setInterval(()=>{if(!document.hidden)refresh();},30000);
  refresh();
})();
