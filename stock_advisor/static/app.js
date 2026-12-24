"use strict";
const $=s=>document.querySelector(s);
// Text always goes in as text nodes, so names from outside can never become HTML.
function h(tag,attrs,...kids){const e=document.createElement(tag);for(const[k,v]of Object.entries(attrs||{})){
 if(v==null||v===false)continue;if(k.startsWith("on"))e.addEventListener(k.slice(2),v);else e.setAttribute(k,v===true?"":v)}
 e.append(...kids.flat().filter(x=>x!=null&&x!==false));return e}
const inr=(x,d=2)=>x==null?"–":"₹"+x.toLocaleString("en-IN",{minimumFractionDigits:d,maximumFractionDigits:d});
const pct=x=>x==null?"–":(x>0?"+":"")+x.toFixed(2)+"%";
const cls=x=>x>0?"up":x<0?"down":"";
const ICON={"STRONG BUY":"▲▲",BUY:"▲",HOLD:"■","BOOK PART PROFIT":"◆",WATCH:"◷",NEUTRAL:"–",AVOID:"▼",SELL:"▼","NO DATA":"?"};
const tag=a=>h("span",{class:"tag "+(/BUY/.test(a)?"up":/AVOID|SELL/.test(a)?"down":"")},a?`${ICON[a]||""} ${a}`:"–");
const TABS={suggestions:"Buy suggestions",stocks:"All stocks",watch:"Watchlist and alerts",holdings:"My holdings",track:"Track record",backtest:"Performance",settings:"Settings"};
let st={},res={},local={get capital(){return +localStorage.capital||0},get risk(){return +localStorage.risk||1}},tab="suggestions",wasRunning=false,newest=-1;
function beep(){try{const c=new AudioContext(),o=c.createOscillator();o.frequency.value=660;o.connect(c.destination);o.start();o.stop(c.currentTime+.15)}catch{}}
async function api(url,body){const r=await fetch(url,body?{method:"POST",headers:{"Content-Type":"application/json","X-Advisor":"1"},body:JSON.stringify(body)}:{});
 const j=await r.json().catch(()=>({error:"The app did not answer properly"}));if(!r.ok)throw Error(j.error||"Request failed");return j}
const fail=e=>{$("#err").textContent=e.message||e;$("#err").hidden=false};
function table(cols,rows){return h("div",{class:"wrap"},h("table",{},h("thead",{},h("tr",{},cols.map(c=>h("th",{class:c[2]?"r":null,scope:"col"},c[0])))),
 h("tbody",{},rows.map(r=>h("tr",{},cols.map(c=>h("td",{class:c[2]?"r":null},c[1](r)))))))) }
const link=r=>[h("button",{class:"link",onclick:()=>openStock(r.symbol)},r.symbol),r.name?h("div",{class:"muted small"},r.name):null];
const demo=()=>res.scan?.source==="demo"&&h("div",{class:"note warn"},"Demo data: these companies and prices are made up. Choose a real price source in Settings.");
// How the rules did in testing, shown wherever the app says BUY.
function proof(){const b=res.backtest,ok=b&&b.source===res.scan?.source&&b.overall,see=h("button",{class:"btn small",onclick:()=>{$("#dlg").close();go("backtest")}},"See the test results");
 if(!ok)return h("div",{class:"note warn"},"These rules have not been tested on this data yet, so nobody knows whether following them pays. ",see);
 const x=Math.abs(b.overall.excess).toFixed(2),n=b.trades.toLocaleString("en-IN");
 if(b.excess_ci?.[1]<0)return h("div",{class:"note bad"},h("b",{},"Do not buy on these signals alone. "),`In ${n} simulated past trades they earned ${x} percentage points less per trade than simply holding the average stock. Use this list as a starting point for your own research. `,see);
 if(!(b.excess_ci?.[0]>0))return h("div",{class:"note warn"},`In ${n} simulated past trades these signals did no better than luck would explain. `,see);
 return h("div",{class:"note"},`In ${n} simulated past trades these signals earned ${x} percentage points more per trade than holding the average stock. That may not continue. `,see)}
// Latest fetched price, and what it means for the plan.
function nowPrice(r){const q=st.prices?.[r.symbol],p=r.plan;if(!q)return "–";const x=q.price,note=x<=p.stop?["below the exit price: skip",1]:x>=p.target?["target already passed: skip",1]:x<=p.entry?["within the buy price",0]:["above the buy price: wait",0];
 return[h("b",{},inr(x)),h("div",{class:"small "+(note[1]?"down":"muted")},note[0])]}
function live(){const src=st.source==="kite"?"Kite":"Yahoo Finance, which can lag the market by several minutes";
 return h("p",{class:"row"},h("button",{onclick:e=>{e.target.disabled=true;e.target.textContent="Fetching prices";api("/api/check",{}).then(refresh).catch(fail)}},"Refresh prices now"),h("span",{class:"small muted"},`${st.open?"Market is open.":"Market is closed."} ${st.checked?`Prices fetched ${st.checked} from ${src}.`:"No prices fetched yet."} ${st.open?`Updates by itself every ${st.source==="kite"?"minute":"5 minutes"}.`:""}`),st.problem&&h("span",{class:"small down"},st.problem))}
const VIEWS={
 suggestions(){const s=res.scan;if(!s)return h("div",{class:"note"},"No scan yet. Press “Scan the market”. The first scan downloads five years of prices and can take a while; later ones are quicker.");
  const buys=s.rows.filter(r=>/BUY/.test(r.action));
  return[demo(),h("p",{class:"muted"},`${buys.length} buy suggestions from ${s.rows.length} stocks analysed. Prices as of ${s.session} close. Scanned ${s.at}.`),
  !s.regime_ok&&h("div",{class:"note warn"},"Nifty is below its 200-day average. Buying works less often in falling markets, so the bar for a BUY has been raised."),
  proof(),st.source===s.source&&live(),
  buys.length?table([["Stock",link],["Advice",r=>[tag(r.action),h("div",{class:"small muted"},r.plan.setup)]],["Price now",r=>nowPrice(r),1],["Close at scan",r=>inr(r.close),1],["Buy at or below",r=>h("b",{},inr(r.plan.entry)),1],
   ["Sell at (target)",r=>[h("b",{},inr(r.plan.target)),h("div",{class:"small up"},pct(100*(r.plan.target/r.plan.entry-1)))],1],["Exit if it falls to",r=>[h("b",{},inr(r.plan.stop)),h("div",{class:"small down"},pct(100*(r.plan.stop/r.plan.entry-1)))],1],
   ["Reward : risk",r=>r.plan.rr.toFixed(1),1],["Chart score",r=>r.tech?.toFixed(0),1],["Fundamentals",r=>r.fund==null?"no data":r.fund.toFixed(0),1]],buys)
  :h("div",{class:"note"},"Nothing passes every check today. Staying in cash is a valid result."),
  h("p",{class:"muted small"},"Place it as a limit order and cancel it if it has not filled within 5 trading days. If neither price is hit in 60 trading days, sell. Scores run 0 to 100, where 50 is neutral; they are not probabilities.")]},
 stocks(){const s=res.scan;if(!s)return VIEWS.suggestions();const box=h("div");let q="",a="";
  const draw=()=>{const m=s.rows.filter(r=>(!a||r.action===a)&&(r.symbol+" "+r.name).toLowerCase().includes(q));
   box.replaceChildren(h("p",{class:"muted small"},`${m.length} stocks${m.length>200?", first 200 shown":""}`),table([["Stock",link],["Advice",r=>tag(r.action)],["Why",r=>h("span",{class:"small"},r.reason)],["Price",r=>inr(r.close),1],["Day",r=>h("span",{class:cls(r.change)},pct(r.change)),1],["Chart",r=>r.tech==null?"–":r.tech.toFixed(0),1],["Fundamentals",r=>r.fund==null?"–":r.fund.toFixed(0),1],["RSI",r=>r.rsi==null?"–":r.rsi.toFixed(0),1]],m.slice(0,200)))};
  draw();return[demo(),h("div",{class:"filters"},h("input",{type:"search",placeholder:"Find a stock","aria-label":"Find a stock",oninput:e=>{q=e.target.value.toLowerCase();draw()}}),
   h("select",{"aria-label":"Filter by advice",onchange:e=>{a=e.target.value;draw()}},h("option",{value:""},"All advice"),["STRONG BUY","BUY","WATCH","NEUTRAL","AVOID"].map(x=>h("option",{},x)))),box]},
 async holdings(){if(!st.logged_in)return h("div",{class:"note"},"Log in to Kite to see your holdings with sell, hold and stop-loss advice. ",st.has_key?null:"First add your Kite API key in Settings.");
  const x=await api("/api/holdings");if(!x.length)return h("div",{class:"note"},"No shares in your demat account.");const v=x.reduce((t,r)=>t+r.value,0),p=x.reduce((t,r)=>t+r.pnl,0);
  return[res.scan?.source==="demo"&&h("div",{class:"note warn"},"The last scan used demo data, so there is no advice here yet. Scan with a real price source."),
  h("div",{class:"facts"},h("div",{},"Value",h("b",{},inr(v,0))),h("div",{},"Profit / loss",h("b",{class:cls(p)},inr(p,0)))),
  table([["Stock",r=>res.scan?.rows.some(s=>s.symbol===r.symbol)?link(r):r.symbol],["Advice",r=>[tag(r.action),h("div",{class:"small muted"},r.reason)]],["Qty",r=>r.qty,1],["Average",r=>inr(r.avg),1],["Now",r=>inr(r.ltp),1],["Profit / loss",r=>h("span",{class:cls(r.pnl)},inr(r.pnl,0)," (",pct(r.pnl_pct),")"),1],["Sell if it closes below",r=>inr(r.stop),1],["Next target",r=>inr(r.target),1]],x)]},
 track(){const t=res.track||[];if(!t.length)return h("div",{class:"note"},"Every buy suggestion is saved here and followed automatically, so you can judge the advice before trusting it with money.");
  const d=t.filter(r=>r.exited),avg=d.length?d.reduce((s,r)=>s+r.ret,0)/d.length:null;
  return[demo(),h("div",{class:"facts"},h("div",{},"Finished",h("b",{},d.length)),h("div",{},"Made money",h("b",{},d.length?Math.round(100*d.filter(r=>r.ret>0).length/d.length)+"%":"–")),h("div",{},"Average result after costs",h("b",{class:cls(avg)},pct(avg)))),
  table([["Suggested",r=>r.date],["Stock",link],["Buy at",r=>inr(r.entry),1],["Target",r=>inr(r.target),1],["Stop",r=>inr(r.stop),1],["Status",r=>r.status],["Result",r=>h("span",{class:cls(r.ret)},pct(r.ret)),1]],t)]},
 async watch(){const w=await api("/api/watch"),by=Object.fromEntries((res.scan?.rows||[]).map(r=>[r.symbol,r])),post=(u,b)=>api(u,b).then(refresh).catch(fail);
  const open=w.alerts.filter(a=>!a.fired),done=w.alerts.filter(a=>a.fired);
  const cols=[["Stock",link],["Goes",a=>a.kind==="above"?"at or above":"at or below"],["Price",a=>inr(a.price),1],["Note",a=>a.note||"–"]];
  return[demo(),st.problem&&h("div",{class:"note warn"},st.problem),
  h("p",{},"Open any stock to add it here or to set an alert. Prices are checked every minute in market hours, only while this app is open. ",h("button",{onclick:()=>post("/api/check",{})},"Check prices now"),st.checked&&h("span",{class:"muted small"}," Last checked "+st.checked)),
  h("h2",{},"Watchlist"),w.symbols.length?table([["Stock",x=>link(by[x]||{symbol:x})],["Advice",x=>by[x]?tag(by[x].action):"–"],["Latest price",x=>inr(st.prices[x]?.price??by[x]?.close),1],["Since last scan",x=>{const p=st.prices[x]?.price,c=by[x]?.close,d=p&&c?100*(p/c-1):null;return h("span",{class:cls(d)},pct(d))},1],["Chart score",x=>by[x]?.tech?.toFixed(0)??"–",1],["Fundamentals",x=>by[x]?.fund?.toFixed(0)??"–",1],["",x=>h("button",{onclick:()=>post("/api/watch",{symbol:x,on:false})},"Remove")]],w.symbols):h("div",{class:"note"},"No stocks on your watchlist yet."),
  h("h2",{},"Active alerts"),open.length?table([...cols,["",a=>h("button",{onclick:()=>post("/api/alerts",{remove:a.id})},"Delete")]],open):h("div",{class:"note"},"No active alerts."),
  done.length&&h("h2",{},"Alerts already triggered"),done.length&&table([...cols,["When",a=>a.fired],["",a=>h("button",{onclick:()=>post("/api/alerts",{remove:a.id})},"Delete")]],done)]},
 backtest(){const b=res.backtest,run=h("button",{onclick:()=>api("/api/backtest",{}).then(poll).catch(fail)},"Run the tests"),
  intro=h("p",{},"Replays the buy and sell rules over the downloaded history, and trains a prediction model that is scored only on dates it had not seen. ",run);
  if(!b)return intro;const m=b.model||{},ci=x=>x?`95% range ${pct(x[0])} to ${pct(x[1])}`:"";
  const fact=(l,v,n,c)=>h("div",{},l,h("b",{class:c},v),n&&h("span",{class:"small muted"},n));
  const model=[h("h2",{},"Prediction model: will a stock beat the median stock over 20 trading days?"),h("div",{class:"note "+(m.skilled?"":"warn")},h("b",{},m.verdict)),
   m.accuracy!=null&&h("div",{class:"facts"},fact("Accuracy",m.accuracy+"%",m.accuracy_ci?`a coin flip gets 50%; 95% range ${m.accuracy_ci[0]}% to ${m.accuracy_ci[1]}%`:"a coin flip gets 50%"),fact("AUC",m.auc.toFixed(3),"0.5 is no skill"),fact("Rank correlation",m.ic.toFixed(3),m.ic_ci&&`95% range ${m.ic_ci[0]} to ${m.ic_ci[1]}`),fact("Top 10% of picks",pct(m.top_decile),"versus average, over 20 days, before costs",cls(m.top_decile))),
   m.accuracy!=null&&h("p",{class:"muted small"},`Trained on ${m.trained_on.toLocaleString("en-IN")} samples from ${m.stocks} stocks, ${m.first} to ${m.last}. That is the history downloaded here, not all market history. Scored on ${m.tested_on.toLocaleString("en-IN")} samples. The app’s chart score alone has a rank correlation of ${m.rule_ic}${m.rule_ic_ci?` (95% range ${m.rule_ic_ci[0]} to ${m.rule_ic_ci[1]})`:""}.`),
   m.deciles&&h("h3",{},"Did the forecasts come true?"),m.deciles&&table([["Group",r=>r.decile===10?"10 (best forecasts)":r.decile===1?"1 (worst forecasts)":r.decile],["Forecast chance",r=>r.forecast+"%",1],["What happened",r=>r.actual+"%",1],["Versus average stock",r=>h("span",{class:cls(r.excess)},pct(r.excess)),1]],[...m.deciles].reverse()),
   m.folds?.length&&h("h3",{},"Each test period"),m.folds?.length&&table([["Tested on",r=>r.period],["Trained on earlier samples",r=>r.trained_on.toLocaleString("en-IN"),1],["Accuracy",r=>r.accuracy+"%",1]],m.folds)];
  const dm=b.source==="demo"&&h("div",{class:"note warn"},"These tests ran on made-up demo data and say nothing about real stocks.");
  if(!b.overall)return[intro,dm,h("div",{class:"note warn"},b.verdict),...model];const o=b.overall,good=b.excess_ci?.[0]>0,p=b.portfolio;
  const cols=n=>[[n,r=>r.name],["Trades",r=>r.trades,1],["Made money",r=>r.win_rate+"%",1],["Average result",r=>h("span",{class:cls(r.avg)},pct(r.avg)),1],["Versus average stock",r=>h("span",{class:cls(r.excess)},pct(r.excess)),1],["Profit factor",r=>r.profit_factor??"–",1]];
  return[intro,dm,h("h2",{},"Buy and sell rules"),h("div",{class:"note "+(good?"":"warn")},h("b",{},b.verdict)),
  h("p",{class:"muted"},`${b.trades} trades in ${b.stocks} stocks, ${b.first} to ${b.last}. Each trade is charged ₹${b.cost.toFixed(2)} per ₹100 for taxes, charges and slippage. Run ${b.at}.`),
  h("div",{class:"facts"},fact("Made money",o.win_rate+"%"),fact("Average per trade",pct(o.avg),"",cls(o.avg)),fact("Versus average stock",pct(o.excess),ci(b.excess_ci),cls(o.excess)),fact("Average holding",o.bars+" days")),
  h("h3",{},`One account following the signals, at most ${p.slots} stocks at a time (${p.taken} trades taken)`),lines(p),
  table([["",r=>r.name],["Total return",r=>h("span",{class:cls(r.total)},pct(r.total)),1],["Per year",r=>pct(r.cagr),1],["Worst drawdown",r=>pct(r.drawdown),1],["Volatility",r=>r.volatility+"%",1],["Sharpe ratio",r=>r.sharpe??"–",1]],p.stats),
  h("p",{class:"muted small"},"Dividends are left out for all three. The Sharpe ratio assumes safe money earns 6% a year."),
  h("h3",{},"By type of setup"),table(cols("Setup"),b.by_setup),h("h3",{},"By chart score"),table(cols("Score"),b.by_score),h("h3",{},"By year"),table(cols("Year"),b.by_year),
  h("p",{class:"muted small"},"Fundamentals are not part of these tests because free sources only give today’s figures. Companies that were delisted are missing too, which makes results look better than they were."),...model]},
 async settings(){const ai=await api("/api/ai"),f=h("form",{onsubmit:async e=>{e.preventDefault();const d=Object.fromEntries(new FormData(f));localStorage.capital=d.capital;localStorage.risk=d.risk;try{await api("/api/settings",d);await refresh()}catch(x){fail(x)}}},
  h("h2",{style:"margin:0"},"Prices"),h("label",{},"Price source",h("select",{name:"source"},[["yahoo","Yahoo Finance (free)"],["kite","Kite Connect (needs the paid plan)"],["demo","Demo (made-up data)"]].map(([v,t])=>h("option",{value:v,selected:st.source===v},t)))),
  h("h2",{style:"margin:0"},"Kite"),h("ol",{class:"small",style:"margin:0;padding-left:20px"},h("li",{},"Open ",h("b",{},"developers.kite.trade")," in your browser, sign up and choose ",h("b",{},"Create new app"),". The free Personal type is enough to see your holdings; live prices need the paid Connect type."),h("li",{},"As the redirect URL enter: ",h("code",{},"http://127.0.0.1:"+location.port+"/callback")),h("li",{},"Copy the API key and API secret from there into the boxes below and press Save."),h("li",{},"Press ",h("b",{},"Log in to Kite")," at the top. Kite asks you to do this once a day.")),
  h("label",{},"Kite API key",h("input",{name:"api_key",value:st.api_key,autocomplete:"off"})),
  h("label",{},"Kite API secret",h("input",{name:"api_secret",type:"password",autocomplete:"new-password",placeholder:st.has_key?"Saved. Leave blank to keep it":""})),
  h("h2",{style:"margin:0"},"Local AI (Ollama)"),
  ai.models==null?h("p",{class:"note warn",style:"margin:0"},"Ollama is not running on this computer. Install it from ollama.com and start it. Everything except the written notes and questions works without it."):
   h("label",{},"AI model",h("select",{name:"model"},[...new Set([ai.model,...ai.models])].map(m=>h("option",{selected:m===ai.model,value:m},m+(ai.models.includes(m)?"":" (not downloaded)"))))),
  ai.models&&!ai.models.includes(ai.model)&&h("div",{},h("button",{type:"button",onclick:()=>api("/api/ai/pull",{model:ai.model}).then(poll).catch(fail)},`Download ${ai.model}`)," ",h("span",{class:"small muted"},"A download of a few GB, once.")),
  h("h2",{style:"margin:0"},"Position size"),h("label",{},"Money set aside for shares (₹)",h("input",{name:"capital",type:"number",min:0,value:local.capital||""})),
  h("label",{},"Most you accept losing on one trade (% of that money)",h("input",{name:"risk",type:"number",min:.1,max:10,step:.1,value:local.risk})),
  h("div",{},h("button",{class:"main"},"Save")," ",st.logged_in&&h("button",{type:"button",onclick:()=>api("/api/logout",{}).then(refresh).catch(fail)},"Log out of Kite")));
  return[f,h("p",{class:"muted small"},"Your key, secret, daily login and all data stay on this computer. The app has no code that can place, change or cancel an order or move money. “Review on Kite” only opens Zerodha’s own page with the details filled in; nothing happens unless you confirm it there.")]}
};
async function render(){const mine=tab;if(!$("#dlg").open)dispose();$("#nav").replaceChildren(...Object.entries(TABS).map(([k,v])=>h("button",{"aria-current":k===tab?"page":null,onclick:()=>go(k)},v)));
 try{const v=await VIEWS[tab]();if(mine===tab)$("#view").replaceChildren(...[v].flat().filter(Boolean))}catch(e){if(mine===tab)$("#view").replaceChildren();fail(e)}}
function go(t){tab=TABS[t]?t:"suggestions";$("#err").hidden=true;history.replaceState(0,"","#"+tab);render()}
async function refresh(){st=await api("/api/status");res=await api("/api/results");head();render()}
function head(){$("#who").textContent=st.logged_in?`Kite: ${st.user||"logged in"} (read-only)`:"";$("#login").hidden=st.logged_in;$("#login").textContent=st.has_key?"Log in to Kite":"Connect Kite";$("#login").onclick=st.has_key?null:e=>{e.preventDefault();go("settings")};
 const ev=st.events||[];$("#events").hidden=!ev.length;if(ev.length)$("#events").replaceChildren(h("b",{},"Alerts"),...ev.slice(0,8).map(e=>h("div",{},`${e.at}  ${e.symbol} ${e.text}`)),h("button",{onclick:()=>api("/api/seen",{}).then(()=>{$("#events").hidden=true})},"Dismiss"));
 if(ev[0]&&ev[0].id>newest){if(newest>=0)beep();newest=ev[0].id}else if(newest<0)newest=0;
 const j=st.job;$("#scan").disabled=j.running;$("#job").hidden=!j.running;
 if(j.running)$("#job").replaceChildren(h("div",{},`${j.text}${j.total?` (${j.done} of ${j.total})`:""}`),h("progress",j.total?{value:j.done,max:j.total}:{}))}
async function poll(){try{st=await api("/api/status");head();if(st.job.running){wasRunning=true;setTimeout(poll,1000)}else if(wasRunning){wasRunning=false;await refresh();if(st.job.error)fail(st.job.error)}}catch(e){fail(e);if(wasRunning)setTimeout(poll,3000)}}
$("#scan").onclick=()=>{$("#err").hidden=true;api("/api/scan",{}).then(poll).catch(fail)};

const css=v=>getComputedStyle(document.documentElement).getPropertyValue(v).trim();
let charts=[];const dispose=()=>{charts.forEach(c=>c.remove());charts=[]};
const LW=LightweightCharts,solid=c=>({type:"solid",color:c});
const base=()=>({autoSize:true,layout:{background:solid(css("--card")),textColor:css("--ink2"),panes:{separatorColor:css("--line")}},grid:{vertLines:{visible:false},horzLines:{color:css("--line")}},rightPriceScale:{borderColor:css("--line")},timeScale:{borderColor:css("--line")},crosshair:{mode:0}});
const S={"20-day average":[["sma20","--s3"]],"50-day average":[["sma50","--s1"]],"200-day average":[["sma200","--s2"]],"Bollinger bands":[["bb_up","--ink2"],["bb_low","--ink2"]],Supertrend:[["supertrend","--s5"]]};
function stockChart(d){const box=h("div",{class:"chart",role:"img","aria-label":`${d.row.symbol} price chart`}),c=d.candles,read=h("div",{class:"small muted"},"Scroll to zoom, drag to move, point at a day for its prices.");
 let on=new Set(["50-day average","200-day average"]),pane="RSI",range=250,ch;
 const line=(k,col,p=0)=>ch.addSeries(LW.LineSeries,{color:css(col),lineWidth:2,priceLineVisible:false,lastValueVisible:false,crosshairMarkerVisible:false},p).setData(c.map((x,i)=>d.indicators[k][i]==null?{time:x[0]}:{time:x[0],value:d.indicators[k][i]}));
 const draw=()=>{if(ch){charts=charts.filter(x=>x!==ch);ch.remove()}ch=LW.createChart(box,base());charts.push(ch);
  const g=css("--good"),b=css("--bad"),k=ch.addSeries(LW.CandlestickSeries,{upColor:css("--card"),downColor:b,borderUpColor:g,borderDownColor:b,wickUpColor:g,wickDownColor:b});k.setData(c.map(x=>({time:x[0],open:x[1],high:x[2],low:x[3],close:x[4]})));
  const v=ch.addSeries(LW.HistogramSeries,{priceScaleId:"vol",color:css("--line"),priceFormat:{type:"volume"},priceLineVisible:false,lastValueVisible:false});v.setData(c.map(x=>({time:x[0],value:x[5]})));ch.priceScale("vol").applyOptions({scaleMargins:{top:.85,bottom:0}});
  for(const n of on)for(const[a,col]of S[n])line(a,col);
  const mark=(price,title,col)=>k.createPriceLine({price,title,color:css(col),lineStyle:2,lineWidth:1,axisLabelVisible:true}),p=d.row.plan;
  if(p&&/BUY/.test(d.row.action)){mark(p.target,"Target","--good");mark(p.entry,"Buy","--ink2");mark(p.stop,"Stop","--bad")}else{if(d.resistances[0])mark(d.resistances[0].price,"Resistance","--ink2");if(d.supports[0])mark(d.supports[0].price,"Support","--ink2")}
  if(pane==="RSI"){line("rsi","--s1",1)}else if(pane==="MACD"){ch.addSeries(LW.HistogramSeries,{color:css("--line"),priceLineVisible:false,lastValueVisible:false},1).setData(c.map((x,i)=>({time:x[0],value:d.indicators.hist[i]??0})));line("macd","--s1",1);line("signal","--s2",1)}
  if(pane!=="None")ch.panes()[1].setHeight(100);
  ch.timeScale().setVisibleLogicalRange({from:c.length-range,to:c.length+3});
  ch.subscribeCrosshairMove(e=>{const x=e.logical==null?null:c[Math.round(e.logical)],i=Math.round(e.logical);if(x)read.textContent=`${x[0]}  Open ${inr(x[1])}  High ${inr(x[2])}  Low ${inr(x[3])}  Close ${inr(x[4])}  Volume ${x[5].toLocaleString("en-IN")}  RSI ${d.indicators.rsi[i]??"–"}`})};
 const btn=(t,act,press)=>{const e=h("button",{type:"button","aria-pressed":String(press()),onclick:()=>{act();draw();bar.querySelectorAll("button").forEach(q=>q.setAttribute("aria-pressed",String(q.press())))}},t);e.press=press;return e};
 const swatch=n=>h("i",{style:`display:inline-block;width:12px;border-top:3px solid var(${S[n][0][1]});vertical-align:middle;margin-right:6px`});
 const bar=h("div",{class:"row"},[["3 months",62],["1 year",250],["3 years",750]].map(([t,n])=>btn(t,()=>range=n,()=>range===n)),h("span",{class:"muted"},"|"),Object.keys(S).map(n=>{const b=btn(n,()=>on.has(n)?on.delete(n):on.add(n),()=>on.has(n));b.prepend(swatch(n));return b}),h("span",{class:"muted"},"|"),["RSI","MACD"].map(n=>btn(n,()=>pane=pane===n?"None":n,()=>pane===n)));
 setTimeout(draw);return[bar,box,read]}
function lines(p){const names=Object.keys(p.lines),cols=["--s1","--s2","--s3"],box=h("div",{class:"chart",role:"img","aria-label":"Growth of 100 rupees"}),read=h("div",{class:"small muted"},"₹100 at the start. Point at the chart for values.");
 setTimeout(()=>{if(!box.isConnected)return;const ch=LW.createChart(box,base());charts.push(ch);names.forEach((n,k)=>ch.addSeries(LW.LineSeries,{color:css(cols[k]),lineWidth:2,priceLineVisible:false}).setData(p.dates.map((t,i)=>({time:t,value:p.lines[n][i]}))));ch.timeScale().fitContent();
  ch.subscribeCrosshairMove(e=>{const i=e.logical==null?-1:Math.round(e.logical);if(p.dates[i])read.textContent=`${p.dates[i]}  `+names.map(n=>`${n}: ₹${p.lines[n][i]}`).join("   ")})},60);
 return h("div",{},h("div",{class:"legend"},names.map((n,k)=>h("span",{},h("i",{style:`border-color:var(${cols[k]})`}),n))),box,read)}
function vote(name,v){const f=v==null?0:Math.abs(v)*50;return h("div",{class:"vote"},h("span",{},name),h("span",{class:"bar"},h("i",{style:`width:${f}%;left:${v<0?50-f:50}%;background:var(--${v<0?"bad":"good"})`})),h("span",{class:"small muted"},v==null?"no data":v>.15?"bullish":v<-.15?"bearish":"neutral"))}
const sec=(t,...k)=>h("section",{class:"sec"},h("h2",{},t),...k);
// Turns the AI's simple markdown into elements. Everything stays text; no HTML is ever parsed.
function prose(t){return t.split("\n").map(l=>/^#+ /.test(l)?h("h4",{},l.replace(/^#+ /,"")):h("div",{},l.split(/\*\*/).map((x,i)=>i%2?h("b",{},x):x)))}
function aiBox(sym){const out=h("div"),hist=[],q=h("input",{placeholder:"Ask about this stock","aria-label":"Ask about this stock",style:"flex:1;min-width:200px"});let busy=false;
 const ask=async question=>{if(busy)return;busy=true;const a=h("div",{class:"answer"},"Thinking. A computer without a graphics card can take a minute or more.");out.append(question?h("div",{class:"answer"},h("b",{},question)):"",a);let t="";
  try{const r=await fetch("/api/ai/ask",{method:"POST",headers:{"Content-Type":"application/json","X-Advisor":"1"},body:JSON.stringify({symbol:sym,question,history:hist})});if(!r.ok)throw Error((await r.json()).error);
   const rd=r.body.getReader(),dec=new TextDecoder();let buf="";for(;;){const{done,value}=await rd.read();if(done)break;buf+=dec.decode(value,{stream:true});const ls=buf.split("\n");buf=ls.pop();for(const l of ls){const j=JSON.parse(l);if(j.error)throw Error(j.error);if(j.t){t+=j.t;a.replaceChildren(...prose(t))}
    if(j.done){if(!t)a.textContent="The model gave no answer. Try again or choose another model.";if(j.unsupported.length)a.append(h("div",{class:"note warn small"},"Check these numbers, which are not in the app’s data: "+j.unsupported.join(", ")))}}}
   hist.push({role:"user",content:question||"Write a research note."},{role:"assistant",content:t})}catch(e){a.textContent=e.message}busy=false};
 return[h("p",{class:"muted small"},"Written by the AI on this computer from the facts on this page. It can be wrong or mix up what a number means, so check it against the tables here. It cannot see your account and does not decide the advice."),h("form",{class:"row",style:"max-width:none;display:flex",onsubmit:e=>{e.preventDefault();if(q.value.trim()){ask(q.value.trim());q.value=""}}},h("button",{type:"button",onclick:()=>ask()},"Write a research note"),q,h("button",{},"Ask")),out]}
function order(r,side,price,stop){const max=local.capital,risk=max*local.risk/100,n=side==="BUY"&&max&&stop<price?Math.floor(Math.min(risk/(price-stop),.2*max/price)):1;
 const qty=h("input",{type:"number",min:1,step:1,value:Math.max(1,n),"aria-label":"Quantity",style:"width:100px"}),px=h("input",{type:"number",min:.05,step:.01,value:price,"aria-label":"Limit price",style:"width:120px"}),sum=h("span",{class:"small muted"});
 const upd=()=>{const loss=side==="BUY"&&stop<+px.value?`, loses about ${inr(qty.value*(px.value-stop),0)} if the stop is hit`:"";sum.textContent=`${inr(qty.value*px.value,0)} in total${loss}`};qty.oninput=px.oninput=upd;upd();
 const go=()=>{if(!(+qty.value>=1&&Number.isInteger(+qty.value)&&+px.value>0))return fail("Enter a whole quantity and a price above zero");
  const f=h("form",{method:"post",action:"https://kite.zerodha.com/connect/basket"},h("input",{type:"hidden",name:"api_key",value:st.api_key}),h("input",{type:"hidden",name:"data",value:JSON.stringify([{variety:"regular",tradingsymbol:r.symbol,exchange:"NSE",transaction_type:side,order_type:"LIMIT",price:+px.value,quantity:+qty.value,product:"CNC",readonly:false}])}));document.body.append(f);f.submit()};
 return h("div",{},h("div",{class:"row"},side==="BUY"?"Buy":"Sell",qty,"shares at",px,sum),h("div",{class:"row",style:"margin-top:8px"},st.source==="demo"?h("span",{class:"small muted"},"Not available for made-up companies."):st.api_key?h("button",{type:"button",onclick:go},"Review on Kite"):h("span",{class:"small muted"},"Add your Kite API key in Settings to open this on Kite, or type it into Kite yourself.")),
  h("p",{class:"small muted"},"This opens Zerodha’s own page with the details filled in. Only you can confirm it there.",side==="BUY"&&max&&n<1?" At your risk limit even one share is too much.":"",side==="BUY"&&!max?" Enter your budget in Settings to get a suggested quantity.":""))}
async function openStock(sym){try{const d=await api("/api/stock/"+encodeURIComponent(sym)),r=d.row,p=r.plan,f=d.fundamentals,buy=/BUY/.test(r.action),P=d.profile||{},A=P.about||{},H=r.holding;let watched=d.watched;
 const say=h("span",{class:"small muted",role:"status"}),alertAt=(kind,price,note)=>api("/api/alerts",{symbol:sym,kind,price,note}).then(()=>{say.textContent=`Alert set at ${inr(+price)}`}).catch(e=>{say.textContent=e.message});
 const wb=h("button",{onclick:()=>api("/api/watch",{symbol:sym,on:!watched}).then(()=>{watched=!watched;wb.textContent=watched?"Remove from watchlist":"Add to watchlist"}).catch(e=>{say.textContent=e.message})},watched?"Remove from watchlist":"Add to watchlist");
 const kind=h("select",{"aria-label":"Alert when price is"},h("option",{value:"above"},"rises to"),h("option",{value:"below"},"falls to")),ap=h("input",{type:"number",min:.05,step:.01,value:r.close,"aria-label":"Alert price",style:"width:120px"});
 const cr=x=>x==null?"–":x.toLocaleString("en-IN",{maximumFractionDigits:0}),yc=["Sales","Operating profit","Net profit","Total debt","Shareholders' equity","Operating cash flow","Free cash flow"].filter(k=>(P.years||[]).some(y=>y[k]!=null));
 $("#dlg").replaceChildren(h("div",{},h("div",{class:"top"},h("div",{},h("h2",{style:"margin:0"},r.symbol," ",tag(r.action)),h("div",{class:"muted"},A.longName||r.name,A.industry?" · "+A.industry:"")),h("button",{onclick:()=>$("#dlg").close()},"Close")),
 h("p",{},r.reason+"."),buy&&proof(),h("div",{class:"facts"},...[...(st.prices[sym]?[[`Latest price, fetched ${st.prices[sym].at}`,inr(st.prices[sym].price)]]:[]),["Close at scan",inr(r.close)],...(buy?[["Buy at or below",inr(p.entry)],["Sell at",inr(p.target)],["Stretch target",inr(p.target2)],["Exit if it falls to",inr(p.stop)]]:H?[["If you own it",H[0]],["Sell if it closes below",inr(H[2])],["Next target",inr(H[3])]]:[]),["Chart score",r.tech?.toFixed(0)??"–"],["Fundamentals",r.fund?.toFixed(0)??"no data"],...(d.forecast!=null&&res.backtest?.model?.skilled?[["Model group (10 is best)",d.forecast]]:[])].map(([a,b])=>h("div",{class:"small muted"},a,h("b",{style:"color:var(--ink)"},b)))),
 buy&&h("p",{class:"muted small"},p.note+"."),d.forecast!=null&&res.backtest?.model?.skilled&&h("p",{class:"muted small"},(m=>`In tests on unseen dates, stocks in model group ${m.decile} beat the median stock ${m.actual}% of the time over 20 trading days.`)(res.backtest.model.deciles.find(m=>m.decile===d.forecast))),h("div",{class:"row"},wb,"Alert me when it",kind,ap,h("button",{onclick:()=>alertAt(kind.value,ap.value,"")},"Set alert"),buy&&h("button",{onclick:async()=>{await alertAt("below",p.entry,"Buy level");await alertAt("above",p.target,"Target");await alertAt("below",p.stop,"Stop: exit level");say.textContent="Alerts set at the buy, target and stop prices"}},"Alert at buy, target and stop"),say),
 h("div",{style:"height:10px"}),...stockChart(d),r.patterns.length?h("p",{},"Recent patterns: "+r.patterns.join(", ")):"",
 sec("Risks",h("ul",{},d.risks.map(x=>h("li",{},x)))),
 sec("Ask the local AI",...aiBox(sym)),
 sec("The company",h("p",{},A.longBusinessSummary||(P.about?"No description was available.":"Company details could not be fetched just now. Close this and open it again to retry.")),h("div",{class:"facts"},...[["Market value",A.marketCap&&`₹${cr(A.marketCap/1e7)} crore`],["Employees",A.fullTimeEmployees&&cr(A.fullTimeEmployees)],["Based in",A.city],["Promoters and insiders",A.heldPercentInsiders!=null&&(100*A.heldPercentInsiders).toFixed(1)+"%"],["Institutions",A.heldPercentInstitutions!=null&&(100*A.heldPercentInstitutions).toFixed(1)+"%"],["Yearly dividend",A.dividendRate&&inr(A.dividendRate)]].filter(x=>x[1]).map(([a,b])=>h("div",{class:"small muted"},a,h("b",{style:"color:var(--ink);font-size:15px"},b)))),
  h("h3",{},"Price history"),h("div",{class:"facts"},d.history.map(x=>h("div",{class:"small muted"},x.period,h("b",{class:cls(x.ret),style:"font-size:15px"},pct(x.ret)))))),
 yc.length>0&&sec("Financial performance",h("p",{class:"small muted"},`${P.currency==="INR"?"₹ crore":P.currency+", in units of 10 million"}, years ending as shown.`),table([["",k=>k],...P.years.slice(-5).map(y=>[y.year,k=>cr(y[k]),1])],yc)),
 d.peers.length>1&&sec("Market position",h("p",{class:"small muted"},"Largest companies in the same industry, among those whose fundamentals this app looked up."),table([["Rank",x=>x.rank],["Company",x=>x.me?h("b",{},x.symbol):x.symbol],["Market value (₹ crore)",x=>cr(x.mcap),1],["Fundamentals",x=>x.fund?.toFixed(0)??"–",1],["Chart score",x=>x.tech?.toFixed(0)??"–",1]],d.peers)),
 sec("Every method",h("div",{class:"cols"},...Object.keys(d.groups).map(g=>h("div",{},h("h3",{},g),d.votes.filter(v=>v.group===g).map(v=>vote(v.method,v.vote)))),
 h("div",{},h("h3",{},"Support and resistance"),[...d.resistances.slice(0,4).reverse().map(x=>["Resistance",x]),...d.supports.slice(0,4).map(x=>["Support",x])].map(([t,x])=>h("div",{class:"small"},`${t} ${inr(x.price)} `,h("span",{class:"muted"},x.kind+(x.kind==="Swing level"?`, touched ${x.touches}×`:""))))),
 h("div",{},h("h3",{},"Fundamentals"),f?f.items.map(i=>h("div",{class:"small"},`${i.name}: ${i.value} `,h("span",{class:"muted"},i.score>=67?"good":i.score>=34?"fair":"poor"))):h("div",{class:"small muted"},"Not available. Only the strongest charts and your holdings are looked up.")))),
 P.news?.length>0&&sec("Recent news",h("ul",{},P.news.map(n=>h("li",{},h("a",{href:n.url,target:"_blank",rel:"noopener noreferrer"},n.title),h("span",{class:"small muted"},` ${n.source} ${n.date}`))))),
 (buy||H?.[0]==="SELL")&&sec(buy?"Buy it on Kite":"Sell it on Kite",buy&&proof(),buy?order(r,"BUY",p.entry,p.stop):order(r,"SELL",r.close,0))));$("#dlg").showModal();$("#dlg").scrollTop=0}catch(e){fail(e)}}
$("#dlg").addEventListener("close",()=>{dispose();if(tab==="watch"||tab==="backtest")render()});
setInterval(async()=>{if(!st.job?.running)try{const was=st.checked;st=await api("/api/status");head();if(st.checked!==was&&tab==="suggestions"&&!$("#dlg").open)render()}catch{}},30000);
tab=TABS[location.hash.slice(1)]?location.hash.slice(1):"suggestions";
refresh().then(poll).catch(fail);
