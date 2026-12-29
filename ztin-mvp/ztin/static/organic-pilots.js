"use strict";
const $=id=>document.getElementById(id);
const node=(tag,text,cls)=>{const el=document.createElement(tag);el.textContent=text??"";if(cls)el.className=cls;return el;};
let busy=false;
async function req(url,data){const r=await fetch(url,{cache:"no-store",...(data?{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(data)}:{})});const d=await r.json();if(!r.ok)throw Error(typeof d.detail==="string"?d.detail:"Request failed ("+r.status+")");return d;}
const status=t=>{$("status").textContent=t;};
function metricText(m){return m.value+" · "+m.start+" to "+m.end;}
function render(d){
 const old=$("site").value;$("site").replaceChildren();
 for(const s of d.sites){const o=node("option",s.name+" — "+s.url);o.value=s.id;$("site").append(o);}
 if(d.sites.some(s=>String(s.id)===old))$("site").value=old;
 $("submit").disabled=busy||!d.sites.length;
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
async function refresh(){try{render(await req("/api/organic-pilots"));}catch(e){status(e.message);}}
$("refresh").addEventListener("click",refresh);
$("create").addEventListener("submit",async e=>{e.preventDefault();if(busy)return;busy=true;$("submit").disabled=true;try{await req("/api/organic-pilots",{site_id:Number($("site").value),name:$("name").value,authorized:$("authorized").checked});$("authorized").checked=false;$("name").value="";status("Pilot created. Review the task list.");}catch(err){status(err.message);}finally{busy=false;await refresh();}});
refresh();
