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
 $("seo-load").disabled=!sites.length;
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
    node("p",x.recommendation));results.append(article);
  }
 }catch(e){if(generation===seoGeneration)$("seo-status").textContent=e.message;}
 finally{if(generation===seoGeneration)button.disabled=false;}
});

refresh();
