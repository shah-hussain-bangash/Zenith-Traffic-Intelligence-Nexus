(()=>{const key="ztin-brand-logo-v1";try{const stored=localStorage.getItem(key);if(stored&&/^data:image\/(png|jpeg|webp);base64,/.test(stored)){document.querySelectorAll(".shared-logo").forEach(img=>{img.src=stored;img.hidden=false;img.previousElementSibling.hidden=true})}}catch(e){}const button=document.getElementById("mobileMenu"),nav=document.getElementById("publicNav");if(button&&nav){button.onclick=()=>{const open=nav.classList.toggle("open");button.setAttribute("aria-expanded",String(open));};nav.querySelectorAll("a").forEach(a=>a.onclick=()=>{nav.classList.remove("open");button.setAttribute("aria-expanded","false")})}const show=document.getElementById("showPassword"),input=document.getElementById("passwordInput");if(show&&input)show.onclick=()=>{const visible=input.type==="password";input.type=visible?"text":"password";show.textContent=visible?"Hide":"Show";show.setAttribute("aria-pressed",String(visible))}})();
;(()=>{const a=document.getElementById("publicBudget"),b=document.getElementById("publicSites"),c=document.getElementById("publicEstimate");if(!a||!b||!c)return;const update=()=>{c.textContent=(Math.max(0,Number(a.value)||0)/Math.max(1,Number(b.value)||1)).toLocaleString(undefined,{style:"currency",currency:"AED",maximumFractionDigits:2})};a.oninput=update;b.oninput=update;update()})();
;(()=>{
  const form=document.getElementById("marketPlanner");
  if(!form)return;
  const $=id=>document.getElementById(id);
  const regionCodes="AE SA QA OM BH KW US GB CA AU DE FR IT ES NL CH AT SE NO DK FI IE PT BE PL TR IN PK BD EG JO MA ZA NG KE SG MY ID TH JP KR CN HK NZ BR MX AR PH VN".split(" ");
  const names=typeof Intl.DisplayNames==="function"?new Intl.DisplayNames(["en"],{type:"region"}):null;
  const list=$("marketCountries");
  for(const code of regionCodes){const opt=document.createElement("option");opt.value=names?names.of(code):code;list.appendChild(opt);}
  const advice={
    "Organic search":"Improve relevant landing pages and publish useful content. Measure search performance through Search Console.",
    "Paid search":"Plan a keyword-based ad campaign in your authorized advertising account. Track real sessions and outcomes with GA4.",
    "Organic social":"Publish relevant posts to your own social channels and track audience response with tagged links.",
    "Paid social":"Prepare an approved audience, creative and budget in the advertising platform. Do not launch without review.",
    "Referral partnerships":"Identify relevant partners and arrange mutually beneficial editorial referrals with transparent attribution.",
    "Email newsletter":"Use a consent-based subscriber list, relevant content and an unsubscribe mechanism.",
    "Local search":"Improve accurate business listings and location-specific pages; measure genuine customer actions."
  };
  const money=n=>new Intl.NumberFormat("en-AE",{style:"currency",currency:"AED",maximumFractionDigits:2}).format(n);
  const number=n=>new Intl.NumberFormat("en-AE",{maximumFractionDigits:1}).format(n);
  const bound=(id,min,max)=>Math.max(min,Math.min(max,Number($(id).value)||min));
  function calculate(){
    const country=$("marketCountry").value.trim()||"Choose target market",channel=$("marketChannel").value,days=bound("marketDays",1,365),visits=bound("marketVisits",1,10000000),budget=bound("marketBudget",0,100000000),rate=bound("marketConversion",0,100);
    $("marketSummary").textContent=country;
    $("marketChannelSummary").textContent=channel+" · "+days+" days";
    $("marketDaily").textContent=number(visits/days);
    $("marketCPV").textContent=money(budget/visits);
    $("marketLeads").textContent=number(visits*rate/100);
    $("marketTotal").textContent=money(budget);
    $("marketAdvice").textContent=advice[channel]||"Choose an acquisition channel.";
    return {target_market:country,channel,period_days:days,target_visits:visits,planning_budget_aed:budget,assumed_conversion_rate_percent:rate,daily_visit_target:visits/days,planning_cost_per_target_visit_aed:budget/visits,illustrative_conversions:visits*rate/100,recommendation:advice[channel],disclaimer:"Planning scenario only. No traffic is generated, delivered or guaranteed."};
  }
  form.addEventListener("input",calculate);
  form.addEventListener("change",calculate);
  form.addEventListener("submit",e=>{
    e.preventDefault();
    const data=calculate(),url=URL.createObjectURL(new Blob([JSON.stringify(data,null,2)],{type:"application/json"}));
    const link=document.createElement("a");link.href=url;link.download="ztin-growth-brief.json";document.body.appendChild(link);link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(url),1000);
  });
  calculate();
})();
