"use strict";
const $=id=>document.getElementById(id), fmt=new Intl.NumberFormat();
const labels={decline:"Click decline",opportunity:"SEO opportunity",evidence_needed:"Evidence needed",monitor:"Monitor"};
const states={setup_required:"Set up",missing:"Missing",limited:"Limited",incomplete:"Incomplete"};
let sites=[], page=0;
function cell(row,value){const td=document.createElement("td");td.textContent=value;row.append(td);return td;}
function value(obs,key){return obs.state==="ready"?fmt.format(obs.values[key]):states[obs.state]||"Unavailable";}
function delta(v){return v===null?"—":(v>0?"+":"")+fmt.format(v);}
function render(){
  const q=$("search").value.trim().toLowerCase(), f=$("filter").value;
  const filtered=sites.filter(s=>(!f||s.priority===f)&&(!q||(s.name+" "+s.url).toLowerCase().includes(q)));
  const pages=Math.max(1,Math.ceil(filtered.length/25));page=Math.min(Math.max(0,page),pages-1);
  $("rows").replaceChildren();
  for(const s of filtered.slice(page*25,page*25+25)){
    const row=document.createElement("tr"), name=cell(row,s.name), url=document.createElement("small");
    url.textContent=s.url;name.append(url);
    const tag=document.createElement("span");tag.className="tag "+(s.priority==="decline"||s.priority==="evidence_needed"?"warn":s.priority==="opportunity"?"good":"");tag.textContent=labels[s.priority];cell(row,"").append(tag);
    cell(row,value(s.search.current,"clicks"));cell(row,delta(s.search.delta===null?null:s.search.delta.clicks));
    cell(row,value(s.search.current,"impressions"));cell(row,value(s.ga4.current,"sessions"));
    cell(row,s.seo_opportunities===null?"Unavailable":fmt.format(s.seo_opportunities));
    cell(row,[s.editorial.draft,s.editorial.approved,s.editorial.recorded].map(n=>fmt.format(n)).join(" / "));
    cell(row,fmt.format(s.pilots));$("rows").append(row);
  }
  $("empty").hidden=filtered.length!==0;$("page").textContent=filtered.length?((page*25+1)+"–"+Math.min(filtered.length,(page+1)*25)+" of "+filtered.length):"0 websites";
  $("prev").disabled=page===0;$("next").disabled=page>=pages-1;
}
async function load(){
  $("refresh").disabled=true;$("data").hidden=true;$("status").textContent="Loading archived report…";$("range").textContent="";
  try{
    const response=await fetch("/api/growth-command?"+new URLSearchParams({end:$("end").value,days:$("days").value}),{cache:"no-store"});
    if(response.status===401){location.assign("/login?next=growth-command");return;}
    if(!response.ok)throw Error("Unable to load comparison ("+response.status+").");
    const result=await response.json(), sum=result.summary;
    $("range").textContent=result.period.start+" to "+result.period.end+" · Previous: "+result.period.previous_start+" to "+result.period.previous_end;
    for(const k of ["websites","search_ready","ga4_ready","declining"])$(k.replaceAll("_","-")).textContent=fmt.format(sum[k]);
    $("work-counts").replaceChildren();
    for(const [k,l] of [["drafts","Draft plans"],["approved","Approved plans"],["recorded","Recorded completions"],["pilots","Organic pilots"]]){
      const box=document.createElement("div"), n=document.createElement("strong"), label=document.createElement("span");
      n.textContent=fmt.format(sum[k]);label.textContent=l;box.append(n,label);$("work-counts").append(box);
    }
    sites=result.sites;page=0;render();$("data").hidden=false;$("status").textContent=sites.length?"Archived evidence loaded.":"No registered websites yet. Use the website portfolio to get started.";
  }catch(e){$("status").textContent=e.message;}finally{$("refresh").disabled=false;}
}
const now=new Date();$("end").max=new Date(now.getTime()-86400000).toISOString().slice(0,10);$("end").value=new Date(now.getTime()-3*86400000).toISOString().slice(0,10);
$("period").addEventListener("submit",e=>{e.preventDefault();load();});$("search").addEventListener("input",()=>{page=0;render();});$("filter").addEventListener("change",()=>{page=0;render();});$("prev").addEventListener("click",()=>{page--;render();});$("next").addEventListener("click",()=>{page++;render();});load();
