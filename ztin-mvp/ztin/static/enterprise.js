/* Account-scoped operations; imported/illustrative data never presented as live delivery. */
(()=>{
const q=id=>document.getElementById(id), n=(tag,text,cls)=>{const e=document.createElement(tag);if(text!==undefined)e.textContent=text;if(cls)e.className=cls;return e};
const say=(msg,error=false)=>{q("notice").textContent=msg;q("notice").className=error?"error":""};
const run=fn=>async e=>{try{await fn(e)}catch(err){say(err.message,true)}};
const req=async(path,body)=>{const r=await fetch(path,body===undefined?{}:{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)});if(r.status===401){location.assign("/login");throw Error("Sign in again")};const d=await r.json();if(!r.ok)throw Error(typeof d.detail==="string"?d.detail:JSON.stringify(d.detail));return d};
const sid=()=>{const id=Number(q("selected").value);if(!id)throw Error("Choose a website first");return id};
const form=f=>Object.fromEntries(new FormData(f));const money=(v,c="AED")=>Number(v).toLocaleString(undefined,{style:"currency",currency:c,maximumFractionDigits:2});
let portfolioRows=[];let audienceRevision=0;
function tableRows(target,rows){target.replaceChildren(...rows.map(values=>{const tr=n("tr");for(const v of values)tr.append(n("td",String(v??"")));return tr}));}
function showPortfolio(){const term=q("portfolioSearch").value.trim().toLowerCase();tableRows(q("portfolioRows"),portfolioRows.filter(r=>[r.name,r.url,r.client].join(" ").toLowerCase().includes(term)).map(r=>[r.name+" — "+r.url,r.client||"Unassigned",r.observations,r.campaigns,r.ga4_property||r.search_property?"Reference saved":"Not connected"]));const row=portfolioRows.find(r=>String(r.id)===q("selected").value);for(const key of ["client","ga4_property","search_property"])q("profileForm").elements[key].value=row?.[key]||"";q("profileForm").querySelector("button").disabled=!row||!!row.demo;}
async function loadPortfolio(){portfolioRows=await req("/api/portfolio");showPortfolio()}
q("portfolioSearch").oninput=showPortfolio;
q("bulkForm").onsubmit=run(async e=>{e.preventDefault();const result=await req("/api/portfolio/import",form(e.target));e.target.reset();await refreshSites();await loadPortfolio();say(result.added+" websites added; "+result.duplicates+" duplicates skipped.")});
q("profileForm").onsubmit=run(async e=>{e.preventDefault();await req("/api/portfolio/"+sid()+"/profile",form(e.target));await loadPortfolio();say("Website profile saved; provider authorization is not connected.")});
const choices={"GA4":[["sessions","conversions"],["daily","country","city","device","channel","landing_page"]],"Search Console":[["clicks","impressions"],["daily","query","country","device","landing_page"]]};
const af=q("audienceFilter"),elements=af.elements;
const filters=()=>form(af);
function optionList(){const [metrics,dimensions]=choices[elements.source.value];elements.metric.replaceChildren(...metrics.map(v=>new Option(v,v)));elements.dimension.replaceChildren(...dimensions.map(v=>new Option(v,v)))}
elements.source.onchange=optionList;optionList();
function chart(target,rows,dimension){
 target.replaceChildren();if(!rows.length){target.append(n("p","No rows in the selected report and date range.","empty"));return}
 const groups=new Map();for(const row of rows){const key=dimension==="daily"?row.day:row.segment;groups.set(key,(groups.get(key)||0)+Number(row.value))}
 let vals=[...groups];if(dimension==="daily")vals=vals.sort((a,b)=>a[0].localeCompare(b[0])).slice(-60);else vals=vals.sort((a,b)=>b[1]-a[1]).slice(0,12);const max=Math.max(...vals.map(x=>x[1]),1);
 const list=n("div",undefined,"trend-bars "+(dimension==="daily"?"daily-bars":"segment-bars"));
 for(const [label,value] of vals){const row=n("div",undefined,"chart-row"),bar=n("div",undefined,"chart-track"),fill=n("div",undefined,"chart-fill");fill.style.setProperty("--pct",Math.max(1,value/max*100)+"%");bar.append(fill);row.append(n("span",label,"chart-label"),bar,n("strong",value.toLocaleString(),"chart-value"));row.title=label+": "+value;list.append(row)}
 target.append(list);if(groups.size>vals.length)target.append(n("p","Chart shows "+vals.length+" of "+groups.size+" groups; export report for all rows.","footnote"));
}
async function loadAudience(){const revision=++audienceRevision;const id=q("selected").value;if(!id){chart(q("audienceChart"),[],"daily");chart(q("overviewTrend"),[],"daily");q("audienceRows").replaceChildren();q("audienceExport").hidden=true;return}
 const f=filters();for(const k of ["start","end"])if(!f[k])delete f[k];const url="/api/audience/"+id,params=new URLSearchParams(f).toString(),[report,trend]=await Promise.all([req(url+"?"+params),req(url+"?source=GA4&metric=sessions&dimension=daily")]);if(revision!==audienceRevision)return;
 q("audienceTitle").textContent=report.source+" · "+report.metric+" by "+report.dimension.replaceAll("_"," ");q("audienceNote").textContent=report.provenance+" · Each dimension is independent; do not combine totals across dimensions.";
 chart(q("audienceChart"),report.rows,report.dimension);chart(q("overviewTrend"),trend.rows,"daily");q("overviewTrend").prepend(n("p",trend.provenance,"footnote"));
 tableRows(q("audienceRows"),report.rows.map(r=>[r.day,r.segment,Number(r.value).toLocaleString(),r.evidence]));q("audienceExport").hidden=false;q("audienceExport").href=url+"/csv?"+params;
 q("audienceImport").querySelector("button").disabled=report.demo;
}
af.onsubmit=run(async e=>{e.preventDefault();await loadAudience()});
q("audienceImport").onsubmit=run(async e=>{e.preventDefault();const f=filters(),result=await req("/api/audience/import",{...form(e.target),site_id:sid(),source:f.source,metric:f.metric,dimension:f.dimension});e.target.reset();await loadAudience();say(result.added+" rows imported; "+result.duplicates+" duplicates skipped.")});
let step=0;
const wizard=q("campaignForm"),panels=[...wizard.querySelectorAll("[data-panel]")],steps=[...wizard.querySelectorAll("[data-step]")];
function setStep(next){step=Math.max(0,Math.min(2,next));panels.forEach((p,i)=>p.hidden=i!==step);steps.forEach((b,i)=>{b.classList.toggle("current",i===step);b.setAttribute("aria-current",i===step?"step":"false")});q("wizardBack").disabled=step===0;q("wizardNext").hidden=step===2;q("wizardSubmit").hidden=step!==2;const d=form(wizard);q("campaignReview").textContent=[d.name,d.channel,d.objective,d.audience,d.start&&d.end?d.start+" to "+d.end:"",money(d.budget||0,d.currency||"AED")+" budget",d.target+" target visits (goal only)"].filter(Boolean).join(" · ");}
function checkPanel(){for(const field of panels[step].querySelectorAll("input,select,textarea"))if(!field.reportValidity())return false;return true}
q("wizardNext").onclick=()=>{if(checkPanel())setStep(step+1)};q("wizardBack").onclick=()=>setStep(step-1);steps.forEach((b,i)=>b.onclick=()=>{if(i<=step)setStep(i);else if(i===step+1&&checkPanel())setStep(i)});wizard.addEventListener("input",()=>{if(step===2)setStep(2)});document.addEventListener("ztin-campaign-saved",()=>setStep(0));setStep(0);
async function loadUsage(){const d=await req("/api/usage");q("usageCards").replaceChildren(...[["Websites",d.websites],["Observations",d.observations],["Audience rows",d.audience_rows],["Campaign plans",d.plans],["Open tickets",d.tickets]].map(([label,val])=>{const c=n("article",undefined,"card metric-card");c.append(n("small",label),n("strong",String(val)));return c}))}
function calc(){q("budgetResult").textContent=money(Math.max(0,Number(q("budgetAmount").value)||0)/Math.max(1,Number(q("budgetSites").value)||1))+" / website"}
q("budgetAmount").oninput=calc;q("budgetSites").oninput=calc;calc();
async function loadKeys(){const rows=await req("/api/developer/keys");q("keyList").replaceChildren(...rows.map(r=>{const a=n("article",undefined,"enterprise-row"),left=n("div");left.append(n("strong",r.name),n("p",r.prefix+"… · site "+r.site_id+" · "+(r.revoked?"Revoked":"Read-only")));a.append(left);if(!r.revoked){const b=n("button","Revoke","secondary");b.onclick=run(async()=>{await req("/api/developer/keys/"+r.id+"/revoke",{});q("keySecret").hidden=true;await loadKeys();say("API key revoked.")});a.append(b)}return a}));}
q("keyForm").onsubmit=run(async e=>{e.preventDefault();const value=await req("/api/developer/keys",{...form(e.target),site_id:sid()});e.target.reset();const box=q("keySecret");box.replaceChildren(n("p","Copy this key now. It is shown only once."),n("code",value.token));box.hidden=false;await loadKeys();say("Read-only key created.")});
async function loadTickets(){const rows=await req("/api/support");q("ticketList").replaceChildren(...rows.map(r=>{const a=n("article",undefined,"enterprise-row"),left=n("div");left.append(n("strong",r.subject),n("p",r.message),n("small",r.status+" · "+r.created));a.append(left);if(r.status==="open"){const b=n("button","Close","secondary");b.onclick=run(async()=>{await req("/api/support/"+r.id+"/close",{});await loadTickets();say("Ticket closed.")});a.append(b)}return a}));}
q("ticketForm").onsubmit=run(async e=>{e.preventDefault();await req("/api/support",form(e.target));e.target.reset();await loadTickets();say("Support ticket saved locally.")});
q("signoutAll").onclick=run(async()=>{if(confirm("Sign out all your sessions?")){await req("/api/account/signout-all",{});location.assign("/login")}});
function applyTheme(v){document.body.classList.toggle("light-portal",v==="light")}try{applyTheme(localStorage.getItem("ztin-theme")||"light")}catch{}
q("themeToggle").onclick=()=>{const v=document.body.classList.contains("light-portal")?"dark":"light";applyTheme(v);try{localStorage.setItem("ztin-theme",v)}catch{}};
document.addEventListener("ztin-sites-updated",run(async()=>{await Promise.all([loadPortfolio(),loadAudience()])}));
window.addEventListener("hashchange",run(async()=>{const h=location.hash;if(h==="#commercial")await loadUsage();if(h==="#developer")await loadKeys();if(h==="#support")await loadTickets();if(h==="#portfolio")await loadPortfolio();if(h==="#intelligence")await loadAudience()}));
run(async()=>{await Promise.all([loadPortfolio(),loadAudience(),loadUsage(),loadKeys(),loadTickets()])})();
})();
