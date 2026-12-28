(async function(){
let D;
try{
  const r = await fetch('/api/bootstrap');
  if(!r.ok) throw new Error('HTTP '+r.status);
  D = await r.json();
}catch(e){
  document.body.innerHTML = '<div style="max-width:640px;margin:80px auto;font:14px/1.8 -apple-system,\'Microsoft YaHei\',sans-serif;color:#333"><h2>无法连接后端</h2><p>请在 workbench 目录运行 <code>python server.py</code>，再访问 <code>http://127.0.0.1:8765/</code>。</p><p style="color:#888">错误：'+String(e.message||e)+'</p></div>';
  return;
}
const NAMES = D.names, INDS = D.inds;
const REJ = {NO_FIN:'数据不足',EPS_NEG:'EPS 为负',PE_RANGE:'PE 超限',ROE_LOW:'扣非ROE过低',YSTZ_LOW:'营收增速不足',NP_NEG:'归母净利同比≤0',DEDS_LOW:'扣非占比不足',G_NEG:'扣非增速≤0',PEG_RANGE:'PEG 超限',PAYOUT_RANGE:'支付率超限',DY_LOW:'股息率不足',MCAP_LOW:'流通市值不足'};
const RSIDE = {rebalance_in:'新进买入',rebalance_out:'调出卖出',rebalance_trim:'超配削减',pending_sell:'顺延卖出'};
const EXIT_TXT = {rebalance_out:'调出卖出',pending_sell:'顺延卖出',trim:'减仓','':''};

const DEF_CFG = {init_cash: D.meta.init_cash, fee_buy: D.meta.fee_buy, fee_sell: D.meta.fee_sell, top_n: D.meta.default_N,
  max_single: (D.meta.max_single!=null ? D.meta.max_single : 0.10)};
const VARIANTS = D.meta.variant_list.slice();

const DEFAULTS = {freq:'Q', dy_min:2.5, payout_min:0.30, payout_max:1.00, pe_max:25, roe_min:3, ded_share_min:0.80,
  ystz_min:5, g_cap:100, peg_min:0.20, peg_max:1.50, w_peg:0.40, w_dy:0.30, w_roe:0.30,
  buffer:15, ind_cap:0.30, min_mcap:0, use_dy_filter:true, use_buffer:true, use_ind_cap:true};

const GROUPS = [
  {t:'分红与股息', items:[
    {k:'payout_min', l:'支付率下限', u:'%', scale:100, step:1},
    {k:'payout_max', l:'支付率上限', u:'%', scale:100, step:1},
    {k:'dy_min', l:'近 3 年股息率 ≥', u:'%', step:0.1},
  ]},
  {t:'估值与质量', items:[
    {k:'pe_max', l:'PE(TTM) 上限', u:'倍', step:1},
    {k:'roe_min', l:'扣非 ROE >', u:'%', step:0.5},
    {k:'ded_share_min', l:'扣非净利占比 ≥', u:'%', scale:100, step:1},
  ]},
  {t:'成长与 PEG', items:[
    {k:'peg_min', l:'PEG 下限', step:0.05},
    {k:'peg_max', l:'PEG 上限', step:0.05},
    {k:'g_cap', l:'扣非增速封顶', u:'%', step:5},
    {k:'ystz_min', l:'营收同比 >', u:'%', step:1},
  ]},
  {t:'打分权重', items:[
    {k:'w_peg', l:'PEG 分位', step:0.05},
    {k:'w_dy', l:'股息率分位', step:0.05},
    {k:'w_roe', l:'扣非 ROE 分位', step:0.05},
  ]},
  {t:'组合约束', items:[
    {k:'buffer', l:'缓冲排名', u:'名', step:1},
    {k:'ind_cap', l:'行业上限', u:'%', scale:100, step:5},
    {k:'min_mcap', l:'流通市值下限 ≥', u:'亿', step:5},
  ]},
  {t:'条款开关', items:[
    {k:'use_dy_filter', l:'股息率过滤', type:'bool'},
    {k:'use_buffer', l:'排名缓冲', type:'bool'},
    {k:'use_ind_cap', l:'行业上限', type:'bool'},
  ]},
];

const C = {code:0,name:1,ind:2,pe:3,roe:4,ystz:5,g:6,dy:7,payout:8,deds:9,npneg:10,miss:11,rej:12,pass:13,rank:14,score:15,mcap:16};
const T = {code:0,name:1,side:2,price:3,shares:4,amount:5,reason:6};
const H = {code:0,name:1,shares:2,avg:3,px:4,mv:5,pnl:6,w:7,date:8,open:9,pxEnd:10,ret:11,contrib:12,exit:13,exitDate:14,exitPx:15,pxStart:16};

const pct = (v,d=1)=> (v>=0?'+':'')+(v*100).toFixed(d)+'%';
const pct2 = v=> (v*100).toFixed(2)+'%';
const num = (v,d=2)=> (v==null?'—':Number(v).toLocaleString('zh-CN',{minimumFractionDigits:d,maximumFractionDigits:d}));
const r2 = v=> Math.round(v*100)/100, r3 = v=> Math.round(v*1000)/1000, r4 = v=> Math.round(v*10000)/10000;
const esc = s=> String(s).replace(/[&<>"]/g, c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const qOf = d=>{const m=+d.slice(5,7); return d.slice(0,4)+'Q'+(Math.floor((m-1)/3)+1);};
const wan = v=> Math.abs(v)>=10000 ? (Math.round(v/1000)/10)+' 万' : Math.round(v)+' 元';
const padTo = (arr, n)=> arr.length >= n ? arr.slice(0, n) : arr.concat(new Array(n - arr.length).fill(null));
function todayStr(){
  const d = new Date(), p = n=> String(n).padStart(2,'0');
  return d.getFullYear()+'-'+p(d.getMonth()+1)+'-'+p(d.getDate());
}
/* 实盘交易日轴：回测 nav_dates + 账本延伸日期（来自 data/index.json） */
function liveDatesX(){
  const L = state.ledger;
  const extra = (L && L.live_dates && L.live_dates.length) ? L.live_dates : [];
  return extra.length ? D.nav_dates.concat(extra) : D.nav_dates;
}

/* ---------- 口径徽标：回测 / 模拟盘 / 实盘 / 计划 ---------- */
const SCOPE_LABEL = {bt:'回测', paper:'模拟盘', live:'实盘', plan:'计划'};
function scopeTag(k){ const c = SCOPE_LABEL[k] ? k : 'bt'; return `<span class="scope ${c}">${SCOPE_LABEL[k]||k}</span>`; }

const LATEST = D.periods[D.periods.length-1].d;
const BASE_CFG = {init_cash: D.meta.init_cash, fee_buy: D.meta.fee_buy, fee_sell: D.meta.fee_sell, top_n: D.meta.default_N};
const state = {
  tab: 'cfg',
  cfg: Object.assign({}, DEF_CFG),
  pickPeriod: LATEST, pickFilter: 'all', pickReason: '', pickLimit: 80,
  tradePeriod: null, tradeMode: 'paper', fills: {}, extraFills: {},
  ledger: null,
  account: null,
  holdPeriod: LATEST, holdOpen: null,
  perOpen: null, perPage: 15, perPageCur: 1, perScope: 'paper',
  retScope: 'paper',
  simPeriod: LATEST,
  nextSource: 'ledger', nextSourceTouched: false, nextTradeDate: '',
  versions: [], activeVer: 'v3',
  cashFlows: [],
};
const VKEY = 'sc_proto_versions_v1', CKEY = 'sc_proto_cfg_v1', PKEY = 'sc_proto_perpage_v1';
try{ const p = Math.floor(Number(localStorage.getItem(PKEY))); if(p>=1) state.perPage = p; }catch(e){}
try{ state.versions = JSON.parse(localStorage.getItem(VKEY) || '[]'); }catch(e){ state.versions = []; }
try{
  const c = JSON.parse(localStorage.getItem(CKEY) || 'null');
  if(c){
    const m = Object.assign({}, DEF_CFG, c);
    if(!(m.max_single>=0 && m.max_single<=1)) m.max_single = DEF_CFG.max_single;
    if(VARIANTS.includes(m.top_n) && m.init_cash>0 && m.fee_buy>=0 && m.fee_sell>=0) state.cfg = m;
  }
}catch(e){}

async function api(path, opt){
  const r = await fetch(path, Object.assign({headers:{'Content-Type':'application/json'}}, opt||{}));
  const d = await r.json().catch(()=>({}));
  if(!r.ok) throw new Error(d.error || ('HTTP '+r.status));
  return d;
}

/* ---------- 配置 / 变体 / 净值重算 ---------- */
function kOf(cfg){ return (cfg||state.cfg).init_cash / D.meta.init_cash; }
function curV(){ return D.variants[String(state.cfg.top_n)]; }
function varPeriods(N){
  const v = D.variants[String(N)];
  return D.periods.map(p=>{ const ch = v.chosen[p.d] || []; return Object.assign({}, p, {chosen: ch, n_chosen: ch.length}); });
}
function curPeriods(){ return varPeriods(state.cfg.top_n); }

const _adjCache = {};
function adjFor(cfg){
  const key = cfg.top_n+'|'+cfg.init_cash+'|'+cfg.fee_buy+'|'+cfg.fee_sell;
  if(_adjCache[key]) return _adjCache[key];
  const v = D.variants[String(cfg.top_n)], k = cfg.init_cash / D.meta.init_cash;
  const dB = cfg.fee_buy - D.meta.fee_buy, dS = cfg.fee_sell - D.meta.fee_sell;
  const deltaBy = {}, feeBy = {};
  Object.keys(v.trades).forEach(d=> v.trades[d].forEach(t=>{
    const amt = t[T.amount] * k, isB = t[T.side]==='B';
    deltaBy[d] = (deltaBy[d]||0) + amt * (isB ? dB : dS);
    feeBy[d] = (feeBy[d]||0) + amt * (isB ? cfg.fee_buy : cfg.fee_sell);
  }));
  const raw = [], cash = [], feeCum = [];
  let cd = 0, cf = 0;
  D.nav_dates.forEach((d,i)=>{
    cd += deltaBy[d] || 0; cf += feeBy[d] || 0;
    raw.push(k * v.nav.raw[i] - cd);
    cash.push(k * v.nav.cash[i] - cd);
    feeCum.push(cf);
  });
  const out = {raw, cash, feeCum, k};
  _adjCache[key] = out;
  return out;
}
function perfOf(raw, dates){
  dates = dates || D.nav_dates;
  const n = raw.length;
  const total = raw[n-1]/raw[0] - 1;
  const years = n / 243;
  const ann = Math.pow(raw[n-1]/raw[0], 1/years) - 1;
  let peak = raw[0], mdd = 0, mddStart = 0, mddEnd = 0, curPeak = 0;
  for(let i=0;i<n;i++){
    if(raw[i] > peak){ peak = raw[i]; curPeak = i; }
    const dd = raw[i]/peak - 1;
    if(dd < mdd){ mdd = dd; mddStart = curPeak; mddEnd = i; }
  }
  const rets = [];
  for(let i=1;i<n;i++) rets.push(raw[i]/raw[i-1] - 1);
  const mu = rets.reduce((a,b)=>a+b,0)/rets.length;
  const sd = Math.sqrt(rets.reduce((a,b)=>a+(b-mu)*(b-mu),0)/rets.length);
  const vol = sd * Math.sqrt(252);
  const sharpe = vol>0 ? (ann-0.02)/vol : 0;
  const calmar = mdd<0 ? ann/Math.abs(mdd) : 0;
  const mv = {};
  dates.forEach((d,i)=> mv[d.slice(0,7)] = raw[i]);
  const ms = Object.keys(mv).sort(); const mrets = [];
  for(let i=1;i<ms.length;i++) mrets.push(mv[ms[i]]/mv[ms[i-1]] - 1);
  const month_win = mrets.length ? mrets.filter(x=>x>0).length/mrets.length : 0;
  const yv = {};
  dates.forEach((d,i)=> yv[d.slice(0,4)] = raw[i]/raw[0]);
  const ys = Object.keys(yv).sort(); const yearly = {};
  ys.forEach((y,i)=> yearly[y] = i===0 ? yv[y]-1 : yv[y]/yv[ys[i-1]]-1);
  return {total, ann, mdd, vol, sharpe, calmar, month_win, yearly, mddStart:dates[mddStart], mddEnd:dates[mddEnd]};
}
function statsOf(cfg){
  const a = adjFor(cfg), p = perfOf(a.raw), v = D.variants[String(cfg.top_n)], k = a.k;
  let buy = 0, sell = 0, ntr = 0;
  Object.keys(v.trades).forEach(d=> v.trades[d].forEach(t=>{
    const amt = t[T.amount]*k;
    if(t[T.side]==='B') buy += amt; else sell += amt;
    ntr++;
  }));
  const avgNav = a.raw.reduce((x,y)=>x+y,0)/a.raw.length;
  const years = D.nav_dates.length/243;
  const turn = (buy+sell)/2/avgNav/years;
  const avgPos = v.nav.npos.reduce((x,y)=>x+y,0)/v.nav.npos.length;
  let cashSum = 0;
  D.nav_dates.forEach((d,i)=> cashSum += v.nav.cash[i]/v.nav.raw[i]);
  const cashRatio = cashSum / D.nav_dates.length;
  return Object.assign({}, p, {buy, sell, ntr, turn, avgPos, cashRatio,
    fees: a.feeCum[a.feeCum.length-1], finalNav: a.raw[a.raw.length-1], init: cfg.init_cash});
}
function yearlyOf(series, dates){
  dates = dates || D.nav_dates;
  const yv = {};
  dates.forEach((d,i)=> yv[d.slice(0,4)] = series[i]);
  const ys = Object.keys(yv).sort(); const out = {};
  ys.forEach((y,i)=> out[y] = i===0 ? yv[y]-1 : yv[y]/yv[ys[i-1]]-1);
  return out;
}

/* ---------- 头部信息 ---------- */
function tabScope(){
  if(state.tab==='trade') return state.tradeMode==='manual' ? 'live' : 'paper';
  if(state.tab==='hold') return (state.tradeMode==='manual' && state.ledger && state.ledger.exists) ? 'live' : 'bt';
  if(state.tab==='next') return 'plan';
  return 'bt';
}
function renderMeta(){
  const c = state.cfg;
  const msTxt = c.max_single>0 ? Math.round(c.max_single*10000)/100+'%' : '不限';
  document.getElementById('meta').innerHTML = [scopeTag(tabScope())].concat([
    '行情截至 '+D.meta.data_as_of+' 收盘', '财报 '+D.meta.report_as_of,
    '初始资金 '+wan(c.init_cash), '费率 '+pct2(c.fee_buy)+' / '+pct2(c.fee_sell),
    '持股上限 '+c.top_n+' 只', '单只上限 '+msTxt, '规则 '+state.activeVer,
  ].map(t=>`<span class="chip">${t}</span>`)).join('');
}

/* ---------- 实盘账本：回填数据与刷新 ---------- */
function fillsFromList(list){
  const byKey = {}, extra = {};
  (list||[]).forEach(f=>{
    if(!f.plan_key){
      (extra[f.period] = extra[f.period] || []).push({code:f.code, side:f.side, price:f.price, shares:f.shares, status:f.status, fee:f.fee, trade_time:f.trade_time, note:f.note||''});
      return;
    }
    const m = byKey[f.period] = byKey[f.period] || {};
    m[f.plan_key] = {key:f.plan_key, code:f.code, side:f.side, price:f.price, shares:f.shares, status:f.status, fee:f.fee, trade_time:f.trade_time};
  });
  return {byKey, extra};
}
function ledgerOk(){ return !!(state.ledger && state.ledger.exists); }
function ledgerPending(){ return !!(state.ledger && state.ledger.pending); }
function ledgerReady(){ return ledgerOk() || ledgerPending(); }
function refreshLedger(){
  return api('/api/ledger').then(d=>{
    state.ledger = d;
    if(state.tab==='trade'){ renderTradePeriods(); renderTradeLedger(); }
    else if(state.tab==='hold'){ renderHoldPeriods(); renderHold(); }
    else if(state.tab==='period') renderPeriod();
    else if(state.tab==='ret') renderRet();
    renderMeta();
    return d;
  }).catch(e=> console.warn('刷新实盘账本失败', e));
}

/* ---------- 配置页 ---------- */
function fillCfgForm(){
  document.getElementById('c_init').value = +(state.cfg.init_cash/10000).toFixed(4);
  document.getElementById('c_fb').value = +(state.cfg.fee_buy*100).toFixed(4);
  document.getElementById('c_fs').value = +(state.cfg.fee_sell*100).toFixed(4);
  document.getElementById('c_ms').value = Math.round(state.cfg.max_single*10000)/100;
  const sel = document.getElementById('c_n');
  sel.innerHTML = VARIANTS.map(n=>{
    const st = statsOf(Object.assign({}, DEF_CFG, {top_n:n}));
    return `<option value="${n}">${n} 只 · 默认配置年化 ${pct(st.ann,1)}</option>`;
  }).join('');
  sel.value = String(state.cfg.top_n);
}
function fmtCmp(v, kind){
  if(kind==='pct') return (v*100).toFixed(1)+'%';
  if(kind==='money') return '¥'+num(v,0);
  if(kind==='f2') return v.toFixed(2);
  if(kind==='f1') return v.toFixed(1);
  if(kind==='int') return String(v);
  if(kind==='x') return v.toFixed(2)+'x';
  return String(v);
}
function fmtDelta(d, kind){
  if(Math.abs(d) < 1e-12) return '—';
  const s = d>0 ? '+' : '-', a = Math.abs(d);
  if(kind==='pct') return s+(a*100).toFixed(1)+'pp';
  if(kind==='money') return s+'¥'+num(a,0);
  if(kind==='f2') return s+a.toFixed(2);
  if(kind==='f1') return s+a.toFixed(1);
  if(kind==='int') return s+a;
  if(kind==='x') return s+a.toFixed(2)+'x';
  return s+String(a);
}
function renderCfgOut(){
  const cur = statsOf(state.cfg), def = statsOf(DEF_CFG);
  document.getElementById('cfgCards').innerHTML = [
    ['期末总资产', '¥'+num(cur.finalNav,0), ''],
    ['累计收益', pct(cur.total,1), cur.total>=0?'up':'down'],
    ['年化收益', pct(cur.ann,1), cur.ann>=0?'up':'down'],
    ['最大回撤', (cur.mdd*100).toFixed(1)+'%', ''],
    ['年化波动', (cur.vol*100).toFixed(1)+'%', ''],
    ['夏普', cur.sharpe.toFixed(2), ''],
    ['累计交易成本', '¥'+num(cur.fees,0), ''],
    ['成交笔数', cur.ntr+' 笔', ''],
  ].map(([k,v,cls])=>`<div class="metric"><div class="k">${k}</div><div class="v ${cls}">${v}</div></div>`).join('');

  const rows = [
    ['期末总资产', 'finalNav', 'money'],
    ['累计收益', 'total', 'pct'],
    ['年化收益', 'ann', 'pct'],
    ['最大回撤', 'mdd', 'pct'],
    ['年化波动', 'vol', 'pct'],
    ['夏普', 'sharpe', 'f2'],
    ['累计交易成本', 'fees', 'money'],
    ['成交笔数', 'ntr', 'int'],
    ['平均持仓', 'avgPos', 'f1'],
    ['日均现金占比', 'cashRatio', 'pct'],
    ['年单边换手', 'turn', 'x'],
  ];
  document.getElementById('cfgCmp').innerHTML = `<thead><tr>
    <th>指标</th><th class="num" style="width:160px">默认配置</th><th class="num" style="width:160px">当前配置</th><th class="num" style="width:130px">变化</th>
  </tr></thead><tbody>${rows.map(([lab,key,kind])=>{
    const a = def[key], b = cur[key], d = b - a;
    const cls = d>0 ? 'pos' : (d<0 ? 'neg' : 'muted');
    return `<tr><td>${lab}</td><td class="num muted">${fmtCmp(a,kind)}</td><td class="num" style="font-weight:600">${fmtCmp(b,kind)}</td><td class="num ${cls}">${fmtDelta(d,kind)}</td></tr>`;
  }).join('')}</tbody>`;

  const c = state.cfg, notes = [];
  const ms = c.max_single, msPct = Math.round(ms*10000)/100, msTxt = ms>0 ? msPct+'%' : '不限';
  notes.push(`当前配置：初始资金 <b>${wan(c.init_cash)}</b> · 持股上限 <b>${c.top_n} 只</b> · 单只上限 <b>${msTxt}</b> · 买入费率 <b>${pct2(c.fee_buy)}</b> / 卖出费率 <b>${pct2(c.fee_sell)}</b>，期末总资产 <b>¥${num(cur.finalNav,0)}</b>（较默认 ${fmtDelta(cur.finalNav-def.finalNav,'money')}），累计交易成本 ¥${num(cur.fees,0)}。`);
  if(ms>0 && c.top_n*ms < 1 - 1e-9){
    notes.push(`注意：单只上限 ${msTxt} 是硬约束，持股上限 ${c.top_n} 只时单只最多 ${msTxt}，组合最多投入 ${Math.round(c.top_n*msPct)}% 仓位，其余只能留现金（该变体日均现金占比 ${(cur.cashRatio*100).toFixed(0)}%）。想提高仓位可在本页放宽「单只上限」（仅作用于下期计划的建仓目标，历史回测 / 模拟盘仍按 10% 预生成）。`);
  }
  if(Math.abs(ms - DEF_CFG.max_single) > 1e-9){
    notes.push(`单只上限已设为 ${msTxt}：作用于「下期计划」的单只目标金额与资金校验，重跑选股后生效；历史回测 / 模拟盘变体按 10% 上限预生成，不随此参数重算。`);
  }
  if(c.init_cash !== D.meta.init_cash || c.fee_buy !== D.meta.fee_buy || c.fee_sell !== D.meta.fee_sell){
    notes.push('初始资金与费率为账本重放口径：股数不变，金额与净值按比例缩放，忽略 100 股整手取整（误差不超过 1 手）；费率变化只影响现金与净值，不改变买卖名单。');
  }
  if(c.top_n === DEF_CFG.top_n && c.init_cash === DEF_CFG.init_cash && c.fee_buy === DEF_CFG.fee_buy && c.fee_sell === DEF_CFG.fee_sell && Math.abs(ms - DEF_CFG.max_single) < 1e-9){
    notes.push('当前即默认配置，与回测基线（v3）完全一致。');
  }
  document.getElementById('cfgHint').innerHTML = notes.join('<br>');
}
function saveCfg(){
  try{ localStorage.setItem(CKEY, JSON.stringify(state.cfg)); }catch(e){}
  return api('/api/config', {method:'PUT', body: JSON.stringify(state.cfg)})
    .then(()=> refreshLedger())
    .catch(e=> console.warn('保存配置到服务端失败', e));
}
function onCfgInput(){
  const initW = Number(document.getElementById('c_init').value);
  const fb = Number(document.getElementById('c_fb').value);
  const fs = Number(document.getElementById('c_fs').value);
  const n = Number(document.getElementById('c_n').value);
  const msEl = document.getElementById('c_ms');
  if(!msEl || msEl.value === '') return;
  const ms = Number(msEl.value);
  if(!(initW>0) || !(fb>=0) || !(fs>=0) || !VARIANTS.includes(n) || !(ms>=0 && ms<=100)) return;
  const oldN = state.cfg.top_n;
  state.cfg = {init_cash: Math.round(initW*10000), fee_buy: fb/100, fee_sell: fs/100, top_n: n, max_single: ms/100};
  saveCfg();
  if(n !== oldN && state.activeVer === 'v3'){
    const b = document.getElementById('p_buffer');
    if(b) b.value = Math.floor(1.5*n);
  }
  renderMeta(); renderCfgOut(); renderSimPeriods();
}
function resetCfg(){
  state.cfg = Object.assign({}, DEF_CFG);
  try{ localStorage.removeItem(CKEY); }catch(e){}
  api('/api/config', {method:'DELETE'}).then(()=> refreshLedger()).catch(e=> console.warn('重置服务端配置失败', e));
  fillCfgForm();
  if(state.activeVer === 'v3'){ const b = document.getElementById('p_buffer'); if(b) b.value = 15; }
  renderMeta(); renderCfgOut(); renderSimPeriods();
}

/* ---------- 规则：读表单 ---------- */
function readForm(){
  const cfg = Object.assign({}, DEFAULTS);
  GROUPS.forEach(g=>g.items.forEach(it=>{
    const el = document.getElementById('p_'+it.k);
    if(!el) return;
    if(it.type==='bool') cfg[it.k] = el.checked;
    else cfg[it.k] = Number(el.value) / (it.scale||1);
  }));
  cfg.top_n = state.cfg.top_n;
  return cfg;
}
function writeForm(cfg){
  GROUPS.forEach(g=>g.items.forEach(it=>{
    const el = document.getElementById('p_'+it.k);
    if(!el) return;
    if(it.type==='bool') el.checked = !!cfg[it.k];
    else el.value = (it.scale ? Math.round(cfg[it.k]*it.scale*100)/100 : cfg[it.k]);
  }));
}

/* ---------- 选股计算（与 11_opt.metrics 同序） ---------- */
function evalRec(rec, cfg){
  if(rec[C.miss]) return 'NO_FIN';
  const pe=rec[C.pe], roe=rec[C.roe], ystz=rec[C.ystz], g=rec[C.g], dy=rec[C.dy], payout=rec[C.payout], deds=rec[C.deds];
  if(pe==null) return 'NO_FIN';
  if(!(pe>0 && pe<cfg.pe_max)) return 'PE_RANGE';
  if(roe==null) return 'NO_FIN';
  if(roe<=cfg.roe_min) return 'ROE_LOW';
  if(ystz<=cfg.ystz_min) return 'YSTZ_LOW';
  if(rec[C.npneg]) return 'NP_NEG';
  if(deds==null) return 'NO_FIN';
  if(deds<cfg.ded_share_min) return 'DEDS_LOW';
  if(g==null || g<=0) return 'G_NEG';
  const g_eff = Math.min(g, cfg.g_cap);
  const peg = pe/g_eff;
  if(!(peg>=cfg.peg_min && peg<=cfg.peg_max)) return 'PEG_RANGE';
  if(payout==null) return 'NO_FIN';
  if(!(payout>=cfg.payout_min && payout<=cfg.payout_max)) return 'PAYOUT_RANGE';
  if(cfg.use_dy_filter && dy<cfg.dy_min) return 'DY_LOW';
  if(cfg.min_mcap>0 && rec[C.mcap]!=null && rec[C.mcap] < cfg.min_mcap) return 'MCAP_LOW';
  return '';
}
function percentile(vals, higher){
  const n=vals.length, idx=[...Array(n).keys()].sort((a,b)=> higher? vals[b]-vals[a] : vals[a]-vals[b]);
  const p=new Array(n).fill(0);
  idx.forEach((i,pos)=>{ p[i] = n>1 ? 1-pos/(n-1) : 1; });
  return p;
}
function rankRecs(recs, cfg){
  const n=recs.length;
  const peg = recs.map(r=> r3(r[C.pe]/Math.min(r[C.g], cfg.g_cap)));
  const dy = recs.map(r=> r2(r[C.dy]));
  const roe = recs.map(r=> r2(r[C.roe]));
  const p1=percentile(peg,false), p2=percentile(dy,true), p3=percentile(roe,true);
  const out = recs.map((r,i)=>({
    code:r[C.code], name:NAMES[r[C.name]], ind:INDS[r[C.ind]],
    pe:r[C.pe], roe:r[C.roe], ystz:r[C.ystz], g:r[C.g], dy:r[C.dy], payout:r[C.payout], deds:r[C.deds],
    peg: peg[i], raw: cfg.w_peg*p1[i]+cfg.w_dy*p2[i]+cfg.w_roe*p3[i]
  }));
  out.sort((a,b)=> b.raw-a.raw);
  out.forEach((o,i)=>{ o.score=r4(o.raw); o.rank=i+1; });
  return out;
}
function pickChosen(order, held, cfg){
  const N=cfg.top_n, buffer = cfg.use_buffer ? cfg.buffer : N;
  const maxPer = cfg.use_ind_cap ? Math.floor(cfg.ind_cap*N) : 0;
  const chosen=[], cnt={};
  order.forEach((o,i)=>{ if(held.has(o.code) && i<buffer){ chosen.push(o); cnt[o.ind]=(cnt[o.ind]||0)+1; } });
  for(const o of order){
    if(chosen.length>=N) break;
    if(chosen.includes(o) || held.has(o.code)) continue;
    if(maxPer && (cnt[o.ind]||0)>=maxPer) continue;
    chosen.push(o); cnt[o.ind]=(cnt[o.ind]||0)+1;
  }
  return chosen;
}
function simulate(cfg, pi){
  const t = D.periods[pi].d;
  const recs = D.cands[t].filter(r=> evalRec(r,cfg)==='');
  const order = rankRecs(recs, cfg);
  const v = curV();
  let held = new Set();
  if(pi>0){
    const prevD = D.periods[pi-1].d;
    held = new Set((v.holdings[prevD] || []).map(h=> h[H.code]));
  }
  const chosen = pickChosen(order, held, cfg);
  return {n_pass: recs.length, order, chosen: chosen.map(o=>o.code)};
}

/* ---------- 规则页 ---------- */
function renderRuleForm(){
  const box = document.getElementById('ruleForm');
  box.innerHTML = GROUPS.map(g=>`<div class="pgroup"><div class="gt"><span>${g.t}</span>${g.t==='打分权重'?'<span id="wsum" class="faint"></span>':''}</div>${
    g.items.map(it=>{
      if(it.type==='bool') return `<div class="prow"><label>${it.l}</label><label class="switch"><input type="checkbox" id="p_${it.k}"><span></span></label></div>`;
      return `<div class="prow"><label>${it.l}</label><span><input type="number" id="p_${it.k}" step="${it.step}" min="0"><span class="unit">${it.u||''}</span></span></div>`;
    }).join('')
  }</div>`).join('');
  box.querySelectorAll('input').forEach(el=> el.addEventListener('input', ()=>{
    const wsum=document.getElementById('wsum');
    if(wsum){ const c=readForm(); wsum.textContent='合计 '+ (c.w_peg+c.w_dy+c.w_roe).toFixed(2); }
  }));
  const wsum=document.getElementById('wsum');
  if(wsum){ const c=readForm(); wsum.textContent='合计 '+ (c.w_peg+c.w_dy+c.w_roe).toFixed(2); }
}
function cfgOf(name){
  if(name==='v3') return Object.assign({}, DEFAULTS);
  const v = state.versions.find(x=>x.name===name);
  return v ? Object.assign({}, DEFAULTS, v.params) : Object.assign({}, DEFAULTS);
}
function diffText(cfg){
  const ch=[];
  GROUPS.forEach(g=>g.items.forEach(it=>{
    const a=DEFAULTS[it.k], b=cfg[it.k];
    if(it.type==='bool'){ if(a!==b) ch.push(it.l+(b?' 开':' 关')); }
    else if(Math.abs(a-b)>1e-9) ch.push(`${it.l} ${it.scale?Math.round(a*it.scale):a}→${it.scale?Math.round(b*it.scale):b}${it.u||''}`);
  }));
  return ch;
}
function renderVersionBar(){
  const sel = document.getElementById('verSel');
  sel.innerHTML = `<option value="v3">v3（回测基线）</option>` + state.versions.map(v=>`<option value="${v.name}">${v.name}（${v.at}）</option>`).join('');
  sel.value = state.activeVer;
  const cfg = cfgOf(state.activeVer);
  const d = diffText(cfg);
  document.getElementById('verNote').textContent = state.activeVer==='v3' ? '回测基线：季度调仓 / 缓冲 15 / 权重 0.4·0.3·0.3' : (d.length? '相对 v3 改动 '+d.length+' 项：'+d.join('、') : '与 v3 一致');
  renderMeta();
}
function renderSimPeriods(){
  const sel = document.getElementById('simPeriod');
  const P = curPeriods().slice().reverse();
  sel.innerHTML = P.map(p=>`<option value="${p.d}">${p.d}（${qOf(p.d)}）· 通过 ${p.n_qual} / 入选 ${p.n_chosen}</option>`).join('');
  sel.value = state.simPeriod;
}
function doSim(){
  const cfg = readForm();
  const P = curPeriods();
  const pi = D.periods.findIndex(p=>p.d===state.simPeriod);
  const p = P[pi];
  const r = simulate(cfg, pi);
  const old = new Set(p.chosen), neu = new Set(r.chosen);
  const add = r.chosen.filter(c=>!old.has(c)), del = p.chosen.filter(c=>!neu.has(c));
  const nameOf = c=>{ const rec=D.cands[p.d].find(x=>x[C.code]===c); return rec? NAMES[rec[C.name]] : c; };
  const out = document.getElementById('simOut');
  out.style.display='block';
  out.innerHTML = `
    <div class="line"><b>${p.d}</b>（${qOf(p.d)}，报告期 ${p.rd}，持股上限 ${cfg.top_n} 只）：合格池 <b>${p.n_qual} → ${r.n_pass}</b>${r.n_pass!==p.n_qual?`（${r.n_pass-p.n_qual>0?'+':''}${r.n_pass-p.n_qual}）`:''}　入选 <b>${p.n_chosen} → ${r.chosen.length}</b></div>
    <div class="line">新进 ${add.length} 只：${add.length? add.map(c=>nameOf(c)+'<span class="faint"> '+c+'</span>').join('、') : '<span class="muted">无</span>'}</div>
    <div class="line">移出 ${del.length} 只：${del.length? del.map(c=>nameOf(c)+'<span class="faint"> '+c+'</span>').join('、') : '<span class="muted">无</span>'}</div>
    ${add.length||del.length?'':'<div class="line muted">名单与当前回测变体（${cfg.top_n} 只）完全一致</div>'}
    <div class="line faint">仅按当期候选池重算，未考虑涨跌停买不进、停牌顺延与现金不足；完整回测需重跑。</div>`;
}
function saveVersion(){
  const cfg = readForm();
  api('/api/versions', {method:'POST', body: JSON.stringify({params: cfg})}).then(d=>{
    state.versions = d.versions;
    state.activeVer = d.name;
    try{ localStorage.setItem(VKEY, JSON.stringify(state.versions)); }catch(e){}
    renderVersionBar();
    document.getElementById('verNote').textContent += ' · 已保存到服务端';
  }).catch(e=>{
    const n = 4 + state.versions.length, name = 'v'+n;
    const at = new Date().toISOString().slice(0,10);
    state.versions.push({name, at, params: cfg});
    try{ localStorage.setItem(VKEY, JSON.stringify(state.versions)); }catch(_e){}
    state.activeVer = name;
    renderVersionBar();
    document.getElementById('verNote').textContent += ' · 服务端保存失败（'+e.message+'），已存本地浏览器';
  });
}
function syncBuffer(){
  if(state.activeVer==='v3'){
    const b = document.getElementById('p_buffer');
    if(b) b.value = Math.floor(1.5*state.cfg.top_n);
  }
}
document.getElementById('verSel').addEventListener('change', e=>{
  state.activeVer = e.target.value;
  writeForm(cfgOf(state.activeVer));
  syncBuffer();
  renderVersionBar();
  document.getElementById('simOut').style.display='none';
});
document.getElementById('btnReset').addEventListener('click', ()=>{
  state.activeVer='v3'; writeForm(DEFAULTS); syncBuffer(); renderVersionBar(); document.getElementById('simOut').style.display='none';
});
document.getElementById('btnSim').addEventListener('click', doSim);
document.getElementById('btnSave').addEventListener('click', saveVersion);
document.getElementById('simPeriod').addEventListener('change', e=>{ state.simPeriod=e.target.value; });

/* ---------- 选股页 ---------- */
function reasonText(rec, code){
  const c = DEFAULTS, pe=rec[C.pe], roe=rec[C.roe], ystz=rec[C.ystz], g=rec[C.g], dy=rec[C.dy], payout=rec[C.payout], deds=rec[C.deds];
  switch(code){
    case 'PE_RANGE': return pe<=0 ? 'PE ≤ 0' : `PE ${pe.toFixed(1)} > ${c.pe_max}`;
    case 'ROE_LOW': return `扣非ROE ${roe.toFixed(1)}% ≤ ${c.roe_min}%`;
    case 'YSTZ_LOW': return `营收增 ${ystz.toFixed(1)}% ≤ ${c.ystz_min}%`;
    case 'DEDS_LOW': return `扣非占比 ${(deds*100).toFixed(0)}% < ${(c.ded_share_min*100).toFixed(0)}%`;
    case 'G_NEG': return g==null?'扣非增速缺失':`扣非增速 ${g.toFixed(1)}% ≤ 0`;
    case 'PEG_RANGE': { const peg = pe/Math.min(g,c.g_cap); return `PEG ${peg.toFixed(2)} 超出 ${c.peg_min}~${c.peg_max}`; }
    case 'PAYOUT_RANGE': return `支付率 ${(payout*100).toFixed(0)}% 超出 ${c.payout_min*100}~${c.payout_max*100}%`;
    case 'DY_LOW': return `股息率 ${dy.toFixed(1)}% < ${c.dy_min}%`;
    case 'NP_NEG': return '归母净利同比 ≤ 0';
    case 'EPS_NEG': return 'EPS 为负';
    default: return '财务数据不足';
  }
}
function renderPickPeriods(){
  const sel = document.getElementById('pickPeriod');
  const P = curPeriods().slice().reverse();
  sel.innerHTML = P.map(p=>`<option value="${p.d}">${p.d}（${qOf(p.d)}）· 通过 ${p.n_qual} / 入选 ${p.n_chosen}</option>`).join('');
  sel.value = state.pickPeriod;
}
function renderPick(){
  const t = state.pickPeriod;
  const P = curPeriods();
  const pi = P.findIndex(x=>x.d===t);
  const p = P[pi];
  const recs = D.cands[t];
  const chosen = new Set(p.chosen);
  const heldPrev = new Set(pi>0 ? P[pi-1].chosen : []);
  const nHeld = p.chosen.filter(c=>heldPrev.has(c)).length;
  document.getElementById('pickMeta').textContent = `调仓日 ${p.d} · 决策日 ${p.sig} · 报告期 ${p.rd} · 持股上限 ${state.cfg.top_n} 只 · 规则 v3`;
  document.getElementById('pickCards').innerHTML = [
    ['候选池', recs.length], ['通过硬条件', p.n_qual], ['入选', p.n_chosen], ['缓冲保留', nHeld],
  ].map(([k,v])=>`<div class="metric"><div class="k">${k}</div><div class="v">${v}</div></div>`).join('');

  let rows = recs.map(r=>({r, pass: r[C.pass]===1, rej: r[C.rej], chosen: chosen.has(r[C.code]), rank: r[C.rank], score: r[C.score]}));
  const passers = rows.filter(x=>x.pass).sort((a,b)=> a.rank-b.rank);
  const fails = rows.filter(x=>!x.pass);
  let list;
  if(state.pickFilter==='pass') list = passers;
  else if(state.pickFilter==='chosen') list = passers.filter(x=>x.chosen);
  else if(state.pickFilter==='reason') list = fails.filter(x=>x.rej===state.pickReason);
  else list = passers.concat(fails);

  const shown = list.slice(0, state.pickLimit);
  const tb = document.getElementById('pickTable');
  tb.innerHTML = `<thead><tr>
    <th style="width:44px">#</th><th>股票</th><th>行业</th>
    <th class="num" style="width:60px">PE</th><th class="num" style="width:56px">PEG</th>
    <th class="num" style="width:64px">股息率</th><th class="num" style="width:74px">扣非ROE</th>
    <th class="num" style="width:56px">得分</th><th style="width:170px">结果</th>
  </tr></thead><tbody>${shown.map(x=>{
    const r=x.r, pe=r[C.pe], g=r[C.g];
    const peg = (pe!=null && g!=null && g>0) ? (pe/Math.min(g,100)) : null;
    let res;
    if(x.pass && x.chosen) res = `<span class="tag ok">入选</span>`;
    else if(x.pass) res = `<span class="tag mut">排名 ${x.rank} · 未入</span>`;
    else res = `<span class="tag err">${esc(reasonText(r, x.rej))}</span>`;
    return `<tr>
      <td class="muted">${x.pass? x.rank : ''}</td>
      <td>${esc(NAMES[r[C.name]])}<span class="faint small"> ${r[C.code]}</span></td>
      <td class="muted">${esc(INDS[r[C.ind]])}</td>
      <td class="num">${pe==null?'—':pe.toFixed(1)}</td>
      <td class="num">${peg==null?'—':peg.toFixed(2)}</td>
      <td class="num">${r[C.dy]==null?'—':r[C.dy].toFixed(1)+'%'}</td>
      <td class="num">${r[C.roe]==null?'—':r[C.roe].toFixed(1)+'%'}</td>
      <td class="num">${x.pass? x.score.toFixed(2) : ''}</td>
      <td>${res}</td></tr>`;
  }).join('')}</tbody>`;
  const more = document.getElementById('pickMore');
  if(list.length > state.pickLimit){
    more.innerHTML = `<button class="btn" id="btnMore">显示更多（已显示 ${shown.length} / ${list.length}）</button>`;
    document.getElementById('btnMore').onclick = ()=>{ state.pickLimit += 120; renderPick(); };
  } else {
    more.innerHTML = `<span class="small muted">共 ${list.length} 条</span>`;
  }

  const cnt = {}; fails.forEach(x=>{ cnt[x.rej]=(cnt[x.rej]||0)+1; });
  const order = Object.keys(cnt).sort((a,b)=> cnt[b]-cnt[a]);
  const notChosen = passers.filter(x=>!x.chosen).length;
  const html = order.map(k=>`<div class="d ${state.pickFilter==='reason'&&state.pickReason===k?'on':''}" data-r="${k}"><span>${REJ[k]||k}</span><b>${cnt[k]}</b></div>`).join('')
    + (notChosen? `<div class="d mut ${state.pickFilter==='reason'&&state.pickReason==='RANK_OUT'?'on':''}" data-r="RANK_OUT"><span>合格但排名未入</span><b>${notChosen}</b></div>`:'');
  document.getElementById('diag').innerHTML = html;
  document.querySelectorAll('#diag .d').forEach(el=> el.onclick = ()=>{
    const r = el.dataset.r;
    if(state.pickFilter==='reason' && state.pickReason===r){ state.pickFilter='all'; state.pickReason=''; }
    else if(r==='RANK_OUT'){ state.pickFilter='pass'; state.pickReason=''; }
    else { state.pickFilter='reason'; state.pickReason=r; state.pickLimit=80; }
    renderPick();
  });
  document.getElementById('btnClearDiag').style.display = (state.pickFilter==='reason'||state.pickFilter==='pass')?'inline-block':'none';
}
document.getElementById('pickPeriod').addEventListener('change', e=>{ state.pickPeriod=e.target.value; state.pickLimit=80; state.pickFilter='all'; state.pickReason=''; renderPick(); });
document.getElementById('btnClearDiag').addEventListener('click', ()=>{ state.pickFilter='all'; state.pickReason=''; state.pickLimit=80; renderPick(); });

/* ---------- 交易页 ---------- */
function isBasePeriod(d){ return D.periods.some(p=> p.d===d); }
function livePeriodExtra(){
  const L = state.ledger;
  const extra = (L && L.live_dates) ? L.live_dates.slice() : [];
  const keys = Object.keys(state.extraFills||{}).filter(d=> !isBasePeriod(d));
  return Array.from(new Set(extra.concat(keys))).sort().reverse();
}
function renderTradePeriods(){
  const sel = document.getElementById('tradePeriod');
  const v = curV();
  const all = [];
  D.periods.slice().reverse().forEach(p=>{
    const n = (v.trades[p.d]||[]).length;
    if(n) all.push({d:p.d, html:`<option value="${p.d}">${p.d}（${qOf(p.d)}）· ${n} 笔</option>`});
  });
  livePeriodExtra().forEach(d=>{
    const cnt = (state.extraFills[d]||[]).length;
    all.push({d, html:`<option value="${d}">${d}（${qOf(d)}）· 实盘期${cnt?' · '+cnt+' 笔补录':''}</option>`});
  });
  all.sort((a,b)=> a.d < b.d ? 1 : (a.d > b.d ? -1 : 0));
  sel.innerHTML = all.map(x=>x.html).join('');
  if(!all.some(x=> x.d===state.tradePeriod)){
    state.tradePeriod = all.length ? all[0].d : D.periods[D.periods.length-1].d;
  }
  sel.value = state.tradePeriod;
}
function fillKeyOf(tr, i){ return tr[T.code]+'_'+tr[T.side]+'_'+i; }
function tradeStats(list, paper, fills){
  let buyAmt=0, sellAmt=0, fee=0, slipSum=0, slipN=0, unfilled=0;
  const k = kOf(), c = state.cfg;
  list.forEach((tr,i)=>{
    const side=tr[T.side], ref=tr[T.price], sh=tr[T.shares];
    const key = fillKeyOf(tr, i);
    const f = (!paper && fills) ? fills[key] : null;
    if(f && f.status==='unfilled'){ unfilled++; return; }
    const fill = f ? f.price : ref, shs = f ? f.shares : sh;
    const slip = ref ? fill/ref-1 : 0;
    const feeAmt = (f && f.fee!=null) ? f.fee : fill*shs*(side==='B'?c.fee_buy:c.fee_sell);
    if(side==='B'){ buyAmt += fill*shs*k; } else { sellAmt += fill*shs*k; }
    fee += feeAmt*k;
    if(f){ slipSum += Math.abs(slip); slipN++; }
  });
  return {buyAmt, sellAmt, fee, slipAvg: slipN? slipSum/slipN : null, unfilled};
}
function tradeCardsHtml(st, paper){
  const n = st.n||0, done = n - (st.unfilled||0);
  return [
    ['成交笔数', done + ' 笔' + (st.unfilled? ' · 未成交 '+st.unfilled : '')],
    ['买入 / 卖出金额', (st.buyAmt/1e4).toFixed(1)+' / '+(st.sellAmt/1e4).toFixed(1)+' 万'],
    ['估算费用', '¥'+num(st.fee,0)],
    [paper? '成交模式' : '平均绝对偏差', paper? '模拟盘 · 开盘价' : (st.slipAvg!=null? (st.slipAvg*100).toFixed(2)+'%' : '未回填')],
  ].map(([k,v])=>`<div class="metric"><div class="k">${k}</div><div class="v" style="font-size:${String(v).length>9?'16px':'21px'}">${v}</div></div>`).join('');
}
let fillTimer = null;
async function doSaveFills(period){
  const arr = Object.values(state.fills[period]||{}).map(f=>({plan_key:f.key, code:f.code, side:f.side, price:f.price, shares:f.shares, status:f.status, fee:f.fee, trade_time:f.trade_time}))
    .concat((state.extraFills[period]||[]).map(f=>({code:f.code, side:f.side, price:f.price, shares:f.shares, status:f.status, fee:f.fee, trade_time:f.trade_time||period, note:f.note})));
  const d = await api('/api/fills', {method:'PUT', body: JSON.stringify({period, fills: arr})});
  const ff = fillsFromList(d.fills);
  state.fills = ff.byKey; state.extraFills = ff.extra;
  await refreshLedger();
  return d;
}
function saveFills(period){
  clearTimeout(fillTimer);
  fillTimer = setTimeout(()=>{ doSaveFills(period).catch(e=> console.warn('保存实盘回填失败', e)); }, 450);
}
function setFill(t, tr, key, price, status, shares){
  const ref = tr[T.price], planSh = tr[T.shares], side = tr[T.side], code = tr[T.code];
  state.fills[t] = state.fills[t] || {};
  let fsh = planSh;
  if(status==='unfilled') fsh = 0;
  else if(shares!=null){ fsh = Math.floor(Number(shares)); if(!(fsh>0)) fsh = planSh; }
  if(status==='filled' && Math.abs(price-ref)<1e-9 && fsh===planSh){
    delete state.fills[t][key];
  } else {
    const fee = status==='unfilled' ? 0 : r2(price*fsh*(side==='B'?state.cfg.fee_buy:state.cfg.fee_sell));
    state.fills[t][key] = {key, code, side, price: r4(price), shares: fsh, status, fee, trade_time: t};
  }
  if(!Object.keys(state.fills[t]).length) delete state.fills[t];
  saveFills(t);
}
function renderTradeLedger(){
  const el = document.getElementById('tradeLedger'); if(!el) return;
  const L = state.ledger, manual = state.tradeMode==='manual';
  const tag = scopeTag(manual ? 'live' : 'paper');
  if(!manual){
    el.innerHTML = `${tag} 模拟盘按调仓日开盘价撮合，成交价 = 参考价；切到「实盘回填」修改成交价 / 成交股数 / 状态，或用「手工补录成交」「出入金 / 分红」记录实际流水后，写入实盘账本并逐日重算净值。`;
    return;
  }
  if(ledgerPending()){
    el.innerHTML = `${tag} 实盘账本已建立：<b>${L.start_date}</b> 起首次建仓，空仓起步（期初资金 <b>${wan(L.base_cash)}</b>，持仓 0 只），等下期真实成交后回填；下期计划已按全现金建仓测算。`;
    return;
  }
  if(!ledgerOk()){
    el.innerHTML = `${tag} 尚无实盘回填成交：修改任意一笔成交价或标记未成交后，实盘账本从该期开始逐日重算（期初承接上一期模拟盘持仓 + 剩余现金）。`;
    return;
  }
  const s = L.summary, fills = L.fills||[], un = fills.filter(f=>f.status==='unfilled').length;
  const extra = (L.live_dates||[]).length ? ` · 实盘延伸至 ${L.summary.end}` : '';
  el.innerHTML = `${tag} 实盘账本：起始 <b>${L.start_date}</b>${L.seeded_from?`（期初承接 ${L.seeded_from} 收盘持仓 ${wan(L.seed_value)} + 现金 ${wan(L.base_cash-L.seed_value)}）`:'（全现金起步）'} · 期初资金 <b>${wan(L.base_cash)}</b>${extra} · 最新总资产 <b>¥${num(s.finalNav,0)}</b> · 累计收益 <b style="color:${s.total>=0?'var(--up)':'var(--down)'}">${pct(s.total,1)}</b> · 持仓 ${L.positions.length} 只 · 回填 ${fills.length} 笔${un?`（未成交 ${un} 笔）`:''} · 未回填期次按计划价假设成交`;
}
function renderAccForm(){
  const sel = document.getElementById('accStart'); if(!sel) return;
  const a = state.account || {};
  const opts = ['<option value="">自动（首个回填期）</option>'];
  const nt = state.nextTradeDate;
  if(nt && !D.periods.some(p=>p.d===nt)){
    opts.push(`<option value="${nt}">${nt}（下期调仓日 · 空仓起步）</option>`);
  }
  D.periods.slice().reverse().forEach(p=> opts.push(`<option value="${p.d}">${p.d}（${qOf(p.d)}）</option>`));
  sel.innerHTML = opts.join('');
  sel.value = a.start_date || '';
  if(sel.value !== (a.start_date || '')) sel.value = '';
  const inp = document.getElementById('accCash');
  if(inp && document.activeElement !== inp) inp.value = a.base_cash!=null ? Math.round(a.base_cash) : '';
  const note = document.getElementById('accNote');
  if(note){
    let t = a.base_cash!=null
      ? '期初资金 '+wan(a.base_cash)+'（清空并保存则跟随配置）'
      : '期初资金跟随配置（'+wan(state.cfg.init_cash)+'）';
    if(ledgerPending()) t += ' · 账本空仓待启动（'+state.ledger.start_date+' 起）';
    else if(ledgerOk()) t += ' · 账本起始 '+state.ledger.start_date;
    note.textContent = t;
  }
}
function saveAccount(){
  const sel = document.getElementById('accStart'), inp = document.getElementById('accCash'), note = document.getElementById('accNote');
  const body = {start_date: sel.value || null};
  const cv = (inp.value || '').trim();
  if(cv === '') body.base_cash = null;
  else {
    const n = Number(cv);
    if(!(n > 0)){ note.textContent = '期初资金必须大于 0'; return; }
    body.base_cash = n;
  }
  api('/api/account', {method:'PUT', body: JSON.stringify(body)}).then(d=>{
    state.account = d.account;
    renderAccForm();
    note.textContent = '已保存，账本按新设置重算中…';
    return refreshLedger();
  }).then(()=>{
    if(state.tab==='trade'){ renderTradeLedger(); renderAccForm(); }
    const n2 = document.getElementById('accNote');
    if(n2) n2.textContent = '已保存 · ' + (ledgerPending()
      ? '实盘账本空仓待启动（' + state.ledger.start_date + ' 起，期初资金 ' + wan(state.ledger.base_cash) + '）'
      : (ledgerOk() ? '实盘账本起始 ' + state.ledger.start_date : '实盘账本尚未建立'));
  }).catch(e=>{ note.textContent = '保存失败：'+e.message; });
}
const btnAccSave = document.getElementById('btnAccSave');
if(btnAccSave) btnAccSave.onclick = saveAccount;
function manualFillsOf(t){ return state.extraFills[t] || []; }
function renderManualFills(t){
  const tb = document.getElementById('manualFillTable'); if(!tb) return;
  const list = manualFillsOf(t);
  if(!list.length){
    tb.innerHTML = `<tbody><tr><td class="muted" style="padding:12px 14px">本期暂无手工补录成交</td></tr></tbody>`;
  } else {
    tb.innerHTML = `<thead><tr>
      <th style="width:52px">方向</th><th>股票</th><th class="num" style="width:70px">股数</th>
      <th class="num" style="width:72px">成交价</th><th class="num" style="width:86px">金额</th>
      <th class="num" style="width:68px">费用</th><th>备注</th><th style="width:38px"></th>
    </tr></thead><tbody>${list.map((f,i)=>`<tr>
      <td>${f.side==='B'?'<span class="tag" style="background:var(--err-bg);color:var(--up)">买入</span>':'<span class="tag" style="background:var(--ok-bg);color:var(--down)">卖出</span>'}</td>
      <td>${esc(nameOfCode(f.code))}<span class="faint small"> ${f.code}</span></td>
      <td class="num">${Number(f.shares).toLocaleString('zh-CN')}</td>
      <td class="num">${Number(f.price).toFixed(2)}</td>
      <td class="num">${num(f.price*f.shares,0)}</td>
      <td class="num muted">${f.fee!=null?num(f.fee,2):'—'}</td>
      <td class="muted">${esc(f.note||'')}</td>
      <td><button class="miniDel" data-i="${i}" title="删除">×</button></td></tr>`).join('')}</tbody>`;
    tb.querySelectorAll('.miniDel').forEach(b=> b.onclick = ()=> delManualFill(Number(b.dataset.i)));
  }
  const form = document.getElementById('manualFillForm'); if(!form) return;
  if(!form.dataset.init){
    form.innerHTML = `
      <select class="mf-side"><option value="B">买入</option><option value="S">卖出</option></select>
      <input type="text" class="mf-code" placeholder="代码 6 位" maxlength="6" style="width:88px">
      <input type="number" class="mf-price" step="0.01" min="0" placeholder="成交价">
      <input type="number" class="mf-shares" step="100" min="1" placeholder="股数">
      <input type="number" class="mf-fee" step="0.01" min="0" placeholder="费用(可空)">
      <input type="text" class="mf-note" placeholder="备注(可空)" style="width:108px">
      <button class="btn" id="btnAddManual">添加</button>
      <span class="small" id="manualFillErr" style="color:var(--err)"></span>
      <span class="small muted mf-hint" style="flex-basis:100%"></span>`;
    form.dataset.init = '1';
    form.querySelector('#btnAddManual').onclick = addManualFill;
  }
  const hint = form.querySelector('.mf-hint');
  if(hint) hint.innerHTML = `记入当前期次 <b>${t}</b>：写入 trade_fill（plan_key 为空），当日收盘估值；费用留空按当前费率自动计算。`;
}
async function addManualFill(){
  const t = state.tradePeriod;
  const form = document.getElementById('manualFillForm'); if(!form) return;
  const code = (form.querySelector('.mf-code').value||'').trim();
  const side = form.querySelector('.mf-side').value;
  const price = Number(form.querySelector('.mf-price').value);
  const shares = Math.floor(Number(form.querySelector('.mf-shares').value));
  const feeRaw = (form.querySelector('.mf-fee').value||'').trim();
  const note = (form.querySelector('.mf-note').value||'').trim();
  const err = document.getElementById('manualFillErr');
  if(!/^\d{6}$/.test(code)){ err.textContent = '代码需为 6 位数字'; return; }
  if(!(price>0)){ err.textContent = '成交价需大于 0'; return; }
  if(!(shares>0)){ err.textContent = '股数需大于 0'; return; }
  let fee = null;
  if(feeRaw !== ''){ fee = Number(feeRaw); if(!(fee>=0) || !isFinite(fee)){ err.textContent = '费用需为不小于 0 的数字'; return; } }
  state.extraFills[t] = state.extraFills[t] || [];
  state.extraFills[t].push({code, side, price: r4(price), shares, status:'filled', fee, trade_time:t, note});
  err.textContent = '';
  try{
    await doSaveFills(t);
    renderTrade();
  }catch(e){ err.textContent = '保存失败：'+e.message; }
}
async function delManualFill(idx){
  const t = state.tradePeriod;
  const arr = (state.extraFills[t]||[]).slice();
  if(idx<0 || idx>=arr.length) return;
  arr.splice(idx,1);
  if(arr.length) state.extraFills[t] = arr; else delete state.extraFills[t];
  try{ await doSaveFills(t); }catch(e){ console.warn('删除手工成交失败', e); }
  renderTrade();
}
const CF_KIND = {deposit:'入金', withdraw:'出金', dividend:'分红', fee:'费用', adjust:'调整'};
function renderCashflows(){
  const form = document.getElementById('cashflowForm'), tb = document.getElementById('cashflowTable');
  if(!form || !tb) return;
  if(!form.dataset.init){
    form.innerHTML = `
      <input type="date" class="cf-date">
      <select class="cf-kind"><option value="deposit">入金</option><option value="withdraw">出金</option>
        <option value="dividend">分红</option><option value="fee">费用</option><option value="adjust">调整</option></select>
      <input type="number" class="cf-amt" step="0.01" placeholder="金额(正入负出)">
      <input type="text" class="cf-note" placeholder="备注(可空)">
      <button class="btn" id="btnAddCf">添加</button>
      <span class="small" id="cfErr" style="color:var(--err)"></span>
      <span class="small muted" style="flex-basis:100%">入金/出金/调整按当日净值折份额（净值不变）；分红（正数）增加现金与净值；费用（负数）减少现金与净值。</span>`;
    form.dataset.init = '1';
    form.querySelector('.cf-date').value = todayStr();
    form.querySelector('#btnAddCf').onclick = addCashflow;
    form.querySelector('.cf-kind').onchange = e=>{
      const amt = form.querySelector('.cf-amt'), v = Number(amt.value);
      if((e.target.value==='withdraw' || e.target.value==='fee') && v>0) amt.value = -v;
      if(e.target.value==='deposit' && v<0) amt.value = -v;
    };
  }
  const list = state.cashFlows || [];
  if(!list.length){
    tb.innerHTML = `<tbody><tr><td class="muted" style="padding:12px 14px">暂无出入金 / 分红记录</td></tr></tbody>`;
  } else {
    tb.innerHTML = `<thead><tr><th style="width:94px">日期</th><th style="width:52px">类型</th>
      <th class="num" style="width:100px">金额</th><th>备注</th><th style="width:38px"></th></tr></thead><tbody>${
      list.slice().reverse().map(c=>`<tr>
        <td class="muted">${c.date}</td><td>${CF_KIND[c.kind]||esc(c.kind)}</td>
        <td class="num" style="color:${c.amount>=0?'var(--up)':'var(--down)'}">${c.amount>=0?'+':''}${num(c.amount,2)}</td>
        <td class="muted">${esc(c.note||'')}</td>
        <td><button class="miniDel" data-id="${c.id}" title="删除">×</button></td></tr>`).join('')}</tbody>`;
    tb.querySelectorAll('.miniDel').forEach(b=> b.onclick = ()=> delCashflow(Number(b.dataset.id)));
  }
}
async function addCashflow(){
  const form = document.getElementById('cashflowForm'); if(!form) return;
  const date = form.querySelector('.cf-date').value;
  const kind = form.querySelector('.cf-kind').value;
  let amt = Number(form.querySelector('.cf-amt').value);
  const note = (form.querySelector('.cf-note').value||'').trim();
  const err = document.getElementById('cfErr');
  if(!/^\d{4}-\d{2}-\d{2}$/.test(date)){ err.textContent = '请选择日期'; return; }
  if(!isFinite(amt) || amt===0){ err.textContent = '金额不能为 0'; return; }
  if((kind==='withdraw' || kind==='fee') && amt>0) amt = -amt;
  if(kind==='deposit' && amt<0) amt = -amt;
  try{
    const d = await api('/api/cashflows', {method:'POST', body: JSON.stringify({date, amount: amt, kind, note})});
    state.cashFlows = d.cash_flows || [];
    form.querySelector('.cf-amt').value = ''; form.querySelector('.cf-note').value = '';
    err.textContent = '';
    await refreshLedger();
    renderTrade();
  }catch(e){ err.textContent = e.message; }
}
async function delCashflow(id){
  try{
    const d = await api('/api/cashflows/'+id, {method:'DELETE'});
    state.cashFlows = d.cash_flows || [];
    await refreshLedger();
    renderTrade();
  }catch(e){ console.warn('删除现金流失败', e); }
}
function renderTrade(){
  const t = state.tradePeriod;
  const base = isBasePeriod(t);
  const list = base ? (curV().trades[t]||[]).slice() : [];
  const paper = state.tradeMode==='paper';
  const fills = state.fills[t] || {};
  const k = kOf();
  document.getElementById('tradeScope').innerHTML = scopeTag(paper ? 'paper' : 'live');
  const lt = document.getElementById('liveTools');
  if(lt) lt.style.display = paper ? 'none' : '';
  const tb = document.getElementById('tradeTable');
  if(!list.length){
    tb.innerHTML = `<tbody><tr><td class="muted" style="padding:18px">${base ? '该期没有成交' : '该期无回测计划成交；请用下方「手工补录成交」记录真实成交'}</td></tr></tbody>`;
  } else {
    const head = paper
      ? `<tr><th style="width:52px">方向</th><th>股票</th><th class="num" style="width:70px">股数</th>
      <th class="num" style="width:74px">参考价</th><th class="num" style="width:96px">成交价</th>
      <th class="num" style="width:86px">成交时间</th><th class="num" style="width:70px">偏差</th>
      <th style="width:92px">原因</th><th style="width:74px">状态</th></tr>`
      : `<tr><th style="width:52px">方向</th><th>股票</th><th class="num" style="width:70px">计划股数</th>
      <th class="num" style="width:74px">参考价</th><th class="num" style="width:86px">成交价</th>
      <th class="num" style="width:84px">成交股数</th><th class="num" style="width:68px">偏差</th>
      <th style="width:92px">原因</th><th style="width:90px">状态</th></tr>`;
    tb.innerHTML = `<thead>${head}</thead><tbody>${list.map((tr,i)=>{
      const code=tr[T.code], side=tr[T.side], ref=tr[T.price], sh=tr[T.shares], reason=tr[T.reason];
      const key = fillKeyOf(tr, i);
      const f = paper ? null : fills[key];
      const status = f ? f.status : 'filled';
      const fill = f ? f.price : ref;
      const fsh = f ? f.shares : sh;
      const unf = status==='unfilled';
      const slip = ref ? fill/ref-1 : 0;
      const sideTag = side==='B'? '<span class="tag" style="background:var(--err-bg);color:var(--up)">买入</span>' : '<span class="tag" style="background:var(--ok-bg);color:var(--down)">卖出</span>';
      const stockCell = `<td>${esc(NAMES[tr[T.name]])}<span class="faint small"> ${code}</span></td>`;
      const slipCell = `<td class="num slip" style="color:${unf?'var(--faint)':(slip>0?'var(--up)':(slip<0?'var(--down)':'var(--faint)'))}">${unf? '—' : (slip*100).toFixed(2)+'%'}</td>`;
      if(paper){
        return `<tr data-ref="${ref}">
          <td>${sideTag}</td>${stockCell}
          <td class="num">${sh.toLocaleString('zh-CN')}</td>
          <td class="num">${ref.toFixed(2)}</td>
          <td class="num">${ref.toFixed(2)}</td>
          <td class="num muted">${t}</td>
          ${slipCell}
          <td class="muted">${RSIDE[reason]||reason}</td>
          <td><span class="tag mut">已成交</span></td>
        </tr>`;
      }
      return `<tr data-ref="${ref}" data-sh="${sh}" class="${unf?'unfilled':''}">
        <td>${sideTag}</td>${stockCell}
        <td class="num">${unf? '<span class="muted" style="text-decoration:line-through">'+sh.toLocaleString('zh-CN')+'</span>' : sh.toLocaleString('zh-CN')}</td>
        <td class="num">${ref.toFixed(2)}</td>
        <td class="num"><input type="number" step="0.01" data-k="${key}" class="fillIn" value="${Number(fill).toFixed(2)}" style="width:80px" ${unf?'disabled':''}></td>
        <td class="num"><input type="number" step="100" min="1" max="${sh}" data-k="${key}" class="fillSh" value="${fsh}" ${unf?'disabled':''}></td>
        ${slipCell}
        <td class="muted">${RSIDE[reason]||reason}</td>
        <td><select class="fillSt" data-k="${key}">
          <option value="filled" ${status==='filled'?'selected':''}>已成交</option>
          <option value="partial" ${status==='partial'?'selected':''}>部分成交</option>
          <option value="unfilled" ${status==='unfilled'?'selected':''}>未成交</option>
        </select></td>
      </tr>`;
    }).join('')}</tbody>`;
  }
  let st;
  if(!paper && !base && (state.extraFills[t]||[]).length){
    let buyAmt=0, sellAmt=0, fee=0;
    state.extraFills[t].forEach(f=>{
      const amt = f.price*f.shares;
      if(f.side==='B') buyAmt += amt; else sellAmt += amt;
      fee += (f.fee!=null ? f.fee : amt*(f.side==='B'?state.cfg.fee_buy:state.cfg.fee_sell));
    });
    st = {buyAmt, sellAmt, fee, slipAvg:null, unfilled:0, n: state.extraFills[t].length};
  } else {
    st = tradeStats(list, paper, fills); st.n = list.length;
  }
  document.getElementById('tradeCards').innerHTML = tradeCardsHtml(st, paper);
  renderTradeLedger();

  const kNote = k!==1 ? ' 当前初始资金非 100 万：金额按比例缩放，股数仍为默认口径的原始成交记录。' : '';
  document.getElementById('tradeHint').innerHTML = (paper
    ? '模拟盘按调仓日开盘价撮合：成交价 = 参考价，偏差恒为 0。切到「实盘回填」可编辑每笔的成交价 / 成交股数 / 状态（已成交 / 部分成交 / 未成交），或用「手工补录成交」补录计划外成交、用「出入金 / 分红」记录资金流水，写入实盘账本后同步重算持仓、周期与收益曲线。'
    : '实盘回填：修改成交价 / 成交股数 / 状态后自动写入服务端 trade_fill，偏差列与上方指标实时更新，实盘账本按成交价 / 股数 / 费用逐日重算；未回填的成交按计划价假设，切回「模拟盘」只看模拟撮合。回测期之后的期次只含手工补录成交，实盘账本按每日收盘估值延伸。') + kNote;

  document.querySelectorAll('#tradeTable .fillIn').forEach(inp=> inp.addEventListener('input', ()=>{
    const v = Number(inp.value);
    if(!(v>0)) return;
    const key = inp.dataset.k, i = list.findIndex((tr,j)=> fillKeyOf(tr,j)===key);
    if(i<0) return;
    const cur = (state.fills[t]||{})[key];
    const stv = cur ? cur.status : 'filled';
    setFill(t, list[i], key, v, stv, cur ? cur.shares : undefined);
    const tr = inp.closest('tr'), ref = Number(tr.dataset.ref);
    const slip = v/ref-1, cell = tr.querySelector('.slip');
    cell.textContent = (slip*100).toFixed(2)+'%';
    cell.style.color = slip>0?'var(--up)':(slip<0?'var(--down)':'var(--faint)');
    const s2 = tradeStats(list, paper, state.fills[t]); s2.n = list.length;
    document.getElementById('tradeCards').innerHTML = tradeCardsHtml(s2, paper);
  }));
  document.querySelectorAll('#tradeTable .fillSh').forEach(inp=> inp.addEventListener('change', ()=>{
    const key = inp.dataset.k, i = list.findIndex((tr,j)=> fillKeyOf(tr,j)===key);
    if(i<0) return;
    const tr = list[i], planSh = tr[T.shares];
    let sh = Math.floor(Number(inp.value));
    if(!(sh>0)) sh = planSh;
    sh = Math.min(planSh, sh);
    const cur = (state.fills[t]||{})[key];
    const price = cur ? cur.price : tr[T.price];
    const status = sh >= planSh ? 'filled' : 'partial';
    setFill(t, tr, key, price, status, sh);
    renderTrade();
  }));
  document.querySelectorAll('#tradeTable .fillSt').forEach(sel=> sel.addEventListener('change', ()=>{
    const key = sel.dataset.k, i = list.findIndex((tr,j)=> fillKeyOf(tr,j)===key);
    if(i<0) return;
    const tr = list[i], cur = (state.fills[t]||{})[key];
    const price = cur ? cur.price : tr[T.price];
    const status = sel.value;
    let sh;
    if(status==='partial') sh = (cur && cur.shares && cur.shares < tr[T.shares]) ? cur.shares : tr[T.shares];
    else if(status==='filled') sh = tr[T.shares];
    setFill(t, tr, key, price, status, sh);
    renderTrade();
  }));
  renderManualFills(t);
  renderCashflows();
}
document.getElementById('tradePeriod').addEventListener('change', e=>{ state.tradePeriod=e.target.value; renderTrade(); });
document.querySelectorAll('#tradeMode button').forEach(b=> b.onclick = ()=>{
  state.tradeMode = b.dataset.mode;
  document.querySelectorAll('#tradeMode button').forEach(x=> x.classList.toggle('on', x===b));
  api('/api/account', {method:'PUT', body: JSON.stringify({mode: state.tradeMode})}).catch(e=> console.warn('保存口径失败', e));
  renderMeta();
  renderTrade();
});

/* ---------- 持仓页 ---------- */
function renderHoldPeriods(){
  const sel = document.getElementById('holdPeriod');
  const v = curV();
  const live = state.tradeMode==='manual' && ledgerOk();
  let P = D.periods.slice().reverse();
  if(live){ const sd = state.ledger.start_date; P = P.filter(p=> p.d >= sd); }
  sel.innerHTML = P.map(p=>{
    const n = live ? ((state.ledger.holdings_by_period[p.d]||[]).length) : (v.holdings[p.d]||[]).length;
    return `<option value="${p.d}">${p.d}（${qOf(p.d)}）· ${n} 只</option>`;
  }).join('');
  if(P.length && !P.some(p=>p.d===state.holdPeriod)) state.holdPeriod = P[0].d;
  if(P.length) sel.value = state.holdPeriod;
}
function renderHoldLive(t){
  const L = state.ledger, idx = D.nav_dates.indexOf(t);
  const hs = L.holdings_by_period[t];
  document.getElementById('holdScope').innerHTML = scopeTag('live');
  if(!hs || idx < L.start_idx){
    document.getElementById('holdMeta').textContent = `实盘账本起始于 ${L.start_date}，该期早于账本起始日`;
    document.getElementById('holdCards').innerHTML = '';
    document.getElementById('holdTable').innerHTML = `<tbody><tr><td class="muted" style="padding:18px">该期无实盘持仓快照</td></tr></tbody>`;
    return;
  }
  const total = L.total_aligned[idx], cash = L.cash_aligned[idx], npos = L.npos_aligned[idx];
  const nav = L.nav_aligned[idx], cum = nav - 1;
  let peak = 1, mdd = 0;
  for(let i=L.start_idx;i<=idx;i++){ const v = L.nav_aligned[i]; if(v==null) continue; peak = Math.max(peak, v); mdd = Math.min(mdd, v/peak-1); }
  const p = D.periods.find(x=>x.d===t);
  document.getElementById('holdMeta').textContent = `实盘账本 · 调仓日 ${t}（${qOf(t)}）收盘 · 报告期 ${p.rd} · 持股上限 ${state.cfg.top_n} 只`;
  document.getElementById('holdCards').innerHTML = [
    ['总资产', '¥'+num(total,0), ''],
    ['累计收益', pct(cum,1), cum>=0?'up':'down'],
    ['最大回撤', (mdd*100).toFixed(1)+'%', ''],
    ['持仓 · 现金', npos+' 只 · '+(cash/total*100).toFixed(1)+'%', ''],
  ].map(([kk,vv,cls])=>`<div class="metric"><div class="k">${kk}</div><div class="v ${cls}">${vv}</div></div>`).join('');
  const tb = document.getElementById('holdTable');
  tb.innerHTML = `<thead><tr>
    <th>股票</th><th class="num" style="width:70px">股数</th><th class="num" style="width:66px">成本</th>
    <th class="num" style="width:66px">现价</th><th class="num" style="width:90px">市值</th>
    <th class="num" style="width:70px">浮盈</th><th class="num" style="width:56px">权重</th>
    <th class="num" style="width:88px">首次买入</th>
  </tr></thead><tbody>${hs.map(h=>{
    const pnl = h.pnl_pct;
    return `<tr>
      <td>${esc(h.name)}<span class="faint small"> ${h.code}</span></td>
      <td class="num">${h.shares.toLocaleString('zh-CN')}</td>
      <td class="num">${h.avg_cost.toFixed(2)}</td>
      <td class="num">${h.price.toFixed(2)}</td>
      <td class="num">${num(h.mv,0)}</td>
      <td class="num" style="color:${pnl>0?'var(--up)':(pnl<0?'var(--down)':'var(--muted)')}">${pnl>0?'+':''}${pnl.toFixed(1)}%</td>
      <td class="num">${h.weight.toFixed(1)}%</td>
      <td class="num muted">${h.open_date||'—'}</td></tr>`;
  }).join('')}</tbody>`;
}
function renderHold(){
  const t = state.holdPeriod;
  const live = state.tradeMode==='manual' && ledgerOk();
  document.getElementById('holdHint').textContent = live
    ? '实盘口径：持仓来自实盘账本（调仓日收盘快照），成本含买入费用；切回「交易 → 模拟盘」可查看回测持仓快照与持有理由。'
    : '回测口径：持仓为回测变体在调仓日的快照；点击任意持仓行，展开「持有理由」（候选排名与得分、是否入选、首次买入日、累计买卖笔数）。';
  if(live){ renderHoldLive(t); return; }
  document.getElementById('holdScope').innerHTML = scopeTag('bt');
  const v = curV();
  const hs = v.holdings[t] || [];
  const A = adjFor(state.cfg), k = A.k;
  const idx = D.nav_dates.indexOf(t);
  const total = A.raw[idx], cash = A.cash[idx], npos = v.nav.npos[idx];
  const cum = total/A.raw[0]-1;
  let peak = A.raw[0], mdd = 0;
  for(let i=0;i<=idx;i++){ peak = Math.max(peak, A.raw[i]); mdd = Math.min(mdd, A.raw[i]/peak-1); }
  const p = D.periods.find(x=>x.d===t);
  document.getElementById('holdMeta').textContent = `决策日 ${p.sig} · 报告期 ${p.rd} · 持股上限 ${state.cfg.top_n} 只`;
  document.getElementById('holdCards').innerHTML = [
    ['总资产', '¥'+num(total,0), ''],
    ['累计收益', pct(cum,1), cum>=0?'up':'down'],
    ['最大回撤', (mdd*100).toFixed(1)+'%', ''],
    ['持仓 · 现金', npos+' 只 · '+(cash/total*100).toFixed(1)+'%', ''],
  ].map(([kk,vv,cls])=>`<div class="metric"><div class="k">${kk}</div><div class="v ${cls}">${vv}</div></div>`).join('');

  const tb = document.getElementById('holdTable');
  const detail = v.hold_detail[t] || {};
  tb.innerHTML = `<thead><tr>
    <th>股票</th><th class="num" style="width:70px">股数</th><th class="num" style="width:60px">成本</th>
    <th class="num" style="width:60px">现价</th><th class="num" style="width:84px">市值</th>
    <th class="num" style="width:70px">浮盈</th><th class="num" style="width:56px">权重</th>
    <th class="num" style="width:72px">持有天数</th>
  </tr></thead><tbody>${hs.map(h=>{
    const code=h[H.code], pnl=h[H.pnl];
    const days = Math.round((new Date(t) - new Date(h[H.open]))/86400000);
    const open = state.holdOpen===code;
    const d = detail[code] || {};
    return `<tr class="clickable" data-c="${code}">
      <td>${esc(NAMES[h[H.name]])}<span class="faint small"> ${code}</span></td>
      <td class="num">${h[H.shares].toLocaleString('zh-CN')}</td>
      <td class="num">${h[H.avg].toFixed(2)}</td>
      <td class="num">${h[H.px].toFixed(2)}</td>
      <td class="num">${num(h[H.mv]*k,0)}</td>
      <td class="num" style="color:${pnl>0?'var(--up)':(pnl<0?'var(--down)':'var(--muted)')}">${pnl>0?'+':''}${pnl.toFixed(1)}%</td>
      <td class="num">${h[H.w].toFixed(1)}%</td>
      <td class="num">${days} 天</td></tr>`
      + (open? `<tr class="detail"><td colspan="8">
        <div class="pd">持有理由：本期（${t}）候选排名 <b>${d.rank!=null? d.rank+' / '+d.n_qual : '—'}</b>，得分 <b>${d.score!=null? d.score.toFixed(2):'—'}</b>，${d.passed?'<span class="tag ok">通过硬条件</span>':'<span class="tag err">本期未通过</span>'}
        　首次买入 ${d.first_buy||'—'}　累计买入 ${d.n_buy||0} 笔 / 卖出 ${d.n_sell||0} 笔
        　<span class="muted">下次调仓若排名跌出缓冲线（前 ${DEFAULTS.buffer} 名）或不再满足硬条件即卖出</span></div>
      </td></tr>` : '');
  }).join('')}</tbody>`;
  tb.querySelectorAll('tr.clickable').forEach(tr=> tr.onclick = ()=>{
    const c = tr.dataset.c; state.holdOpen = state.holdOpen===c ? null : c; renderHold();
  });
}
document.getElementById('holdPeriod').addEventListener('change', e=>{ state.holdPeriod=e.target.value; state.holdOpen=null; renderHold(); });

/* ---------- 周期页 ---------- */
function periodRows(){
  const A = adjFor(state.cfg), P = curPeriods(), dates = D.nav_dates, v = curV(), k = A.k, cfg = state.cfg;
  const idxOf = {}; dates.forEach((d,i)=> idxOf[d] = i);
  return P.map((p,i)=>{
    const i0 = idxOf[p.d], i1 = (i+1<P.length ? idxOf[P[i+1].d]-1 : dates.length-1);
    const s0 = i===0 ? i0 : i0-1;
    const nav0 = A.raw[s0], nav1 = A.raw[i1];
    const ret = nav1/nav0 - 1;
    const b0 = D.bench.hs300[s0], b1 = D.bench.hs300[i1], bret = b1/b0 - 1;
    let peak = nav0, mdd = 0;
    for(let j=s0;j<=i1;j++){ peak = Math.max(peak, A.raw[j]); mdd = Math.min(mdd, A.raw[j]/peak-1); }
    const tr = [];
    for(let j=i0;j<=i1;j++) (v.trades[dates[j]]||[]).forEach(t=> tr.push(t));
    let buy = 0, sell = 0, fee = 0;
    tr.forEach(t=>{
      const amt = t[T.amount]*k;
      if(t[T.side]==='B'){ buy += amt; fee += amt*cfg.fee_buy; } else { sell += amt; fee += amt*cfg.fee_sell; }
    });
    return {p, i, start:dates[s0], end:dates[i1], d:p.d, nav0, nav1, ret, bret, excess:ret-bret, mdd,
            npos:v.nav.npos[i0], cashPct:A.cash[i1]/nav1, ntr:tr.length, buy, sell, fee, tr,
            holdings:v.holdings[p.d]||[], last: i===P.length-1};
  });
}
function livePeriodRows(){
  const L = state.ledger;
  if(!L || !L.exists) return [];
  const P = D.periods, dates = D.nav_dates, idxOf = {}; dates.forEach((d,i)=> idxOf[d] = i);
  const sIdx = L.start_idx, rows = [];
  for(let i=0;i<P.length;i++){
    const p = P[i], i0 = idxOf[p.d];
    if(i0 < sIdx) continue;
    const i1 = (i+1<P.length ? idxOf[P[i+1].d]-1 : dates.length-1);
    const s0 = i0===sIdx ? sIdx : i0-1;
    const nav0 = i0===sIdx ? 1.0 : L.nav_aligned[s0];
    const nav1 = L.nav_aligned[i1];
    const ret = nav1/nav0 - 1;
    const b0 = D.bench.hs300[s0], b1 = D.bench.hs300[i1], bret = b1/b0 - 1;
    let peak = nav0, mdd = 0;
    for(let j=s0;j<=i1;j++){ const v = L.nav_aligned[j]; if(v==null) continue; peak = Math.max(peak, v); mdd = Math.min(mdd, v/peak-1); }
    const trAll = L.trades_by_period[p.d]||[];
    const tr = trAll.filter(t=> t.status!=='unfilled');
    let buy = 0, sell = 0, fee = 0;
    tr.forEach(t=>{ if(t.side==='B') buy += t.amount; else sell += t.amount; fee += t.fee; });
    const asset0 = i0===sIdx ? L.base_cash : L.total_aligned[s0];
    const asset1 = L.total_aligned[i1], cash1 = L.cash_aligned[i1];
    rows.push({p, i, start:dates[s0], end:dates[i1], d:p.d, nav0:asset0, nav1:asset1, ret, bret, excess:ret-bret, mdd,
      npos: L.npos_aligned[i0]!=null ? L.npos_aligned[i0] : (L.npos_aligned[i1]||0),
      cashPct: cash1/asset1, ntr: tr.length, buy, sell, fee, tr, trAll,
      holdings: L.holdings_by_period[p.d]||[], last: i===P.length-1, live:true});
  }
  return rows;
}
function miniChartHtml(){
  const L = state.ledger;
  const dates = liveDatesX(), n = dates.length;
  const A = adjFor(state.cfg);
  const baseRaw = D.variants[String(D.meta.default_N)].nav.raw;
  const series = [
    {k:'回测基准', tag:'bt', v: padTo(baseRaw.map(v=> v/baseRaw[0]), n), c:'#1c1c1a', w:1.4, dash:'6 3'},
    {k:'模拟盘', tag:'paper', v: padTo(A.raw.map(v=> v/A.raw[0]), n), c:'#c8372d', w:2, dash:''},
    {k:'实盘账本', tag:'live', v: (L&&L.exists)? padTo(L.nav_aligned||[], n) : new Array(n).fill(null), c:'#1f8a5b', w:2, dash:''},
  ];
  document.getElementById('perLegend').innerHTML = series.map(s=>`<span><i class="${s.dash?'dash':''}" style="border-color:${s.c}"></i>${s.k}${s.tag?' '+scopeTag(s.tag):''}</span>`).join('');
  const W=1040, Hh=170, pl=46, pr=16, pt=12, pb=22;
  let lo=Infinity, hi=-Infinity;
  series.forEach(s=> s.v.forEach(v=>{ if(v!=null){ lo=Math.min(lo,v); hi=Math.max(hi,v); } }));
  const pad=(hi-lo)*0.06 || 0.05; lo-=pad; hi+=pad;
  const X=i=> pl+(W-pl-pr)*i/(n-1), Y=v=> pt+(Hh-pt-pb)*(1-(v-lo)/(hi-lo));
  let grid='', ylab='';
  for(let t=0;t<=4;t++){ const v=lo+(hi-lo)*t/4, y=Y(v); grid+=`<line x1="${pl}" y1="${y.toFixed(1)}" x2="${W-pr}" y2="${y.toFixed(1)}" stroke="#eceae3"/>`; ylab+=`<text x="${pl-8}" y="${(y+4).toFixed(1)}" text-anchor="end" font-size="11" fill="#a5a29a">${v.toFixed(2)}</text>`; }
  let xlab='', lastY='';
  for(let i=0;i<n;i++){ const y=dates[i].slice(0,4); if(y!==lastY){ lastY=y; xlab+=`<text x="${X(i).toFixed(1)}" y="${Hh-6}" text-anchor="middle" font-size="11" fill="#a5a29a">${y}</text>`; } }
  const lines = series.map(s=>{ let d=''; s.v.forEach((v,i)=>{ if(v==null) return; d+=(d?'L':'M')+X(i).toFixed(1)+','+Y(v).toFixed(1); }); return d?`<path d="${d}" fill="none" stroke="${s.c}" stroke-width="${s.w}" ${s.dash?`stroke-dasharray="${s.dash}"`:''} stroke-linejoin="round" stroke-linecap="round"/>`:''; }).join('');
  document.getElementById('perChart').innerHTML = `<svg viewBox="0 0 ${W} ${Hh}" role="img" aria-label="三口径累计净值" style="display:block;width:100%;height:auto">${grid}${ylab}${xlab}${lines}</svg>`;
}
function renderPeriod(){
  const live = state.perScope==='live';
  document.querySelectorAll('#perScope button').forEach(b=> b.classList.toggle('on', b.dataset.scope===state.perScope));
  document.getElementById('perScopeBadge').innerHTML = scopeTag(live ? 'live' : 'paper');
  miniChartHtml();
  const L = state.ledger, hasLive = ledgerOk();
  const sel = document.getElementById('perMeta');
  const tb = document.getElementById('perTable');
  const pager = document.getElementById('perPager');
  if(live && !hasLive){
    if(ledgerPending()){
      sel.textContent = `实盘口径 · 账本空仓待启动（${L.start_date} 起，期初资金 ${wan(L.base_cash)}），等下期首次建仓后才有周期记录`;
      tb.innerHTML = `<tbody><tr><td class="muted" style="padding:18px">实盘账本尚未开始交易</td></tr></tbody>`;
    } else {
      sel.textContent = `实盘口径 · 尚无实盘回填：在「交易 → 实盘回填」修改任意一笔成交价或标记未成交后，账本从该期开始逐日重算`;
      tb.innerHTML = `<tbody><tr><td class="muted" style="padding:18px">尚无实盘回填成交，暂无实盘周期记录</td></tr></tbody>`;
    }
    pager.innerHTML = '';
    return;
  }
  const rows = live ? livePeriodRows() : periodRows();
  if(live && !rows.length){
    sel.textContent = `实盘口径 · 账本起始 ${L.start_date}，尚无完整季度周期（首个周期需等下一调仓日之后）`;
    tb.innerHTML = `<tbody><tr><td class="muted" style="padding:18px">暂无完整季度周期记录，当前净值与持仓见「交易 / 收益」页</td></tr></tbody>`;
    pager.innerHTML = '';
    return;
  }
  const total = rows.length;
  const per = Math.max(1, Math.min(Math.max(1, total), Math.floor(state.perPage) || 15));
  state.perPage = per;
  const pages = Math.max(1, Math.ceil(total / per));
  const pg = Math.min(Math.max(1, state.perPageCur || 1), pages);
  state.perPageCur = pg;
  const desc = rows.slice().reverse();
  const pageRows = desc.slice((pg-1)*per, pg*per);
  const from = total ? (pg-1)*per + 1 : 0, to = (pg-1)*per + pageRows.length;
  sel.textContent = live
    ? `实盘账本 · 起始 ${L.start_date} · 共 ${rows.length} 个季度周期 · ${rows[0].start} 至 ${rows[rows.length-1].end} · 期初资金 ${wan(L.base_cash)} · 回填 ${(L.fills||[]).length} 笔`
    : `共 ${rows.length} 个季度周期 · ${rows[0].start} 至 ${rows[rows.length-1].end} · 持股上限 ${state.cfg.top_n} 只 · 初始资金 ${wan(state.cfg.init_cash)}`;
  const col = v=> v>0 ? 'var(--up)' : (v<0 ? 'var(--down)' : 'var(--muted)');
  let html = `<thead><tr>
    <th style="width:30px">#</th><th style="width:118px">调仓日</th><th style="width:190px">区间</th>
    <th class="num">期初资产</th><th class="num">期末资产</th>
    <th class="num" style="width:76px">期间收益</th><th class="num" style="width:72px">沪深300</th><th class="num" style="width:70px">超额</th>
    <th class="num" style="width:70px">期间回撤</th><th class="num" style="width:44px">持仓</th>
    <th class="num" style="width:62px">期末现金</th><th class="num" style="width:46px">成交</th><th class="num" style="width:70px">费用</th>
  </tr></thead><tbody>`;
  pageRows.forEach(r=>{
    const open = state.perOpen === r.p.d;
    html += `<tr class="clickable" data-d="${r.p.d}">
      <td class="muted">${r.i+1}</td>
      <td>${r.p.d}<span class="pill">${qOf(r.p.d)}</span></td>
      <td class="muted small">${r.start} → ${r.end}</td>
      <td class="num">${num(r.nav0,0)}</td>
      <td class="num">${num(r.nav1,0)}</td>
      <td class="num" style="color:${col(r.ret)};font-weight:600">${pct(r.ret,1)}</td>
      <td class="num" style="color:${col(r.bret)}">${pct(r.bret,1)}</td>
      <td class="num" style="color:${col(r.excess)}">${pct(r.excess,1)}</td>
      <td class="num muted">${(r.mdd*100).toFixed(1)}%</td>
      <td class="num">${r.npos}</td>
      <td class="num muted">${(r.cashPct*100).toFixed(0)}%</td>
      <td class="num muted">${r.ntr}</td>
      <td class="num muted">¥${num(r.fee,0)}</td>
    </tr>`;
    if(open && r.live){
      const hs = r.holdings;
      html += `<tr class="detail"><td colspan="13"><div class="pd">
        <div class="pdstats">
          <span><b>期初资产</b>¥${num(r.nav0,0)}</span>
          <span><b>期末资产</b>¥${num(r.nav1,0)}</span>
          <span><b>期间收益</b><span style="color:${col(r.ret)}">${pct(r.ret,1)}</span></span>
          <span><b>沪深300</b><span style="color:${col(r.bret)}">${pct(r.bret,1)}</span></span>
          <span><b>超额</b><span style="color:${col(r.excess)}">${pct(r.excess,1)}</span></span>
          <span><b>期间最大回撤</b>${(r.mdd*100).toFixed(1)}%</span>
          <span><b>期末现金</b>${(r.cashPct*100).toFixed(1)}%</span>
          <span><b>买入 / 卖出</b>¥${num(r.buy,0)} / ¥${num(r.sell,0)}</span>
          <span><b>费用</b>¥${num(r.fee,0)}</span>
        </div>
        <div class="pdsub">期初持仓 ${hs.length} 只（调仓日 ${r.d} 收盘快照，成本含买入费用）</div>
        <table><thead><tr>
          <th>股票</th><th class="num">股数</th><th class="num">成本</th><th class="num">期初价</th>
          <th class="num">市值</th><th class="num">浮盈</th><th class="num">权重</th><th class="num">首次买入</th>
        </tr></thead><tbody>${hs.map(h=>`<tr>
          <td>${esc(h.name)}<span class="faint small"> ${h.code}</span></td>
          <td class="num">${h.shares.toLocaleString('zh-CN')}</td>
          <td class="num">${h.avg_cost.toFixed(2)}</td>
          <td class="num">${h.price.toFixed(2)}</td>
          <td class="num">${num(h.mv,0)}</td>
          <td class="num" style="color:${col(h.pnl_pct)}">${h.pnl_pct>0?'+':''}${h.pnl_pct.toFixed(1)}%</td>
          <td class="num">${h.weight.toFixed(1)}%</td>
          <td class="num muted">${h.open_date||'—'}</td></tr>`).join('')}</tbody></table>
        ${(r.trAll||[]).length? `<div class="pdsub">期内成交 ${(r.trAll||[]).length} 笔（未回填的按计划价假设；回填成交按实际价格 / 状态）</div>
        <table><thead><tr><th>方向</th><th>股票</th><th class="num">价格</th><th class="num">股数</th><th class="num">金额</th><th class="num">费用</th><th>来源</th><th>状态</th><th class="num">成交日</th></tr></thead><tbody>${
          (r.trAll||[]).map(t=>`<tr>
            <td>${t.side==='B'?'<span class="tag" style="background:var(--err-bg);color:var(--up)">买入</span>':'<span class="tag" style="background:var(--ok-bg);color:var(--down)">卖出</span>'}</td>
            <td>${esc(t.name)}<span class="faint small"> ${t.code}</span></td>
            <td class="num">${Number(t.price).toFixed(2)}</td>
            <td class="num">${t.status==='unfilled'? '<span class="muted" style="text-decoration:line-through">'+Number(t.shares).toLocaleString('zh-CN')+'</span>' : Number(t.shares).toLocaleString('zh-CN')}</td>
            <td class="num">${t.status==='unfilled'? '—' : num(t.amount,0)}</td>
            <td class="num muted">${t.status==='unfilled'? '—' : num(t.fee,0)}</td>
            <td>${t.source==='fill'? '<span class="tag blue">回填</span>' : '<span class="tag mut">计划价</span>'}</td>
            <td>${t.status==='unfilled'? '<span class="tag err">未成交</span>' : '<span class="tag ok">已成交</span>'}</td>
            <td class="num muted">${t.trade_time||r.d}</td></tr>`).join('')
        }</tbody></table>` : ''}
      </div></td></tr>`;
    } else if(open){
      const hs = r.holdings;
      const indOf = {};
      D.cands[r.p.d].forEach(rec=>{ indOf[rec[0]] = INDS[rec[2]]; });
      html += `<tr class="detail"><td colspan="13"><div class="pd">
        <div class="pdstats">
          <span><b>期初资产</b>¥${num(r.nav0,0)}</span>
          <span><b>期末资产</b>¥${num(r.nav1,0)}</span>
          <span><b>期间收益</b><span style="color:${col(r.ret)}">${pct(r.ret,1)}</span></span>
          <span><b>沪深300</b><span style="color:${col(r.bret)}">${pct(r.bret,1)}</span></span>
          <span><b>超额</b><span style="color:${col(r.excess)}">${pct(r.excess,1)}</span></span>
          <span><b>期间最大回撤</b>${(r.mdd*100).toFixed(1)}%</span>
          <span><b>期末现金</b>${(r.cashPct*100).toFixed(1)}%</span>
          <span><b>买入 / 卖出</b>¥${num(r.buy,0)} / ¥${num(r.sell,0)}</span>
          <span><b>费用</b>¥${num(r.fee,0)}</span>
        </div>
        <div class="pdsub">期初持仓 ${hs.length} 只（期初价：本期新买入取 ${r.d} 开盘价，续持取调仓前一日收盘价，首期取建仓日收盘价；期末价取 ${r.end} 收盘；状态列为实际退出结果）</div>
        <table><thead><tr>
          <th>股票</th><th>行业</th><th class="num">股数</th><th class="num">期初价</th><th class="num">期末价</th>
          <th class="num">期间收益</th><th class="num">期初权重</th><th class="num">收益贡献</th><th>状态</th><th class="num">买入日</th>
        </tr></thead><tbody>${hs.map(h=>{
          const ex = h[H.exit];
          const exTxt = ex ? (EXIT_TXT[ex]||ex) : (r.last ? '持有至期末' : '持有中');
          const exTag = ex==='rebalance_out' ? 'warn' : (ex==='trim' ? 'mut' : (ex==='pending_sell' ? 'err' : 'ok'));
          return `<tr>
            <td>${esc(NAMES[h[H.name]])}<span class="faint small"> ${h[H.code]}</span></td>
            <td class="muted">${esc(indOf[h[H.code]]||'—')}</td>
            <td class="num">${h[H.shares].toLocaleString('zh-CN')}</td>
            <td class="num">${h[H.pxStart].toFixed(2)}</td>
            <td class="num">${h[H.pxEnd].toFixed(2)}</td>
            <td class="num" style="color:${col(h[H.ret])}">${pct(h[H.ret]/100,1)}</td>
            <td class="num">${h[H.w].toFixed(1)}%</td>
            <td class="num" style="color:${col(h[H.contrib])}">${pct(h[H.contrib]/100,2)}</td>
            <td><span class="tag ${exTag}">${exTxt}</span>${h[H.exitDate]?`<span class="faint small"> ${h[H.exitDate]} @ ${h[H.exitPx].toFixed(2)}</span>`:''}</td>
            <td class="num muted">${h[H.open]}</td></tr>`;
        }).join('')}</tbody></table>
        ${r.tr.length? `<div class="pdsub">期内成交 ${r.tr.length} 笔（${r.d} 调仓日开盘）</div>
        <table><thead><tr><th>方向</th><th>股票</th><th class="num">价格</th><th class="num">股数</th><th class="num">金额</th><th>原因</th></tr></thead><tbody>${
          r.tr.map(t=>`<tr>
            <td>${t[T.side]==='B'?'<span class="tag" style="background:var(--err-bg);color:var(--up)">买入</span>':'<span class="tag" style="background:var(--ok-bg);color:var(--down)">卖出</span>'}</td>
            <td>${esc(NAMES[t[T.name]])}<span class="faint small"> ${t[T.code]}</span></td>
            <td class="num">${t[T.price].toFixed(2)}</td>
            <td class="num">${t[T.shares].toLocaleString('zh-CN')}</td>
            <td class="num">${num(t[T.amount]*kOf(),0)}</td>
            <td class="muted">${RSIDE[t[T.reason]]||t[T.reason]}</td></tr>`).join('')
        }</tbody></table>` : ''}
      </div></td></tr>`;
    }
  });
  tb.innerHTML = html + '</tbody>';
  tb.querySelectorAll('tr.clickable').forEach(tr=> tr.onclick = ()=>{
    const d = tr.dataset.d; state.perOpen = state.perOpen===d ? null : d; renderPeriod();
  });

  const pgBtn = i=> `<button data-pg="${i}" class="${i===pg?'on':''}">${i}</button>`;
  let nums = '';
  if(pages <= 7){ for(let i=1;i<=pages;i++) nums += pgBtn(i); }
  else {
    const arr = Array.from(new Set([1,2,pg-1,pg,pg+1,pages-1,pages].filter(i=>i>=1&&i<=pages))).sort((a,b)=>a-b);
    let prev = 0;
    arr.forEach(i=>{ if(i-prev>1) nums += '<span class="ell">…</span>'; nums += pgBtn(i); prev = i; });
  }
  pager.innerHTML = `<span class="small muted">每页 <input type="number" id="perPageInp" min="1" max="${Math.max(1,total)}" step="1" value="${per}"> 条</span>
    <span class="small muted">第 ${from}–${to} 条 / 共 ${total} 条</span>
    <span class="sp"></span>
    <button data-pg="${pg-1}" ${pg<=1?'disabled':''}>上一页</button>
    ${nums}
    <button data-pg="${pg+1}" ${pg>=pages?'disabled':''}>下一页</button>
    <span class="small muted">第 ${pg} / ${pages} 页</span>`;
  pager.querySelectorAll('button[data-pg]').forEach(b=> b.onclick = ()=>{
    const p = Number(b.dataset.pg);
    if(!(p>=1) || p>pages || p===pg) return;
    state.perPageCur = p; state.perOpen = null; renderPeriod();
  });
  const inp = document.getElementById('perPageInp');
  inp.addEventListener('change', ()=>{
    let v = Math.floor(Number(inp.value));
    if(!(v>=1)) v = 15;
    v = Math.max(1, Math.min(Math.max(1,total), v));
    state.perPage = v; state.perPageCur = 1; state.perOpen = null;
    try{ localStorage.setItem(PKEY, String(v)); }catch(e){}
    renderPeriod();
  });
  inp.addEventListener('keydown', e=>{ if(e.key==='Enter') inp.blur(); });
}
document.querySelectorAll('#perScope button').forEach(b=> b.onclick = ()=>{
  state.perScope = b.dataset.scope; state.perPageCur = 1; state.perOpen = null; renderPeriod();
});

/* ---------- 收益页 ---------- */
function renderRet(){
  const L = state.ledger, hasLive = ledgerOk();
  let scope = state.retScope;
  if(scope==='live' && !hasLive) scope = 'paper';
  state.retScope = scope;
  document.querySelectorAll('#retScope button').forEach(b=> b.classList.toggle('on', b.dataset.scope===scope));
  document.getElementById('retScopeBadge').innerHTML = scopeTag(scope);

  const A = adjFor(state.cfg);
  let st, line, yearObj, yTitle;
  if(scope==='bt'){
    st = statsOf(BASE_CFG);
    line = `${scopeTag('bt')} 回测基准 v3（默认配置）：初始资金 <b>${wan(BASE_CFG.init_cash)}</b> · 持股上限 <b>${BASE_CFG.top_n} 只</b> · 费率 买 <b>${pct2(BASE_CFG.fee_buy)}</b> / 卖 <b>${pct2(BASE_CFG.fee_sell)}</b> · 期末总资产 <b>¥${num(st.finalNav,0)}</b> · 累计交易成本 <b>¥${num(st.fees,0)}</b>（买入 ¥${num(st.buy,0)} / 卖出 ¥${num(st.sell,0)}）`;
    yearObj = st.yearly; yTitle = '回测基准 · v3 默认配置';
  } else if(scope==='paper'){
    st = statsOf(state.cfg);
    line = `${scopeTag('paper')} 模拟盘（当前配置）：初始资金 <b>${wan(state.cfg.init_cash)}</b> · 持股上限 <b>${state.cfg.top_n} 只</b> · 费率 买 <b>${pct2(state.cfg.fee_buy)}</b> / 卖 <b>${pct2(state.cfg.fee_sell)}</b> · 期末总资产 <b>¥${num(st.finalNav,0)}</b> · 累计交易成本 <b>¥${num(st.fees,0)}</b>（买入 ¥${num(st.buy,0)} / 卖出 ¥${num(st.sell,0)}）`;
    yearObj = st.yearly; yTitle = '模拟盘 · 当前配置回测撮合';
  } else {
    const s = L.summary, fills = L.fills||[], un = fills.filter(f=>f.status==='unfilled').length;
    st = Object.assign({}, s, {mddStart: s.mdd_start, mddEnd: s.mdd_end});
    line = `${scopeTag('live')} 实盘账本：起始 <b>${L.start_date}</b>${L.seeded_from?`（期初承接 ${L.seeded_from} 收盘持仓 ${wan(L.seed_value)} + 现金 ${wan(L.base_cash-L.seed_value)}）`:'（全现金起步）'} · 期初资金 <b>${wan(L.base_cash)}</b> · 回填 <b>${fills.length}</b> 笔${un?`（未成交 ${un} 笔）`:''} · 最新总资产 <b>¥${num(s.finalNav,0)}</b> · 累计交易费用 <b>¥${num(s.fees,0)}</b> · 持仓 ${L.positions.length} 只`;
    yearObj = s.yearly; yTitle = '实盘账本';
  }

  document.getElementById('retCards').innerHTML = [
    ['累计收益', pct(st.total,1)], ['年化收益', pct(st.ann,1)], ['最大回撤', (st.mdd*100).toFixed(1)+'%'], ['年化波动', (st.vol*100).toFixed(1)+'%'],
    ['夏普', st.sharpe.toFixed(2)], ['卡玛', st.calmar.toFixed(2)], ['月胜率', (st.month_win*100).toFixed(1)+'%'], ['年单边换手', st.turn.toFixed(2)+'x'],
  ].map(([kk,vv])=>`<div class="metric"><div class="k">${kk}</div><div class="v">${vv}</div></div>`).join('');
  document.getElementById('retLine').innerHTML = line;
  document.getElementById('yearTitle').textContent = '（' + yTitle + '）';

  const ys = Object.keys(yearObj).sort();
  const yb = {hs300: yearlyOf(D.bench.hs300), zzhl: yearlyOf(D.bench.zzhl), zzqz: yearlyOf(D.bench.zzqz)};
  const col = v=> v>=0? 'var(--up)':'var(--down)';
  const ybCell = v=> v==null ? '—' : pct(v,1);
  const ybCol = v=> col(v||0);
  const yColName = scope==='bt' ? '回测基准' : (scope==='paper' ? '模拟盘' : '实盘账本');
  document.getElementById('yearTable').innerHTML = `<thead><tr><th style="width:80px">年度</th><th class="num">${yColName}</th><th class="num">沪深300</th><th class="num">中证红利</th><th class="num">中证全指</th></tr></thead><tbody>${
    ys.map(y=>`<tr><td>${y}${scope!=='live' && y===ys[0]?'<span class="pill">10/15起</span>':''}</td>
        <td class="num" style="color:${col(yearObj[y])};font-weight:600">${pct(yearObj[y],1)}</td>
        <td class="num" style="color:${ybCol(yb.hs300[y])}">${ybCell(yb.hs300[y])}</td>
        <td class="num" style="color:${ybCol(yb.zzhl[y])}">${ybCell(yb.zzhl[y])}</td>
        <td class="num" style="color:${ybCol(yb.zzqz[y])}">${ybCell(yb.zzqz[y])}</td></tr>`).join('')
  }</tbody>`;

  const baseN = D.nav_dates.length;
  const dates = liveDatesX(), n = dates.length;
  const baseRaw = D.variants[String(D.meta.default_N)].nav.raw;
  const baseNav = padTo(baseRaw.map(v=> v/baseRaw[0]), n);
  const strategy = padTo(A.raw.map(v=> v/A.raw[0]), n);
  const liveNav = hasLive ? padTo(L.nav_aligned.slice(), n) : new Array(n).fill(null);
  const poolAlignedBase = []; { let j=0; const pe=D.pool_eq; for(let i=0;i<baseN;i++){ while(j+1<pe.length && pe[j+1][0]<=D.nav_dates[i]) j++; poolAlignedBase.push(pe[j][0]<=D.nav_dates[i]? pe[j][1] : 1); } }
  const poolAligned = padTo(poolAlignedBase, n);
  const series = [
    {k:'回测基准', tag:'bt', v:baseNav, c:'#1c1c1a', w:1.5, dash:'6 3', main:true, cash:baseRaw[0]},
    {k:'模拟盘', tag:'paper', v:strategy, c:'#c8372d', w:2, dash:'', main:true, cash:A.raw[0]},
    {k:'实盘账本', tag:'live', v:liveNav, c:'#1f8a5b', w:2, dash:'', main:true, cash:hasLive?L.base_cash:null},
    {k:'沪深300', v:padTo(D.bench.hs300, n), c:'#a3a099', w:1.2, dash:''},
    {k:'中证红利', v:padTo(D.bench.zzhl, n), c:'#c79a2e', w:1.2, dash:''},
    {k:'中证全指', v:padTo(D.bench.zzqz, n), c:'#8a78bd', w:1.1, dash:''},
    {k:'红利池等权（月末）', v:poolAligned, c:'#2f8f8a', w:1.1, dash:'5 3'},
  ];
  document.getElementById('legend').innerHTML = series.map(s=>`<span><i class="${s.dash?'dash':''}" style="border-color:${s.c}"></i>${s.k}${s.tag?' '+scopeTag(s.tag):''}</span>`).join('');
  const draw = series.slice().sort((a,b)=> (a.main?1:0)-(b.main?1:0));

  const W=1040, Hh=320, pl=46, pr=16, pt=16, pb=26;
  let lo=Infinity, hi=-Infinity;
  series.forEach(s=> s.v.forEach(v=>{ if(v!=null){ lo=Math.min(lo,v); hi=Math.max(hi,v); } }));
  const pad=(hi-lo)*0.06; lo-=pad; hi+=pad;
  const X=i=> pl+(W-pl-pr)*i/(n-1);
  const Y=v=> pt+(Hh-pt-pb)*(1-(v-lo)/(hi-lo));
  const yticks=[]; const nt=5;
  for(let i=0;i<=nt;i++){ const v=lo+(hi-lo)*i/nt; yticks.push([Y(v), v.toFixed(2)]); }
  let grid='', ylab='';
  yticks.forEach(([y,lab])=>{ grid+=`<line x1="${pl}" y1="${y.toFixed(1)}" x2="${W-pr}" y2="${y.toFixed(1)}" stroke="#eceae3" stroke-width="1"/>`; ylab+=`<text x="${pl-8}" y="${(y+4).toFixed(1)}" text-anchor="end" font-size="11" fill="#a5a29a">${lab}</text>`; });
  let xlab='', lastY='';
  for(let i=0;i<n;i++){ const y=dates[i].slice(0,4); if(y!==lastY){ lastY=y; xlab+=`<text x="${X(i).toFixed(1)}" y="${Hh-8}" text-anchor="middle" font-size="11" fill="#a5a29a">${y}</text>`; } }
  const lines = draw.map(s=>{
    let d=''; s.v.forEach((v,i)=>{ if(v==null) return; d+=(d?'L':'M')+X(i).toFixed(1)+','+Y(v).toFixed(1); });
    return d ? `<path d="${d}" fill="none" stroke="${s.c}" stroke-width="${s.w}" ${s.dash?`stroke-dasharray="${s.dash}"`:''} stroke-linejoin="round" stroke-linecap="round"/>` : '';
  }).join('');
  document.getElementById('chartBox').innerHTML = `<div id="tip"></div>
  <svg viewBox="0 0 ${W} ${Hh}" role="img" aria-label="净值曲线">
    ${grid}${ylab}${xlab}${lines}
    <line id="cross" x1="0" y1="${pt}" x2="0" y2="${Hh-pb}" stroke="#c9c6bd" stroke-width="1" stroke-dasharray="3 3" style="display:none"/>
  </svg>`;

  const box = document.getElementById('chartBox'), tip = document.getElementById('tip'), cross = document.getElementById('cross');
  box.onmousemove = e=>{
    const r = box.getBoundingClientRect();
    const x = (e.clientX - r.left) / r.width * W;
    let i = Math.round((x - pl) / (W-pl-pr) * (n-1));
    i = Math.max(0, Math.min(n-1, i));
    const px = X(i);
    cross.setAttribute('x1', px); cross.setAttribute('x2', px); cross.style.display='block';
    tip.style.display='block';
    tip.style.left = (px / W * 100) + '%';
    const yi = Math.min(i, strategy.length - 1);
    const yv = strategy[yi]!=null ? strategy[yi] : 1;
    tip.style.top = (Y(yv) / Hh * 100) + '%';
    tip.innerHTML = `<b>${dates[i]}</b><br>` + series.map(s=>{
      const v = s.v[i];
      const extra = (s.cash!=null && v!=null) ? ` <span style="opacity:.7">¥${num(v*s.cash,0)}</span>` : '';
      return `<span style="display:inline-block;width:8px;height:8px;border-radius:2px;background:${s.c};margin-right:6px"></span>${s.k} ${v==null?'—':v.toFixed(2)}${extra}`;
    }).join('<br>');
  };
  box.onmouseleave = ()=>{ tip.style.display='none'; cross.style.display='none'; };

  document.getElementById('retNote').innerHTML =
    `样本 ${dates[0]} 至 ${dates[n-1]}，共 ${n} 个交易日；三口径同时画在曲线上。<br>` +
    `<b>回测基准</b>：v3 默认配置（100 万、10 只、买 0.10% / 卖 0.15%）完整回测；<b>模拟盘</b>：当前配置下的回测撮合（改资金 / 费率走账本重放，改持股上限切换完整重跑变体）。<br>` +
    `<b>实盘账本</b>：自 ${hasLive?L.start_date:'（尚无回填）'} 起，以计划成交为骨架、叠加人工回填（成交价 / 股数 / 未成交 / 费用）与出入金，按收盘价逐日估值；期初承接模拟盘上一期持仓（按资金等比缩放）+ 剩余现金；未回填期次按计划价假设成交，所以未回填时实盘曲线与模拟盘基本重合。<br>` +
    `当前所选口径（${SCOPE_LABEL[scope]}）最大回撤区间 ${st.mddStart} 至 ${st.mddEnd}；累计 / 年化 / 回撤 / 夏普按日频净值计算，实盘按份额净值（出入金已折算份额）。<br>` +
    `信号在调仓日前一交易日收盘生成，调仓日开盘成交；红利池等权为月末值，仅作对照。`;
}

/* ---------- 下期计划页 ---------- */
let nextPolling = false;
const NEXT_OP = {
  buy:  {t:'买入', tag:'style="background:var(--err-bg);color:var(--up)"', note:'新进买入'},
  sell: {t:'卖出', tag:'style="background:var(--ok-bg);color:var(--down)"', note:'调出清仓'},
  trim: {t:'减仓', tag:'background warn', note:'超配减仓至单只上限'},
  hold: {t:'持有', tag:'mut', note:'继续持有'},
  skip: {t:'跳过', tag:'mut', note:'未下单'},
};
function nameOfCode(code){
  for(let i=D.periods.length-1;i>=0;i--){
    const rec = (D.cands[D.periods[i].d]||[]).find(r=> r[C.code]===code);
    if(rec) return NAMES[rec[C.name]];
  }
  return code;
}
function setRunBtn(running){
  const b = document.getElementById('btnRunQuarter');
  b.disabled = !!running;
  b.textContent = running ? '运行中…' : '运行选股';
}
function pollJob(id){
  if(nextPolling) return;
  nextPolling = true;
  setRunBtn(true);
  document.getElementById('nextJob').textContent = '任务 #'+id+' 运行中…';
  const tick = async ()=>{
    try{
      const d = await api('/api/jobs/'+id);
      const j = d.job;
      if(j && j.status==='running'){ setTimeout(tick, 1200); return; }
      nextPolling = false; setRunBtn(false);
      renderNext();
    }catch(e){
      nextPolling = false; setRunBtn(false);
      document.getElementById('nextJob').textContent = '查询任务失败：'+e.message;
    }
  };
  setTimeout(tick, 800);
}
function renderNextView(d){
  const q = d.data, job = d.job;
  const st = document.getElementById('nextJob');
  if(job && job.status!=='running'){
    st.textContent = '最近运行 #'+job.id+' '+(job.status==='done'?'完成':'失败')+' · '+(job.finished_at||'');
  }
  const logBox = document.getElementById('nextLogBox');
  if(job && job.log){ logBox.style.display='block'; document.getElementById('nextLog').textContent = job.log; }
  else logBox.style.display='none';

  // 持仓来源下拉：未手动改过时跟随服务端建议（有实盘账本→实盘，否则回测）
  const srcSel = document.getElementById('nextSource');
  const preferred = d.preferred_source || (((state.ledger && (state.ledger.exists || state.ledger.pending))) ? 'ledger' : 'backtest');
  if(srcSel && !state.nextSourceTouched){
    state.nextSource = preferred;
    srcSel.value = preferred;
  }
  const chosenSrc = srcSel ? srcSel.value : state.nextSource;
  const warnEl = document.getElementById('nextWarn');
  const warn = [];
  if(chosenSrc==='ledger' && !d.ledger_exists){
    warn.push('实盘账本尚未建立（还没有回填成交，也未设置起始期），运行时将回退到回测账本。');
  }

  const meta = document.getElementById('nextMeta');
  const infoEl = document.getElementById('nextInfo');
  const pendTxt = (chosenSrc==='ledger' && d.ledger_pending)
    ? `实盘账本为空仓待启动：${d.ledger_start||'—'} 起首次建仓，期初资金 ¥${num(d.ledger_cash||0,0)}、持仓 0 只。本期计划按全现金建仓测算，没有卖出 / 减仓。`
    : '';
  if(infoEl){ infoEl.style.display = pendTxt ? 'block' : 'none'; infoEl.textContent = pendTxt; }
  const emptyTb = msg=> `<tbody><tr><td class="muted" style="padding:18px">${msg}</td></tr></tbody>`;
  if(!d.exists || !q){
    meta.textContent = '暂无计划数据，点击右侧「运行选股」生成';
    document.getElementById('nextCards').innerHTML = '';
    ['nextPlan','nextPos','nextPicks'].forEach(id=> document.getElementById(id).innerHTML = emptyTb('暂无数据'));
    document.getElementById('nextPosSrc').textContent = '';
    if(warnEl){ warnEl.style.display = warn.length ? 'block' : 'none'; warnEl.textContent = warn.join('\n'); }
    return;
  }
  const srcLabel = q.source==='ledger' ? '实盘账本' : '回测账本';
  const srcPending = q.source==='ledger' && (q.source_pending || !q.source_end);
  const srcNote = q.source==='ledger'
    ? (srcPending
        ? `持仓来源 实盘账本（空仓待启动，${q.source_start||'—'} 起）`
        : `持仓来源 实盘账本（${q.source_start||'—'} 起，截至 ${q.source_end}）`)
    : `持仓来源 回测账本（截至 ${q.source_end||'—'}）`;
  meta.textContent = `调仓日 ${q.trade_date} · 决策基准 ${q.asof} · 报告期 ${q.rd} · ${q.preview?'预演（数据尚未到调仓前一日）':'正式'} · ${srcNote} · 规则 N=${q.rule.N} / 缓冲 ${q.rule.buffer} / 单只上限 ${(q.rule.max_single!=null ? (q.rule.max_single>0 ? Math.round(q.rule.max_single*10000)/100+'%' : '不限') : '—')} · 生成于 ${d.updated_at||'—'}`;
  // 计划落后于当前口径 / 账本的提示
  if(q.source !== preferred){
    warn.push(preferred==='ledger'
      ? '当前计划基于回测账本生成；已切换为实盘持仓口径，点「运行选股」按实盘账本重算。'
      : '当前计划基于实盘账本生成，但实盘账本当前不可用，建议切回回测账本重跑。');
  }
  if(d.stale) warn.push((d.stale_reason || '实盘账本已变化') + '，建议重新运行选股。');
  if(q.preview){
    warn.push(`当前为预演版：决策基准 ${q.asof}，正式版需在 ${d.final_asof||'调仓日前一交易日'} 收盘后重跑；重跑时请勾选「联网更新数据」，否则候选池行情可能仍停留在旧日期。`);
  }
  const qms = q.rule && q.rule.max_single!=null ? q.rule.max_single : 0.10;
  const cms = state.cfg.max_single!=null ? state.cfg.max_single : 0.10;
  if(Math.abs(qms - cms) > 1e-9){
    const fmtMs = v=> v>0 ? Math.round(v*10000)/100+'%' : '不限';
    warn.push(`当前计划的单只上限为 ${fmtMs(qms)}，与「配置」页当前值 ${fmtMs(cms)} 不一致，建议点「运行选股」按新配置重算。`);
  }
  ((q.fund && q.fund.warnings) || []).forEach(w=> warn.push('资金校验：' + w + '。'));
  if(warnEl){ warnEl.style.display = warn.length ? 'block' : 'none'; warnEl.textContent = warn.join('\n'); }
  document.getElementById('nextPosSrc').textContent = q.source==='ledger'
    ? (srcPending ? '（来自实盘账本 · 空仓起步）' : `（来自实盘账本，截至 ${q.source_end}）`)
    : `（来自回测账本${q.source_end?'，截至 '+q.source_end:''}）`;
  const posPct = q.total ? (q.chosen.length*q.target_per/q.total*100) : 0;
  const fund = q.fund || null;
  const card4 = fund
    ? ['计划买入 / 建仓后现金', `${fund.n_buy} 只 · ¥${num(fund.buy_amount,0)}<div class="small muted" style="font-weight:400">投入 ${(fund.invested_ratio*100).toFixed(1)}% · 留现金 ${(fund.cash_ratio*100).toFixed(1)}%</div>`]
    : ['目标仓位', `${q.chosen.length} 只 · ${posPct.toFixed(1)}%`];
  document.getElementById('nextCards').innerHTML = [
    ['调仓日', q.trade_date + (q.preview?'（预演）':'')],
    ['候选池 / 合格 / 入选', `${q.pool.size} / ${q.qualified} / ${q.chosen.length}`],
    ['总资产 · 现金', '¥'+num(q.total,0)+' · ¥'+num(q.cash,0)],
    card4,
  ].map(([k,v])=>`<div class="metric"><div class="k">${k}</div><div class="v" style="font-size:17px">${v}</div></div>`).join('');

  // 交易计划
  const plan = q.plan || {}, rows = [];
  (plan.buy||[]).forEach(x=> rows.push(Object.assign({op:'buy'}, x)));
  (plan.sell||[]).forEach(x=> rows.push(Object.assign({op:'sell'}, x)));
  (plan.trim||[]).forEach(x=> rows.push(Object.assign({op:'trim'}, x)));
  (plan.hold||[]).forEach(x=> rows.push(Object.assign({op:'hold'}, x)));
  (plan.skip||[]).forEach(x=> rows.push(Object.assign({op:'skip'}, x)));
  const tbPlan = document.getElementById('nextPlan');
  tbPlan.innerHTML = rows.length ? `<thead><tr>
      <th style="width:58px">操作</th><th>股票</th><th class="num" style="width:72px">股数</th>
      <th class="num" style="width:62px">参考价</th><th class="num" style="width:84px">金额</th><th>说明</th>
    </tr></thead><tbody>${rows.map(x=>{
      const op = NEXT_OP[x.op];
      const tag = x.op==='trim' ? '<span class="tag warn">减仓</span>'
        : x.op==='hold' ? '<span class="tag mut">持有</span>'
        : x.op==='skip' ? '<span class="tag mut">跳过</span>'
        : `<span class="tag" ${op.tag}>${op.t}</span>`;
      const px = x.price!=null ? Number(x.price).toFixed(2) : '—';
      const amt = x.amount!=null ? Number(x.amount) : (x.price!=null && x.shares!=null ? x.shares*x.price : null);
      return `<tr><td>${tag}</td>
        <td>${esc(x.name || nameOfCode(x.code))}<span class="faint small"> ${x.code}</span></td>
        <td class="num">${x.op==='skip' ? '—' : (x.shares||0).toLocaleString('zh-CN')}</td>
        <td class="num">${px}</td>
        <td class="num">${amt!=null ? '¥'+num(amt,0) : '—'}</td>
        <td class="muted">${esc(x.reason || op.note)}</td></tr>`;
    }).join('')}</tbody>` : emptyTb('本期无交易计划');

  // 当前持仓
  const pos = q.positions || [];
  document.getElementById('nextPos').innerHTML = pos.length ? `<thead><tr>
      <th>股票</th><th class="num">股数</th><th class="num">现价</th><th class="num">市值</th><th class="num">权重</th>
    </tr></thead><tbody>${pos.map(x=>`<tr>
      <td>${esc(x.name || nameOfCode(x.code))}<span class="faint small"> ${x.code}</span></td>
      <td class="num">${(x.shares||0).toLocaleString('zh-CN')}</td>
      <td class="num">${Number(x.price||0).toFixed(2)}</td>
      <td class="num">¥${num(x.value,0)}</td>
      <td class="num">${q.total ? (x.value/q.total*100).toFixed(1)+'%' : '—'}</td></tr>`).join('')}</tbody>`
    : emptyTb('当前无持仓');

  // 入选股票
  const picks = q.picks || [];
  document.getElementById('nextPicks').innerHTML = picks.length ? `<thead><tr>
      <th style="width:36px">#</th><th>股票</th><th>行业</th>
      <th class="num">PE</th><th class="num">PEG</th><th class="num">股息率</th>
      <th class="num">扣非ROE</th><th class="num">营收增</th><th class="num">扣非增速</th>
      <th class="num">流通市值</th><th class="num">得分</th><th style="width:70px">结果</th>
    </tr></thead><tbody>${picks.map(x=>`<tr>
      <td class="muted">${x.rank}</td>
      <td>${esc(x.name)}<span class="faint small"> ${x.code}</span></td>
      <td class="muted">${esc(x.ind)}</td>
      <td class="num">${x.pe!=null?Number(x.pe).toFixed(1):'—'}</td>
      <td class="num">${x.peg!=null?Number(x.peg).toFixed(2):'—'}</td>
      <td class="num">${x.dy!=null?Number(x.dy).toFixed(1)+'%':'—'}</td>
      <td class="num">${x.roe!=null?Number(x.roe).toFixed(1)+'%':'—'}</td>
      <td class="num">${x.ystz!=null?Number(x.ystz).toFixed(1)+'%':'—'}</td>
      <td class="num">${x.g!=null?Number(x.g).toFixed(1)+'%':'—'}</td>
      <td class="num">${x.mcap!=null?Number(x.mcap).toFixed(0)+' 亿':'—'}</td>
      <td class="num">${x.score!=null?Number(x.score).toFixed(2):'—'}</td>
      <td>${x.in_chosen?'<span class="tag ok">入选</span>':'<span class="tag mut">未入</span>'}</td></tr>`).join('')}</tbody>`
    : emptyTb('本期没有通过硬条件的股票');
}
function renderNext(){
  api('/api/next-quarter').then(d=>{
    renderNextView(d);
    if(d.job && d.job.status==='running') pollJob(d.job.id);
  }).catch(e=>{ document.getElementById('nextMeta').textContent = '无法获取计划：'+e.message; });
}
document.getElementById('btnRunQuarter').onclick = ()=>{
  if(nextPolling) return;
  const online = document.getElementById('nextOnline').checked;
  const srcEl = document.getElementById('nextSource');
  const source = srcEl ? srcEl.value : state.nextSource;
  setRunBtn(true);
  document.getElementById('nextJob').textContent = '正在启动…';
  api('/api/run-quarter', {method:'POST', body: JSON.stringify({offline: !online, source})}).then(d=>{
    pollJob(d.job.id);
  }).catch(e=>{
    setRunBtn(false);
    renderNext();
    document.getElementById('nextJob').textContent = '启动失败：'+e.message;
  });
};
const nextSrcEl = document.getElementById('nextSource');
if(nextSrcEl){
  nextSrcEl.addEventListener('change', e=>{
    state.nextSource = e.target.value;
    state.nextSourceTouched = true;
    renderNext();
  });
}

/* ---------- Tab 切换 ---------- */
function switchTab(name){
  state.tab = name;
  document.querySelectorAll('nav.tabs button').forEach(b=> b.classList.toggle('on', b.dataset.tab===name));
  document.querySelectorAll('section.tab').forEach(s=> s.classList.toggle('on', s.id==='tab-'+name));
  renderMeta();
  if(name==='cfg') renderCfgOut();
  if(name==='rule'){ renderSimPeriods(); }
  if(name==='pick'){ renderPickPeriods(); renderPick(); }
  if(name==='trade'){ renderTradePeriods(); renderAccForm(); renderTrade(); }
  if(name==='hold'){ renderHoldPeriods(); renderHold(); }
  if(name==='period') renderPeriod();
  if(name==='next') renderNext();
  if(name==='ret') renderRet();
  window.scrollTo({top:0});
}
document.querySelectorAll('nav.tabs button').forEach(b=> b.onclick = ()=> switchTab(b.dataset.tab));

/* ---------- 初始化 ---------- */
try{
  const [cR, vR, fR, aR, lR, cfR] = await Promise.all([
    api('/api/config'), api('/api/versions'), api('/api/fills'), api('/api/account'), api('/api/ledger'),
    api('/api/cashflows').catch(()=>({cash_flows:[]})),
  ]);
  const c = cR.config;
  if(c && c.init_cash>0 && c.fee_buy>=0 && c.fee_sell>=0 && VARIANTS.includes(c.top_n)){
    const ms = (typeof c.max_single==='number' && c.max_single>=0 && c.max_single<=1) ? c.max_single : DEF_CFG.max_single;
    state.cfg = {init_cash: c.init_cash, fee_buy: c.fee_buy, fee_sell: c.fee_sell, top_n: c.top_n, max_single: ms};
  }
  if(vR.versions && vR.versions.length){
    const by = {};
    state.versions.concat(vR.versions).forEach(v=>{ if(v && v.name) by[v.name] = v; });
    state.versions = Object.keys(by).sort().map(k=> by[k]);
  }
  if(fR.fills){
    const ff = fillsFromList(fR.fills);
    state.fills = ff.byKey; state.extraFills = ff.extra;
  }
  if(aR.account && (aR.account.mode==='paper' || aR.account.mode==='manual')) state.tradeMode = aR.account.mode;
  if(aR.account) state.account = aR.account;
  if(aR.next_trade_date) state.nextTradeDate = aR.next_trade_date;
  if(lR && typeof lR.exists==='boolean') state.ledger = lR;
  if(cfR && cfR.cash_flows) state.cashFlows = cfR.cash_flows;
}catch(e){ console.warn('服务端同步失败，使用本地数据', e); }
document.querySelectorAll('#tradeMode button').forEach(x=> x.classList.toggle('on', x.dataset.mode===state.tradeMode));
renderMeta();
fillCfgForm();
renderCfgOut();
renderRuleForm();
writeForm(DEFAULTS);
renderVersionBar();
renderSimPeriods();
renderPickPeriods();
renderPick();
renderTradePeriods();
renderTrade();
renderAccForm();
renderHoldPeriods();
renderHold();
['c_init','c_fb','c_fs','c_n','c_ms'].forEach(id=>{
  const el = document.getElementById(id);
  el.addEventListener('input', onCfgInput);
  el.addEventListener('change', onCfgInput);
});
document.getElementById('btnCfgReset').addEventListener('click', resetCfg);
switchTab('cfg');
window.__WB__ = {D, state, switchTab, renderNext, renderNextView, api, onCfgInput, saveVersion, saveFills, doSaveFills, setFill, refreshLedger, fillsFromList, renderPeriod, renderTrade, renderTradeLedger, renderAccForm, saveAccount, renderPick, renderHold, renderHoldLive, renderRet, renderMeta, livePeriodRows, miniChartHtml, scopeTag, renderCashflows, renderManualFills, addManualFill, delManualFill, addCashflow, delCashflow, evalRec, simulate, livePeriodExtra, liveDatesX};
})();
