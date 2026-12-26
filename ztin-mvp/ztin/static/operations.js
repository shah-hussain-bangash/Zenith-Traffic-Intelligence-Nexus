(()=> {
const q=id=>document.getElementById(id),n=(tag,text,cls)=>{const e=document.createElement(tag);if(text!==undefined)e.textContent=text;if(cls)e.className=cls;return e};
const say=(message,error=false)=>{q("notice").textContent=message;q("notice").className=error?"error":""};
const run=fn=>async e=>{try{await fn(e)}catch(err){say(err.message,true)}};
const data=f=>Object.fromEntries(new FormData(f));const selected=()=>{const id=Number(q("selected").value);if(!id)throw Error("Select a website first");return id};
async function req(url,payload){const r=await fetch(url,payload===undefined?{}:{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(payload)});const j=await r.json();if(!r.ok)throw Error(typeof j.detail==="string"?j.detail:"Check your inputs");return j}
function row(title,detail){const a=n("article",undefined,"enterprise-row"),box=n("div");box.append(n("strong",title),n("p",detail));a.append(box);return a}
function action(label,callback){const b=n("button",label,"secondary");b.onclick=run(callback);return b}
async function syncList(){const rows=await req("/api/sync");q("syncList").replaceChildren(...rows.map(r=>{const a=row(r.provider+" · site "+r.site_id,(r.enabled?"Enabled":"Disabled")+" · every "+r.interval_hours+"h · "+r.last_status);if(r.enabled)a.append(action("Disable",async()=>{await req("/api/sync/"+r.id+"/disable",{});await syncList();say("Schedule disabled.")}));return a}))}
q("syncForm").onsubmit=run(async e=>{e.preventDefault();const f=data(e.target);f.site_id=selected();f.interval_hours=Number(f.interval_hours);f.authorized=e.target.elements.authorized.checked;const r=await req("/api/sync",f);say(r.worker_running?"Schedule enabled.":"Schedule saved; start worker with ZTIN_SYNC_WORKER=1.");await syncList()});
const googleForm=q("storedGoogleForm");
let googleStatusRevision=0;
async function googleStatus(){
    const revision=++googleStatusRevision,id=q("selected").value,box=q("googleCredentialStatus");
    box.textContent="Select a registered website.";
    if(!id)return;
    const status=await req("/api/sync/google-status/"+id);
    if(revision!==googleStatusRevision||id!==q("selected").value)return;
    box.textContent=status.map(r=>r.provider+": "+(r.configured?(r.mode==="shared"?"shared credentials loaded":"direct credentials loaded"):"not configured")).join(" · ");
}
async function googlePull(historical){
    if(!googleForm.reportValidity())return;
    const f=data(googleForm),siteId=selected();
    if(historical&&(!f.start||!f.end))throw Error("Choose both historical report dates");
    const payload={site_id:siteId,provider:f.provider,authorized:googleForm.elements.authorized.checked};
    if(historical){payload.start=f.start;payload.end=f.end}
    const buttons=[...googleForm.querySelectorAll("button")];
    buttons.forEach(b=>b.disabled=true);
    q("storedGoogleResult").textContent="Retrieving "+f.provider+" for site "+siteId+"...";
    try{
        const r=await req("/api/sync/google-pull",payload);
        const detail=r.provider+" · site "+siteId+" · "+r.start+" to "+r.end+" · "+r.imported+" imported, "+r.duplicates+" existing.";
        q("storedGoogleResult").textContent=detail+(r.returned===0?" Provider returned no observations.":"");
        say("Google report request completed.");
    }catch(err){q("storedGoogleResult").textContent=err.message;throw err}
    finally{buttons.forEach(b=>b.disabled=false)}
}
googleForm.onsubmit=run(async e=>{e.preventDefault();await googlePull(true)});
q("googleSyncNow").onclick=run(async()=>{await googlePull(false)});
async function billing(){const d=await req("/api/billing");q("billingState").textContent=d.configured?"Stripe sandbox · "+d.status:"Stripe sandbox not configured. See setup instructions.";q("checkoutTest").disabled=!d.configured||!["free","canceled","incomplete_expired"].includes(d.status);q("manageTest").disabled=!d.configured||d.status==="free"}
q("checkoutTest").onclick=run(async()=>{if(!confirm("Open Stripe sandbox checkout? No real charges."))return;const d=await req("/api/billing/checkout",{});location.assign(d.url)});
q("manageTest").onclick=run(async()=>{const d=await req("/api/billing/manage",{});location.assign(d.url)});
let sharedId=null;
async function agency(){const d=await req("/api/agency");q("agencyMembers").replaceChildren(...d.members.map(m=>{const r=row(m.email,m.name+" · "+m.role);r.append(action("Revoke",async()=>{await req("/api/agency/sites/"+m.site_id+"/members/"+m.account_id+"/revoke",{});await agency();say("Site access revoked.")}));return r}));
q("agencyShared").replaceChildren(...d.shared.map(s=>{const r=row(s.name,s.url+" · "+s.role);r.append(action("View report",async()=>{const x=await req("/api/agency/sites/"+s.id+"/report");q("agencyReport").textContent=JSON.stringify(x,null,2);q("agencyReport").hidden=false}));if(s.role==="planner")r.append(action("Propose plan",()=>{sharedId=s.id;q("agencyProposal").hidden=false}));return r}));
q("agencyProposals").replaceChildren(...d.proposals.map(p=>{const r=row(p.title,p.name+" · "+p.status+" · "+p.objective);const owned=[...q("selected").options].some(o=>String(o.value)===String(p.site_id));if(owned&&p.status==="draft")for(const decision of ["approved","rejected"])r.append(action(decision==="approved"?"Approve":"Reject",async()=>{await req("/api/agency/proposals/"+p.id+"/review",{decision});await agency()}));return r}))}
q("agencyInvite").onsubmit=run(async e=>{e.preventDefault();const d=await req("/api/agency/invite",{...data(e.target),site_id:selected()});q("inviteToken").replaceChildren(n("p","Share this private one-time token with the invited account."),n("code",d.token));q("inviteToken").hidden=false;e.target.reset();say("Invitation generated; expires in 24 hours.")});
q("agencyJoin").onsubmit=run(async e=>{e.preventDefault();try{await req("/api/agency/join",data(e.target));await agency();say("Shared site joined.")}finally{e.target.reset()}});
q("agencyProposal").onsubmit=run(async e=>{e.preventDefault();if(!sharedId)throw Error("Choose a shared site");await req("/api/agency/sites/"+sharedId+"/proposals",data(e.target));e.target.reset();e.target.hidden=true;await agency();say("Proposal submitted for owner review.")});
async function workflows(){const id=q("selected").value;if(!id){q("workflowList").replaceChildren(n("p","Choose a website."));return}const rows=await req("/api/growth-workflows/"+id);q("workflowList").replaceChildren(...rows.map(w=>{const a=n("article",undefined,"panel");a.append(n("h3",w.origin+" · "+w.status+(w.payload.demo?" · Demo":"")));for(const step of w.payload.actions){a.append(n("strong",step.channel),n("p",step.action),n("p","Success metric: "+step.success_metric),n("p","Evidence: "+step.evidence,"footnote"))}if(w.status==="draft")for(const decision of ["approved","rejected"])a.append(action(decision==="approved"?"Approve exact plan":"Reject",async()=>{await req("/api/growth-workflows/"+w.id+"/review",{decision,expected_hash:w.hash});await workflows();say("Workflow reviewed. No external action performed.")}));if(w.status==="approved"){const link=n("a","Export plan","button-secondary");link.href="/api/growth-workflows/"+w.id+"/export";a.append(link)}return a}))}
q("workflowForm").onsubmit=run(async e=>{e.preventDefault();const d=data(e.target);await req("/api/growth-workflows",{site_id:selected(),mode:d.mode,authorized:e.target.elements.authorized.checked});await workflows();say("Workflow drafted for review.")});
async function loadCurrent(){switch(location.hash){case "#sync":await Promise.all([syncList(),googleStatus()]);break;case "#commercial":await billing();break;case "#agency":await agency();break;case "#workflows":await workflows();break}}
q("selected").addEventListener("change",run(async()=>{if(location.hash==="#sync")await googleStatus()}));
window.addEventListener("hashchange",run(loadCurrent));document.addEventListener("ztin-sites-updated",run(loadCurrent));run(loadCurrent)();
})();
