(()=>{
const q=id=>document.getElementById(id);const node=(tag,text,cls)=>{const a=document.createElement(tag);if(text!==undefined)a.textContent=text;if(cls)a.className=cls;return a};const say=(text,error=false)=>{q("notice").textContent=text;q("notice").className=error?"error":""};const guarded=fn=>async e=>{try{await fn(e)}catch(error){say(error.message,true)}};
async function request(path,body){const r=await fetch(path,body===undefined?{}:{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)});if(r.status===401){location.assign("/login");throw Error("Sign in to continue");}const data=await r.json();if(!r.ok)throw Error(typeof data.detail==="string"?data.detail:JSON.stringify(data.detail));return data;}
let profile;
async function syncSiteControls(){const rows=await request("/api/sites");const selected=q("campaignSite").value;const available=rows.filter(s=>!s.demo);q("campaignSite").replaceChildren(new Option("Choose registered site",""),...available.map(s=>{const o=new Option(s.name,s.id);o.dataset.url=s.url;return o}));if(available.some(s=>String(s.id)===selected))q("campaignSite").value=selected;else if(available.some(s=>String(s.id)===q("selected").value))q("campaignSite").value=q("selected").value;q("wizardSubmit").disabled=!available.length;document.dispatchEvent(new Event("ztin-campaign-site-options"));syncReport();}
function syncReport(){const id=q("selected").value;const link=q("reportLink");link.hidden=!id;if(id){link.href="/api/sites/"+encodeURIComponent(id)+"/report";q("reportStatus").textContent="Report ready for the currently selected website.";}else{link.removeAttribute("href");q("reportStatus").textContent="Select a website to download its report.";}}
const transitions={planned:[["in_progress","Start planning"],["cancelled","Cancel plan"]],in_progress:[["paused","Pause"],["completed","Mark complete"],["cancelled","Cancel plan"]],paused:[["in_progress","Resume"],["cancelled","Cancel plan"]],completed:[],cancelled:[]};
let campaignRows=[],visibleCampaignRows=[],qaState={worker_enabled:false,jobs:[]},socialState={worker_enabled:false,posts:[]},selectedSocial=null,selectedQA=null;
const isQA=c=>["Website QA","Website test visits"].includes(c.channel);
const statusLabels={planned:"Planned",in_progress:"In progress",paused:"Paused",completed:"Completed",cancelled:"Cancelled"};
function selectOptions(select,entries,label){
  const previous=select.value;select.replaceChildren(new Option(label,"all"),...entries.map(([value,name])=>new Option(name,value)));
  select.value=entries.some(([value])=>String(value)===previous)?previous:"all";
}
function campaignSummary(){
  const count=status=>campaignRows.filter(c=>c.status===status).length;
  const totals=[["All plans",campaignRows.length],["In progress",count("in_progress")],["Completed",count("completed")],["Paused or cancelled",count("paused")+count("cancelled")]];
  q("campaignSummary").replaceChildren(...totals.map(([label,value])=>{const card=node("div",undefined,"panel");card.append(node("small",label),node("strong",String(value)));return card;}));
}
function filterCampaigns(rows,filters){
  const term=filters.term.trim().toLowerCase();
  return rows.filter(c=>(filters.status==="all"||c.status===filters.status)&&(filters.site==="all"||String(c.site_id)===filters.site)&&(filters.channel==="all"||c.channel===filters.channel)&&(!term||[c.name,c.site_name,c.objective,c.audience,c.channel].join(" ").toLowerCase().includes(term))).sort((a,b)=>filters.sort==="name"?a.name.localeCompare(b.name):filters.sort==="start"?a.start.localeCompare(b.start)||b.id-a.id:b.id-a.id);
}
function renderCampaigns(){
  const filters={term:q("campaignSearch").value,status:q("campaignFilter").value,site:q("campaignWebsiteFilter").value,channel:q("campaignChannelFilter").value,sort:q("campaignSort").value};
  visibleCampaignRows=filterCampaigns(campaignRows,filters);
  q("campaignResultCount").textContent=visibleCampaignRows.length+" of "+campaignRows.length+" campaign plans";
  q("campaignExport").disabled=!visibleCampaignRows.length;
  const rows=visibleCampaignRows.map(c=>{
    const tr=node("tr"),name=node("td"),status=node("td"),goal=node("td"),dates=node("td"),actions=node("td"),buttons=node("div",undefined,"campaign-row-actions");
    name.append(node("strong",c.name),node("small",c.site_name),node("small",c.objective));
    status.append(node("span",statusLabels[c.status]||c.status,"campaign-status status-"+c.status));
    goal.append(node("strong",c.target==null?"Not set":Number(c.target).toLocaleString()+(c.channel==="Website test visits"?" test visits":c.channel==="Website QA"?" checks":" target visits")),node("small",c.budget==null?"No budget":c.currency+" "+Number(c.budget).toLocaleString()));
    dates.append(node("small",c.start),node("small","to "+c.end));
    if(c.channel==="Organic social"){
      const post=socialState.posts.find(j=>j.id===c.id);
      if(post?.state)status.append(node("small","Facebook: "+post.state));
      if(post?.post_id)goal.append(node("small","Post ID: "+post.post_id));
      const b=node("button",post?.state?"Review social post":"Prepare social post","secondary");b.type="button";b.onclick=()=>openSocial(c);buttons.append(b);
    }
    if(isQA(c)){
      const job=qaState.jobs.find(j=>j.id===c.id);
      if(job?.state){
        status.append(node("small",(job.method==="OUTLINE"?"Browser outline QA: ":"QA: ")+job.state));
        goal.append(node("small",job.completed+" of "+job.target+" attempts · "+job.successful+" successful"));
        if(["scheduled","running"].includes(job.state))dates.append(node("small","Earliest next: "+new Date(job.next_run*1000).toLocaleString()));
        for(const [action,label] of (["scheduled","running"].includes(job.state)?[["pause","Pause QA"],["stop","Stop QA"]]:job.state==="paused"?[["resume","Resume QA"],["stop","Stop QA"]]:[])){
          const b=node("button",label,"secondary");b.type="button";b.onclick=guarded(async()=>{b.disabled=true;try{await request("/api/qa/"+c.id+"/control",{action});await loadCampaigns();say("QA job "+action+" requested. An in-flight check may finish.")}finally{b.disabled=false}});buttons.append(b);
        }
        const logButton=node("button","Check results","secondary");logButton.type="button";logButton.onclick=guarded(()=>showQAResults(c));buttons.append(logButton);
      }else if(!["completed","cancelled"].includes(c.status)){
        const visit=c.channel==="Website test visits";const b=node("button",visit?"Schedule test visits":"Schedule QA","");b.type="button";b.disabled=!qaState.worker_enabled||!job?.allowed||(visit&&!qaState.page_visits_enabled);
        b.onclick=guarded(async()=>{if(!confirm("I authorize up to "+c.target+(visit?" identifiable HTTPS GET page loads on ":" identifiable HTTPS HEAD checks on ")+c.site_name+". No analytics events are sent. Continue?"))return;b.disabled=true;try{await request("/api/qa/"+c.id+"/schedule",{authorized:true});say("QA job scheduled (Dubai dates).");await loadCampaigns()}finally{b.disabled=false}});buttons.append(b);
        if(visit&&qaState.browser_snapshot_enabled){
          const outline=node("button","Schedule browser outline QA","secondary");outline.type="button";outline.disabled=b.disabled;
          outline.onclick=guarded(async()=>{if(!confirm("Authorize "+c.target+" identifiable HTTPS GET checks and offline, script-free browser outline renders? No additional visits or analytics events."))return;outline.disabled=true;try{await request("/api/qa/"+c.id+"/schedule",{authorized:true,browser_snapshot:true});say("Browser outline QA scheduled.");await loadCampaigns()}finally{outline.disabled=false}});buttons.append(outline);
        }
        if(b.disabled)goal.append(node("small",visit&&!qaState.page_visits_enabled?"Enable ZTIN_QA_PAGE_VISITS=1 in .env.local":"Enable QA worker and approve hostname in .env.local"));
      }
    }
    for(const [next,label] of (isQA(c)?(qaState.jobs.find(j=>j.id===c.id)?.state?[]:(transitions[c.status]||[]).filter(([next])=>next==="cancelled")):transitions[c.status]||[])){
      const b=node("button",label,"secondary");b.type="button";
      b.onclick=guarded(async()=>{if(next==="cancelled"&&!confirm("Cancel this campaign plan?"))return;b.disabled=true;try{await request("/api/campaigns/"+c.id+"/status",{status:next});say("Campaign planning status updated. No external campaign delivered.");await loadCampaigns();}finally{b.disabled=false;}});buttons.append(b);
    }
    if(c.utm_url){const link=node("a","Tracking link","text-link");link.href=c.utm_url;link.target="_blank";link.rel="noopener noreferrer";buttons.append(link)}
    actions.append(buttons);tr.append(name,status,node("td",c.channel),goal,dates,actions);return tr;
  });
  if(!rows.length){const tr=node("tr"),td=node("td",campaignRows.length?"No plans match these filters.":"No campaigns yet. Select New campaign to get started.","campaign-empty");td.colSpan=6;tr.append(td);rows.push(tr)}
  q("campaignList").replaceChildren(...rows);
}
async function loadCampaigns(){
  [campaignRows,qaState,socialState]=await Promise.all([request("/api/campaigns"),request("/api/qa/jobs"),request("/api/social/posts")]);
  const sites=[...new Map(campaignRows.map(c=>[String(c.site_id),c.site_name])).entries()].sort((a,b)=>a[1].localeCompare(b[1]));
  const channels=[...new Set(campaignRows.map(c=>c.channel))].sort().map(c=>[c,c]);
  selectOptions(q("campaignWebsiteFilter"),sites,"All websites");selectOptions(q("campaignChannelFilter"),channels,"All channels");campaignSummary();renderCampaigns();
}
function dubaiDate(value){
 const t=new Date(value*1000+4*3600000);return t.toISOString().slice(0,16)
}
function openSocial(c){
 selectedSocial=c.id;const post=socialState.posts.find(j=>j.id===c.id),f=q("socialForm");
 q("socialPanel").hidden=false;q("socialTitle").textContent=c.name+" — Facebook Page";
 q("socialConfig").textContent=post?.configured?"Configured Page ID: "+post.configured_page+(socialState.worker_enabled?" · Worker enabled":" · Worker disabled"):"Configure the site's Facebook Page ID and Page token in .env.local before saving.";
 f.hidden=!(post?.configured&&(!post.state||post.state==="draft")&&!["completed","cancelled","paused"].includes(c.status));
 f.elements.message.value=post?.message||"";
 f.elements.publish_at.value=post?.publish_at?dubaiDate(post.publish_at):"";
 q("socialPreview").hidden=!post?.state;
 if(post?.state){
   q("socialPreviewMessage").textContent=post.message;q("socialPreviewPage").textContent=post.page_id;q("socialPreviewLink").textContent=post.link;q("socialPreviewTime").textContent=dubaiDate(post.publish_at).replace("T"," ");
   q("socialPreviewStatus").textContent=post.state+(post.post_id?" · ID "+post.post_id:"")+(post.state==="unknown"?" · Reconcile manually on Facebook; no retry":"");
   q("socialApprove").hidden=post.state!=="draft";q("socialApprove").disabled=!socialState.worker_enabled||!post.configured;
   q("socialCancel").hidden=!["draft","scheduled"].includes(post.state);
 }
 q("socialPanel").scrollIntoView({block:"nearest"});
}
function refreshSocialPanel(){const c=campaignRows.find(x=>x.id===selectedSocial);if(c)openSocial(c)}
q("socialClose").onclick=()=>{selectedSocial=null;q("socialPanel").hidden=true};
q("socialForm").onsubmit=guarded(async e=>{e.preventDefault();const id=selectedSocial,f=e.target;const submit=f.querySelector("button");submit.disabled=true;try{await request("/api/social/"+id+"/draft",Object.fromEntries(new FormData(f)));await loadCampaigns();refreshSocialPanel();say("Facebook post draft saved. Review the saved content before approval.")}finally{submit.disabled=false}});
q("socialApprove").onclick=guarded(async()=>{const id=selectedSocial,post=socialState.posts.find(j=>j.id===id);if(!post||!confirm("Authorize this exact saved Facebook Page post, link, Page ID and scheduled Dubai time?"))return;const b=q("socialApprove");b.disabled=true;try{await request("/api/social/"+id+"/approve",{expected_hash:post.payload_hash,authorized:true});await loadCampaigns();refreshSocialPanel();say("Facebook post scheduled; audience visits are not guaranteed.")}finally{b.disabled=false}});
q("socialCancel").onclick=guarded(async()=>{if(!confirm("Cancel this unpublished social post?"))return;await request("/api/social/"+selectedSocial+"/cancel",{});await loadCampaigns();refreshSocialPanel();say("Post cancelled.")});
async function showQAResults(c,scroll=true){
  selectedQA=c.id;
  const rows=await request("/api/qa/"+c.id+"/checks");
  q("qaResultTitle").textContent=c.name+" — QA check results";
  q("qaResultPanel").hidden=false;
  q("qaResults").replaceChildren(...rows.map(r=>{const tr=node("tr");for(const value of [new Date(r.started*1000).toLocaleString(),r.method||"HEAD",r.result,r.status_code??"—",r.latency_ms==null?"—":r.latency_ms+" ms",r.sample_bytes==null?"—":r.sample_bytes.toLocaleString()+" bytes",r.page_title||"—"])tr.append(node("td",String(value)));return tr}));
  q("qaResultEmpty").hidden=rows.length>0;
  if(scroll)q("qaResultPanel").scrollIntoView({block:"nearest"});
}
q("qaResultClose").onclick=()=>{selectedQA=null;q("qaResultPanel").hidden=true};
async function refreshQA(){await loadCampaigns();if(selectedQA!==null){const c=campaignRows.find(x=>x.id===selectedQA);if(c)await showQAResults(c,false)}}
q("qaRefresh").onclick=guarded(async()=>{await refreshQA();if(selectedSocial!==null)refreshSocialPanel()});
let refreshingQA=false;
setInterval(async()=>{if(refreshingQA||!q("qaAutoRefresh").checked||document.hidden||location.hash!=="#campaigns"||q("campaignHome").hidden)return;refreshingQA=true;try{await refreshQA()}catch(e){say(e.message,true)}finally{refreshingQA=false}},20000);
function exportCampaigns(){
  if(!visibleCampaignRows.length)return;
  const output={type:"ztin_campaign_plans",note:"Targets and budgets are planning assumptions, not actual delivered traffic.",campaigns:visibleCampaignRows.map(c=>({website:c.site_name,name:c.name,channel:c.channel,status:c.status,start:c.start,end:c.end,objective:c.objective,audience:c.audience,budget:c.budget,currency:c.currency,target:c.target,utm_url:c.utm_url}))};
  const url=URL.createObjectURL(new Blob([JSON.stringify(output,null,2)],{type:"application/json"}));
  const a=node("a");a.href=url;a.download="ztin-campaign-plans.json";document.body.append(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(url),1000);
}
async function loadIntegrations(){const rows=await request("/api/integrations");q("integrationList").replaceChildren(...rows.map(r=>{const c=node("article",undefined,"card");c.append(node("small","Provider"),node("strong",r.name),node("p","On-demand access"),node("p",r.mode));const a=node("a","Retrieve or import report →","text-link");a.href="#connections";c.append(a);return c}));}
async function loadAdmin(){if(profile?.role!=="admin")return;const rows=await request("/api/admin/accounts");q("adminRows").replaceChildren(...rows.map(a=>{const tr=node("tr");for(const x of [a.name,a.email,a.role,String(a.site_count),a.disabled?"Disabled":"Enabled"])tr.append(node("td",x));const td=node("td");if(a.role!=="admin"){const b=node("button",a.disabled?"Enable":"Disable","secondary");b.onclick=guarded(async()=>{if(!confirm((a.disabled?"Enable":"Disable")+" this local account?"))return;await request("/api/admin/accounts/"+a.id+"/status",{disabled:!Boolean(a.disabled)});say("Account status updated.");await loadAdmin()});td.append(b)}else td.textContent="Protected";tr.append(td);return tr}));}
q("logout").onclick=guarded(async()=>{await request("/api/auth/logout",{});location.assign("/");});
q("campaignForm").onsubmit=guarded(async e=>{e.preventDefault();const form=e.target,data=Object.fromEntries(new FormData(form));data.site_id=Number(data.site_id);data.budget=Number(data.budget||0);data.target=Number(data.target||0);const submit=q("wizardSubmit");if(submit.disabled)return;submit.disabled=true;try{await request("/api/campaigns",data)}finally{submit.disabled=false}form.reset();document.dispatchEvent(new Event("ztin-campaign-saved"));say("Campaign plan created; it has not been externally scheduled.");await syncSiteControls();await loadCampaigns();});
q("passwordForm").onsubmit=guarded(async e=>{e.preventDefault();await request("/api/account/password",Object.fromEntries(new FormData(e.target)));e.target.reset();say("Password updated. Previous sessions revoked.");});
q("refreshAdmin").onclick=guarded(loadAdmin);for(const id of ["campaignFilter","campaignWebsiteFilter","campaignChannelFilter","campaignSort"])q(id).onchange=guarded(renderCampaigns);
q("campaignSearch").oninput=guarded(renderCampaigns);q("campaignExport").onclick=guarded(exportCampaigns);q("selected").addEventListener("change",syncReport);
document.addEventListener("ztin-sites-updated",guarded(syncSiteControls));
guarded(async()=>{profile=await request("/api/account");q("profileName").textContent=profile.name;q("profileEmail").textContent=profile.email;q("profileRole").textContent=profile.role+" · "+profile.plan;q("adminNav").hidden=profile.role!=="admin";document.dispatchEvent(new Event("ztin-profile-updated"));await Promise.all([syncSiteControls(),loadCampaigns(),loadIntegrations(),loadAdmin()]);})();
})();

