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
    sessionEnabled=value.enabled;sessionConsent.disabled=!sessionEnabled||busy;sessionControls();
    if(!sessionEnabled)sessionStatus.textContent="Enable ZTIN_QA_BROWSER_SESSIONS=1 to run local browser QA.";
    const rows=value.sessions.map(item=>{
      const row=document.createElement("p");
      const checks=Object.entries(item.checks||{}).map(([name,ok])=>name+": "+(ok?"pass":"fail")).join(" · ");
      row.textContent=new Date(item.started*1000).toLocaleString()+" — "+item.viewport+" — "+item.state+(item.elapsed_ms==null?"":" — "+item.elapsed_ms+" ms")+(checks?" — "+checks:"");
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
})();

