"use strict";
const $=id=>document.getElementById(id);
const node=(tag,text,cls)=>{const el=document.createElement(tag);el.textContent=text??"";if(cls)el.className=cls;return el;};
let busy=false, sites=[];
async function req(url,data){const r=await fetch(url,{cache:"no-store",...(data?{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(data)}:{})});const d=await r.json();if(!r.ok)throw Error(typeof d.detail==="string"?d.detail:"Request failed ("+r.status+")");return d;}
const status=t=>{$("status").textContent=t;};
function metricText(m){return m.value+" · "+m.start+" to "+m.end;}
function fillSites(id,preferred){
 const select=$(id),old=preferred??select.value;select.replaceChildren();
 for(const s of sites){const o=node("option",s.name+" — "+s.url);o.value=s.id;select.append(o);}
 if(sites.some(s=>String(s.id)===String(old)))select.value=old;
}
function readiness(){
 const selected=sites.find(s=>String(s.id)===$("site").value);
 $("submit").disabled=busy||!selected?.baseline.length;
 $("import-submit").disabled=busy||!sites.length;
 const baseline=sites.find(s=>String(s.id)===$("baseline-site").value)?.baseline??[];
 const preview=$("baseline-preview");preview.replaceChildren(node("h3","Latest saved observations"));
 if(!baseline.length)preview.append(node("p","No supported baseline saved for this website."));
 for(const m of baseline)preview.append(node("p",m.source+" · "+m.metric+": "+metricText(m)+" · Reference: "+m.evidence));
}
function render(d,preferred){
 sites=d.sites;fillSites("site",preferred);fillSites("baseline-site",preferred);fillSites("seo-site",preferred);$("seo-load").disabled=!sites.length;clearSeo();readiness();
 $("note").textContent=d.measurement_note;
 $("pilots").replaceChildren();
 if(!d.pilots.length)$("pilots").append(node("p","No pilots yet. Register a website and import observed analytics to begin."));
 for(const p of d.pilots){
  const card=node("article","","pilot");card.append(node("h3",p.name),node("p",p.site_name+" — "+p.url),node("p",p.tasks.filter(t=>t.completion).length+"/"+p.tasks.length+" tasks recorded"));
  const table=node("table","","measurement");const head=node("tr");
  for(const h of ["Observed metric","Baseline","Later comparable period","Change"])head.append(node("th",h));
  const thead=node("thead");thead.append(head);table.append(thead);
  const tbody=node("tbody");
  for(const m of p.measurements){const b=m.baseline,f=m.followup,row=node("tr");for(const v of [b.source+" · "+b.metric,metricText(b),f?metricText(f.observation):"Not yet available",f?String(f.delta):"—"])row.append(node("td",v));tbody.append(row);}
  table.append(tbody);const wrap=node("div","","table-wrap");wrap.append(table);card.append(wrap);
  for(const t of p.tasks){
   const item=node("div","","task");item.append(node("strong",t.title),node("p",t.instruction));
   if(t.completion)item.append(node("p","Recorded evidence: "+t.completion.evidence));
   else{const form=node("form","","evidence"),label=node("label","Evidence of completed work"),input=node("input");input.required=true;input.minLength=5;input.maxLength=500;label.append(input);const button=node("button","Record completed task");button.type="submit";form.append(label,button);form.addEventListener("submit",async e=>{e.preventDefault();button.disabled=true;try{await req("/api/organic-pilots/"+p.id+"/tasks/"+t.key+"/complete",{evidence:input.value});await refresh();status("Task evidence recorded.");}catch(err){status(err.message);button.disabled=false;}});item.append(form);}
   card.append(item);
  }
  $("pilots").append(card);
 }
}
async function refresh(preferred){try{render(await req("/api/organic-pilots"),preferred);}catch(e){status(e.message);}}
$("site").addEventListener("change",readiness);
$("baseline-site").addEventListener("change",readiness);
async function onboarding(form, action){
 if(busy)return;busy=true;const button=form.querySelector("button");button.disabled=true;readiness();
 try{const result=await action();form.reset();status(result.message);await refresh(result.site);}
 catch(e){status(e.message);}
 finally{busy=false;button.disabled=false;readiness();}
}
$("register-site").addEventListener("submit",e=>{
 e.preventDefault();if(!$("website-authorized").checked)return;
 onboarding(e.target,async()=>{const s=await req("/api/sites",{name:$("website-name").value,url:$("website-url").value});return {site:s.id,message:"Website registered. Import an observed analytics baseline."};});
});
$("baseline-form").addEventListener("submit",e=>{
 e.preventDefault();if(!$("baseline-confirm").checked)return;
 const site=Number($("baseline-site").value),[source,metric]=$("baseline-metric").value.split("|");
 onboarding(e.target,async()=>{await req("/api/metrics",{site_id:site,source,metric,value:Number($("baseline-value").value),start:$("baseline-start").value,end:$("baseline-end").value,evidence:$("baseline-evidence").value});return {site,message:"Observation saved. You can now create a pilot for this website."};});
});
$("refresh").addEventListener("click",()=>refresh());
$("create").addEventListener("submit",async e=>{e.preventDefault();if(busy)return;busy=true;$("submit").disabled=true;try{await req("/api/organic-pilots",{site_id:Number($("site").value),name:$("name").value,authorized:$("authorized").checked});$("authorized").checked=false;$("name").value="";status("Pilot created. Review the task list.");}catch(err){status(err.message);}finally{busy=false;await refresh();}});

let seoGeneration=0;
function clearSeo(){
 seoGeneration++;$("seo-results").replaceChildren();$("seo-status").textContent="";
 $("seo-load").disabled=!sites.length;clearContent();
}
$("seo-site").addEventListener("change",clearSeo);
$("seo-load").addEventListener("click",async()=>{
 const id=Number($("seo-site").value);if(!id)return;
 const generation=++seoGeneration,button=$("seo-load");
 button.disabled=true;$("seo-results").replaceChildren();$("seo-status").textContent="Reading saved evidence…";
 try{
  const d=await req("/api/organic-pilots/seo/"+id);
  if(generation!==seoGeneration)return;
  const messages={setup_required:"Configure the matching Search Console property first.",no_report:"No saved Search Console report. Retrieve a final search report or schedule synchronization.",detail_unavailable:"The latest report has no saved query/page detail. Retrieve a fresh report."};
  if(d.state!=="ready"){$("seo-status").textContent=messages[d.state]??"No evidence available.";return;}
  const report=d.report,results=$("seo-results");
  $("seo-status").textContent=d.opportunities.length+" review opportunities · "+report.start+" to "+report.end;
  results.append(node("p","Property "+report.property+" · retrieved "+report.retrieved),node("p",d.note));
  if(report.totals)results.append(node("p","Property clicks: "+report.totals.clicks+" · impressions: "+report.totals.impressions+" · CTR: "+(report.totals.ctr===null?"Unavailable":(100*report.totals.ctr).toFixed(2)+"%")));
  if(!d.opportunities.length){results.append(node("p","No rows meet the review criteria (50+ impressions and below-property CTR). This does not establish SEO health."));return;}
  for(const x of d.opportunities){
   const article=node("article","","pilot");
   article.append(node("h3",x.dimension+" · "+x.label),
    node("p",x.impressions+" impressions · "+x.clicks+" clicks · "+(100*x.ctr).toFixed(2)+"% CTR"),
    node("p",x.recommendation));const draft=node("button","Create editorial draft");draft.addEventListener("click",()=>startContent(id,x));article.append(draft);results.append(article);
  }
 }catch(e){if(generation===seoGeneration)$("seo-status").textContent=e.message;}
 finally{if(generation===seoGeneration)button.disabled=false;}
});


let contentSource=null,contentGeneration=0,contentBusy=false;
function clearContent(){
 contentGeneration++;contentSource=null;$("content-form").reset();$("content-form").hidden=true;
 $("content-plans").replaceChildren();$("content-weekly").replaceChildren();$("content-status").textContent="";
 $("content-load").disabled=!sites.length;channelChanged();
}
function channelChanged(){
 const active=$("content-channel").value!=="none";
 const d=$("content-distribution");d.disabled=!active;d.required=active;d.minLength=active?10:0;if(!active)d.value="";
}
$("content-channel").addEventListener("change",channelChanged);
$("content-cancel").addEventListener("click",()=>{contentSource=null;$("content-form").reset();$("content-form").hidden=true;channelChanged();});
function startContent(id,x){
 contentSource={id,key:x.evidence_key};const form=$("content-form");form.reset();form.hidden=false;channelChanged();
 $("content-source").textContent=x.dimension+" · "+x.label+" · "+x.impressions+" impressions. Review intent and accuracy; no inferred query/page relationship.";
 $("content-url").value=x.dimension==="page"?x.label:"";$("content-url").readOnly=x.dimension==="page";
 $("content-notes").value=x.recommendation;
 $("content-title").focus();form.scrollIntoView({block:"nearest"});
}
$("content-form").addEventListener("submit",async e=>{
 e.preventDefault();if(!contentSource||contentBusy||!$("content-authorized").checked)return;
 const source=contentSource,generation=contentGeneration,button=e.target.querySelector("button[type=submit]");
 contentBusy=true;button.disabled=true;
 try{
  await req("/api/content-plans",{site_id:source.id,evidence_key:source.key,target_url:$("content-url").value,title:$("content-title").value,description:$("content-description").value,content_notes:$("content-notes").value,internal_links:$("content-links").value,channel:$("content-channel").value,distribution:$("content-distribution").value,authorized:true});
  if(generation!==contentGeneration)return;
  $("content-cancel").click();$("content-status").textContent="Draft saved for human review.";await refreshContent();
 }catch(e){if(generation===contentGeneration)$("content-status").textContent=e.message;}
 finally{contentBusy=false;button.disabled=false;}
});
const channels={none:"None",owned_social:"Owned social",opt_in_email:"Opt-in email",earned_referral:"Earned referral"};
async function refreshContent(){
 const id=Number($("seo-site").value);if(!id)return;
 const generation=++contentGeneration,button=$("content-load");button.disabled=true;
 try{
  const data=await req("/api/content-plans/"+id);if(generation!==contentGeneration)return;
  const weekly=$("content-weekly");weekly.replaceChildren(node("h3","Weekly Search Console comparison"));
  const w=data.weekly;weekly.append(node("p",w.note));
  if(w.state==="ready")weekly.append(node("p",w.previous.start+" to "+w.previous.end+": "+w.previous.clicks+" clicks / "+w.previous.impressions+" impressions"),node("p",w.latest.start+" to "+w.latest.end+": "+w.latest.clicks+" clicks / "+w.latest.impressions+" impressions"),node("p","Change: "+w.clicks_delta+" clicks · "+w.impressions_delta+" impressions"));
  else weekly.append(node("p","Two consecutive seven-day reports are not available."));
  const plans=$("content-plans");plans.replaceChildren();
  if(!data.plans.length)plans.append(node("p","No editorial drafts for this website."));
  for(const p of data.plans){
   const v=p.payload,card=node("article","","pilot");
   card.append(node("h3",v.title),node("p",p.state+" · "+v.target_url),node("p","Evidence: "+v.opportunity.dimension+" · "+v.opportunity.label+" · "+v.report.start+" to "+v.report.end),
    node("p","Meta description: "+v.description),node("p","Content notes: "+v.content_notes),node("p","Internal links: "+v.internal_links),node("p","Distribution: "+channels[v.channel]+" "+v.distribution));
   if(p.state==="draft"||p.state==="approved"){
    const form=node("form","","task"),label=node("label",""),confirm=node("input");confirm.type="checkbox";confirm.required=true;
    label.append(confirm,document.createTextNode(p.state==="draft"?" I reviewed the exact content and authorized distribution plan.":" I confirm the approved work was completed manually."));
    if(p.state==="approved"){
     const evidence=node("textarea");evidence.required=true;evidence.minLength=10;evidence.maxLength=1000;evidence.placeholder="Published page revision / manual distribution evidence";evidence.setAttribute("aria-label","Manual completion evidence");form.append(evidence);
     const done=node("button","Record manual completion");done.type="submit";form.append(label,done);
     form.addEventListener("submit",async e=>{e.preventDefault();await contentAction(generation,done,"/api/content-plans/"+p.id+"/complete",{expected_hash:p.payload_hash,evidence:evidence.value,authorized:confirm.checked});});
    }else{
     const approve=node("button","Approve for manual work"),reject=node("button","Reject draft");approve.type=reject.type="submit";approve.value="approved";reject.value="rejected";form.append(label,approve,reject);
     form.addEventListener("submit",async e=>{e.preventDefault();const chosen=e.submitter??approve;await contentAction(generation,chosen,"/api/content-plans/"+p.id+"/review",{expected_hash:p.payload_hash,decision:chosen.value,authorized:confirm.checked});});
    }
    card.append(form);
   }
   if(p.completion_evidence)card.append(node("p","Operator-recorded evidence: "+p.completion_evidence));
   plans.append(card);
  }
 }catch(e){if(generation===contentGeneration)$("content-status").textContent=e.message;}
 finally{if(generation===contentGeneration)button.disabled=false;}
}
async function contentAction(generation,button,url,payload){
 if(contentBusy)return;contentBusy=true;button.disabled=true;
 try{await req(url,payload);if(generation===contentGeneration){$("content-status").textContent="Review record saved. No external action was sent.";await refreshContent();}}
 catch(e){if(generation===contentGeneration)$("content-status").textContent=e.message;}
 finally{contentBusy=false;button.disabled=false;}
}
$("content-load").addEventListener("click",refreshContent);
refresh();
