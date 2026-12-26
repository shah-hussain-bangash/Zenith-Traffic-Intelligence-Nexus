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
let step=0,furthest=0;
const wizard=q("campaignForm"),panels=[...wizard.querySelectorAll("[data-panel]")],steps=[...wizard.querySelectorAll("[data-step]")],fields=wizard.elements;
const types=[
["Website test visits","Automated page test visits","Scheduled identifiable HTTPS page loads on authorized websites"],
["Organic search","Search visibility","SEO content and landing-page improvements"],
["Local search","Local discovery","Improve business profile and local pages"],
["Organic social","Social outreach","Publish useful content to real audiences"],
["Earned referrals","Partner referrals","Coordinate relevant partner links"],
["Opt-in email","Email outreach","Send to consenting subscribers"],
["Paid search","Search advertising","Plan a genuine paid search campaign"],
["Paid social","Social advertising","Plan sponsored audience acquisition"],
["Content and AI discovery","Content distribution","Publish helpful articles and resources"],
["Website QA","Website monitoring plan","Plan authorized tracking and availability checks; no production traffic inflation"]
];
const presets=[
["New website","Establish baseline measurement and improve landing pages",""],
["Property launch","Promote relevant property information to prospective investors","Dubai property investors; Arabic and English"],
["Local business","Improve local visibility and relevant landing pages","Local customers and UAE residents"],
["Tracking check","Verify availability and tracking configuration","Authorized synthetic QA only; exclude from production reports"],
["Page test","Load the authorized homepage and record HTTP and HTML evidence","Authorized synthetic page tests only; no production analytics events"]
];
function tile(title,desc,fn){const b=n("button",undefined,"secondary campaign-tile");b.type="button";b.append(n("strong",title),n("small",desc));b.onclick=fn;return b}
function chooseCampaignType(value){
 const select=q("campaignType");
 select.value=value;
 if(select.value!==value)return;
 updateCampaignPreview();
 if(select.reportValidity()){setStep(1);q("campaignSetup").scrollIntoView({block:"start"});fields.site_id.focus({preventScroll:true})}
}
q("campaignTypes").replaceChildren(...types.map(([value,title,desc])=>{
 const b=tile(title,desc,()=>chooseCampaignType(value));
 b.dataset.channel=value;
 b.setAttribute("aria-label","Select "+title+" and continue to website");
 b.append(n("span","Select and continue ›","campaign-tile-action"));
 return b;
}));
q("campaignPresets").replaceChildren(...presets.map(([title,objective,audience],i)=>tile(title,objective,()=>{if(i===4)fields.channel.value="Website test visits";else if(i===3&&fields.channel.value!=="Website test visits")fields.channel.value="Website QA";fields.objective.value=objective;fields.audience.value=audience;updateCampaignPreview()})));
function campaignSite(){return fields.site_id.selectedOptions[0]}
function updateCampaignPreview(){
 const d=form(wizard),option=campaignSite(),row=portfolioRows.find(r=>String(r.id)===d.site_id),url=option?.dataset.url||row?.url||"";
 const pageTest=d.channel==="Website test visits",qa=d.channel==="Website QA"||pageTest;
 q("campaignTypeContinue").disabled=!d.channel;
 q("campaignGoalLabel").textContent=pageTest?"Planned test visits (goal)":qa?"Planned QA checks (goal)":"Target qualified visits (goal)";
 q("campaignAudienceHint").textContent=qa?"Describe the authorized pages and checks. Use separate test analytics.":"Specify the audience, geography and language you want to reach.";
 q("campaignSiteUrl").textContent=url||"Select a website";
 q("campaignProperty").textContent=row?.ga4_property||"No saved reference found";
 q("campaignPreviewName").textContent=d.name||"Untitled campaign";
 for(const b of q("campaignTypes").children){const active=b.dataset.channel===d.channel;b.classList.toggle("chosen",active);b.setAttribute("aria-pressed",String(active))}
 let tracking=url||"Choose a website first";
 if(url){try{const u=new URL(url);for(const key of ["utm_source","utm_medium","utm_campaign"])if(d[key])u.searchParams.set(key,d[key]);tracking=u.href}catch{}}
 q("campaignTrackingPreview").textContent=tracking;
 const summary=[["Channel",d.channel],["Website",url],["Goal",d.target+" "+(pageTest?"planned test visits":qa?"planned checks":"target visits")],["Schedule",d.start&&d.end?d.start+" to "+d.end:""],["Budget",money(d.budget||0,d.currency||"AED")],["Audience",d.audience],["Tracking",d.utm_source||d.utm_medium||d.utm_campaign?tracking:"No custom UTM"],["Objective",d.objective]];
 q("campaignPreviewDetails").replaceChildren(...summary.map(([label,value])=>{const item=n("div");item.append(n("dt",label),n("dd",value||"Not set"));return item}));
 q("campaignReview").replaceChildren(...[["Campaign name",d.name],...summary].map(([label,value])=>{const item=n("div");item.append(n("small",label),n("strong",value||"Not set"));return item}));
}
function checkPanel(index=step){for(const field of panels[index].querySelectorAll("input,select,textarea"))if(!field.reportValidity())return false;return true}
fields.end.addEventListener("input",()=>fields.end.setCustomValidity(""));
fields.start.addEventListener("input",()=>fields.end.setCustomValidity(""));
function setStep(next){step=Math.max(0,Math.min(panels.length-1,next));furthest=Math.max(furthest,step);panels.forEach((p,i)=>p.hidden=i!==step);steps.forEach((b,i)=>{b.classList.toggle("current",i===step);b.classList.toggle("done",i<step);b.disabled=i>furthest;b.setAttribute("aria-current",i===step?"step":"false")});q("wizardBack").disabled=step===0;q("wizardNext").hidden=step===panels.length-1;q("wizardSubmit").hidden=step!==panels.length-1;updateCampaignPreview()}
function validateStep(){fields.end.setCustomValidity(fields.start.value&&fields.end.value&&fields.end.value<fields.start.value?"End date must be on or after start date.":"");return checkPanel()}
function openCampaign(){wizard.reset();const active=q("selected").value;if([...fields.site_id.options].some(o=>o.value===active))fields.site_id.value=active;furthest=0;q("campaignHome").hidden=true;q("campaignSetup").hidden=false;setStep(0);loadPortfolio().then(updateCampaignPreview).catch(()=>{});}
function closeCampaign(){q("campaignSetup").hidden=true;q("campaignHome").hidden=false;furthest=0;setStep(0)}
q("campaignNew").onclick=openCampaign;
q("campaignExit").onclick=()=>{if(confirm("Discard this unsaved campaign draft?"))closeCampaign()};
q("campaignTypeContinue").onclick=()=>{if(q("campaignType").reportValidity())chooseCampaignType(q("campaignType").value)};
q("wizardNext").onclick=()=>{if(validateStep()){setStep(step+1);q("campaignSetup").scrollIntoView({block:"start"})}};
q("wizardBack").onclick=()=>setStep(step-1);
steps.forEach((b,i)=>b.onclick=()=>{if(i<=step)setStep(i);else if(i<=furthest&&validateStep())setStep(i)});
wizard.addEventListener("input",updateCampaignPreview);
wizard.addEventListener("change",()=>{if(!fields.name.value&&fields.site_id.value)fields.name.value=campaignSite()?.textContent+" campaign";updateCampaignPreview()});
wizard.addEventListener("submit",e=>{if(step!==panels.length-1){e.preventDefault();e.stopImmediatePropagation();return}for(let i=0;i<panels.length-1;i++){setStep(i);if(!validateStep()){e.preventDefault();e.stopImmediatePropagation();return}}setStep(panels.length-1)},true);
document.addEventListener("ztin-campaign-site-options",updateCampaignPreview);
document.addEventListener("ztin-campaign-saved",()=>{closeCampaign()});
setStep(0);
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
(()=> {
"use strict";
const q=id=>document.getElementById(id), el=(tag,text,cls)=>{const e=document.createElement(tag);if(text!==undefined)e.textContent=text;if(cls)e.className=cls;return e};
const form=q("portfolioIntelForm"),btn=form.querySelector("button"),status=q("portfolioIntelStatus");
let data=null,page=0,revision=0;const pageSize=25;
const day=offset=>{const d=new Date();d.setDate(d.getDate()+offset);return [d.getFullYear(),String(d.getMonth()+1).padStart(2,"0"),String(d.getDate()).padStart(2,"0")].join("-")};
form.elements.start.value=day(-30);form.elements.end.value=day(-1);
const fmt=v=>v===null||v===undefined?"-":Number(v).toLocaleString(undefined,{maximumFractionDigits:2});
const pct=v=>v===null||v===undefined?"-":fmt(v*100)+"%";
const metric=(r,m)=>["sessions","engagementRate"].includes(m)?(!r.ga4?.limited?r.ga4?.[m]??null:null):r.search?.[m]??null;
const rankMetric=()=>q("portfolioIntelMetric").value;
const getFiltered=()=>{const term=q("portfolioIntelSearch").value.trim().toLowerCase(),filter=q("portfolioIntelFilter").value;return (data?.sites||[]).filter(r=>[r.name,r.url,r.client].join(" ").toLowerCase().includes(term)&&(
filter==="all"||filter==="ga4"&&r.ga4||filter==="search"&&r.search||filter==="missing"&&(!r.ga4||!r.search)||filter==="unconfigured"&&Object.values(r.providers).some(p=>!p.configured||!p.reference_saved)
)).sort((a,b)=>{const m=rankMetric(),x=metric(a,m),y=metric(b,m);return x===null?(y===null?a.name.localeCompare(b.name):1):y===null?-1:y-x||a.name.localeCompare(b.name)})};
function bar(box,label,value,max,display){const row=el("div",undefined,"portfolio-intel-bar"),head=el("div");head.append(el("span",label),el("strong",display));const track=el("div",undefined,"analytics-hbar-track"),fill=el("span",undefined,"analytics-fill teal");fill.style.width=(max>0?Math.min(100,value/max*100):0)+"%";track.append(fill);row.append(head,track);box.append(row)}
function health(p){return !p.reference_saved?"No reference":!p.configured?"No credentials":p.mode==="shared"?"Shared credentials":"Direct credentials"}
function syncText(p){const s=p.sync;return !s?"Not scheduled":!s.enabled?"Disabled":!p.configured?"Credentials missing":s.last_status||"Pending"}
function redraw(){
    const rows=getFiltered(),m=rankMetric(),box=q("portfolioIntelChart");box.replaceChildren();
    const ranked=rows.filter(r=>metric(r,m)!==null).slice(0,10),peak=Math.max(0,...ranked.map(r=>metric(r,m)));
    for(const r of ranked)bar(box,r.name,metric(r,m),peak,m==="engagementRate"?pct(metric(r,m)):fmt(metric(r,m)));
    if(!ranked.length)box.append(el("p","No comparable reports for this metric.","footnote"));else box.append(el("p","Top "+ranked.length+" websites with exact-period data. Limited GA4 totals excluded from ranking.","footnote"));
    const n=Math.max(1,Math.ceil(rows.length/pageSize));page=Math.min(page,n-1);
    q("portfolioIntelRows").replaceChildren(...rows.slice(page*pageSize,(page+1)*pageSize).map(r=>{
        const tr=el("tr"),site=el("td"),open=el("button",r.name,"secondary portfolio-site-link");open.type="button";open.onclick=()=>{const select=q("selected");if(![...select.options].some(o=>o.value===String(r.id)))return;select.value=String(r.id);select.dispatchEvent(new Event("change",{bubbles:true}));location.hash="#measurement"};site.append(open,el("small",r.url),el("small",r.client||"Unassigned"));tr.append(site);
        const val=(value,latest,limited=false)=>{const td=el("td",value);if(limited)td.append(el("small","Limited"));if(value==="-"&&latest)td.append(el("small","Last saved: "+latest.start+" to "+latest.end));return td};
        tr.append(val(fmt(r.ga4?.sessions),r.latest_ga4,r.ga4?.limited),val(pct(r.ga4?.engagementRate),null,r.ga4?.limited),val(r.ga4?.session_change==null?"-":(r.ga4.session_change>0?"+":"")+pct(r.ga4.session_change)),val(fmt(r.search?.clicks),r.latest_search),val(fmt(r.search?.impressions)));
        const cfg=el("td"),sync=el("td");for(const [p,name] of [["GA4","GA4"],["Search Console","GSC"]]){const h=r.providers[p];cfg.append(el("small",name+": "+health(h)));sync.append(el("small",name+": "+syncText(h)));if(h.sync?.last_run)sync.append(el("small",h.sync.last_run,"footnote"))}tr.append(cfg,sync);return tr
    }));
    if(!rows.length){const tr=el("tr"),td=el("td","No matching websites.");td.colSpan=8;tr.append(td);q("portfolioIntelRows").append(tr)}
    q("portfolioIntelPage").textContent=rows.length?"Showing "+(page*pageSize+1)+"-"+Math.min((page+1)*pageSize,rows.length)+" of "+rows.length:"0 websites";
    q("portfolioIntelPrev").disabled=page===0;q("portfolioIntelNext").disabled=page>=n-1;q("portfolioIntelExport").disabled=!data||!rows.length
}
function paint(){
    const rows=data?.sites||[],ga=rows.filter(r=>r.ga4),search=rows.filter(r=>r.search),configured=rows.filter(r=>Object.values(r.providers).every(p=>p.configured&&p.reference_saved)),scheduled=rows.filter(r=>Object.values(r.providers).some(p=>p.sync?.enabled)),comparable=ga.filter(r=>!r.ga4.limited&&r.ga4.sessions!=null);
    const total=comparable.reduce((sum,r)=>sum+r.ga4.sessions,0),kpis=q("portfolioIntelKpis");kpis.replaceChildren(...[
        ["Registered websites",rows.length,"blue","Non-demo sites in your account"],["Comparable sessions",comparable.length?fmt(total):"-","teal",comparable.length+" websites; not deduplicated"],["GA4 reports",ga.length+" / "+rows.length,"blue","Exact selected period"],["SEO reports",search.length+" / "+rows.length,"gold","Exact selected period"],["Both configured",configured.length,"teal","References and credentials saved"]
    ].map(([label,value,color,desc])=>{const card=el("article",undefined,"analytics-kpi "+color);card.append(el("span",label),el("strong",String(value)),el("small",desc));return card}));
    const box=q("portfolioIntelCoverage");box.replaceChildren();for(const [label,count] of [["GA4 exact-period reports",ga.length],["Search exact-period reports",search.length],["Both providers configured",configured.length],["At least one sync schedule",scheduled.length]])bar(box,label,count,rows.length,count+" / "+rows.length);
    box.append(el("p","Sync worker configured: "+(data?.worker_configured?"Yes":"No")+". Configuration is not a live health check.","footnote"));redraw()
}
async function load(){
    if(!form.reportValidity())return;const tag=++revision,params=new URLSearchParams(new FormData(form));btn.disabled=true;data=null;page=0;paint();status.textContent="Reading saved portfolio reports...";
    try{const r=await fetch("/api/portfolio/intelligence?"+params);if(r.status===401){location.assign("/login");return}const d=await r.json();if(!r.ok)throw Error(typeof d.detail==="string"?d.detail:JSON.stringify(d.detail));if(tag!==revision)return;data=d;paint();status.textContent="Exact reporting period: "+d.start+" to "+d.end+". Retrieve matching audience and SEO reports in Analytics for missing websites."}
    catch(e){if(tag===revision)status.textContent=e.message}
    finally{if(tag===revision)btn.disabled=false}
}
form.onsubmit=e=>{e.preventDefault();load()};for(const id of ["portfolioIntelMetric","portfolioIntelFilter","portfolioIntelSearch"])q(id).addEventListener(id==="portfolioIntelSearch"?"input":"change",()=>{page=0;redraw()});
q("portfolioIntelPrev").onclick=()=>{page--;redraw()};q("portfolioIntelNext").onclick=()=>{page++;redraw()};
q("portfolioIntelExport").onclick=()=>{if(!data)return;const rows=[["start","end","website","url","client","sessions","engagement_rate","session_change","search_clicks","search_impressions","ga4_limited","ga4_configuration","gsc_configuration","ga4_sync","gsc_sync"]];for(const r of getFiltered())rows.push([data.start,data.end,r.name,r.url,r.client,r.ga4?.sessions,r.ga4?.engagementRate,r.ga4?.session_change,r.search?.clicks,r.search?.impressions,r.ga4?.limited,health(r.providers.GA4),health(r.providers["Search Console"]),syncText(r.providers.GA4),syncText(r.providers["Search Console"])]);const cell=v=>{let x=String(v??"");if(typeof v!=="number"&&/^[\s]*[=+@-]/.test(x))x="'"+x;return '"'+x.replaceAll('"','""')+'"'};const url=URL.createObjectURL(new Blob([rows.map(r=>r.map(cell).join(",")).join("\r\n")],{type:"text/csv;charset=utf-8"})),link=el("a");link.href=url;link.download="ztin-portfolio-"+data.start+"-"+data.end+".csv";link.click();setTimeout(()=>URL.revokeObjectURL(url),1000)};
window.addEventListener("hashchange",()=>{if(location.hash==="#portfolio")load()});document.addEventListener("ztin-sites-updated",()=>{if(location.hash==="#portfolio")load()});if(location.hash==="#portfolio")load();
})();
