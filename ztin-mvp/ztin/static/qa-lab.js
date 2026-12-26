"use strict";
(() => {
  const el = id => document.getElementById(id);
  const consent = el("consent"), run = el("run"), result = el("result");
  let configuration = null, used = false;
  consent.addEventListener("change", () => { run.disabled = !configuration || !consent.checked || used; });
  async function request(path, options) {
    const response = await fetch(path, {cache:"no-store", ...options});
    const value = await response.json();
    if (!response.ok) throw new Error(typeof value.detail === "string" ? value.detail : "QA request failed.");
    return value;
  }
  run.addEventListener("click", async () => {
    if (!configuration || !consent.checked || used) return;
    used = true; run.disabled = true; consent.disabled = true;
    result.textContent = "Requesting authorization...";
    try {
      const approved = await request("/api/qa-analytics/authorize", {
        method:"POST", headers:{"Content-Type":"application/json"},
        body:JSON.stringify({authorized:true, property_id:configuration.property_id, measurement_id:configuration.measurement_id})
      });
      if (!approved.enabled || approved.property_id !== configuration.property_id ||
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
        gtag("event", "ztin_qa_check", {send_to:id, debug_mode:true, qa_scope:"local_test",
          event_callback:() => {callback = true; result.textContent = "Tag callback returned. Check DebugView to verify receipt.";}, event_timeout:10000});
        result.textContent = "One debug event requested. Check DebugView; receipt is not yet verified.";
        setTimeout(() => {if (!callback) result.textContent = "No callback received; check DebugView and browser network settings.";}, 12000);
      };
      document.head.appendChild(script);
    } catch (error) {result.textContent = error.message + " Reload to retry after reviewing the issue.";}
  });
  request("/api/qa-analytics/status").then(data => {
    if (!data.enabled) {el("config").textContent = data.reason; return;}
    configuration = data;
    el("property").textContent = data.property_id;
    el("measurement").textContent = data.measurement_id;
    el("config").textContent = "Dedicated destination configured. Confirm the property before sending.";
    consent.disabled = false;
  }).catch(error => {el("config").textContent = error.message;});
})();
