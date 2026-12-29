"use strict";
(() => {
  const el = id => document.getElementById(id);
  const consent = el("consent"), run = el("run"), result = el("result"), pageViewRun = el("pageViewRun");
  let configuration = null, used = false;
  function controls(){run.disabled = !configuration || !consent.checked || used;pageViewRun.disabled = run.disabled || !configuration?.page_view_enabled;}
  consent.addEventListener("change", controls);
  async function request(path, options) {
    const response = await fetch(path, {cache:"no-store", ...options});
    const value = await response.json();
    if (!response.ok) throw new Error(typeof value.detail === "string" ? value.detail : "QA request failed.");
    return value;
  }
  async function runAnalytics(mode) {
    if (!configuration || !consent.checked || used || (mode === "page_view" && !configuration.page_view_enabled)) return;
    used = true; controls(); consent.disabled = true;
    result.textContent = "Requesting authorization...";
    try {
      const approved = await request("/api/qa-analytics/authorize", {
        method:"POST", headers:{"Content-Type":"application/json"},
        body:JSON.stringify({authorized:true, property_id:configuration.property_id, measurement_id:configuration.measurement_id,mode})
      });
      if (!approved.enabled || approved.mode !== mode || approved.property_id !== configuration.property_id ||
          approved.measurement_id !== configuration.measurement_id || !/^G-[A-Z0-9]{5,20}$/.test(approved.measurement_id)) {
        throw new Error("Unexpected QA configuration.");
      }
      const id = approved.measurement_id;
      window.dataLayer = [];
      const gtag = function(){window.dataLayer.push(arguments);};
      window.gtag = gtag;
      const script = document.createElement("script");
      script.async = true;
      script.src = "https://www.googletagmanager.com/gtag/js?id=" + encodeURIComponent(id);
      script.onerror = () => {result.textContent = "Google tag failed to load; no delivery verified.";};
      script.onload = () => {
        gtag("js", new Date());
        gtag("config", id, {send_page_view:false, debug_mode:true, allow_google_signals:false, allow_ad_personalization_signals:false, cookie_prefix:"ztin_qa"});
        let callback = false;
        gtag("event", mode === "page_view" ? "page_view" : "ztin_qa_check", {send_to:id, debug_mode:true, qa_scope:"local_test",
          event_callback:() => {callback = true; result.textContent = "Tag callback returned. Check DebugView to verify receipt.";}, event_timeout:10000});
        result.textContent = "One debug event requested. Check DebugView; receipt is not yet verified.";
        setTimeout(() => {if (!callback) result.textContent = "No callback received; check DebugView and browser network settings.";}, 12000);
      };
      document.head.appendChild(script);
    } catch (error) {result.textContent = error.message + " Reload to retry after reviewing the issue.";}
  }
  run.addEventListener("click",()=>runAnalytics("diagnostic"));
  pageViewRun.addEventListener("click",()=>runAnalytics("page_view"));
  request("/api/qa-analytics/status").then(data => {
    if (!data.enabled) {el("config").textContent = data.reason; return;}
    configuration = data;
    el("property").textContent = data.property_id;
    el("measurement").textContent = data.measurement_id;
    el("config").textContent = "Dedicated destination configured. Confirm the property before sending.";
    consent.disabled = false; controls();
  }).catch(error => {el("config").textContent = error.message;});
  const sessionConsent=el("sessionConsent"),sessionRun=el("sessionRun"),sessionStatus=el("sessionStatus");
  let sessionEnabled=false, busy=false;
  function sessionControls(){sessionRun.disabled=!sessionEnabled||!sessionConsent.checked||busy;}
  sessionConsent.addEventListener("change",sessionControls);
  async function sessionHistory(){
    const value=await request("/api/browser-qa/sessions");
    el("sessionCooldown").textContent="One session per "+(value.cooldown_seconds/60)+" minutes across the local service. Results are QA evidence, not visitors.";
    sessionEnabled=value.enabled;sessionConsent.disabled=!sessionEnabled||busy;sessionControls();
    if(!sessionEnabled)sessionStatus.textContent="Enable ZTIN_QA_BROWSER_SESSIONS=1 to run local browser QA.";
    const rows=value.sessions.map(item=>{
      const row=document.createElement("p");
      const checks=Object.entries(item.checks||{}).map(([name,ok])=>name+": "+(ok?"pass":"fail")).join(" · ");
      row.textContent=new Date(item.started*1000).toLocaleString()+" — "+item.viewport+" — "+(item.schedule_id?"schedule #"+item.schedule_id:"manual")+" — "+item.state+(item.elapsed_ms==null?"":" — "+item.elapsed_ms+" ms")+(checks?" — "+checks:"");
      return row;
    });
    if(!rows.length){const empty=document.createElement("p");empty.textContent="No local browser sessions recorded.";rows.push(empty);}
    el("sessionHistory").replaceChildren(...rows);
  }
  sessionRun.addEventListener("click",async()=>{
    if(!sessionEnabled||busy||!sessionConsent.checked)return;
    busy=true;sessionControls();sessionConsent.disabled=true;sessionStatus.textContent="Running one local browser fixture...";
    try{
      const result=await request("/api/browser-qa/sessions",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({authorized:true,viewport:el("sessionViewport").value})});
      sessionStatus.textContent="Browser result: "+result.state+". No analytics traffic was sent.";
      await sessionHistory();
    }catch(error){sessionStatus.textContent=error.message;}
    finally{busy=false;sessionConsent.checked=false;sessionConsent.disabled=!sessionEnabled;sessionControls();}
  });
  sessionHistory().then(()=>{if(sessionEnabled)sessionStatus.textContent="Ready for a local synthetic diagnostic.";}).catch(error=>{sessionStatus.textContent=error.message;});
  const scheduleConsent=el("scheduleConsent"),scheduleStart=el("scheduleStart"),scheduleStatus=el("scheduleStatus");
  let scheduleEnabled=false,scheduleBusy=false,hasActive=false,refreshBusy=false,telemetry=null,verificationBusy=false;
  const telemetryConsent=el("telemetryConsent");
  let preview=null,previewBusy=false;
  const campaignInput=()=>({target_attempts:Number(el("scheduleRuns").value),interval_minutes:Number(el("scheduleInterval").value)});
  const key=()=>JSON.stringify(campaignInput());
  function invalidatePreview(){preview=null;scheduleConsent.checked=false;telemetryConsent.checked=false;el("campaignCapacity").textContent="Check capacity before creating a campaign.";scheduleControls();}
  for(const id of ["scheduleRuns","scheduleInterval","campaignName","scheduleViewport"])el(id).addEventListener("input",invalidatePreview);
  el("campaignPreview").addEventListener("click",async()=>{
    if(previewBusy)return;
    const input=campaignInput(),requestKey=key();
    previewBusy=true;el("campaignPreview").disabled=true;preview=null;scheduleConsent.checked=false;telemetryConsent.checked=false;scheduleControls();
    try{
      const result=await request("/api/browser-qa/campaign-preview",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(input)});
      if(requestKey!==key())return;
      preview={key:requestKey,eligible:result.eligible};
      el("campaignCapacity").textContent="Requested: "+result.target_attempts+" · Maximum now: "+result.maximum_now+" · Outside capacity: "+result.unschedulable_attempts+" · Remaining rolling-day budget: "+result.rolling_day_remaining+". "+(result.eligible?"Eligible for scheduling (not a delivery guarantee).":result.reasons.join("; ")+". Choose a smaller target or review the scheduler.");
    }catch(error){el("campaignCapacity").textContent=error.message;}
    finally{previewBusy=false;el("campaignPreview").disabled=false;scheduleControls();}
  });
  function scheduleControls(){
    scheduleConsent.disabled=!scheduleEnabled||scheduleBusy||hasActive||!preview?.eligible||preview.key!==key()||!el("campaignName").value.trim();
    scheduleStart.disabled=scheduleConsent.disabled||!scheduleConsent.checked;
    telemetryConsent.disabled=scheduleConsent.disabled||!telemetry?.enabled;
    if(telemetryConsent.disabled&&!scheduleBusy)telemetryConsent.checked=false;
  }
  scheduleConsent.addEventListener("change",scheduleControls);
  async function refreshSchedules(){
    if(refreshBusy)return;
    refreshBusy=true;
    try{
      const value=await request("/api/browser-qa/schedules");
      scheduleEnabled=value.enabled;
      const previous=telemetry;
      telemetry=value.telemetry;
      if(previous&&(previous.property_id!==telemetry?.property_id||previous.measurement_id!==telemetry?.measurement_id))telemetryConsent.checked=false;
      el("telemetryDestination").textContent=telemetry?.enabled?"Optional QA summary → Property "+telemetry.property_id+" / "+telemetry.measurement_id:"Optional QA summary not configured. Local schedules are still available.";
      el("scheduleInterval").min=value.min_interval_minutes;
      el("scheduleCooldown").textContent=value.min_interval_minutes+"-minute";
      hasActive=value.schedules.some(item=>["scheduled","paused"].includes(item.state));
      scheduleControls();
      const rows=value.schedules.map(item=>{
        const card=document.createElement("div");card.className="schedule-card";
        const heading=document.createElement("strong");
        heading.textContent=(item.campaign_name?item.campaign_name+" · ":"")+"Schedule #"+item.id+" · "+item.viewport+" · "+item.state;
        const summary=document.createElement("p");
        const finished=item.passed+item.failed;
        summary.textContent=item.attempts+"/"+item.max_runs+" attempts · "+item.passed+" passed · "+item.failed+" failed · "+item.running+" running"+
          (finished?" · "+Math.round(item.passed/finished*100)+"% pass rate":"")+
          (item.average_ms==null?"":" · "+Math.round(item.average_ms)+" ms average");
        const timing=document.createElement("p");
        timing.textContent="Every "+Math.max(item.interval_minutes,value.min_interval_minutes)+" min · Expires "+new Date(item.expires*1000).toLocaleString()+
          (item.state==="scheduled"?" · Earliest next "+new Date(item.next_run*1000).toLocaleString():"");
        card.append(heading,summary,timing);
        if(item.telemetry_state){
          const status=document.createElement("p");
          status.textContent="QA summary: "+item.telemetry_state.replaceAll("_"," ")+(item.telemetry_state==="http_accepted"?" (HTTP accepted; confirm event separately in GA4)":"");
          card.append(status);
          if(item.diagnostics){
            const details=document.createElement("p");
            try{
              const d=JSON.parse(item.diagnostics);
              details.textContent=Object.entries(d).map(([k,v])=>k.replaceAll("_"," ")+": "+String(v)).join(" · ");
            }catch{details.textContent="Diagnostic detail unavailable.";}
            if(details.textContent)card.append(details);
          }
          if(item.report_ref){
            const ref=document.createElement("small");ref.textContent="QA report reference: "+item.report_ref;card.append(ref);
          }
          if(item.verification_state){
            const line=document.createElement("p");
            line.textContent="GA4 receipt: "+item.verification_state.replaceAll("_"," ")+(item.observed_count==null?"":" · "+item.observed_count+" event(s)")+
              (item.verified_at==null?"":" · Last check started "+new Date(item.verified_at*1000).toLocaleString())+
              (item.verification_state==="aggregate_observed"?" — legacy aggregate only; individual receipt unproven":"");
            card.append(line);
          }
          if(item.report_ref&&["http_accepted","delivery_unknown"].includes(item.telemetry_state)){
            const auto=document.createElement("p");
            const confirmed=["observed","duplicate_observed"].includes(item.verification_state);
            const status=confirmed?item.verification_state:(!value.auto_reconciliation_enabled?"disabled":(item.auto_state||"waiting"));
            const due=item.auto_next_at??(item.telemetry_attempted+value.auto_initial_delay_seconds);
            auto.textContent="Automatic receipt checks: "+status.replaceAll("_"," ")+" · "+(item.auto_attempts??0)+"/"+value.auto_max_attempts+
              (status==="waiting"?" · Earliest next "+new Date(due*1000).toLocaleString():"")+
              (status==="exhausted"?" — not confirmed within the automatic attempt budget; no event resent.":"")+
              (status==="blocked"?" — review QA destination, OAuth and last receipt status.":"");
            card.append(auto);
          }
          if(["http_accepted","delivery_unknown"].includes(item.telemetry_state)&&!["observed","duplicate_observed"].includes(item.verification_state)){
            const verify=document.createElement("button");verify.type="button";verify.textContent="Verify GA4 receipt";
            verify.disabled=!value.verification_enabled||verificationBusy;
            verify.addEventListener("click",async()=>{
              if(verificationBusy)return;
              verificationBusy=true;verify.disabled=true;
              try{
                const result=await request("/api/browser-qa/schedules/"+item.id+"/verify",{method:"POST"});
                scheduleStatus.textContent="GA4 read-only verification: "+result.state.replaceAll("_"," ")+". No event resent.";
              }catch(error){scheduleStatus.textContent=error.message;}
              finally{verificationBusy=false;await refreshSafe();}
            });
            card.append(verify);
            if(!value.verification_enabled){
              const note=document.createElement("p");note.textContent="Configure dedicated read-only GA4 OAuth to enable receipt checks.";card.append(note);
            }
          }
        }
        const actions=item.state==="scheduled"?["pause","stop"]:item.state==="paused"?["resume","stop"]:[];
        actions.forEach(action=>{
          const button=document.createElement("button");button.type="button";button.textContent=action[0].toUpperCase()+action.slice(1);
          button.disabled=scheduleBusy||(action==="resume"&&!scheduleEnabled);
          button.addEventListener("click",async()=>{
            if(scheduleBusy)return;
            scheduleBusy=true;scheduleControls();button.disabled=true;
            try{
              await request("/api/browser-qa/schedules/"+item.id+"/control",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({action})});
              scheduleStatus.textContent="Schedule updated. Any in-flight run may finish.";
            }catch(error){scheduleStatus.textContent=error.message;}
            finally{scheduleBusy=false;scheduleControls();await refreshSchedules();}
          });
          card.append(button);
        });
        return card;
      });
      if(!rows.length){const empty=document.createElement("p");empty.textContent="No schedules yet.";rows.push(empty);}
      el("scheduleHistory").replaceChildren(...rows);
      if(!scheduleEnabled) scheduleStatus.textContent="Scheduler disabled. Set ZTIN_QA_BROWSER_SESSIONS=1 and ZTIN_QA_BROWSER_SCHEDULER=1.";
      else if(scheduleStatus.textContent==="Checking scheduler configuration...")scheduleStatus.textContent="Ready. Schedules run locally while the service is running.";
      await sessionHistory();
    }finally{refreshBusy=false;}
  }
  const refreshSafe=()=>refreshSchedules().catch(error=>{scheduleStatus.textContent=error.message;});
  el("scheduleRefresh").addEventListener("click",refreshSafe);
  el("scheduleForm").addEventListener("submit",async event=>{
    event.preventDefault();
    if(!scheduleEnabled||scheduleBusy||hasActive||!scheduleConsent.checked||!preview?.eligible||preview.key!==key())return;
    const approved=Boolean(telemetry?.enabled&&telemetryConsent.checked);
    const destination=approved?{report_qa:true,qa_property_id:telemetry.property_id,qa_measurement_id:telemetry.measurement_id}:{};
    scheduleBusy=true;scheduleControls();
    try{
      await request("/api/browser-qa/schedules",{method:"POST",headers:{"Content-Type":"application/json"},
        body:JSON.stringify({authorized:true,viewport:el("scheduleViewport").value,interval_minutes:Number(el("scheduleInterval").value),max_runs:Number(el("scheduleRuns").value),campaign_name:el("campaignName").value.trim(),...destination})});
      scheduleStatus.textContent="Schedule created. The worker will run the first eligible test.";
    }catch(error){scheduleStatus.textContent=error.message;}
    finally{scheduleBusy=false;invalidatePreview();await refreshSafe();}
  });
  refreshSafe();
  setInterval(()=>{if(!document.hidden&&!scheduleBusy)refreshSafe();},15000);
})();

