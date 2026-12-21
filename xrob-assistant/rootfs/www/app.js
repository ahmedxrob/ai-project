
// XROB Assistant 2.0.0 · built-in Mikasa, grouped routines and finance reports
const $=s=>document.querySelector(s), $$=s=>[...document.querySelectorAll(s)];
const isoDate=d=>[d.getFullYear(),String(d.getMonth()+1).padStart(2,'0'),String(d.getDate()).padStart(2,'0')].join('-');
let today=isoDate(new Date());let cache={},calendarMonth=new Date(today+'T12:00:00'),mealFilter='all',refreshSequence=0;
let appSettings={meal_intensity_light_max_kcal:400,meal_intensity_medium_max_kcal:700,treadmill_heat_red_max_minutes:30,treadmill_heat_green_min_minutes:60,gym_heat_red_max_sessions:1,gym_heat_green_min_sessions:3};
const titles={overview:'Good day.',calendar:'Planner',fitness:'Fitness',bills:'Bills & payments',finance:'Financials',care:'Routines',meals:'Meals',mikasa:'Mikasa',settings:'Settings','app-info':'App info & help'};
let selectedCalendarDate=today;
function formatDate(v){if(!v)return '—';const m=String(v).match(/^(\d{4})-(\d{2})-(\d{2})/);return m?`${m[3]}/${m[2]}/${m[1].slice(-2)}`:String(v)}
function formatDateTime(v){if(!v)return '—';const s=String(v);return `${formatDate(s)}${s.includes('T')?' '+s.slice(11,16):''}`}
function parseDateInput(v){const s=String(v||'').trim();if(!s)return '';let m=s.match(/^(\d{4})-(\d{2})-(\d{2})$/);if(m)return s;m=s.match(/^(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{2}|\d{4})$/);if(!m)throw Error('Enter the date as DD/MM/YY, for example 16/11/26.');let [,dd,mm,yy]=m;let year=Number(yy);if(yy.length===2)year+=2000;const d=new Date(year,Number(mm)-1,Number(dd));if(d.getFullYear()!==year||d.getMonth()!==Number(mm)-1||d.getDate()!==Number(dd))throw Error('Please enter a valid date.');return `${year}-${String(mm).padStart(2,'0')}-${String(dd).padStart(2,'0')}`}
function displayDateInput(v=today){return formatDate(v)}
function parseDateTimeInput(v){const s=String(v||'').trim();if(!s)return '';if(/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$/.test(s))return s;const m=s.match(/^(.+?)\s+(\d{1,2}):(\d{2})$/);if(!m)throw Error('Enter date and time as DD/MM/YY HH:MM.');const date=parseDateInput(m[1]),hour=Number(m[2]),minute=Number(m[3]);if(hour>23||minute>59)throw Error('Please enter a valid time.');return `${date}T${String(hour).padStart(2,'0')}:${String(minute).padStart(2,'0')}`}
function displayDateTimeInput(v){return v?formatDateTime(v):''}
function updateTodayLabel(){const day=new Date(today+'T12:00:00');$('#today-label').textContent=`${day.toLocaleDateString('en-GB',{weekday:'long'}).toUpperCase()} · ${formatDate(today)}`}
updateTodayLabel();
function longDateLabel(value){const d=new Date(value+'T12:00:00');return `${d.toLocaleDateString('en-GB',{weekday:'long'})} · ${formatDate(value)}`}
function syncCurrentDate(serverDay=null){const next=/^\d{4}-\d{2}-\d{2}$/.test(String(serverDay||''))?String(serverDay):isoDate(new Date());if(next===today){updateTodayLabel();return}const previous=today,wasViewingToday=selectedCalendarDate===previous;today=next;if(wasViewingToday){selectedCalendarDate=next;calendarMonth=new Date(next+'T12:00:00')}updateTodayLabel();$$('.date-entry').forEach(input=>{if(input.value===displayDateInput(previous))input.value=displayDateInput(today)})}
let syncChannel=null;try{if(typeof BroadcastChannel!=='undefined')syncChannel=new BroadcastChannel('xrob-assistant-data')}catch(_error){syncChannel=null}
let externalRefreshTimer=null;
function queueExternalRefresh(){
 if(externalRefreshTimer)clearTimeout(externalRefreshTimer);
 externalRefreshTimer=setTimeout(()=>{externalRefreshTimer=null;refresh()},250);
}
if(syncChannel)syncChannel.addEventListener('message',event=>{if(event.data?.type==='data-changed')queueExternalRefresh()});
else window.addEventListener('storage',event=>{if(event.key==='xrob-assistant-data-changed')queueExternalRefresh()});
function announceDataChange(){
 if(syncChannel){syncChannel.postMessage({type:'data-changed',at:Date.now()});return}
 try{localStorage.setItem('xrob-assistant-data-changed',String(Date.now()))}catch(_error){}
}
async function api(path,opts={}){
 const method=String(opts.method||'GET').toUpperCase(),maxAttempts=method==='GET'?2:1;
 let lastError=null;
 for(let attempt=0;attempt<maxAttempts;attempt++){
  let response,controller=null,timeoutId=null;
  const requestOptions={cache:'no-store',headers:{'Content-Type':'application/json'},...opts};
  if(typeof AbortController!=='undefined'&&!opts.signal){
   controller=new AbortController();requestOptions.signal=controller.signal;
   timeoutId=setTimeout(()=>controller.abort(),8000);
  }
  try{response=await fetch('/api/'+path,requestOptions)}
  catch(error){
   lastError=error?.name==='AbortError'&&controller?.signal.aborted?Error(`The XROB API timed out while loading ${path}.`):error;
   if(attempt+1<maxAttempts){await new Promise(resolve=>setTimeout(resolve,250));continue}
   throw lastError;
  }finally{if(timeoutId!==null)clearTimeout(timeoutId)}
  if((response.status===429||response.status>=500)&&attempt+1<maxAttempts){await new Promise(resolve=>setTimeout(resolve,250));continue}
  let data;
  try{data=await response.json()}
  catch(error){
   lastError=Error('The server returned an empty or invalid JSON response.');
   if(method==='GET'&&attempt+1<maxAttempts){await new Promise(resolve=>setTimeout(resolve,250));continue}
   throw lastError;
  }
  if(!response.ok)throw Error(data.detail||`Request failed (${response.status})`);
  if(method!=='GET'&&opts.broadcast!==false)announceDataChange();
  return data;
 }
 throw lastError||Error('Request failed');
}
// 2.0.0 finance, routine and built-in Mikasa workspace.
let financeCurrentMonth=today.slice(0,7),financeCache={overview:null,transactions:[],bills:[],reportSettings:null};
function financeMonthLabel(value){const [y,m]=String(value||financeCurrentMonth).split('-').map(Number);return new Date(y,m-1,1).toLocaleDateString('en-GB',{month:'short',year:'2-digit'})}
function financeStat(label,value,hint,kind=''){return `<div class="stat"><div class="label">${esc(label)}</div><div class="value ${kind}">${value}</div><div class="hint">${esc(hint||'')}</div></div>`}
async function loadFinance(){
 const status=$('#finance-status');if(!status)return;
 try{
  const monthInput=$('#finance-month');if(monthInput&&!monthInput.value)monthInput.value=today.slice(0,7);
  financeCurrentMonth=monthInput?.value||today.slice(0,7);
  const results=await Promise.allSettled([
   api(`finance/overview?month=${encodeURIComponent(financeCurrentMonth)}`),
   api(`finance/transactions?month=${encodeURIComponent(financeCurrentMonth)}`),
   api('bills?limit=10000'),
   api('finance/report-settings')
  ]);
  if(results[0].status==='rejected')throw results[0].reason;
  const overview=results[0].value,warnings=[];
  const transactions=results[1].status==='fulfilled'?results[1].value:(warnings.push('transactions'),financeCache.transactions||[]);
  const bills=results[2].status==='fulfilled'?results[2].value:(warnings.push('bills'),financeCache.bills||[]);
  const reportSettings=results[3].status==='fulfilled'?results[3].value:(warnings.push('report settings'),financeCache.reportSettings||{enabled:false,time:'18:00',telegram_configured:false,next_report_date:null});
  financeCache={overview,transactions,bills,reportSettings};
  const income=Number(overview.income_mad||0),expense=Number(overview.expense_mad||0),net=Number(overview.net_mad||0);
  $('#finance-stats').innerHTML=financeStat('Total account balance',money(overview.account_balance_mad),'Across active accounts')+financeStat('Income',money(income),`${financeMonthLabel(financeCurrentMonth)} · ${overview.transaction_count} transactions`,'income')+financeStat('Expenses',money(expense),'Recorded spending','expense')+financeStat('Net cash flow',money(net),net>=0?'Income exceeds expenses':'Expenses exceed income',net>=0?'income':'expense');
  renderFinanceTrend(overview.trend||[]);renderFinanceAccounts(overview.accounts||[]);renderFinanceBudgets(overview.budgets||[]);renderFinanceTransactions(transactions||[]);
  renderFinanceBills((bills||[]).filter(b=>Number(b.show_in_finance??1)===1));
  const enabled=$('#finance-weekly-report-enabled'),reportTime=$('#finance-weekly-report-time'),reportStatus=$('#finance-weekly-report-status');
  if(enabled)enabled.checked=Boolean(reportSettings.enabled);if(reportTime)reportTime.value=reportSettings.time||'18:00';
  if(reportStatus){const next=reportSettings.next_report_date?formatDate(reportSettings.next_report_date):'next Friday';reportStatus.textContent=warnings.includes('report settings')?'Report settings unavailable · Save the schedule to retry.':`Next report: ${next} · ${reportSettings.telegram_configured?'Telegram connected':'Configure Telegram in add-on settings to receive reports'}`;}
  status.textContent=`Updated · ${financeMonthLabel(financeCurrentMonth)} · ${Number(overview.unpaid_bills_count||0)} Financials bills unpaid (${money(overview.unpaid_bills_mad)})${warnings.length?` · Partial data: ${warnings.join(', ')}`:''}`;
 }catch(error){status.textContent='Could not load financial records';console.error('Finance page error:',error);$('#finance-stats').innerHTML=empty(`Financial page could not load: ${esc(error.message)}`)}
}
function renderFinanceBills(items){
 const el=$('#finance-bills');if(!el)return;
 if(!items.length){el.innerHTML='<div class="finance-empty">No bills are set to appear in Financials. Change the visibility on the Bills page.</div>';return;}
 const groups=groupBillSeries(items);
 el.innerHTML=groups.slice(0,8).map(renderBillSeriesCard).join('')+(groups.length>8?`<p class="muted">${groups.length-8} more bill series · open Bills to view all</p>`:'');
}
function renderFinanceTrend(points){
 const el=$('#finance-trend');if(!el)return;if(!points.length){el.innerHTML=empty('Add income or expenses to build your cash-flow chart.');return}
 const max=Math.max(1,...points.flatMap(p=>[Number(p.income_mad||0),Number(p.expense_mad||0)]));
 el.innerHTML=points.map(p=>{const i=Number(p.income_mad||0),e=Number(p.expense_mad||0),im=i/max*100,em=e/max*100;return `<div class="finance-trend-month" title="${esc(p.month)} · Income ${money(i)} · Expenses ${money(e)}"><div class="finance-trend-bars"><i class="finance-trend-bar" style="height:${Math.max(i?3:0,im)}%"></i><i class="finance-trend-bar expense" style="height:${Math.max(e?3:0,em)}%"></i></div><small>${esc(financeMonthLabel(p.month))}</small></div>`}).join('')+'<div class="finance-trend-legend"><span>Income</span><span class="expense">Expenses</span></div>';
}

function renderFinanceAccounts(accounts){
 const el=$('#finance-accounts');if(!el)return;if(!accounts.length){el.innerHTML='<div class="finance-empty">No active accounts. Add cash, bank or wallet account.</div>';return}
 el.innerHTML=accounts.map(a=>`<div class="finance-account-row"><div class="finance-account-head"><b>${esc(a.name)}</b><span class="finance-amount">${money(a.balance_mad)}</span></div><small>${esc(String(a.account_type||'account').replaceAll('_',' '))} · Opening ${money(a.opening_balance)}</small><div class="finance-account-actions"><button class="mini-btn" type="button" data-finance-edit-account="${Number(a.id)}">Edit</button><button class="mini-btn danger-btn" type="button" data-finance-archive-account="${Number(a.id)}">Archive</button></div></div>`).join('');
}
function renderFinanceBudgets(items){
 const el=$('#finance-budgets');if(!el)return;if(!items.length){el.innerHTML='<div class="finance-empty">No budgets for this month. Add a limit for any spending category.</div>';return}
 el.innerHTML=items.map(b=>{const pct=Math.max(0,Number(b.used_percent||0)),over=pct>100;return `<div class="finance-budget-row ${over?'over':''}"><div class="finance-budget-head"><b>${esc(b.category)}</b><span>${money(b.spent_mad)} / ${money(b.limit_mad)}</span></div><div class="finance-bar"><i style="width:${Math.min(100,pct)}%"></i></div><div class="finance-category-head"><small>${over?`Over budget by ${money(Math.abs(b.remaining_mad))}`:`${money(Math.max(0,b.remaining_mad))} remaining`}</small><div class="action-group"><button class="mini-btn" type="button" data-finance-edit-budget="${Number(b.id)}" data-category="${esc(b.category)}" data-limit="${Number(b.limit_mad)}">Edit</button><button class="mini-btn danger-btn" type="button" data-finance-delete-budget="${Number(b.id)}">Delete</button></div></div></div>`}).join('');
}
function renderFinanceTransactions(items){
 const el=$('#finance-transactions');if(!el)return;const count=$('#finance-transaction-count');if(count)count.textContent=`${items.length} records`;
 if(!items.length){el.innerHTML='<div class="finance-empty">No transactions in this month. Add your first income, expense or transfer.</div>';return}
 const glyph={income:'↙',expense:'↗',transfer:'⇄'};
 el.innerHTML=items.map(t=>{const kind=t.transaction_type||'expense',amount=money(t.amount_mad),sign=kind==='income'?'+':kind==='expense'?'−':'';const linked=t.related_bill_id!==null&&t.related_bill_id!==undefined;const account=kind==='transfer'?`${t.account_name||'Account'} → ${t.to_account_name||'Account'}`:(t.account_name||'Account');return `<div class="finance-transaction-row"><div class="finance-transaction-head"><div class="finance-transaction-main"><span class="finance-transaction-icon">${glyph[kind]||'•'}</span><div class="finance-transaction-copy"><b>${esc(t.description||t.category||'Transaction')}</b><small>${esc(formatDate(t.transaction_date))} · ${esc(t.category||kind)} · ${esc(account)}${linked?' · Bill payment':''}</small></div></div><span class="finance-amount ${kind}">${sign}${amount}</span></div>${!linked?`<div class="finance-transaction-actions"><button class="mini-btn" type="button" data-finance-edit-transaction="${Number(t.id)}">Edit</button><button class="mini-btn danger-btn" type="button" data-finance-delete-transaction="${Number(t.id)}">Delete</button></div>`:'<small>Linked to a bill · edit it from Bills &amp; payments</small>'}</div>`}).join('');
}
async function openFinanceModal(kind,existing=null){
 const accounts=await api('finance/accounts');const categories=await api('finance/categories');
 $('#modal-title').textContent=kind==='transaction'?(existing?'Edit transaction':'Add transaction'):kind==='account'?(existing?'Edit account':'Add account'):(existing?'Edit budget':'Set monthly budget');
 const form=$('#modal-form');
 if(kind==='transaction'){
  const currentType=existing?.transaction_type||'expense';
  const accountOptions=accounts.map(a=>`<option value="${Number(a.id)}" ${Number(existing?.account_id||accounts[0]?.id)===Number(a.id)?'selected':''}>${esc(a.name)}</option>`).join('');
  const sourceAccountId=Number(existing?.account_id||accounts[0]?.id||0);
  const defaultDestinationId=Number(existing?.to_account_id||accounts.find(a=>Number(a.id)!==sourceAccountId)?.id||0);
  const toOptions=accounts.map(a=>`<option value="${Number(a.id)}" ${defaultDestinationId===Number(a.id)?'selected':''}>${esc(a.name)}</option>`).join('');
  const cats=[...new Set([...categories.income,...categories.expense])];
  form.innerHTML=`<label>Type<select name="transaction_type" id="finance-transaction-type"><option value="income" ${currentType==='income'?'selected':''}>Income</option><option value="expense" ${currentType==='expense'?'selected':''}>Expense</option><option value="transfer" ${currentType==='transfer'?'selected':''}>Transfer between accounts</option></select></label><label>Amount (MAD)<input name="amount_mad" type="number" min="0.01" step="0.01" required value="${existing?Number(existing.amount_mad):''}"/></label><label>Category<select name="category" id="finance-transaction-category">${cats.map(c=>`<option ${String(existing?.category||'Other')===c?'selected':''}>${esc(c)}</option>`).join('')}</select></label><label>Description<input name="description" maxlength="160" required value="${esc(existing?.description||'')}" placeholder="e.g. Groceries"/></label><label>From account<select name="account_id" required>${accountOptions}</select></label><label id="finance-to-account-wrap" ${currentType==='transfer'?'':'hidden'}>To account<select name="to_account_id">${toOptions}</select></label><label>Date<input name="transaction_date" type="date" required value="${esc(existing?.transaction_date||today)}"/></label><label>Notes<textarea name="notes" maxlength="1000">${esc(existing?.notes||'')}</textarea></label><button class="primary">${existing?'Save changes':'Save transaction'}</button>`;
  const typeSelect=form.elements.transaction_type,categorySelect=form.elements.category,toWrap=$('#finance-to-account-wrap');
  const updateType=()=>{const type=typeSelect.value;toWrap.hidden=type!=='transfer';const choices=type==='income'?categories.income:type==='expense'?categories.expense:['Transfer'];categorySelect.innerHTML=choices.map(c=>`<option>${esc(c)}</option>`).join('');if(existing&&type===currentType)categorySelect.value=existing.category||choices[0]};
  typeSelect.addEventListener('change',updateType);updateType();
  form.onsubmit=async e=>{e.preventDefault();try{const d=Object.fromEntries(new FormData(form));d.amount_mad=Number(d.amount_mad);d.account_id=Number(d.account_id);d.to_account_id=d.transaction_type==='transfer'?Number(d.to_account_id):null;const result=await api(existing?`finance/transactions/${existing.id}`:'finance/transactions',{method:existing?'PATCH':'POST',body:JSON.stringify({data:d})});closeModal();toast(existing?'Transaction updated':'Transaction saved');loadFinance()}catch(err){toast(err.message)}};
 }else if(kind==='account'){
  form.innerHTML=`<label>Account name<input name="name" maxlength="80" required value="${esc(existing?.name||'')}" placeholder="Cash, bank, savings…"/></label><label>Type<select name="account_type">${['cash','bank','savings','wallet','credit','other'].map(x=>`<option value="${x}" ${existing?.account_type===x?'selected':''}>${x[0].toUpperCase()+x.slice(1)}</option>`).join('')}</select></label><label>Opening balance (MAD)<input name="opening_balance" type="number" step="0.01" value="${Number(existing?.opening_balance||0)}"/></label><label>Notes<textarea name="notes">${esc(existing?.notes||'')}</textarea></label><button class="primary">${existing?'Save account':'Add account'}</button>`;
  form.onsubmit=async e=>{e.preventDefault();try{const d=Object.fromEntries(new FormData(form));d.opening_balance=Number(d.opening_balance||0);await api(existing?`finance/accounts/${existing.id}`:'finance/accounts',{method:existing?'PATCH':'POST',body:JSON.stringify({data:d})});closeModal();toast(existing?'Account updated':'Account added');loadFinance()}catch(err){toast(err.message)}};
 }else{
  const month=financeCurrentMonth;const currentCategory=existing?.category||'Food & groceries';
  form.innerHTML=`<label>Category<select name="category">${categories.expense.map(c=>`<option ${currentCategory===c?'selected':''}>${esc(c)}</option>`).join('')}</select></label><label>Month<input name="month_key" type="month" required value="${esc(existing?.month_key||month)}"/></label><label>Monthly limit (MAD)<input name="limit_mad" type="number" min="0.01" step="0.01" required value="${Number(existing?.limit_mad||'')}"/></label><label>Notes<textarea name="notes">${esc(existing?.notes||'')}</textarea></label><button class="primary">Save budget</button>`;
  form.onsubmit=async e=>{e.preventDefault();try{const d=Object.fromEntries(new FormData(form));d.limit_mad=Number(d.limit_mad);await api('finance/budgets',{method:'POST',body:JSON.stringify({data:d})});closeModal();toast('Budget saved');loadFinance()}catch(err){toast(err.message)}};
 }
 $('#modal').classList.remove('hidden');
}
async function loadMikasaBrain(){
 try{
  const d=await api('mikasa/brain');
  const status=$('#mikasa-studio-status');
  if(status)status.textContent=`Built into XROB · ${Number(d.knowledge_count||0)} knowledge entries · ${Number(d.learned_count||0)} learned replies`;
  const banner=$('.mikasa-brain-banner');
  if(banner){const p=banner.querySelector('.mikasa-brain-copy p');if(p)p.textContent=`Built-in intelligence is active. Mikasa can use ${Number(d.knowledge_count||0)} enabled knowledge entries, ${Number(d.learned_count||0)} learned replies, saved memories and live XROB records.`;}
 }catch(error){const status=$('#mikasa-studio-status');if(status)status.textContent='Built-in assistant · data status unavailable';console.warn('Mikasa built-in status unavailable:',error.message)}
}
$('#finance-month')?.addEventListener('change',loadFinance);
$('#finance-current-month')?.addEventListener('click',()=>{$('#finance-month').value=today.slice(0,7);loadFinance()});
$('#finance-weekly-report-save')?.addEventListener('click',async()=>{const enabled=$('#finance-weekly-report-enabled').checked,time=$('#finance-weekly-report-time').value||'18:00';if(!/^(?:[01]\d|2[0-3]):[0-5]\d$/.test(time)){toast('Choose a valid report time.');return}try{const d=await api('finance/report-settings',{method:'POST',body:JSON.stringify({data:{enabled,time}})});$('#finance-weekly-report-status').textContent=`${d.enabled?'Enabled':'Paused'} · Every Friday · Next report ${formatDate(d.next_report_date)} · ${d.telegram_configured?'Telegram connected':'Telegram not configured'}`;toast('Friday report schedule saved')}catch(error){toast(error.message)}});
$('#finance-export-csv')?.addEventListener('click',()=>{const month=$('#finance-month')?.value||today.slice(0,7);window.location.href=`/api/finance/transactions/export.csv?month=${encodeURIComponent(month)}`});

function toast(s){let t=$('#toast');t.textContent=s;t.classList.add('show');setTimeout(()=>t.classList.remove('show'),2400)}
function money(n){return Number(n||0).toLocaleString('en-GB',{minimumFractionDigits:2,maximumFractionDigits:2})+' MAD'}
function billCountdown(bill){if(!bill)return '—';let days=Number(bill.days_left);if(!Number.isFinite(days)&&bill.due_date){const due=new Date(String(bill.due_date).slice(0,10)+'T12:00:00'),base=new Date(today+'T12:00:00');if(Number.isFinite(due.getTime()))days=Math.round((due-base)/86400000)}if(!Number.isFinite(days))return 'Date unavailable';if(days<0)return `Overdue ${Math.abs(days)} ${Math.abs(days)===1?'day':'days'}`;if(days===0)return 'Due today';return `${days} ${days===1?'day':'days'} left`;}
function formatKg(n){return Number(n||0).toLocaleString('en-GB',{minimumFractionDigits:2,maximumFractionDigits:2})}
function empty(s='Nothing here yet. Add your first record to get started.'){return `<div class="empty">${s}</div>`}
function item(title,sub='',tag='',actions=''){return `<div class="row-item"><div class="row-main"><b>${esc(title)}</b><small>${esc(sub)}</small></div>${tag?`<span class="tag">${esc(tag)}</span>`:''}${actions?`<div class="action-group">${actions}</div>`:''}</div>`}
function groupBillSeries(bills){
 const grouped=new Map();
 for(const bill of bills||[]){const key=String(bill.series_id??bill.id);if(!grouped.has(key))grouped.set(key,{seriesId:key,records:[]});grouped.get(key).records.push(bill)}
 return [...grouped.values()].map(group=>{
  const unpaid=group.records.filter(b=>b.status!=='paid').sort((a,b)=>a.due_date.localeCompare(b.due_date)||Number(a.id)-Number(b.id));
  const paid=group.records.filter(b=>b.status==='paid').sort((a,b)=>String(b.paid_at||b.due_date).localeCompare(String(a.paid_at||a.due_date))||Number(b.id)-Number(a.id));
  return {...group,unpaid,paid,next:unpaid[0]||null,latestPayment:paid[0]||null,otherUnpaid:unpaid.slice(1)};
 }).sort((a,b)=>{
  if(a.next&&b.next)return a.next.due_date.localeCompare(b.next.due_date)||Number(a.next.id)-Number(b.next.id);
  if(a.next)return -1;if(b.next)return 1;
  return String(b.latestPayment?.paid_at||b.latestPayment?.due_date||'').localeCompare(String(a.latestPayment?.paid_at||a.latestPayment?.due_date||''));
 });
}
function renderBillSeriesCard(group){
 const bill=group.next||group.latestPayment;if(!bill)return '';
 const recurring=(bill.recurrence||'none')!=='none';
 const countdown=group.next?billCountdown(group.next):'Paid';
 const overdue=group.next&&countdown.startsWith('Overdue');
 const tag=group.next?`<span class="tag ${overdue?'bad':'warn'}">${esc(overdue?countdown:`Unpaid · ${countdown}`)}</span>`:'<span class="tag good">Paid</span>';
 const visibilityTag=Number(bill.show_in_finance??1)===1?'<span class="tag good">In Financials</span>':'<span class="tag">Reminder only</span>';
 const amountText=value=>Number(value)>0?`${money(value)} · `:'';
 const primary=group.next?`${amountText(group.next.amount_mad)}Next due ${formatDate(group.next.due_date)}`:`${amountText(bill.amount_mad)}Paid ${formatDate(bill.paid_at||bill.due_date)}`;
 const lastPayment=group.next&&group.latestPayment?`<small class="bill-last-payment">Last paid ${formatDate(group.latestPayment.paid_at||group.latestPayment.due_date)}${Number(group.latestPayment.amount_mad)>0?' · '+money(group.latestPayment.amount_mad):''}</small>`:'';
 const deleteButton=`<button class="mini-btn danger-btn" data-delete-bill="${Number(bill.id)}" data-bill-series="${recurring?'true':'false'}">${recurring?'Delete series':'Delete bill'}</button>`;
 const actions=group.next
  ?`<button class="mini-btn" data-edit-bill="${Number(group.next.id)}">${recurring?'Edit next bill':'Edit bill'}</button><button class="mini-btn" data-pay="${Number(group.next.id)}">Mark paid</button>${group.latestPayment?`<button class="mini-btn" data-edit-payment="${Number(group.latestPayment.id)}">Edit last payment</button>`:''}${deleteButton}`
  :`<button class="mini-btn" data-edit-bill="${Number(bill.id)}">Edit bill</button><button class="mini-btn" data-edit-payment="${Number(bill.id)}">Edit payment</button>${deleteButton}`;
 const history=group.paid.length?`<details class="bill-history"><summary>Payment history · ${group.paid.length} ${group.paid.length===1?'payment':'payments'}</summary><div class="bill-history-list">${group.paid.map(payment=>`<div class="bill-history-row"><span><b>${formatDate(payment.paid_at||payment.due_date)}</b><small>Paid${Number(payment.amount_mad)>0?' · '+money(payment.amount_mad):''} · Due ${formatDate(payment.due_date)}</small></span><button class="mini-btn" data-edit-payment="${Number(payment.id)}">Edit payment</button></div>`).join('')}</div></details>`:'';
 const extraUnpaid=group.otherUnpaid.length?`<details class="bill-history bill-review"><summary>Review ${group.otherUnpaid.length} additional unpaid occurrence${group.otherUnpaid.length===1?'':'s'}</summary><div class="bill-history-list">${group.otherUnpaid.map(other=>`<div class="bill-history-row"><span><b>Due ${formatDate(other.due_date)}</b><small>${Number(other.amount_mad)>0?money(other.amount_mad)+' · ':''}Still unpaid</small></span><span class="action-group"><button class="mini-btn" data-edit-bill="${Number(other.id)}">Edit</button><button class="mini-btn" data-pay="${Number(other.id)}">Mark paid</button></span></div>`).join('')}</div></details>`:'';
 return `<div class="row-item bill-series-item"><div class="row-main"><div class="bill-title-line"><b>${esc(bill.name)}</b>${tag}${visibilityTag}</div><div class="bill-primary-meta">${primary}</div>${lastPayment}${extraUnpaid}${history}</div><div class="action-group">${actions}</div></div>`;
}
function esc(s){return String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]))}
function stat(label,value,hint=''){return `<div class="stat"><div class="label">${label}</div><div class="value">${value}</div><div class="hint">${hint}</div></div>`}
function uniqueWeightsPerDay(weights){const byDay=new Map();for(const w of [...weights].sort((a,b)=>Number(a.id)-Number(b.id)))byDay.set(w.date,w);return [...byDay.values()].sort((a,b)=>a.date.localeCompare(b.date)||Number(a.id)-Number(b.id))}
function weightLatest(weights){return uniqueWeightsPerDay(weights).slice(-1)[0]}
function weightTrendCopy(progress){
 if(!progress?.latest)return 'No weigh-ins recorded yet';
 if(!progress.previous)return 'One weigh-in saved · another is needed to compare';
 const change=Number(progress.change_kg||0),amount=`${formatKg(Math.abs(change))} kg`;
 if(progress.direction==='increased')return `↑ Increased by ${amount} since ${formatDate(progress.previous.date)}`;
 if(progress.direction==='decreased')return `↓ Decreased by ${amount} since ${formatDate(progress.previous.date)}`;
 return `Unchanged since ${formatDate(progress.previous.date)}`;
}
function estimateCalories(duration,weights){const latest=weightLatest(weights);const kg=latest?Number(latest.kg):70;return Math.round((3.5*3.5*kg/200)*Number(duration||0))}
function updateTreadmillPreview(){const d=Number($('#treadmill-form [name="duration_min"]')?.value||0);const el=$('#treadmill-calorie-preview');if(!el)return;const kg=weightLatest(cache.weights||[]);if(d>0){el.textContent=`${estimateCalories(d,cache.weights||[])} kcal`;el.title=kg?`Estimate based on ${formatKg(kg.kg)} kg`: 'Estimate uses a 70 kg default because no weight is saved yet.'}else el.textContent='— kcal'}
function weekStartISO(v){const d=new Date(v+'T12:00:00');d.setDate(d.getDate()-((d.getDay()+6)%7));return isoDate(d)}
function addDaysISO(v,days){const d=new Date(v+'T12:00:00');d.setDate(d.getDate()+days);return isoDate(d)}
const WEEKDAY_LABELS=['Monday','Tuesday','Wednesday','Thursday','Friday','Saturday','Sunday'];
function movableHomeReservation(recipe,day,meals=cache.daily_meals||[]){
 if(recipe.meal_source==='outside')return null;
 const ready=Math.max(0,Number(recipe.plates_ready||0));
 const reserved=meals.filter(m=>m.status==='pending'&&Number(m.recipe_id)===Number(recipe.id)&&m.plan_date>=today&&m.plan_date!==day);
 if(ready>reserved.length)return null;
 return reserved.filter(m=>m.plan_date>day&&['automatic','unknown'].includes(m.assignment_source||'unknown')).sort((a,b)=>b.plan_date.localeCompare(a.plan_date))[0]||null;
}
function recipeCanBeAssignedForDay(recipe,day,meals=cache.daily_meals||[]){
 const weekdayIndex=(new Date(day+'T12:00:00').getDay()+6)%7;
 if((recipe.excluded_weekdays||[]).map(Number).includes(weekdayIndex))return false;
 const interval=Math.max(1,Number(recipe.eating_interval_days||1));
 const previous=meals.filter(m=>Number(m.recipe_id)===Number(recipe.id)&&m.plan_date<day&&['pending','eaten'].includes(m.status)).sort((a,b)=>b.plan_date.localeCompare(a.plan_date))[0];
 if(previous&&day<addDaysISO(previous.plan_date,interval))return false;
 const following=meals.filter(m=>Number(m.recipe_id)===Number(recipe.id)&&m.plan_date>day&&(m.status==='eaten'||(m.status==='pending'&&m.assignment_source==='manual'))).sort((a,b)=>a.plan_date.localeCompare(b.plan_date))[0];
 if(following&&addDaysISO(day,interval)>following.plan_date)return false;
 if(recipe.meal_source==='outside')return true;
 const ready=Math.max(0,Number(recipe.plates_ready||0));
 if(ready<=0)return false;
 const reserved=meals.filter(m=>m.status==='pending'&&Number(m.recipe_id)===Number(recipe.id)&&m.plan_date>=today&&m.plan_date!==day);
 if(ready>reserved.length)return true;
 return meals.some(m=>m.status==='pending'&&Number(m.recipe_id)===Number(recipe.id)&&m.plan_date>day&&['automatic','unknown'].includes(m.assignment_source||'unknown'));
}
function renderFitnessStats(treadmills,workouts,weights){
 const all=[...treadmills.map(x=>({date:x.date})),...workouts.map(x=>({date:x.date}))];
 const thisMonth=all.filter(x=>(x.date||'').slice(0,7)===today.slice(0,7)).length;
 const activeWeeks=new Set(all.map(x=>weekStartISO(x.date)));
 let streak=0,week=new Date(weekStartISO(today)+'T12:00:00');while(activeWeeks.has(isoDate(week))&&streak<520){streak++;week.setDate(week.getDate()-7)}
 const thisWeek=weekStartISO(today);
 const thisWeekWeights=uniqueWeightsPerDay(weights).filter(x=>x.date>=thisWeek&&x.date<=today);
 const weeklyAverage=thisWeekWeights.length?thisWeekWeights.reduce((sum,x)=>sum+Number(x.kg),0)/thisWeekWeights.length:null;
 const startISO=addDaysISO(today,-83);
 const treadmillMins=treadmills.filter(x=>x.date>=startISO&&x.date<=today).reduce((a,x)=>a+Number(x.duration_min||0),0);
 const gymCount=workouts.filter(x=>x.date>=startISO&&x.date<=today).length;
 const uniqueWeights=uniqueWeightsPerDay(weights),latest=uniqueWeights[uniqueWeights.length-1],previous=uniqueWeights[uniqueWeights.length-2],weightDelta=latest&&previous?Number(latest.kg)-Number(previous.kg):null;
 const deltaLabel=weightDelta===null?'Need another weigh-in':Math.abs(weightDelta)<0.01?'Unchanged':`${weightDelta>0?'↑ ':'↓ '}${formatKg(Math.abs(weightDelta))} kg`;
 $('#fitness-stats').innerHTML=stat('Workouts',all.length,'Treadmill + gym')+stat('This month',thisMonth,'Sessions')+stat('Week streak',streak,'Consecutive active weeks')+stat('Since previous',deltaLabel,previous?`Compared with ${formatDate(previous.date)}`:'Weight trend')+stat('This week avg weight',weeklyAverage===null?'—':`${formatKg(weeklyAverage)} kg`,`${thisWeekWeights.length} weight ${thisWeekWeights.length===1?'entry':'entries'} this week`)+stat('Treadmill avg / week',`${Math.round(treadmillMins/12)} min`,'Last 12 weeks')+stat('Gym avg / week',`${(gymCount/12).toFixed(1)}`,'Sessions · last 12 weeks');
}
function renderWeightHistory(weights){
 const sorted=[...uniqueWeightsPerDay(weights)].sort((a,b)=>b.date.localeCompare(a.date)||Number(b.id)-Number(a.id));
 $('#weight-history-count').textContent=`${sorted.length} entries`;
 $('#weight-history').innerHTML=sorted.map(w=>`<div class="history-entry"><div class="history-entry-main"><b>${formatDate(w.date)}</b><small>Recorded weight</small></div><div class="history-entry-side"><strong>${formatKg(w.kg)} kg</strong><button class="mini-btn danger-btn" data-delete="weights:${w.id}" aria-label="Delete weight record from ${formatDate(w.date)}" title="Remove this weight record">Delete</button></div></div>`).join('')||empty('No weight records yet.');
}
function renderWeightGraph(weights){
 const host=$('#weight-graph');if(!host)return;
 const sorted=uniqueWeightsPerDay(weights);
 if(!sorted.length){host.innerHTML=empty('Record your weight to see your progress graph.');return}
 const W=960,H=280,L=62,R=28,T=22,B=48,plotW=W-L-R,plotH=H-T-B;
 const vals=sorted.map(x=>Number(x.kg)).filter(Number.isFinite);let min=Math.min(...vals),max=Math.max(...vals);
 if(min===max){min-=0.5;max+=0.5}else{const pad=Math.max((max-min)*0.12,0.25);min-=pad;max+=pad}
 const xAt=i=>sorted.length===1?L+plotW/2:L+(i/(sorted.length-1))*plotW;
 const yAt=v=>T+((max-v)/(max-min))*plotH;
 const grid=Array.from({length:5},(_,i)=>{const value=min+(max-min)*i/4,y=yAt(value);return `<line class="weight-grid-line" x1="${L}" y1="${y}" x2="${W-R}" y2="${y}"/><text class="weight-axis-label" x="${L-10}" y="${y+4}" text-anchor="end">${value.toFixed(1)}</text>`}).join('');
 const points=sorted.map((r,i)=>`${xAt(i)},${yAt(Number(r.kg))}`).join(' ');
 const dots=sorted.map((r,i)=>`<circle class="weight-point" cx="${xAt(i)}" cy="${yAt(Number(r.kg))}" r="5.5" tabindex="0" role="img" data-date="${esc(formatDate(r.date))}" data-weight="${esc(formatKg(r.kg))}"><title>${formatDate(r.date)} · ${formatKg(r.kg)} kg</title></circle>`).join('');
 const tickCount=Math.min(6,sorted.length),ticks=Array.from({length:tickCount},(_,i)=>{const ix=tickCount===1?0:Math.round(i*(sorted.length-1)/(tickCount-1));return `<text class="weight-axis-label" x="${xAt(ix)}" y="${H-15}" text-anchor="middle">${formatDate(sorted[ix].date)}</text>`}).join('');
 const latest=sorted[sorted.length-1];
 host.innerHTML=`<div class="weight-chart-scroll"><div class="weight-chart-wrap"><svg class="weight-chart" viewBox="0 0 ${W} ${H}" role="img" aria-label="Weight progress graph, ${sorted.length} records, latest ${formatKg(latest.kg)} kilograms"><defs><linearGradient id="weight-area" x1="0" x2="0" y1="0" y2="1"><stop offset="0%" stop-color="var(--green)" stop-opacity=".24"/><stop offset="100%" stop-color="var(--green)" stop-opacity="0"/></linearGradient></defs>${grid}<polygon class="weight-area" points="${L},${T+plotH} ${points} ${W-R},${T+plotH}"/><polyline class="weight-line" points="${points}"/>${dots}${ticks}</svg><div class="weight-chart-tooltip" role="status" hidden></div></div></div><div class="weight-chart-meta"><span>First: ${formatKg(sorted[0].kg)} kg · ${formatDate(sorted[0].date)}</span><b>Latest: ${formatKg(latest.kg)} kg · ${formatDate(latest.date)}</b></div>`;
 const wrap=host.querySelector('.weight-chart-wrap'),tip=host.querySelector('.weight-chart-tooltip');
 const showTip=(point,event)=>{const rect=wrap.getBoundingClientRect();const px=event&&Number.isFinite(event.clientX)?event.clientX:point.getBoundingClientRect().left+point.getBoundingClientRect().width/2;const py=event&&Number.isFinite(event.clientY)?event.clientY:point.getBoundingClientRect().top;tip.innerHTML=`<b>${point.dataset.weight} kg</b><span>${point.dataset.date}</span>`;tip.hidden=false;tip.style.left=`${Math.max(8,Math.min(rect.width-145,px-rect.left+12))}px`;tip.style.top=`${Math.max(4,Math.min(rect.height-58,py-rect.top-52))}px`};
 const hideTip=()=>{tip.hidden=true};
 wrap.querySelectorAll('.weight-point').forEach(point=>{point.addEventListener('pointerenter',e=>showTip(point,e));point.addEventListener('pointermove',e=>showTip(point,e));point.addEventListener('pointerleave',hideTip);point.addEventListener('focus',()=>showTip(point));point.addEventListener('blur',hideTip);point.addEventListener('click',e=>showTip(point,e))});
}
function renderWeeklyWeightAverages(weights){
 const host=$('#weekly-weight-average');if(!host)return;
 const grouped=new Map();
 for(const w of uniqueWeightsPerDay(weights)){const start=weekStartISO(w.date);if(!grouped.has(start))grouped.set(start,[]);grouped.get(start).push(Number(w.kg))}
 const weeks=[...grouped.entries()].sort((a,b)=>a[0].localeCompare(b[0])).map(([start,values])=>({start,avg:values.reduce((a,b)=>a+b,0)/values.length,count:values.length}));
 if(!weeks.length){host.innerHTML=empty('Add weight records to compare weekly averages.');return}
 const min=Math.min(...weeks.map(x=>x.avg)),max=Math.max(...weeks.map(x=>x.avg)),span=max-min||1;
 const bars=weeks.map((w,i)=>{const height=38+((w.avg-min)/span)*132;const end=new Date(w.start+'T12:00:00');end.setDate(end.getDate()+6);const endISO=isoDate(end);const tip=`Week ${formatDate(w.start)}–${formatDate(endISO)} · average ${formatKg(w.avg)} kg · ${w.count} ${w.count===1?'entry':'entries'}`;return `<div class="week-average-column" title="${esc(tip)}" aria-label="${esc(tip)}"><span class="week-average-value">${formatKg(w.avg)}</span><div class="week-average-track"><i style="height:${height}px"></i></div><small>${i%4===0||i===weeks.length-1?formatDate(w.start):''}</small></div>`}).join('');
 const minChartWidth=Math.max(320,weeks.length*52);
 host.innerHTML=`<div class="weekly-average-summary"><span>${weeks.length} weeks with recorded weight</span><b>Latest week: ${formatKg(weeks[weeks.length-1].avg)} kg</b></div><div class="weekly-average-scroll"><div class="weekly-average-chart" style="--week-count:${weeks.length};min-width:${minChartWidth}px">${bars}</div></div><p class="muted weekly-average-help">Each bar is the average of all weigh-ins recorded during that Monday–Sunday week. The chart fills the card; older weeks remain available by horizontal scrolling.</p>`;
}
function renderHeatmap(id,records,kind){
 const host=$(id);if(!host)return;const values={};for(const r of records){const key=r.date;if(!key)continue;values[key]=(values[key]||0)+(kind==='minutes'?Number(r.duration_min||0):1)}
 const red=kind==='minutes'?Number(appSettings.treadmill_heat_red_max_minutes):Number(appSettings.gym_heat_red_max_sessions);
 const green=kind==='minutes'?Number(appSettings.treadmill_heat_green_min_minutes):Number(appSettings.gym_heat_green_min_sessions);
 const end=new Date(today+'T12:00:00'),start=new Date(end);start.setDate(start.getDate()-364);start.setDate(start.getDate()-start.getDay());
 const days=[];for(let d=new Date(start);d<=end;d.setDate(d.getDate()+1)){const date=isoDate(d),value=values[date]||0;let level=0;if(value>0){if(value<=red)level=1;else if(value>=green)level=4;else{const progress=(value-red)/Math.max(1,green-red);level=progress<1/3?2:progress<2/3?3:4}}days.push({date,value,level,week:Math.floor((d-start)/86400000/7),weekday:d.getDay(),month:d.getMonth()})}
 const weeks=Math.max(...days.map(x=>x.week))+1;let monthHtml='',seen=-1;for(const day of days){if(day.month!==seen&&day.weekday===0){const label=new Date(day.date+'T12:00:00').toLocaleDateString('en-GB',{month:'short'});monthHtml+=`<span style="grid-column:${day.week+1}/span 3">${label}</span>`;seen=day.month}}
 const cells=days.map(x=>`<span class="heat-cell level-${x.level}" style="grid-column:${x.week+1};grid-row:${x.weekday+1}" title="${formatDate(x.date)} · ${kind==='minutes'?`${x.value} min`:`${x.value} gym session${x.value===1?'':'s'}`}" aria-label="${formatDate(x.date)} ${x.value}"></span>`).join('');
 const rangeStart=isoDate(new Date(end.getTime()-364*86400000));
 const period=records.filter(x=>x.date>=rangeStart&&x.date<=today);
 const total=kind==='minutes'?period.reduce((a,x)=>a+Number(x.duration_min||0),0):period.length;
 host.innerHTML=`<div class="heatmap-scroll"><div class="heatmap-months" style="--weeks:${weeks}">${monthHtml}</div><div class="heatmap-grid" style="--weeks:${weeks}">${cells}</div></div><div class="heatmap-footer"><span>${kind==='minutes'?`${Math.round(total)} minutes trained`:`${total} gym sessions`} · ${period.length} entries in view</span><span class="heat-legend">No / low <i class="level-0"></i><i class="level-1"></i><i class="level-2"></i><i class="level-3"></i><i class="level-4"></i> High</span></div>`;
}
function renderTodayAgenda(agenda){
 const host=$('#today-agenda');if(!host)return;
 const items=Array.isArray(agenda?.items)?agenda.items:[];
 const sections=[
  {title:'Needs your attention',hint:'Due, overdue or waiting for confirmation',items:items.filter(x=>['overdue','due','pending'].includes(x.status))},
  {title:'Coming up',hint:'Appointments, bill alerts and expiry reminders',items:items.filter(x=>['scheduled','upcoming'].includes(x.status))},
  {title:'Already handled',hint:'Your completed routines and activity logs',items:items.filter(x=>x.status==='completed')}
 ];
 const actionFor=x=>{
  const id=Number(x.id);
  if(x.type==='routine'&&id)return `<span class="action-group"><button class="mini-btn success" data-complete="${id}">Done</button><button class="mini-btn" data-tomorrow="${id}">Tomorrow</button><button class="mini-btn" data-skip-routine="${id}">Skip this time</button></span>`;
  if(x.type==='task'&&id)return `<button class="mini-btn success" data-taskdone="${id}">Done</button>`;
  if(x.type==='bill'&&id)return `<button class="mini-btn" data-pay="${id}">Mark paid</button>`;
  if(x.type==='meal'&&x.status==='pending'&&id)return `<span class="action-group"><button class="mini-btn success" data-meal-confirm="${id}" data-meal-decision="yes">I ate it</button><button class="mini-btn" data-meal-confirm="${id}" data-meal-decision="no">Move</button></span>`;
  if(x.type==='meal'&&x.status==='completed'&&id)return `<button class="mini-btn" data-meal-confirm="${id}" data-meal-decision="undo">Undo eaten</button>`;
  if(x.type==='cook')return `<button class="mini-btn" data-go="meals">Meals</button>`;
  return '';
 };
 const statusLabel={overdue:'Overdue',due:'Due today',pending:'Pending',scheduled:'Scheduled',upcoming:'Soon',completed:'Done'};
 host.innerHTML=sections.filter(section=>section.items.length).map(section=>`<section class="agenda-section"><div class="agenda-section-head"><b>${esc(section.title)}</b><span>${section.items.length}</span><small>${esc(section.hint)}</small></div><div class="agenda-section-list">${section.items.map(x=>`<div class="agenda-entry agenda-${esc(x.type)} agenda-${esc(x.status)}"><span class="agenda-dot"></span><div class="agenda-entry-copy"><b>${esc(x.title)}</b><small>${x.time?`${esc(x.time)} · `:''}${esc(x.detail)}</small></div><span class="agenda-status agenda-status-${esc(x.status)}">${statusLabel[x.status]||esc(x.status)}</span>${actionFor(x)}</div>`).join('')}</div></section>`).join('')||`<div class="agenda-clear"><span>✦</span><b>You're all clear today.</b><small>Nothing due or scheduled. Enjoy the breathing room.</small></div>`;
}
function renderTodayProgress(agenda){
 const host=$('#today-progress');if(!host)return;
 const entries=Array.isArray(agenda?.items)?agenda.items:[];
 const routineCount=entries.filter(x=>x.type==='routine'&&['overdue','due'].includes(x.status)).length;
 host.innerHTML=`<div class="today-progress-grid"><div><b>${Number(agenda?.open_count||0)}</b><span>To handle</span></div><div><b>${Number(agenda?.scheduled_count||0)}</b><span>Scheduled</span></div><div><b>${Number(agenda?.completed_count||0)}</b><span>Completed</span></div><div><b>${routineCount}</b><span>Routines due</span></div></div><p class="muted today-progress-note">${Number(agenda?.count||0)} total item${Number(agenda?.count||0)===1?'':'s'} across your day. Changes sync to Planner, Telegram and Home Assistant.</p>`;
}

async function refresh(){const requestId=++refreshSequence;try{
 // The add-on timezone is authoritative. Use the API date so iPhone, Android,
 // desktop and Telegram all interpret today and due dates in the same timezone.
 const sum=await api('summary');
 if(requestId!==refreshSequence)return;
 $('#api-status').textContent='API connected · loading data…';
 $('#api-status').title='The XROB API is responding. Dashboard data is still loading.';
 syncCurrentDate(sum.today);
 const mealWeekStart=weekStartISO(today),mealWeekEnd=addDaysISO(mealWeekStart,13);
 const endpoints=[
  'events?limit=10000','tasks?limit=10000','weights?limit=10000','treadmill?limit=10000','workouts?limit=10000','workout_plan','bills?limit=10000','routines?limit=10000','recipes?limit=10000','daily_meals?limit=10000','shopping_items?limit=10000','meal_cook_reminders?limit=10000',`meal-schedule-skips?start_date=${mealWeekStart}&end_date=${mealWeekEnd}`
 ];
 // A single optional endpoint failure must not blank every dashboard page.
 // Keep the last successful dataset for that resource and report partial status.
 const settled=await Promise.allSettled(endpoints.map(path=>api(path)));
 if(requestId!==refreshSequence)return;
 const failed=[];
 const take=(index,key)=>{const result=settled[index];if(result.status==='fulfilled')return result.value;failed.push(endpoints[index]);const previous=cache[key];return Array.isArray(previous)?previous:[]};
 const events=take(0,'events'),tasks=take(1,'tasks'),weights=take(2,'weights'),treadmills=take(3,'treadmill'),workouts=take(4,'workouts'),workout_plan=take(5,'workout_plan'),bills=take(6,'bills'),routines=take(7,'routines'),recipes=take(8,'recipes'),dailyMeals=take(9,'daily_meals'),shoppingItems=take(10,'shopping_items'),cookReminders=take(11,'meal_cook_reminders'),mealSkips=take(12,'meal_schedule_skips');
 const todayAgenda=sum.today_agenda||{date:today,count:0,open_count:0,scheduled_count:0,completed_count:0,items:[]};const greeting=$('#overview-greeting');if(greeting)greeting.textContent='A clear plan for today.';const overviewSubtitle=$('#overview-subtitle');if(overviewSubtitle){const open=Number(todayAgenda.open_count||0),done=Number(todayAgenda.completed_count||0);overviewSubtitle.textContent=open?`You have ${open} ${open===1?'thing':'things'} to take care of today${done?` — and ${done} already handled`:''}. I’ve brought everything together for you.`:done?`You’ve handled ${done} ${done===1?'item':'items'} today. Everything else is looking clear — enjoy the breathing room.`:'Your schedule, reminders and progress are all in one place. Let’s keep the day feeling manageable.';}cache={events,tasks,weights,treadmill:treadmills,workouts,workout_plan,bills,routines,recipes,daily_meals:dailyMeals,shopping_items:shoppingItems,meal_cook_reminders:cookReminders,meal_schedule_skips:mealSkips,today_agenda:todayAgenda,outside_meal_week:sum.outside_meal_week_status||{outside_plates_this_week:0,outside_plates_limit:1}};const billGroups=groupBillSeries(bills);$('#api-status').textContent=failed.length?`API connected · ${failed.length} data source(s) unavailable`:'API connected';if(failed.length)console.warn('Some XROB data sources could not refresh; previous values were retained where available:',failed);
 const nextBill=sum.upcoming_bill;
 const billHint=nextBill?`${esc(nextBill.name)} · ${formatDate(nextBill.due_date)}`:'No unpaid bills coming up';
 const tomorrowISO=addDaysISO(today,1);
 const tomorrowSchedules = events.filter(e=>String(e.start_at||'').slice(0,10)===tomorrowISO).length
  + tasks.filter(t=>t.status!=='done'&&t.due_date===tomorrowISO).length
  + routines.filter(r=>r.next_due===tomorrowISO).length
  + dailyMeals.filter(m=>m.plan_date===tomorrowISO).length
  + cookReminders.filter(r=>r.due_date===tomorrowISO&&r.status==='open').length
  + billGroups.filter(group=>group.next&&group.next.due_date===tomorrowISO).length;
 const weightProgress=sum.weight_progress||{};
 const latestWeightHint=weightProgress.previous?weightTrendCopy(weightProgress):sum.latest_weight?'One weigh-in saved · trend starts with the next entry':'Fitness log';
 $('#stats').innerHTML=stat("Today's items",Number(todayAgenda.count||0),`${Number(todayAgenda.open_count||0)} to handle · ${Number(todayAgenda.completed_count||0)} completed`)+stat('Tomorrow schedules',tomorrowSchedules,'All scheduled items')+stat('Latest weight',sum.latest_weight?formatKg(sum.latest_weight.kg)+' kg':'—',latestWeightHint)+stat('Upcoming bills',billCountdown(nextBill),billHint);
 renderTodayMeal();renderTodayAgenda(todayAgenda);renderTodayProgress(todayAgenda);
 const weightTone=weightProgress.direction==='decreased'?'down':weightProgress.direction==='increased'?'up':'steady';
 $('#fitness-snapshot').innerHTML=`<div><div class="big-number">${sum.latest_weight?formatKg(sum.latest_weight.kg)+' kg':'—'}</div><small class="muted">Latest weight</small><small class="weight-trend ${weightTone}">${esc(weightTrendCopy(weightProgress))}</small></div><div><div class="big-number">${treadmills.length}</div><small class="muted">Treadmill sessions</small></div><div><div class="big-number">${workouts.length}</div><small class="muted">Gym workouts</small></div>`;
 const weightInsight=$('#weight-progress-insight');if(weightInsight){weightInsight.className=`weight-progress-insight ${weightTone}`;weightInsight.textContent=sum.latest_weight?weightTrendCopy(weightProgress):'Record your first weigh-in to start tracking changes.';}
 renderCalendar(events);
 renderWeightHistory(weights);renderWeightGraph(weights);renderWeeklyWeightAverages(weights);
 $('#treadmill-history-count').textContent=`${treadmills.length} sessions`;
 $('#treadmill-history').innerHTML=[...treadmills].sort((a,b)=>b.date.localeCompare(a.date)||Number(b.id)-Number(a.id)).map(t=>`<div class="history-entry"><div class="history-entry-main"><b>${Number(t.duration_min)} min · ${Number(t.distance_km).toFixed(2)} km</b><small>${formatDate(t.date)} · ${Number(t.speed_kmh||5).toFixed(0)} km/h · 0% incline</small></div><div class="history-entry-side"><strong>${Number(t.calories_kcal||0)} kcal</strong><small>Estimated</small><button class="mini-btn danger-btn" data-delete="treadmill:${t.id}" aria-label="Delete treadmill session from ${formatDate(t.date)}" title="Remove this treadmill session">Delete</button></div></div>`).join('')||empty();
 $('#workout-history-count').textContent=`${workouts.length} workouts`;
 $('#workout-history').innerHTML=[...workouts].sort((a,b)=>b.date.localeCompare(a.date)||Number(b.id)-Number(a.id)).map(w=>`<div class="history-entry"><div class="history-entry-main"><b>${esc(w.name)}</b><small>${formatDate(w.date)}${w.notes?' · '+esc(w.notes):''}</small></div><div class="history-entry-side"><span class="tag">Gym</span><button class="mini-btn" data-delete="workouts:${w.id}">Delete</button></div></div>`).join('')||empty();
 renderFitnessStats(treadmills,workouts,weights);renderHeatmap('#treadmill-activity',treadmills,'minutes');renderHeatmap('#gym-activity',workouts,'count');updateTreadmillPreview();
 $('#workout-plan-list').innerHTML=workout_plan.sort((a,b)=>['Monday','Tuesday','Wednesday','Thursday','Friday','Saturday','Sunday'].indexOf(a.weekday)-['Monday','Tuesday','Wednesday','Thursday','Friday','Saturday','Sunday'].indexOf(b.weekday)).map(w=>item(w.weekday,w.name,'Planned',`<button class="mini-btn" data-delete="workout_plan:${w.id}">Delete</button>`)).join('')||empty('No workout days planned yet.');
 $('#bill-summary').innerHTML=stat('Unpaid bills',sum.unpaid_bills,'Awaiting payment')+stat('Next bill',nextBill?esc(nextBill.name):'—',nextBill?`${formatDate(nextBill.due_date)} · ${billCountdown(nextBill)}`:'No unpaid bills')+stat('Open tasks',sum.open_tasks,'In Planner');
 $('#bills-list').innerHTML=billGroups.map(renderBillSeriesCard).join('')||empty('No bills yet. Add a bill to track its due date and payment history.');
 const routineCard=r=>{const rollover=r.routine_late_time&&Number(r.routine_rollover_after_late)===1;const cadence=Number(r.keep_schedule_on_late)===1;const lateLabel=r.routine_late_time?`Late alert ${r.routine_late_time}${rollover?' · moves to tomorrow when missed':''}`:'Late alert off';const cadenceLabel=cadence?' · keeps its scheduled cycle when completed late':'';const ha=r.ha_action_type&&r.ha_action_type!=='none'?` · HA ${r.ha_action_type}: ${r.ha_entity_id}`:'';const group=String(r.routine_group||'personal')==='mikasa';const notice=Number(r.ha_notify_telegram??1)===1&&r.ha_action_type&&r.ha_action_type!=='none'?' · Telegram notice on':'';return item(r.name,`Last: ${r.last_done?formatDate(r.last_done):'Not recorded'} · Next: ${r.next_due?formatDate(r.next_due):'—'} · Time ${r.routine_time||'—'} · ${lateLabel}${cadenceLabel}${ha}${notice}`,cadence?'Fixed cycle':`${r.interval_days} days`,`<button class="mini-btn success" data-complete="${r.id}">Done</button><button class="mini-btn" data-tomorrow="${r.id}">Tomorrow</button><button class="mini-btn" data-skip-routine="${r.id}">Skip this time</button><button class="mini-btn" data-edit-routine="${r.id}">Edit</button><button class="mini-btn" data-edit-routine-record="${r.id}">History</button>${r.ha_action_type&&r.ha_action_type!=='none'?`<button class="mini-btn" data-run-ha="${r.id}">Run HA</button>`:''}<button class="mini-btn danger-btn" data-delete-routine="${r.id}">Delete</button>`)};
 const mikasaRoutines=routines.filter(r=>String(r.routine_group||'personal')==='mikasa'),myRoutines=routines.filter(r=>String(r.routine_group||'personal')!=='mikasa');
 $('#mikasa-routines-list').innerHTML=mikasaRoutines.map(routineCard).join('')||empty('No Mikasa routines yet. Add a Home Assistant routine or choose Mikasa routines in the routine editor.');
 $('#my-routines-list').innerHTML=myRoutines.map(routineCard).join('')||empty('No personal routines yet. Add a routine for your own habits and reminders.');
 $('#mikasa-routine-count').textContent=String(mikasaRoutines.length);$('#my-routine-count').textContent=String(myRoutines.length);
 renderMeals();renderPlannerShopping();
 }catch(e){if(requestId!==refreshSequence)return;const detail=String(e?.message||e||'Unknown API error');$('#api-status').textContent='API unavailable · retry';$('#api-status').title=detail;console.error('XROB dashboard refresh failed:',e);window.__xrobBootShowError?.(`Could not load XROB data: ${detail}. Check the add-on log, then press Retry connection.`)}}
function calendarItemsForDay(day){
 const c=cache;
 if(day===today&&Array.isArray(c.today_agenda?.items)){
  const typeMap={routine:'routine','routine-done':'care',cook:'care','workout-plan':'gym',workout:'gym',meal:'meal',bill:'bill',task:'task','task-done':'task',document:'task',event:'event'};
  return c.today_agenda.items.map(x=>({type:x.type==='meal'&&x.status==='completed'?'meal-eaten':(typeMap[x.type]||x.type),status:x.status||'scheduled',sortTime:x.time||null,text:`${x.time?x.time+' ':''}${x.title}`,detail:x.detail}));
 }
 const items=[];
 for(const e of (c.events||[]).filter(x=>x.start_at.slice(0,10)===day))items.push({type:'event',status:'scheduled',sortTime:e.start_at.includes('T')?e.start_at.slice(11,16):null,text:`${e.start_at.includes('T')?e.start_at.slice(11,16)+' ':''}${e.title}`,detail:`Event${e.category?' · '+e.category:''}`});
 for(const t of (c.tasks||[]).filter(x=>x.status!=='done'&&x.due_date===day))items.push({type:'task',status:day<today?'overdue':day===today?'due':'scheduled',sortTime:t.due_time||null,text:`${t.due_time?t.due_time+' ':''}${t.title}`,detail:'Task reminder'});
 const weight=uniqueWeightsPerDay(c.weights||[]).find(x=>x.date===day);if(weight)items.push({type:'weight',status:'completed',sortTime:null,text:`${formatKg(weight.kg)} kg`,detail:'Recorded weight'});
 const tread=(c.treadmill||[]).filter(x=>x.date===day);if(tread.length){const mins=tread.reduce((a,x)=>a+Number(x.duration_min||0),0);items.push({type:'treadmill',status:'completed',sortTime:null,text:`Treadmill ${Math.round(mins)} min`,detail:`${tread.length} session${tread.length===1?'':'s'} · ${tread.reduce((a,x)=>a+Number(x.calories_kcal||0),0)} estimated kcal`})}
 for(const w of (c.workouts||[]).filter(x=>x.date===day))items.push({type:'gym',status:'completed',sortTime:null,text:`Gym: ${w.name}${Number(w.duration_min||0)>0?' · '+Number(w.duration_min)+' min':''}`,detail:w.notes||'Gym workout'});
 for(const r of (c.routines||[])){if(r.next_due===day)items.push({type:'routine',id:r.id,status:day<today?'overdue':day===today?'due':'scheduled',sortTime:r.routine_time||null,text:`${r.routine_time?r.routine_time+' ':''}Routine: ${r.name}`,detail:`Scheduled routine · late reminder ${r.routine_late_time||'off'}${r.routine_late_time&&Number(r.routine_rollover_after_late)?' · moves to tomorrow if still incomplete':''} · every ${Math.max(1,Number(r.interval_days||1))} days`})}
 for(const group of groupBillSeries(c.bills||[]).filter(x=>x.next&&x.next.due_date===day))items.push({type:'bill',status:group.next.due_date<today?'overdue':group.next.due_date===today?'due':'scheduled',sortTime:null,text:`Bill: ${group.next.name}`,detail:`${formatDate(group.next.due_date)} · payment status: unpaid`});
 for(const m of (c.daily_meals||[]).filter(x=>x.plan_date===day))items.push({type:m.status==='eaten'?'meal-eaten':'meal',status:m.status==='eaten'?'completed':m.plan_date<today?'overdue':'pending',sortTime:null,text:`${m.status==='eaten'?'✓ ':'🍽 '}${m.recipe_name||'Meal'}`,detail:`Daily plate · ${m.status==='eaten'?'confirmed eaten':'waiting for confirmation'}${m.calories_kcal!=null?' · '+Number(m.calories_kcal)+' kcal':''}`});
 for(const r of (c.meal_cook_reminders||[]).filter(x=>x.due_date===day))items.push({type:'care',status:r.due_date<today?'overdue':r.due_date===today?'due':'scheduled',sortTime:null,text:`🍳 Cook: ${r.recipe_name}`,detail:'Home meal stock ran out · replenish ready plates'});

 // Items with explicit times come first, sorted from earliest to latest;
 // date-only logs follow them in a stable, predictable order.
 return items.map((item,index)=>({...item,_index:index})).sort((a,b)=>{
   const at=a.sortTime||'99:99',bt=b.sortTime||'99:99';
   return at.localeCompare(bt)||a._index-b._index;
 }).map(({_index,sortTime,...item})=>item);
}
function renderCalendar(events){
 const year=calendarMonth.getFullYear(),month=calendarMonth.getMonth();$('#calendar-month-label').textContent=calendarMonth.toLocaleDateString('en-GB',{month:'long',year:'numeric'});
 const first=new Date(year,month,1),start=new Date(year,month,1-first.getDay());const heads=['Sun','Mon','Tue','Wed','Thu','Fri','Sat'].map(x=>`<div class="cal-head">${x}</div>`).join('');let cells='';
 for(let i=0;i<42;i++){
  const d=new Date(start);d.setDate(start.getDate()+i);const iso=isoDate(d);const entries=calendarItemsForDay(iso);const shown=entries.slice(0,4);
  cells+=`<div class="cal-day ${d.getMonth()!==month?'outside':''} ${iso===today?'today':''} ${iso===selectedCalendarDate?'selected':''} ${entries.length?'has-event':''}" data-calendar-date="${iso}" role="button" tabindex="0" title="${formatDate(iso)} · ${entries.length} item${entries.length===1?'':'s'}"><div class="day-number">${d.getDate()}</div><div class="cal-day-items">${shown.map(x=>`<span class="cal-event ${x.type}" title="${esc(x.detail)}">${esc(x.text)}</span>`).join('')}${entries.length>4?`<span class="cal-more">+${entries.length-4} more</span>`:''}</div></div>`;
 }
 $('#calendar-grid').innerHTML=heads+cells;
 const selectedItems=calendarItemsForDay(selectedCalendarDate);const selected=new Date(selectedCalendarDate+'T12:00:00');
 $('#calendar-selected-label').textContent=longDateLabel(selectedCalendarDate);
 $('#calendar-day-detail').innerHTML=selectedItems.length?selectedItems.map(x=>`<div class="calendar-detail-row"><span class="calendar-detail-dot ${esc(x.type)} ${x.status?`status-${esc(x.status)}`:''}"></span><div><b>${esc(x.text)}</b><small>${esc(x.detail)}</small>${x.type==='routine'&&x.id?`<div class="action-group"><button class="mini-btn" data-skip-routine="${Number(x.id)}">Skip this time</button></div>`:''}</div></div>`).join(''):empty('Nothing scheduled or recorded on this day.');
}
function shiftCalendarMonth(delta){calendarMonth=new Date(calendarMonth.getFullYear(),calendarMonth.getMonth()+delta,1);selectedCalendarDate=isoDate(calendarMonth);renderCalendar(cache.events||[])}
$('#month-prev').onclick=()=>shiftCalendarMonth(-1);$('#month-next').onclick=()=>shiftCalendarMonth(1);$('#month-today').onclick=()=>{calendarMonth=new Date(today+'T12:00:00');selectedCalendarDate=today;renderCalendar(cache.events||[])};$('#calendar-day-today').onclick=()=>{calendarMonth=new Date(today+'T12:00:00');selectedCalendarDate=today;renderCalendar(cache.events||[])};$('#calendar-grid').addEventListener('keydown',e=>{if((e.key==='Enter'||e.key===' ')&&e.target.closest('[data-calendar-date]')){e.preventDefault();selectedCalendarDate=e.target.closest('[data-calendar-date]').dataset.calendarDate;renderCalendar(cache.events||[])}});
function navigate(page){if(!titles[page]||!$('#'+CSS.escape(page)+'.page'))return;$$('.page').forEach(p=>p.classList.toggle('active',p.id===page));$$('#nav button').forEach(b=>{const active=b.dataset.page===page;b.classList.toggle('active',active);if(active)b.setAttribute('aria-current','page');else b.removeAttribute('aria-current')});document.body.classList.toggle('inner-page',page!=='overview');$('#page-title').textContent=titles[page]||'XROB';if(page==='finance')loadFinance();if(page==='mikasa')loadMikasaStudio();if(page==='settings'){loadAppSettings();loadMikasaPreferences();loadMikasaPhotos();loadMikasaUpdateStatus();loadMikasaBrain()}if(page==='app-info'){loadSystemDiagnostics();loadMikasaUpdateStatus()}}

$('#nav').addEventListener('click',e=>{let b=e.target.closest('[data-page]');if(b)navigate(b.dataset.page)});
document.addEventListener('click',e=>{let calendarDay=e.target.closest('[data-calendar-date]');if(calendarDay){selectedCalendarDate=calendarDay.dataset.calendarDate;renderCalendar(cache.events||[])}let go=e.target.closest('[data-go]');if(go){navigate(go.dataset.go);if(go.hasAttribute('data-mikasa-open-photos')){const gallery=$('#mikasa-photo-gallery'),toggle=$('#mikasa-photo-gallery-toggle');if(gallery)gallery.hidden=false;if(toggle){toggle.textContent=`Hide Mikasa's pictures (${gallery?.dataset.photoCount||0})`;toggle.setAttribute('aria-expanded','true')}$('#mikasa-photo-card')?.scrollIntoView({behavior:'smooth',block:'center'})}}let del=e.target.closest('[data-delete]');if(del){let [r,id]=del.dataset.delete.split(':');if(!confirm('Delete this record? This cannot be undone.'))return;api(r+'/'+id,{method:'DELETE'}).then(()=>{toast('Deleted');refresh()}).catch(err=>toast(err.message))}let deleteMeal=e.target.closest('[data-delete-recipe]');if(deleteMeal){deleteRecipeOption(Number(deleteMeal.dataset.deleteRecipe));return}let done=e.target.closest('[data-taskdone]');if(done)api('tasks/'+done.dataset.taskdone,{method:'PATCH',body:JSON.stringify({data:{status:'done'}})}).then(()=>{toast('Task completed');refresh()});let pay=e.target.closest('[data-pay]');if(pay)api('bills/'+pay.dataset.pay+'/pay',{method:'POST'}).then(()=>{toast('Bill marked paid');refresh();if($('#finance')?.classList.contains('active'))loadFinance()}).catch(err=>toast(err.message));let editBill=e.target.closest('[data-edit-bill]');if(editBill){const b=[...(financeCache.bills||[]),...(cache.bills||[])].find(x=>x.id===Number(editBill.dataset.editBill));if(b)openModal('bill',b)}let editPayment=e.target.closest('[data-edit-payment]');if(editPayment){const b=[...(financeCache.bills||[]),...(cache.bills||[])].find(x=>x.id===Number(editPayment.dataset.editPayment));if(b)openModal('bill_payment',b)}let comp=e.target.closest('[data-complete]');if(comp)api('routines/'+comp.dataset.complete+'/complete',{method:'POST'}).then(result=>{const ha=result?.home_assistant_action;toast(ha?.status==='failed'?`Routine completed, but Home Assistant action failed: ${ha.message||'check the HA log'}`:ha?.executed?'Routine completed · Home Assistant action ran':'Routine completed');refresh()}).catch(err=>toast(err.message));let tomorrow=e.target.closest('[data-tomorrow]');if(tomorrow)api('routines/'+tomorrow.dataset.tomorrow+'/tomorrow',{method:'POST'}).then(result=>{toast(`${result.name||'Routine'} moved to tomorrow`);refresh()}).catch(err=>toast(err.message));let skipRoutine=e.target.closest('[data-skip-routine]');if(skipRoutine)api('routines/'+skipRoutine.dataset.skipRoutine+'/skip',{method:'POST'}).then(result=>{toast(`${result.name||'Routine'} skipped · next due ${formatDate(result.next_due)}`);refresh()}).catch(err=>toast(err.message));let edit=e.target.closest('[data-edit-routine]');if(edit){const r=(cache.routines||[]).find(x=>x.id===Number(edit.dataset.editRoutine));if(r)openModal('routine',r)}let editRecord=e.target.closest('[data-edit-routine-record]');if(editRecord){const r=(cache.routines||[]).find(x=>x.id===Number(editRecord.dataset.editRoutineRecord));if(r)openModal('routine_record',{...r,completed_at:r.last_done||today})}let modal=e.target.closest('[data-modal]');if(modal)openModal(modal.dataset.modal)});
const configs={planner:{title:'Add planner item'},bill:{title:'Add bill',resource:'bills',fields:[['name','Bill name','text',true],['amount_mad','Amount (MAD · optional)','number',false],['due_date','Due date','date',true],['recurrence','Recurrence','select',['none','monthly','quarterly','yearly']],['show_in_finance','Show this bill in Financials (uncheck for family/reminder-only bills)','checkbox'],['notes','Notes','textarea']]},bill_payment:{title:'Edit payment record'},routine:{title:'Add routine',resource:'routines',fields:[['name','Routine name','text',true],['interval_days','Repeat every (days)','number',true],['routine_time','Routine time (24-hour)','time24'],['routine_late_time','Late reminder time (optional)','time24'],['category','Category','text'],['notes','Notes','textarea']]},routine_record:{title:'Edit last completion record',resource:'routines',fields:[['completed_at','Last completed on','date',true]]}};
async function loadHomeAssistantEntities(){const status=$('#routine-ha-status');try{const result=await api('home-assistant/entities');const datalist=$('#routine-ha-entity-options');if(datalist)datalist.innerHTML=(result.entities||[]).map(item=>`<option value="${esc(item.entity_id)}">${esc(item.name)} · ${esc(item.domain)}</option>`).join('');if(status)status.textContent=result.connected?'Home Assistant connected':'Home Assistant not connected';return result}catch(error){if(status)status.textContent='HA unavailable';return {connected:false,entities:[],message:error.message}}}
function openModal(type,existing=null){
 delete $('#modal').dataset.lockBackdrop;
 const c=configs[type];$('#modal-title').textContent=type==='bill_payment'?`Edit payment · ${existing?.name||'Bill'}`:existing?'Edit '+(existing.name||'routine'):c.title;
 if(type==='planner'){
  $('#modal-form').innerHTML=`<label>Type<select name="kind"><option value="task">Task / reminder</option><option value="event">Event / appointment</option></select></label><label>Title<input name="title" required maxlength="160" placeholder="What do you need to do?" /></label><label data-field="date">Date<input name="date" type="text" inputmode="numeric" value="${displayDateInput(selectedCalendarDate)}" placeholder="DD/MM/YY (optional for tasks)" autocomplete="off" /></label><label data-field="time">Time<input name="time" type="text" inputmode="numeric" placeholder="HH:MM (optional)" maxlength="5" pattern="(?:[01][0-9]|2[0-3]):[0-5][0-9]" autocomplete="off" /></label><label data-field="end_time" hidden>End time (event only)<input name="end_time" type="text" inputmode="numeric" placeholder="HH:MM (optional)" maxlength="5" pattern="(?:[01][0-9]|2[0-3]):[0-5][0-9]" autocomplete="off" /></label><label data-field="priority">Priority<select name="priority"><option>normal</option><option>high</option><option>low</option></select></label><label data-field="category">Category<input name="category" placeholder="general" /></label><label>Notes<textarea name="notes" placeholder="Optional details"></textarea></label><button class="primary">Save planner item</button>`;
  const kind=$('#modal-form [name="kind"]');const showFields=()=>{const isEvent=kind.value==='event';$('#modal-form [data-field="end_time"]').hidden=!isEvent;$('#modal-form [data-field="priority"]').hidden=isEvent;$('#modal-form [data-field="date"]').querySelector('input').placeholder=isEvent?'DD/MM/YY (required)':'DD/MM/YY (optional)';$('#modal-form [data-field="category"]').querySelector('input').placeholder=isEvent?'personal':'general'};kind.addEventListener('change',showFields);showFields();
  $('#modal-form').onsubmit=async e=>{e.preventDefault();try{const d=Object.fromEntries(new FormData(e.target));const day=d.date?parseDateInput(d.date):'';for(const field of ['time','end_time'])if(d[field]&&!/^(?:[01]\d|2[0-3]):[0-5]\d$/.test(d[field]))throw Error('Enter time as 24-hour HH:MM.');let resource,payload;if(d.kind==='event'){if(!day)throw Error('Events need a date.');resource='events';payload={title:d.title.trim(),start_at:day+(d.time?'T'+d.time:''),end_at:d.end_time?day+'T'+d.end_time:null,category:d.category||'personal',notes:d.notes||''};if(payload.end_at&&payload.end_at<=payload.start_at)throw Error('End time must be after start time.')}else{resource='tasks';if(d.time&&!day)throw Error('Choose a date before setting a task reminder time.');payload={title:d.title.trim(),due_date:day||null,due_time:d.time||null,priority:d.priority||'normal',category:d.category||'general',notes:d.notes||''}}if(!payload.title)throw Error('Enter a title.');await api(resource,{method:'POST',body:JSON.stringify({data:payload})});$('#modal').classList.add('hidden');toast(d.kind==='event'?'Event saved':'Task saved');refresh()}catch(err){toast(err.message)}};
 }else if(type==='routine'){
  const lateValue=existing?.routine_late_time||'';
  const rolloverValue=existing?Number(existing.routine_rollover_after_late)===1:Boolean(lateValue);
  const keepScheduleValue=existing?Number(existing.keep_schedule_on_late)===1:false;
  $('#modal-form').innerHTML=`<label>Routine name<input name="name" required maxlength="160" value="${esc(existing?.name||'')}" placeholder="e.g. Read Sourat Al-Kahf"></label><label>Repeat every (days)<input name="interval_days" id="routine-interval-days" type="number" min="1" max="365" step="1" required value="${Number(existing?.interval_days||7)}"></label><label>Routine group<select name="routine_group" id="routine-group"><option value="personal" ${String(existing?.routine_group||'personal')==='personal'?'selected':''}>My routines</option><option value="mikasa" ${String(existing?.routine_group||'personal')==='mikasa'?'selected':''}>Mikasa routines</option></select></label><div class="two-field"><label>Routine time<input name="routine_time" type="text" inputmode="numeric" maxlength="5" pattern="(?:[01][0-9]|2[0-3]):[0-5][0-9]" value="${esc(existing?.routine_time||'10:00')}" placeholder="HH:MM"></label><label>Late reminder (optional)<input name="routine_late_time" type="text" inputmode="numeric" maxlength="5" pattern="(?:[01][0-9]|2[0-3]):[0-5][0-9]" value="${esc(lateValue)}" placeholder="Leave blank to disable"></label></div><div class="routine-cadence-setting" id="routine-cadence-setting"><label class="routine-option-toggle"><input type="checkbox" name="keep_schedule_on_late" ${keepScheduleValue?'checked':''}><span><b>Keep scheduled day when completed late</b><small>Preserves the original repeat cycle. Example: a Friday routine completed on Saturday is next due Friday, not Saturday. Best for weekly routines such as Sourat Al-Kahf. Available for intervals of 2–365 days.</small></span></label></div><div class="rollover-setting" id="routine-rollover-setting" ${lateValue?'':'hidden'}><label class="rollover-toggle"><input type="checkbox" name="routine_rollover_after_late" ${rolloverValue?'checked':''}><span><b>Move to tomorrow if still incomplete</b><small>After the late Telegram reminder, an unfinished routine shifts to tomorrow. This cannot be combined with keeping the scheduled day.</small></span></label></div><label>Category<input name="category" value="${esc(existing?.category||'personal')}" placeholder="personal"></label><label>Notes<textarea name="notes" placeholder="Optional">${esc(existing?.notes||'')}</textarea></label><div class="panel-head" style="margin-top:8px"><div><b>Home Assistant action</b><small class="muted">Optional: run a scene, automation or script when this routine is due or completed.</small></div><span class="tag" id="routine-ha-status">Checking HA…</span></div><label>Action type<select name="ha_action_type" id="routine-ha-action-type"><option value="none" ${!existing?.ha_action_type||existing.ha_action_type==='none'?'selected':''}>No action</option><option value="scene" ${existing?.ha_action_type==='scene'?'selected':''}>Activate scene</option><option value="automation" ${existing?.ha_action_type==='automation'?'selected':''}>Trigger automation</option><option value="script" ${existing?.ha_action_type==='script'?'selected':''}>Run script</option></select></label><label>Home Assistant entity ID<input name="ha_entity_id" id="routine-ha-entity-id" list="routine-ha-entity-options" value="${esc(existing?.ha_entity_id||'')}" placeholder="scene.evening_lights"><datalist id="routine-ha-entity-options"></datalist></label><label>When should it run?<select name="ha_action_timing"><option value="due" ${!existing?.ha_action_timing||existing.ha_action_timing==='due'?'selected':''}>When the routine becomes due</option><option value="completed" ${existing?.ha_action_timing==='completed'?'selected':''}>When I mark it completed</option><option value="both" ${existing?.ha_action_timing==='both'?'selected':''}>Both</option></select></label><label class="form-checkbox"><input type="checkbox" name="ha_notify_telegram" id="routine-ha-notify" ${Number(existing?.ha_notify_telegram??1)===1?'checked':''}><span>Send me a Telegram message after Home Assistant starts successfully</span></label><label>Optional Telegram message<textarea name="ha_notification_message" id="routine-ha-message" maxlength="500" placeholder="Example: The vacuum cleaner has started.">${esc(existing?.ha_notification_message||'')}</textarea><small class="muted">Leave this blank for Mikasa's default message, such as “I started Vacuum cleaner.”</small></label><small class="muted">A successful scheduled action is recorded as completed and advances the next interval automatically. Home Assistant runs once per occurrence; Mikasa sends your message only after Home Assistant confirms success. Scenes use scene.turn_on, automations use automation.trigger and scripts use script.turn_on.</small><button class="primary">${existing?'Save changes':'Save routine'}</button>`;
  const form=$('#modal-form'),lateInput=form.elements.routine_late_time,intervalInput=form.elements.interval_days,rolloverBox=$('#routine-rollover-setting'),rolloverInput=form.elements.routine_rollover_after_late,keepInput=form.elements.keep_schedule_on_late;let rolloverTouched=false;
  const haType=form.elements.ha_action_type,haEntity=form.elements.ha_entity_id,haStatus=$('#routine-ha-status'),haNotify=form.elements.ha_notify_telegram,haMessage=form.elements.ha_notification_message,groupInput=form.elements.routine_group;let groupTouched=Boolean(existing);
  groupInput.addEventListener('change',()=>{groupTouched=true});
  const updateHaRequired=()=>{const active=haType.value!=='none';haEntity.required=active;haEntity.disabled=!active;if(!active)haEntity.value='';haNotify.disabled=!active;haMessage.disabled=!active;if(!active){haNotify.checked=false;haMessage.value='';}else if(!existing&&!groupTouched){groupInput.value='mikasa';}};
  haType.addEventListener('change',updateHaRequired);updateHaRequired();
  loadHomeAssistantEntities().then(result=>{if(haStatus)haStatus.textContent=result.connected?'Home Assistant connected':'HA not connected';}).catch(()=>{if(haStatus)haStatus.textContent='HA unavailable'});
  const updateRoutineOptions=()=>{const enabled=Boolean(lateInput.value.trim()),interval=Number(intervalInput.value||1),keep=keepInput.checked;keepInput.disabled=interval<2; if(interval<2)keepInput.checked=false; const preserve=keepInput.checked;rolloverBox.hidden=!enabled||preserve;rolloverInput.disabled=!enabled||preserve;if(!enabled||preserve)rolloverInput.checked=false;else if(!rolloverTouched&&!existing)rolloverInput.checked=true;};
  lateInput.addEventListener('input',updateRoutineOptions);intervalInput.addEventListener('input',updateRoutineOptions);keepInput.addEventListener('change',updateRoutineOptions);rolloverInput.addEventListener('change',()=>{rolloverTouched=true});updateRoutineOptions();
  form.onsubmit=async e=>{e.preventDefault();try{const d=Object.fromEntries(new FormData(form));d.interval_days=Number(d.interval_days);d.routine_late_time=d.routine_late_time.trim()||null;d.keep_schedule_on_late=keepInput.checked?1:0;d.routine_rollover_after_late=d.routine_late_time&&rolloverInput.checked&&!keepInput.checked?1:0;d.ha_action_type=d.ha_action_type||'none';d.ha_entity_id=(d.ha_entity_id||'').trim();d.ha_notify_telegram=d.ha_action_type!=='none'&&haNotify.checked?1:0;d.ha_notification_message=haMessage.value.trim().slice(0,500);if(d.ha_action_type==='none'&&!groupTouched)d.routine_group='personal';if(d.ha_action_type!=='none'&&!/^(scene|automation|script)\.[a-z0-9_]+$/.test(d.ha_entity_id))throw Error('Choose a valid Home Assistant scene, automation or script entity ID.');if(d.ha_action_type==='none')d.ha_entity_id='';if(!['due','completed','both'].includes(d.ha_action_timing))throw Error('Choose when the Home Assistant action should run.');if(!Number.isInteger(d.interval_days)||d.interval_days<1||d.interval_days>365)throw Error('Repeat interval must be between 1 and 365 days.');for(const field of ['routine_time','routine_late_time'])if(d[field]&&!/^(?:[01]\d|2[0-3]):[0-5]\d$/.test(d[field]))throw Error('Enter time in 24-hour HH:MM format.');if(d.routine_time&&d.routine_late_time&&d.routine_late_time<=d.routine_time)throw Error('Late reminder must be later than routine time.');const path=existing?`routines/${existing.id}`:'routines';await api(path,{method:existing?'PATCH':'POST',body:JSON.stringify({data:d})});closeModal();toast(existing?'Routine updated':'Routine saved');refresh()}catch(err){toast(err.message)}};
 }else if(type==='bill_payment'){
  const paidAt=existing?.paid_at||'';
  $('#modal-form').innerHTML=`<p class="muted">Correct the payment record for <b>${esc(existing?.name||'this bill')}</b>. The amount is optional; changing this does not create another payment or alter the due date.</p><label>Amount paid (MAD · optional)<input name="amount_mad" type="number" min="0" step="0.01" value="${existing?.amount_mad==null?'':Number(existing.amount_mad)>0?Number(existing.amount_mad):''}"></label><label>Payment date and time<input name="paid_at" type="text" inputmode="numeric" autocomplete="off" placeholder="DD/MM/YY HH:MM" required value="${esc(displayDateTimeInput(paidAt))}"></label><button class="primary">Save payment record</button>`;
  $('#modal-form').onsubmit=async e=>{e.preventDefault();try{const d=Object.fromEntries(new FormData(e.target));const paid_at=parseDateTimeInput(d.paid_at);if(!paid_at)throw Error('Enter when the payment was made.');const data={paid_at};if(d.amount_mad.trim()!==''){const amount=Number(d.amount_mad);if(!Number.isFinite(amount)||amount<0)throw Error('Enter a valid non-negative payment amount.');data.amount_mad=amount;}await api(`bills/${existing.id}`,{method:'PATCH',body:JSON.stringify({data})});closeModal();toast('Payment record updated');refresh();if($('#finance')?.classList.contains('active'))loadFinance()}catch(err){toast(err.message)}};
 }else{
  $('#modal-form').innerHTML=c.fields.map(([n,l,t,req])=>{const v=existing?.[n]??(n==='interval_days'?'7':n==='routine_time'?'10:00':n==='routine_late_time'?'':n==='due_date'||n==='expiry_date'?today:'');if(t==='checkbox')return `<label class="form-checkbox"><input type="checkbox" name="${n}" ${Number(v??1)===1?'checked':''}><span>${l}</span></label>`;if(t==='textarea')return `<label>${l}<textarea name="${n}">${esc(v)}</textarea></label>`;if(t==='select')return `<label>${l}<select name="${n}">${req.map(x=>`<option ${String(v)===x?'selected':''}>${x}</option>`).join('')}</select></label>`;const inputType=(t==='date'||t==='datetime-local'||t==='time24')?'text':t;const value=t==='date'?(v?displayDateInput(v):''):t==='datetime-local'?displayDateTimeInput(v):v;const dateAttrs=t==='date'?'inputmode="numeric" placeholder="DD/MM/YY" autocomplete="off"':t==='datetime-local'?'placeholder="DD/MM/YY HH:MM" autocomplete="off"':t==='time24'?(n==='routine_late_time'?'inputmode="numeric" placeholder="Optional · leave blank to disable" maxlength="5" pattern="(?:[01][0-9]|2[0-3]):[0-5][0-9]" autocomplete="off"':'inputmode="numeric" placeholder="HH:MM (00:00–23:59)" maxlength="5" pattern="(?:[01][0-9]|2[0-3]):[0-5][0-9]" autocomplete="off"'):'';return `<label>${l}<input name="${n}" type="${inputType}" ${dateAttrs} ${req===true?'required':''} ${n==='interval_days'?'min="1" step="1"':''} ${n==='amount_mad'?'step="0.01" min="0"':''} value="${esc(value)}"></label>`}).join('')+'<button class="primary">'+(existing?'Save changes':'Save')+'</button>';
  $('#modal-form').onsubmit=async e=>{e.preventDefault();try{let d=Object.fromEntries(new FormData(e.target));for(const [n,l,t] of c.fields){if(t==='date'&&d[n])d[n]=parseDateInput(d[n]);if(t==='datetime-local'&&d[n])d[n]=parseDateTimeInput(d[n])}for(let k of ['amount_mad','reminder_days','interval_days'])if(d[k]!==undefined&&d[k]!=='')d[k]=Number(d[k]);if(type==='bill'&&d.amount_mad==='')d.amount_mad=null;if(type==='bill')d.show_in_finance=e.target.elements.show_in_finance.checked?1:0;for(const field of ['routine_time','routine_late_time'])if(d[field]&&!/^(?:[01]\d|2[0-3]):[0-5]\d$/.test(d[field]))throw Error('Enter time in 24-hour HH:MM format, from 00:00 to 23:59.');if(type==='routine'&&d.routine_time&&d.routine_late_time&&d.routine_late_time<=d.routine_time)throw Error('Late reminder time must be later than the routine time.');const path=type==='routine_record'?`routines/${existing.id}/last-record`:existing?`${c.resource}/${existing.id}`:c.resource;await api(path,{method:existing?'PATCH':'POST',body:JSON.stringify({data:d})});closeModal();toast(existing?'Changes saved':'Saved successfully');refresh();if(type==='bill'&&$('#finance')?.classList.contains('active'))loadFinance()}catch(err){toast(err.message)}}
 }
 $('#modal').classList.remove('hidden');
}
function closeModal(){if($('#modal').dataset.lockBackdrop==='true')delete $('#modal').dataset.lockBackdrop;$('#modal').classList.add('hidden')}
$('#modal-close').onclick=closeModal;$('#modal').onclick=e=>{if(e.target.id==='modal'){e.preventDefault();e.stopPropagation()}};
document.addEventListener('keydown',e=>{if(e.key==='Escape'&&$('#modal').dataset.lockBackdrop==='true'){e.preventDefault();e.stopPropagation()}});
function bindForm(id,resource,transform=x=>x){$(id).addEventListener('submit',async e=>{e.preventDefault();try{let d=Object.fromEntries(new FormData(e.target));for(const [k,v] of Object.entries(d))if(['date','due_date','expiry_date','last_done','next_due'].includes(k)&&v)d[k]=parseDateInput(v);d=transform(d);await api(resource,{method:'POST',body:JSON.stringify({data:d})});e.target.reset();e.target.querySelectorAll('.date-entry').forEach(x=>x.value=displayDateInput(today));const successMessage=resource==='treadmill'?'Treadmill session saved':resource==='weights'?'Weight saved':'Saved successfully';toast(successMessage);refresh()}catch(err){toast(err.message)}})}
bindForm('#plan-form','workout_plan');bindForm('#weight-form','weights',d=>{const kg=Number(String(d.kg).replace(',','.'));if(!Number.isFinite(kg)||kg<=0)throw Error('Enter a valid weight.');return {...d,kg}});bindForm('#treadmill-form','treadmill',d=>({date:d.date,duration_min:Number(d.duration_min)}));bindForm('#workout-form','workouts',d=>({name:d.name,date:d.date,notes:d.notes}));

function mealIntensityMarkup(value,compact=false){
 const hasValue=value!==null&&value!==undefined&&String(value).trim()!==''&&Number.isFinite(Number(value));
 if(!hasValue){return `<div class="meal-intensity is-unrated ${compact?'is-compact':''}"><div class="meal-intensity-head"><span>Kcal not set</span><b>Unrated</b></div><div class="meal-intensity-track" aria-hidden="true"><i style="width:0%"></i></div></div>`}
 const kcal=Math.max(0,Math.round(Number(value)));
 const band=kcal<=Number(appSettings.meal_intensity_light_max_kcal)?'light':kcal<=Number(appSettings.meal_intensity_medium_max_kcal)?'medium':'high';
 const label=band==='light'?'Light':band==='medium'?'Medium':'High';
 const percent=Math.max(kcal>0?3:0,Math.min(100,kcal/1000*100));
 return `<div class="meal-intensity ${band} ${compact?'is-compact':''}" aria-label="${kcal} kilocalories per plate, ${label.toLowerCase()} calorie intensity"><div class="meal-intensity-head"><span>${kcal.toLocaleString('en-GB')} kcal / plate</span><b>${label}</b></div><div class="meal-intensity-track" role="meter" aria-label="Meal calorie intensity" aria-valuemin="0" aria-valuemax="1000" aria-valuenow="${Math.min(1000,kcal)}"><i style="width:${percent}%"></i></div></div>`;
}
function renderMealWeek(start,weekLabel,meals,recipes,skips){
 const end=addDaysISO(start,6),days=Array.from({length:7},(_,i)=>addDaysISO(start,i));
 const weekMeals=meals.filter(m=>m.plan_date>=start&&m.plan_date<=end);
 const eaten=weekMeals.filter(m=>m.status==='eaten').length,pending=weekMeals.filter(m=>m.status==='pending').length;
 const knownKcal=weekMeals.filter(m=>m.status==='pending').reduce((sum,m)=>sum+(m.calories_kcal==null?0:Number(m.calories_kcal)||0),0);
 const weekSummary=`${pending} planned · ${eaten} eaten${knownKcal?` · ${knownKcal.toLocaleString('en-GB')} kcal scheduled`:''}`;
 const dayCards=days.map(day=>{
  const meal=meals.find(x=>x.plan_date===day),skipped=skips.has(day),isPast=day<today,weekday=new Date(day+'T12:00:00').getDay();
  const title=longDateLabel(day),isToday=day===today;
  const state=meal?.status==='eaten'?'<span class="weekly-state is-eaten">✓ Eaten</span>':meal?'<span class="weekly-state is-pending">Planned</span>':skipped?'<span class="weekly-state is-skipped">Day off</span>':'<span class="weekly-state is-empty">Not planned</span>';
  const name=meal?esc(meal.recipe_name||'Meal'):skipped?'No meal planned':'Choose what to eat';
  const meta=meal?`${meal.meal_source==='outside'?'🍴 Outside':'🏠 Home'}`:skipped?'You chose to keep this day free':'No plate assigned yet';
  const intensity=meal?mealIntensityMarkup(meal.calories_kcal,true):'';
  let controls='';
  if(!isPast&&meal?.status!=='eaten'){
   const options=recipes.filter(r=>recipeCanBeAssignedForDay(r,day,meals));
   const optionHtml=options.map(r=>{
    const current=meal&&Number(meal.recipe_id)===Number(r.id);
    const reserved=meals.filter(m=>m.status==='pending'&&Number(m.recipe_id)===Number(r.id)&&m.plan_date>=today&&m.plan_date!==day).length;
    const free=Math.max(0,Number(r.plates_ready||0)-reserved);
    const stockText=r.meal_source==='outside'?'Outside':free>0?`${free} free`:'move later reservation';
    return `<option value="${Number(r.id)}" ${current?'selected':''}>${esc(r.name)} · ${stockText}</option>`;
   }).join('');
   const selector=options.length?`<div class="weekly-meal-editor"><label class="sr-only" for="weekly-meal-${day}">Select meal for ${esc(title)}</label><select id="weekly-meal-${day}" data-week-meal-select="${day}"><option value="">Choose a meal…</option>${optionHtml}</select><button type="button" class="mini-btn weekly-save-btn" data-week-assign="${day}">${meal?'Change':'Add meal'}</button></div>`:`<small class="weekly-no-options">No eligible meals. Add an option or update Home stock.</small>`;
   const skipButton=skipped?`<button type="button" class="mini-btn" data-week-restore="${day}">Restore day</button>`:`<button type="button" class="mini-btn weekly-skip-btn" data-week-skip="${day}">Skip day</button>`;
   controls=`<div class="weekly-meal-controls">${selector}${skipButton}</div>`;
  }
  return `<article class="weekly-day-card ${isToday?'is-today':''} ${isPast?'is-past':''} ${skipped?'is-day-off':''}"><div class="weekly-day-top"><b>${esc(title)}</b>${isToday?'<span class="weekly-today-label">Today</span>':''}</div><div class="weekly-day-content"><div class="weekly-meal-name">${name}</div><div class="weekly-meal-meta">${esc(meta)}</div>${intensity}</div><div class="weekly-day-bottom">${state}${controls}</div></article>`;
 }).join('');
 return `<section class="meal-week-block" aria-label="${weekLabel}"><div class="meal-week-heading"><div><h4>${weekLabel}</h4><p>${formatDate(start)} – ${formatDate(end)}</p></div><span class="meal-week-count">${weekSummary}</span></div><div class="weekly-meal-grid">${dayCards}</div></section>`;
}
function recipeCard(r){
 const ingredients=Array.isArray(r.ingredients)?r.ingredients:[];
 const kcal=mealIntensityMarkup(r.calories_kcal);
 const interval=Math.max(1,Number(r.eating_interval_days||1));
 const next=(cache.daily_meals||[]).filter(m=>Number(m.recipe_id)===Number(r.id)&&m.status==='pending'&&m.plan_date>=today).sort((a,b)=>a.plan_date.localeCompare(b.plan_date))[0];
 const home=r.meal_source!=='outside';
 const stock=Math.max(0,Number(r.plates_ready||0));
 const reminder=(cache.meal_cook_reminders||[]).find(x=>Number(x.recipe_id)===Number(r.id)&&x.status==='open');
 const excluded=(r.excluded_weekdays||[]).map(x=>WEEKDAY_LABELS[Number(x)]).filter(Boolean);
 const excludedLine=excluded.length?`<div class="meal-excluded-days">Not scheduled: ${excluded.map(esc).join(', ')}</div>`:'';
 const reminderPreference=home?`<div class="meal-reminder-state ${Number(r.remind_when_empty||0)===1?'enabled':'disabled'}"><span class="meal-reminder-dot"></span>${Number(r.remind_when_empty||0)===1?'Empty-stock reminders enabled':'No empty-stock reminders'}</div>`:'';
 const stockControl=home?`<div class="meal-stock-control"><div><small>Ready plates now</small><b>${stock}</b></div><label class="sr-only" for="meal-stock-${r.id}">Ready plates</label><input id="meal-stock-${r.id}" type="number" min="0" max="1000" step="1" value="${stock}" data-stock-input="${r.id}"><button class="mini-btn" data-stock-save="${r.id}">Update</button></div>`:`<div class="meal-outside-note">No kitchen stock tracking · eating outside</div>`;
 return `<article class="recipe-card ${home?'home-meal-card':'outside-meal-card'}"><div class="recipe-card-top"><span class="meal-routine-badge">${home?'🏠 Home':'🍴 Outside'} · Every ${interval} day${interval===1?'':'s'}</span><span class="recipe-plates">${home?`${stock} ready`:'No stock limit'}</span></div><div class="recipe-card-heading"><h3>${esc(r.name)}</h3></div>${kcal}${stockControl}${reminderPreference}${excludedLine}<div class="recipe-ingredients"><b>Ingredients</b><div class="ingredient-chip-list">${ingredients.map(x=>`<span class="ingredient-chip">${esc(x)}</span>`).join('')||'<span class="muted">No ingredients saved</span>'}</div></div><div class="recipe-next-line">${reminder?`<span class="recipe-next-dot"></span><b>Cooking needed · ${formatDate(reminder.due_date)}</b>`:next?`<span class="recipe-next-dot"></span>Next plate · <b>${formatDate(next.plan_date)}</b>`:'<span class="recipe-next-dot muted-dot"></span>No plate currently scheduled'}</div><div class="recipe-card-actions"><button class="mini-btn" data-edit-recipe="${r.id}">Edit meal</button><button class="mini-btn danger" data-delete-recipe="${r.id}">Delete meal</button></div></article>`;
}
function renderMeals(){
 const recipes=cache.recipes||[];
 const home=recipes.filter(r=>r.meal_source!=='outside'), outside=recipes.filter(r=>r.meal_source==='outside');
 const ready=home.reduce((a,r)=>a+Math.max(0,Number(r.plates_ready||0)),0);
 const filtered=mealFilter==='all'?recipes:recipes.filter(r=>(r.meal_source||'home')===mealFilter);
 $('#meal-option-count').textContent=`${recipes.length} saved option${recipes.length===1?'':'s'}`;
 const shoppingLeft=(cache.shopping_items||[]).filter(x=>!Number(x.checked)).length;
 const outsideWeekStatus=cache.outside_meal_week||{outside_plates_this_week:0,outside_plates_limit:1};
 $('#meal-overview-strip').innerHTML=`<div class="meal-overview-stat"><span>Saved options</span><b>${recipes.length}</b></div><div class="meal-overview-stat"><span>Home plates ready</span><b>${ready}</b></div><div class="meal-overview-stat" title="Counts pending and eaten plates. Automatic scheduling allows one Outside plate per Monday–Sunday week; manual choices are allowed."><span>🍴 Outside this week</span><b>${Number(outsideWeekStatus.outside_plates_this_week||0)} / 1</b></div><div class="meal-overview-stat"><span>🛒 Shopping list items left to buy</span><b>${shoppingLeft}</b></div>`;
 $$('#meal-source-tabs [data-meal-filter]').forEach(b=>{const active=b.dataset.mealFilter===mealFilter;b.classList.toggle('active',active);b.setAttribute('aria-selected',String(active));b.textContent=b.dataset.mealFilter==='all'?`All options (${recipes.length})`:b.dataset.mealFilter==='home'?'🏠 Home meals':'🍴 Outside options'});
 const emptyText=mealFilter==='home'?['🏠','No home meals yet','Add meals you cook at home. They stay visible even when no plates are ready.','＋ Add home meal']:mealFilter==='outside'?['🍴','No outside meal options yet','Add dishes you can choose when you eat outside.','＋ Add outside option']:['🍽️','Your meal options will appear here','Add a home meal or an outside option. Saved options remain available even when home stock is zero.','＋ Add meal'];
 $('#meal-recipe-list').innerHTML=filtered.map(recipeCard).join('')||`<div class="meal-empty-state"><div class="meal-empty-icon">${emptyText[0]}</div><h3>${emptyText[1]}</h3><p>${emptyText[2]}</p><button class="primary" id="empty-add-meal" data-default-meal-source="${mealFilter==='outside'?'outside':'home'}">${emptyText[3]}</button></div>`;
 renderTodayMeal();
 renderWeeklyMealPlan();
}
function renderWeeklyMealPlan(){
 const host=$('#weekly-meal-plan');if(!host)return;
 const start=weekStartISO(today),nextStart=addDaysISO(start,7),end=addDaysISO(start,13);
 const range=$('#meal-week-range');if(range)range.textContent=`${formatDate(start)} – ${formatDate(end)}`;
 const meals=cache.daily_meals||[],recipes=cache.recipes||[],skips=new Set((cache.meal_schedule_skips||[]).map(x=>x.plan_date));
 const allDays=Array.from({length:14},(_,i)=>addDaysISO(start,i));
 const upcomingDays=allDays.filter(day=>day>=today);
 const planned=upcomingDays.filter(day=>meals.some(m=>m.plan_date===day&&m.status==='pending')).length;
 const eaten=upcomingDays.filter(day=>meals.some(m=>m.plan_date===day&&m.status==='eaten')).length;
 const free=upcomingDays.filter(day=>skips.has(day)).length;
 const open=upcomingDays.filter(day=>!meals.some(m=>m.plan_date===day)&&!skips.has(day)).length;
 const summary=$('#weekly-meal-summary');
 if(summary)summary.innerHTML=`<div><b>${planned}</b><span>upcoming plates</span></div><div><b>${eaten}</b><span>confirmed eaten</span></div><div><b>${free}</b><span>days off</span></div><div><b>${open}</b><span>open days</span></div>`;
 host.innerHTML=renderMealWeek(start,'This week',meals,recipes,skips)+renderMealWeek(nextStart,'Next week',meals,recipes,skips);
}

function renderPlannerShopping(){
 const shopping=cache.shopping_items||[];
 const open=shopping.filter(x=>!Number(x.checked)), bought=shopping.filter(x=>Number(x.checked));
 const count=shopping.length, progress=count?Math.round(bought.length/count*100):0;
 $('#meals-shopping-summary').innerHTML=`<div class="shopping-progress-copy"><b>${open.length} left to buy</b><span>${bought.length} of ${count} completed</span></div><div class="shopping-progress-track"><span style="width:${progress}%"></span></div>`;
 const row=(i)=>`<div class="shopping-row ${Number(i.checked)?'is-checked':''}"><label><input type="checkbox" data-shopping-check="${i.id}" ${Number(i.checked)?'checked':''}><span>${esc(i.name)}</span></label><button class="mini-btn shopping-delete" data-delete="shopping_items:${i.id}" aria-label="Remove ${esc(i.name)}">×</button></div>`;
 const openHtml=open.map(row).join(''), boughtHtml=bought.map(row).join('');
 $('#meals-shopping-list').innerHTML=(openHtml?`<div class="shopping-group"><div class="shopping-group-title"><span class="shopping-group-dot"></span>To buy <b>${open.length}</b></div>${openHtml}</div>`:'')+(boughtHtml?`<div class="shopping-group purchased-group"><div class="shopping-group-title"><span class="shopping-group-dot bought"></span>Purchased <b>${bought.length}</b></div>${boughtHtml}</div>`:'')||`<div class="shopping-empty"><span>🛒</span><b>Your shopping list is clear</b><small>Add items here or collect ingredients from your upcoming meal routines.</small></div>`;
}
function renderTodayMeal(){
 const hosts=[$('#today-meal-card'),$('#meals-today-meal-card')].filter(Boolean);
 if(!hosts.length)return;
 const meal=(cache.daily_meals||[]).find(x=>x.plan_date===today);
 const meals=cache.daily_meals||[];
 const choices=(cache.recipes||[]).filter(r=>recipeCanBeAssignedForDay(r,today,meals));
 const pickerMarkup=`<div class="today-meal-empty"><div class="today-meal-empty-copy"><b>No plate selected for today</b><p class="muted">Choose a Home meal with ready plates or an Outside option. When all Home plates are reserved later in the plan, choosing one moves the latest automatic reservation to today; your manual choices are protected.</p></div><div class="today-meal-picker"><label>Select today's meal</label><select data-today-meal-choice aria-label="Select today's meal" ${choices.length?'':'disabled'}><option value="">${choices.length?'Choose a meal…':'No meals currently available'}</option>${choices.map(r=>{const reserved=meals.filter(m=>m.status==='pending'&&Number(m.recipe_id)===Number(r.id)&&m.plan_date>=today).length,free=Math.max(0,Number(r.plates_ready||0)-reserved),stock=r.meal_source==='outside'?'Outside':free>0?`${free} ready`:'move later reservation';return `<option value="${Number(r.id)}">${esc(r.name)} · ${stock}</option>`}).join('')}</select><button type="button" class="primary" data-select-today-meal ${choices.length?'':'disabled'}>Choose this meal</button></div>${choices.length?'':'<small class="muted">Add an Outside meal or update the stock of a Home meal in the meal options below.</small>'}</div>`;
 hosts.forEach(host=>{
  const isMealsPage=host.id==='meals-today-meal-card';
  if(!meal){
   host.innerHTML=isMealsPage?pickerMarkup:'<div class="today-meal-empty today-meal-empty-overview"><div class="today-meal-empty-copy"><b>No plate selected for today</b><p class="muted">Pick something lovely from your saved meals.</p></div><button type="button" class="secondary" data-go="meals">Choose a meal ↗</button></div>';
  }else{
   const kcal=meal.calories_kcal==null?'Calories not set':`${Number(meal.calories_kcal)} kcal per plate`;
   const eaten=meal.status==='eaten';
   const state=isMealsPage
    ? (eaten?'<span class="meal-confirmed">✓ Confirmed eaten</span>':'<span class="meal-pending">Waiting for your 22:00 Telegram check-in</span>')
    : (eaten?'<span class="meal-confirmed">✓ Enjoyed</span>':'<span class="meal-pending">Your 22:00 check-in is ready</span>');
   const actions=eaten
    ? `<span class="tag good">Done</span><button class="mini-btn" data-meal-confirm="${meal.id}" data-meal-decision="undo">Undo eaten</button>`
    : isMealsPage
     ? `<button class="mini-btn success" data-meal-confirm="${meal.id}" data-meal-decision="yes">I ate it</button><button class="mini-btn" data-meal-confirm="${meal.id}" data-meal-decision="no">Move to tomorrow</button><button class="mini-btn danger" data-remove-plate="${meal.id}" aria-label="Remove this pending plate">Remove plate</button>`
     : `<button class="mini-btn success" data-meal-confirm="${meal.id}" data-meal-decision="yes">I ate it</button><button class="mini-btn" data-meal-confirm="${meal.id}" data-meal-decision="no">Not today</button>`;
   host.innerHTML=`<div class="today-meal-main ${eaten?'is-eaten':'is-pending'} ${isMealsPage?'':'is-compact'}"><div class="today-meal-copy"><h3>${esc(meal.recipe_name||'Meal')}</h3>${mealIntensityMarkup(meal.calories_kcal,!isMealsPage)}${state}</div><div class="today-meal-actions">${actions}</div></div>`;
  }
  host.classList.toggle('has-meal',Boolean(meal));
 });
}
async function removePlate(id){
 if(!confirm('Remove this pending plate from the schedule? It will not be marked as eaten and your ready-plate stock will stay unchanged.'))return;
 try{await api(`daily_meals/${id}`,{method:'DELETE'});toast('Plate removed from the schedule');refresh()}catch(err){toast(err.message)}
}
async function deleteRecipeOption(id){
 const recipe=(cache.recipes||[]).find(r=>Number(r.id)===id);
 if(!recipe)return;
 if(!confirm(`Remove “${recipe.name}” from your meal options? Pending plates will be cancelled. Any confirmed eaten history will be kept.`))return;
 try{const result=await api(`recipes/${id}`,{method:'DELETE'});toast(result.history_preserved?'Meal option removed; eaten history kept':'Meal option deleted');refresh()}catch(err){toast(err.message)}
}

function parseMealIngredients(text){
 const list=String(text||'').split(/[\n,;]+/).map(x=>x.trim().replace(/^[-•]\s*/,'' )).filter(Boolean);
 const seen=new Set();return list.filter(x=>{const k=x.toLowerCase().replace(/\s+/g,' ');if(seen.has(k))return false;seen.add(k);return true;});
}
function openRecipeModal(existing=null,defaultSource='home'){
 $('#modal').dataset.lockBackdrop='true';
 const form=$('#modal-form');$('#modal-title').textContent=existing?'Edit meal':'Add a meal';
 const ingredients=Array.isArray(existing?.ingredients)?existing.ingredients.join('\n'):'';
 const source=existing?.meal_source||defaultSource||'home';
 const excludedDays=new Set((existing?.excluded_weekdays||[]).map(Number));
 const weekdayFields=WEEKDAY_LABELS.map((name,index)=>`<label class="weekday-exclude-option"><input type="checkbox" name="excluded_weekdays" value="${index}" ${excludedDays.has(index)?'checked':''}><span>${name}</span></label>`).join('');
 form.innerHTML=`<label>Meal type<select name="meal_source"><option value="home" ${source==='home'?'selected':''}>Home meal</option><option value="outside" ${source==='outside'?'selected':''}>Outside meal</option></select></label><label>Meal name<input name="name" required maxlength="160" value="${esc(existing?.name||'')}" placeholder="e.g. Chicken tagine"></label><label class="meal-kcal-field"><span>Kcal per plate</span><input name="calories_kcal" type="number" min="0" max="10000" step="1" value="${existing?.calories_kcal??''}" placeholder="e.g. 650"></label><div class="two-field"><label>Eat every (days)<input name="eating_interval_days" type="number" min="1" max="90" step="1" required value="${Number(existing?.eating_interval_days||1)}"><small class="muted">Choosing this meal again restarts its repeat interval from that day.</small></label><label class="home-stock-field">Plates ready now<input name="plates_ready" type="number" min="0" max="1000" step="1" value="${Number(existing?.plates_ready??existing?.batch_plates??1)}"></label></div><fieldset class="meal-empty-reminder-field home-reminder-field"><label class="meal-empty-reminder-option"><input type="checkbox" name="remind_when_empty" ${Number(existing?.remind_when_empty||0)===1?'checked':''}><span><b>Remind me when this meal has zero ready plates</b><small>Optional and off by default. Mikasa will only remind you to prepare this meal when its home stock is empty.</small></span></label></fieldset><fieldset class="weekday-exclude-field"><legend>Don't schedule this meal on</legend><p>Use this for restaurants that close on certain days, such as Sunday.</p><div class="weekday-exclude-grid">${weekdayFields}</div></fieldset><label class="meal-ingredients-field"><span>Ingredients · one item per line</span><textarea name="ingredients" rows="5" placeholder="Chicken\nOnions\nTomatoes\nOlive oil">${esc(ingredients)}</textarea></label><button class="primary">${existing?'Save changes':'Save meal'}</button>`;
 const sourceSelect=form.elements.meal_source,stockField=form.querySelector('.home-stock-field'),reminderField=form.querySelector('.home-reminder-field'),ingredientsInput=form.elements.ingredients,ingredientsLabel=form.querySelector('.meal-ingredients-field span'),kcalLabel=form.querySelector('.meal-kcal-field span');
 const syncSource=()=>{const outside=sourceSelect.value==='outside';stockField.hidden=outside;reminderField.hidden=outside;ingredientsInput.required=!outside;ingredientsLabel.textContent=outside?'Ingredients (optional) · one item per line':'Ingredients · one item per line';kcalLabel.textContent=outside?'Kcal per plate (optional)':'Kcal per plate'};sourceSelect.addEventListener('change',syncSource);syncSource();
 form.onsubmit=async e=>{e.preventDefault();try{const f=new FormData(form);const names=parseMealIngredients(f.get('ingredients'));const outside=sourceSelect.value==='outside';if(!outside&&!names.length)throw Error('Add at least one ingredient for a Home meal.');const rawKcal=String(f.get('calories_kcal')||'').trim();const payload={name:String(f.get('name')||'').trim(),meal_source:String(f.get('meal_source')),calories_kcal:rawKcal?Number(rawKcal):null,eating_interval_days:Number(f.get('eating_interval_days')),plates_ready:sourceSelect.value==='home'?Number(f.get('plates_ready')):0,batch_plates:sourceSelect.value==='home'?Math.max(1,Number(f.get('plates_ready'))):1,ingredients_json:JSON.stringify(names),excluded_weekdays_json:JSON.stringify(f.getAll('excluded_weekdays').map(Number)),remind_when_empty:!outside&&f.get('remind_when_empty')==='on'};if(!payload.name)throw Error('Meal name is required.');if(!Number.isInteger(payload.eating_interval_days)||payload.eating_interval_days<1||payload.eating_interval_days>90)throw Error('Eating interval must be between 1 and 90 days.');if(sourceSelect.value==='home'&&(!Number.isInteger(payload.plates_ready)||payload.plates_ready<0||payload.plates_ready>1000))throw Error('Ready plates must be a whole number from 0 to 1000.');if(payload.calories_kcal!==null&&(!Number.isFinite(payload.calories_kcal)||payload.calories_kcal<0||payload.calories_kcal>10000))throw Error('Enter valid kcal per plate.');await api(existing?`recipes/${existing.id}`:'recipes',{method:existing?'PATCH':'POST',body:JSON.stringify({data:payload})});closeModal();toast(existing?'Meal updated':'Meal saved');refresh()}catch(err){toast(err.message)}};
 $('#modal').classList.remove('hidden');
}
$('#add-recipe-btn').addEventListener('click',()=>openRecipeModal());
$('#meal-source-tabs').addEventListener('click',e=>{const b=e.target.closest('[data-meal-filter]');if(!b)return;mealFilter=b.dataset.mealFilter;renderMeals()});
document.addEventListener('click',e=>{const emptyBtn=e.target.closest('#empty-add-meal');if(emptyBtn)openRecipeModal(null,emptyBtn.dataset.defaultMealSource||'home')});
async function buildShoppingList(){try{const future=(cache.daily_meals||[]).filter(x=>x.plan_date>=today).map(x=>x.plan_date).sort();if(!future.length)throw Error('No upcoming meal ingredients are available yet.');const data=await api('meals/shopping-list',{method:'POST',body:JSON.stringify({data:{start_date:today,end_date:future[future.length-1]}})});toast(`${data.new_items} item(s) added to shopping list`);refresh()}catch(err){toast(err.message)}}
$('#meals-shopping-from-plan').addEventListener('click',buildShoppingList);
document.addEventListener('click',async e=>{const btn=e.target.closest('[data-stock-save]');if(!btn)return;const id=Number(btn.dataset.stockSave),input=document.querySelector(`[data-stock-input="${id}"]`);const qty=Number(input?.value);if(!Number.isInteger(qty)||qty<0||qty>1000){toast('Enter a whole number from 0 to 1000.');return}try{await api(`recipes/${id}/stock`,{method:'POST',body:JSON.stringify({data:{plates_ready:qty}})});toast('Ready plates updated');refresh()}catch(err){toast(err.message)}});
$('#meals-shopping-add-form').addEventListener('submit',async e=>{e.preventDefault();try{const f=new FormData(e.target);await api('shopping_items',{method:'POST',body:JSON.stringify({data:{name:f.get('name'),source:'manual'}})});e.target.reset();toast('Item added');refresh()}catch(err){toast(err.message)}});
$('#meals-shopping-list').addEventListener('change',async e=>{const input=e.target.closest('[data-shopping-check]');if(!input)return;try{await api(`shopping_items/${input.dataset.shoppingCheck}`,{method:'PATCH',body:JSON.stringify({data:{checked:input.checked?1:0}})});refresh()}catch(err){toast(err.message)}});
$('#clear-bought-items').addEventListener('click',async()=>{const bought=(cache.shopping_items||[]).filter(i=>Number(i.checked));if(!bought.length){toast('No purchased items to clear');return}if(!confirm(`Remove ${bought.length} purchased item(s) from the list?`))return;try{await Promise.all(bought.map(i=>api(`shopping_items/${i.id}`,{method:'DELETE'})));toast('Purchased items cleared');refresh()}catch(err){toast(err.message)}});
async function confirmMeal(id,decision){
 if(decision==='undo'&&!confirm('Undo the eaten confirmation? The plate will return to pending and Home-meal stock will be restored.'))return;
 try{const result=await api(`daily-meals/${id}/confirm`,{method:'POST',body:JSON.stringify({data:{decision}})});if(result.outside_warning){showMikasaWidgetReply(result.outside_warning);toast('Mikasa has a message about your Outside meal')}else toast(decision==='yes'?'Plate confirmed':decision==='undo'?'Eaten confirmation undone · plate restored':'Plate and following days moved');refresh()}catch(err){toast(err.message)}
}
document.addEventListener('click',async e=>{
 const resetWeek=e.target.closest('[data-reset-week-plan]');
 if(resetWeek){if(!confirm('Generate a fresh upcoming plan from tomorrow? This replaces pending future plates and clears future day-off markers. Today’s plate, past history and confirmed eaten plates stay; overdue plates are rolled forward normally.'))return;resetWeek.disabled=true;try{const result=await api('daily-meals/reset-week',{method:'POST',body:JSON.stringify({data:{}})});toast(`Upcoming plan refreshed · ${result.created} new plate(s)`);await refresh()}catch(err){toast(err.message)}finally{resetWeek.disabled=false}return}
 const weekAssign=e.target.closest('[data-week-assign]');
 if(weekAssign){const day=weekAssign.dataset.weekAssign,select=document.querySelector(`[data-week-meal-select="${day}"]`),recipeId=Number(select?.value),recipe=(cache.recipes||[]).find(r=>Number(r.id)===recipeId);if(!recipeId){toast('Choose a meal for this day first.');return}const movable=recipe?movableHomeReservation(recipe,day):null;if(movable&&!confirm(`A plate of ${recipe.name} is currently reserved for ${formatDate(movable.plan_date)}. Move that automatic reservation to ${formatDate(day)}?`))return;weekAssign.disabled=true;try{const result=await api('daily-meals/assign',{method:'POST',body:JSON.stringify({data:{plan_date:day,recipe_id:recipeId}})});const repeat=result.next_planned_date?` · next repeat ${formatDate(result.next_planned_date)}`:'';toast((result.reallocated_from?`Meal saved · moved reservation from ${formatDate(result.reallocated_from)}`:`Meal saved for ${formatDate(day)}`)+repeat);await refresh()}catch(err){toast(err.message)}finally{weekAssign.disabled=false}return}
 const weekSkip=e.target.closest('[data-week-skip]');
 if(weekSkip){const day=weekSkip.dataset.weekSkip,meal=(cache.daily_meals||[]).find(x=>x.plan_date===day);if(!confirm(meal?`Cancel the pending ${meal.recipe_name} plate for ${formatDate(day)} and leave this day free? Ready-plate stock will not be consumed.`:`Leave ${formatDate(day)} free of a meal?`))return;weekSkip.disabled=true;try{await api('daily-meals/assign',{method:'POST',body:JSON.stringify({data:{plan_date:day,recipe_id:null}})});toast('Day left free');await refresh()}catch(err){toast(err.message)}finally{weekSkip.disabled=false}return}
 const weekRestore=e.target.closest('[data-week-restore]');
 if(weekRestore){const day=weekRestore.dataset.weekRestore;weekRestore.disabled=true;try{await api('daily-meals/restore',{method:'POST',body:JSON.stringify({data:{plan_date:day}})});toast('Day restored to automatic planning');await refresh()}catch(err){toast(err.message)}finally{weekRestore.disabled=false}return}
 const choose=e.target.closest('[data-select-today-meal]');if(choose){const host=choose.closest('.today-meal-card'),select=host?.querySelector('[data-today-meal-choice]'),recipeId=Number(select?.value),recipe=(cache.recipes||[]).find(r=>Number(r.id)===recipeId);if(!recipeId){toast('Choose a meal first.');return}const movable=recipe?movableHomeReservation(recipe,today):null;if(movable&&!confirm(`A plate of ${recipe.name} is currently reserved for ${formatDate(movable.plan_date)}. Use it today and move that reservation?`))return;choose.disabled=true;try{const result=await api('daily-meals/select',{method:'POST',body:JSON.stringify({data:{recipe_id:recipeId,plan_date:today}})});const repeat=result.next_planned_date?` · next repeat ${formatDate(result.next_planned_date)}`:'';toast((result.reallocated_from?`Today's plate selected · moved a reservation from ${formatDate(result.reallocated_from)}`:`Today's plate selected · ${result.name}`)+repeat);await refresh()}catch(err){toast(err.message)}finally{choose.disabled=false}return}
 const edit=e.target.closest('[data-edit-recipe]');if(edit){const recipe=(cache.recipes||[]).find(r=>r.id===Number(edit.dataset.editRecipe));if(recipe)openRecipeModal(recipe)}const mealConfirmBtn=e.target.closest('[data-meal-confirm]');if(mealConfirmBtn)confirmMeal(Number(mealConfirmBtn.dataset.mealConfirm),mealConfirmBtn.dataset.mealDecision);const remove=e.target.closest('[data-remove-plate]');if(remove)removePlate(Number(remove.dataset.removePlate))
});
function syncMikasaPreferenceControls(){
 const morning=!!$('#mikasa-morning-enabled')?.checked;
 const playful=!!$('#mikasa-playful-enabled')?.checked;
 const morningOptions=$('#mikasa-morning-options'),playfulOptions=$('#mikasa-playful-options');
 if(morningOptions)morningOptions.classList.toggle('is-disabled',!morning);
 if(playfulOptions)playfulOptions.classList.toggle('is-disabled',!playful);
 $('#mikasa-morning-time')?.toggleAttribute('disabled',!morning);
 $('#mikasa-playful-frequency')?.toggleAttribute('disabled',!playful);
 const photoEnabled=!!$('#mikasa-photo-rotation-enabled')?.checked;
 $('#mikasa-photo-rotation-interval')?.toggleAttribute('disabled',!photoEnabled);
}
async function loadMikasaPreferences(){
 const status=$('#mikasa-settings-status');
 try{
  const prefs=await api('telegram-settings');
  $('#mikasa-morning-enabled').checked=!!prefs.morning_report_enabled;
  $('#mikasa-morning-time').value=prefs.morning_report_time||'07:30';
  $('#mikasa-playful-enabled').checked=!!prefs.playful_messages_enabled;
  $('#mikasa-playful-frequency').value=prefs.playful_frequency||'few';
  $('#mikasa-photo-rotation-enabled').checked=!!prefs.mikasa_photo_rotation_enabled;
  $('#mikasa-photo-rotation-interval').value=prefs.mikasa_photo_rotation_interval||'weekly';
  syncMikasaPreferenceControls();
  loadMikasaUpdateStatus();
  if(status)status.textContent=prefs.telegram_configured?`Telegram connected · ${prefs.timezone||'Local time'}`:'Save your preferences here. Telegram messages start after you configure the token and chat ID in the Home Assistant add-on options.';
 }catch(error){if(status)status.textContent=`Could not load Telegram settings: ${error.message}`}
}
$('#mikasa-morning-enabled')?.addEventListener('change',syncMikasaPreferenceControls);
$('#mikasa-playful-enabled')?.addEventListener('change',syncMikasaPreferenceControls);
$('#mikasa-photo-rotation-enabled')?.addEventListener('change',syncMikasaPreferenceControls);
$('#mikasa-settings-save')?.addEventListener('click',async()=>{
 const button=$('#mikasa-settings-save'),status=$('#mikasa-settings-status');
 button.disabled=true;button.textContent='Saving…';
 try{
  const result=await api('telegram-settings',{method:'POST',body:JSON.stringify({data:{
   morning_report_enabled:$('#mikasa-morning-enabled').checked,
   morning_report_time:$('#mikasa-morning-time').value||'07:30',
   playful_messages_enabled:$('#mikasa-playful-enabled').checked,
   playful_frequency:$('#mikasa-playful-frequency').value||'few',
   mikasa_photo_rotation_enabled:$('#mikasa-photo-rotation-enabled').checked,
   mikasa_photo_rotation_interval:$('#mikasa-photo-rotation-interval').value||'weekly'
  }})});
  if(status)status.textContent=result.telegram_configured?`Saved · Telegram connected · ${result.timezone||'Local time'}`:'Saved · Configure Telegram token and chat ID in the Home Assistant add-on options to receive messages.';
  toast('Mikasa message settings saved');
 }catch(error){if(status)status.textContent=error.message;toast(error.message)}
 finally{button.disabled=false;button.textContent='Save message settings'}
});
async function loadMikasaPhotos(){
 const host=$('#mikasa-photo-gallery'),status=$('#mikasa-photo-status');if(!host)return;
 try{
  const data=await api('mikasa/photos');
  const photos=data.photos||[];
  host.dataset.photoCount=String(data.count||0);
  const toggle=$('#mikasa-photo-gallery-toggle');
  if(toggle){const shown=!host.hidden;toggle.textContent=`${shown?'Hide':'Show'} Mikasa's pictures (${data.count||0})`;toggle.setAttribute('aria-expanded',String(shown));}
  if(status)status.textContent=`${data.count||0} photo${Number(data.count||0)===1?'':'s'} · ${data.telegram_token_configured?'Telegram connected · selections sync both places':'Telegram token not configured · photo changes are disabled'}`;
  if(!photos.length){host.innerHTML='<div class="empty">No photos cached yet. Use “Sync photos from Telegram” to import profile photos, or add a JPG from your device.</div>';return}
  host.innerHTML=photos.map(photo=>{
   const url=photo.url+'?v='+encodeURIComponent(photo.filename);
   return `<article class="mikasa-photo-item"><img src="${esc(url)}" alt="Mikasa photo ${esc(photo.filename)}" loading="lazy"><div class="mikasa-photo-meta"><b>${esc(photo.filename)}</b><small>${humanBytes(photo.size_bytes)} · ${photo.source==='telegram'?'Telegram profile':'Device upload'}${photo.is_avatar?' · Current chat avatar':''}${photo.is_active?' · Current Telegram profile':''}</small><div class="action-group"><button type="button" class="mini-btn" data-select-mikasa-photo="${esc(photo.filename)}">${photo.is_avatar&&photo.is_active?'Synced':'Set on Telegram + XROB'}</button><button type="button" class="mini-btn danger" data-delete-mikasa-photo="${esc(photo.filename)}">Delete</button></div></div>${photo.is_active?'<span class="tag good">Current</span>':''}</article>`;
  }).join('');
 }catch(error){if(status)status.textContent=`Could not load Mikasa's photo gallery: ${error.message}`}
}
$('#mikasa-photo-gallery-toggle')?.addEventListener('click',()=>{
 const host=$('#mikasa-photo-gallery'),button=$('#mikasa-photo-gallery-toggle');if(!host||!button)return;
 host.hidden=!host.hidden;
 const count=Number(host.dataset.photoCount||0);
 button.textContent=`${host.hidden?'Show':'Hide'} Mikasa's pictures (${count})`;
 button.setAttribute('aria-expanded',String(!host.hidden));
});
async function uploadMikasaPhotos(){
 const input=$('#mikasa-photo-files'),button=$('#mikasa-photo-upload'),status=$('#mikasa-photo-status');
 const files=[...(input?.files||[])];if(!files.length){if(status)status.textContent='Choose one or more JPG/JPEG pictures first.';return}
 button.disabled=true;button.textContent='Uploading…';
 let uploaded=0;const errors=[];
 try{
  for(const file of files){
   if(!/\.jpe?g$/i.test(file.name)||file.type&&file.type!=='image/jpeg'){errors.push(`${file.name}: JPG/JPEG only`);continue}
   if(file.size>10*1024*1024){errors.push(`${file.name}: larger than 10 MB`);continue}
   const url='/api/mikasa/photos/upload?filename='+encodeURIComponent(file.name);
   const response=await fetch(url,{method:'POST',headers:{'Content-Type':'image/jpeg'},body:file,cache:'no-store'});
   const result=await response.json().catch(()=>({}));
   if(!response.ok){errors.push(`${file.name}: ${result.detail||'upload failed'}`);continue}
   uploaded++;
  }
  if(input)input.value='';
  if(status)status.textContent=errors.length?`Uploaded ${uploaded}. ${errors.join(' · ')}`:`Uploaded ${uploaded} photo${uploaded===1?'':'s'}. Select one below to update Telegram and XROB together.`;
  if(uploaded)toast(`${uploaded} Mikasa photo${uploaded===1?'':'s'} uploaded`);
  await loadMikasaPhotos();
 }catch(error){if(status)status.textContent=`Photo upload failed: ${error.message}`;toast(error.message)}
 finally{button.disabled=false;button.textContent='Upload selected photos'}
}
async function deleteMikasaPhoto(filename){
 if(!confirm(`Remove ${filename} from Mikasa's gallery?`))return;
 try{await api('mikasa/photos/'+encodeURIComponent(filename),{method:'DELETE'});toast('Photo removed from Mikasa’s gallery');await loadMikasaPhotos();refreshMikasaAvatarImages()}
 catch(error){toast(error.message)}
}
$('#mikasa-photo-upload')?.addEventListener('click',uploadMikasaPhotos);
$('#mikasa-photo-gallery')?.addEventListener('click',async event=>{
 const select=event.target.closest('[data-select-mikasa-photo]');
 const remove=event.target.closest('[data-delete-mikasa-photo]');
 try{
  if(select){select.disabled=true;const status=$('#mikasa-photo-status');if(status)status.textContent='Updating Telegram profile and XROB avatar…';const result=await api('mikasa/photos/select',{method:'POST',body:JSON.stringify({data:{filename:select.dataset.selectMikasaPhoto}})});refreshMikasaAvatarImages();await loadMikasaPhotos();if(status)status.textContent=`Synchronized ${result.filename} · Telegram and website now use the same picture.`;toast('Mikasa photo synchronized with Telegram and XROB')}
  else if(remove)await deleteMikasaPhoto(remove.dataset.deleteMikasaPhoto);
 }catch(error){toast(error.message)}
});
async function syncMikasaTelegramPhotos(){
 const button=$('#mikasa-photo-sync-telegram'),status=$('#mikasa-photo-status');if(!button)return;
 button.disabled=true;button.textContent='Syncing…';
 try{const data=await api('mikasa/photos/sync-telegram',{method:'POST',body:JSON.stringify({data:{}})});if(status)status.textContent=data.message||`Imported ${data.synced||0} Telegram photos.`;refreshMikasaAvatarImages();await loadMikasaPhotos();toast(data.message||'Telegram photos synced')}
 catch(error){if(status)status.textContent=error.message;toast(error.message)}
 finally{button.disabled=false;button.textContent='Sync photos from Telegram'}
}
$('#mikasa-photo-sync-telegram')?.addEventListener('click',syncMikasaTelegramPhotos);

async function loadMikasaUpdateStatus(){
 const status=$('#mikasa-update-status');if(!status)return;
 try{
  const data=await api('mikasa/update-status');
  const last=data.last_checked?` · Checked ${String(data.last_checked).replace('T',' ').slice(0,16)}`:'';
  status.textContent=`Mikasa ${data.current_version||'version unknown'} · ${data.source||'bundled file'} · GitHub: ${data.github_file||'mikasa_persona.py'}${last}${data.last_result?' · '+data.last_result:''}`;
 }catch(error){status.textContent=`Could not load Mikasa status: ${error.message}`}
}
$('#mikasa-update-check')?.addEventListener('click',async()=>{
 const button=$('#mikasa-update-check'),status=$('#mikasa-update-status');
 if(!button||button.disabled)return;
 button.disabled=true;button.textContent='Checking…';
 if(status)status.textContent='Checking GitHub and validating the single Mikasa Python file…';
 try{
  const result=await api('mikasa/update/check',{method:'POST',body:JSON.stringify({data:{}})});
  if(status)status.textContent=result.message||'Mikasa update check finished.';
  toast(result.message||'Mikasa update check finished.');
  if(result.updated){await loadMikasaChatHistory();}
 }catch(error){if(status)status.textContent=error.message;toast(error.message)}
 finally{button.disabled=false;button.textContent='Check for updates';await loadMikasaUpdateStatus()}
});

function humanBytes(value){
 const bytes=Number(value);
 if(!Number.isFinite(bytes)||bytes<0)return 'Unavailable';
 if(bytes<1024)return `${bytes} B`;
 const units=['KB','MB','GB','TB'];let size=bytes/1024,index=0;
 while(size>=1024&&index<units.length-1){size/=1024;index++}
 return `${size.toFixed(size>=100?0:1)} ${units[index]}`;
}

let mikasaStudioPromise=null;
function showMikasaTab(name){
 $$('.mikasa-tab').forEach(button=>{const active=button.dataset.mikasaTab===name;button.classList.toggle('active',active);button.setAttribute('aria-selected',String(active));button.tabIndex=active?0:-1});
 $$('[data-mikasa-panel]').forEach(panel=>{const active=panel.dataset.mikasaPanel===name;panel.hidden=!active;panel.classList.toggle('active',active)});
 if(name==='activity'){loadMikasaActivity()}
 if(name==='memory'){loadMikasaMemory()}
}
$$('.mikasa-tab').forEach(button=>button.addEventListener('click',()=>showMikasaTab(button.dataset.mikasaTab)));
$$('[data-mikasa-show-activity]').forEach(button=>button.addEventListener('click',()=>showMikasaTab('activity')));
$('.mikasa-tabs')?.addEventListener('keydown',event=>{
 if(!['ArrowLeft','ArrowRight','Home','End'].includes(event.key))return;
 event.preventDefault();const tabs=$$('.mikasa-tab');const current=tabs.indexOf(document.activeElement);let next=current;
 if(event.key==='Home')next=0;else if(event.key==='End')next=tabs.length-1;else next=(current+(event.key==='ArrowRight'?1:-1)+tabs.length)%tabs.length;
 const target=tabs[next];if(target){showMikasaTab(target.dataset.mikasaTab);target.focus()}
});
$('#mikasa-chat-refresh')?.addEventListener('click',loadMikasaChatHistory);
let mikasaActivityOffset=0;
const MIKASA_ACTIVITY_PAGE_SIZE=50;
let mikasaActivityTotal=0;
let mikasaActivityItems=[];
function renderMikasaActivity(data){
 const host=$('#mikasa-activity-list'),summary=$('#mikasa-activity-summary');if(!host)return;
 const counts=data.counts||{};
 if(summary)summary.innerHTML=[['Commands',counts.command||0],['Actions',counts.action||0],['Unmatched',counts.missed||0]].map(([label,value])=>`<div class="mikasa-activity-stat"><span>${label}</span><b>${Number(value).toLocaleString('en-GB')}</b></div>`).join('');
 mikasaActivityItems=data.items||[];mikasaActivityTotal=Number(data.total||0);
 const tag=$('#mikasa-activity-total');if(tag)tag.textContent=`${mikasaActivityTotal.toLocaleString('en-GB')} records`;
 if(!mikasaActivityItems.length){host.innerHTML='<p class="muted">No activity has been recorded yet. Commands and actions will appear here when Mikasa handles them.</p>'}
 else host.innerHTML=mikasaActivityItems.map(item=>{const eventName=({command:'Command',action:'Action',missed:'Unmatched',error:'Error',conversation:'Chat'})[item.event_type]||item.event_type||'Event';const outcomeName=({processed:'Processed',missed:'Unmatched',error:'Error'})[item.outcome]||item.outcome||'Recorded';return `<article class="mikasa-activity-card"><div class="mikasa-activity-head"><div class="mikasa-activity-tags"><span class="tag ${item.event_type==='missed'?'warn':item.event_type==='error'?'danger':item.event_type==='action'?'good':''}">${esc(eventName)}</span><span class="tag">${esc(outcomeName)}</span><span class="tag">${esc(item.source||'local')}</span></div><small>${esc(String(item.created_at||'').replace('T',' ').slice(0,16))}</small></div><div class="mikasa-activity-meta"><b>${esc(item.operation||item.intent||'message')}</b><span>${esc(item.operation||item.intent||'message')} · ${esc(item.persona_version||'Mikasa')}</span></div><div class="mikasa-activity-message"><b>You</b><p dir="auto">${esc(item.user_text||'')}</p></div><div class="mikasa-activity-reply"><b>Mikasa 💗</b><p dir="auto">${esc(item.response_text||'')}</p></div>${item.error_type?`<small class="mikasa-activity-error">Error: ${esc(item.error_type)}</small>`:''}</article>`}).join('');
 const page=$('#mikasa-activity-page');if(page)page.textContent=mikasaActivityTotal?`${mikasaActivityOffset+1}–${Math.min(mikasaActivityTotal,mikasaActivityOffset+mikasaActivityItems.length)} of ${mikasaActivityTotal}`:'0 messages';
 const newer=$('#mikasa-activity-newer'),older=$('#mikasa-activity-older');if(newer)newer.disabled=mikasaActivityOffset<=0;if(older)older.disabled=mikasaActivityOffset+mikasaActivityItems.length>=mikasaActivityTotal;
}
async function loadMikasaActivity(){
 const host=$('#mikasa-activity-list');if(!host)return;
 try{const filter=$('#mikasa-activity-filter')?.value||'all',q=$('#mikasa-activity-search')?.value.trim()||'';const data=await api(`mikasa/activity?event_type=${encodeURIComponent(filter)}&limit=${MIKASA_ACTIVITY_PAGE_SIZE}&offset=${mikasaActivityOffset}&q=${encodeURIComponent(q)}`);renderMikasaActivity(data)}
 catch(error){host.textContent=`Could not load Mikasa activity: ${error.message}`}
}
async function deleteMikasaActivity(id){if(!confirm('Delete this activity record?'))return;try{await api(`mikasa/activity/${id}`,{method:'DELETE'});await loadMikasaActivity()}catch(error){toast(error.message)}}
$('#mikasa-activity-list')?.addEventListener('click',event=>{const button=event.target.closest('[data-delete-activity]');if(button)deleteMikasaActivity(Number(button.dataset.deleteActivity))});
$('#mikasa-activity-filter')?.addEventListener('change',()=>{mikasaActivityOffset=0;loadMikasaActivity()});
let mikasaActivitySearchTimer=null;
$('#mikasa-activity-search')?.addEventListener('input',()=>{if(mikasaActivitySearchTimer)clearTimeout(mikasaActivitySearchTimer);mikasaActivitySearchTimer=setTimeout(()=>{mikasaActivityOffset=0;loadMikasaActivity()},250)});
$('#mikasa-activity-refresh')?.addEventListener('click',()=>loadMikasaActivity());
$('#mikasa-activity-newer')?.addEventListener('click',()=>{mikasaActivityOffset=Math.max(0,mikasaActivityOffset-MIKASA_ACTIVITY_PAGE_SIZE);loadMikasaActivity()});
$('#mikasa-activity-older')?.addEventListener('click',()=>{mikasaActivityOffset=Math.min(Math.max(0,mikasaActivityTotal-1),mikasaActivityOffset+MIKASA_ACTIVITY_PAGE_SIZE);loadMikasaActivity()});
$('#mikasa-activity-clear')?.addEventListener('click',async()=>{if(!confirm('Clear Mikasa activity, chat history and unresolved/ignored message records from exports? Learned replies and all your XROB records will be kept. This cannot be undone.'))return;try{const result=await api('mikasa/history/clear',{method:'POST',body:JSON.stringify({data:{confirm:'CLEAR'}})});mikasaActivityOffset=0;const d=result.deleted||{};toast(`Cleared ${d.activity||0} activity, ${d.conversations||0} chat and ${d.missed||0} missed records`);await Promise.allSettled([loadMikasaActivity(),loadMikasaChatHistory(),loadMikasaContextPreview()])}catch(error){toast(error.message)}});

function formatMikasaMessage(value){
 let safe=esc(String(value??''));
 safe=safe.replace(/`([^`]+)`/g,'<code>$1</code>');
 safe=safe.replace(/\*\*(.+?)\*\*/g,'<strong>$1</strong>');
 safe=safe.replace(/(^|[^*])\*([^*]+)\*(?!\*)/g,'$1<em>$2</em>');
 return safe.replace(/\n/g,'<br>');
}

async function sendMikasaChat(message){
 const history=$('#mikasa-chat-history'),input=$('#mikasa-chat-input'),button=$('#mikasa-chat-send');if(!message.trim()||button.disabled)return;
 const emptyNode=history.querySelector('.mikasa-chat-empty');if(emptyNode)emptyNode.remove();
 history.insertAdjacentHTML('beforeend',`<div class="mikasa-chat-message user"><span>You</span><p dir="auto">${esc(message)}</p></div>`);history.insertAdjacentHTML('beforeend','<div class="mikasa-chat-message assistant pending" id="mikasa-chat-pending"><span>Mikasa</span><p>Checking your saved XROB data…</p></div>');history.scrollTop=history.scrollHeight;
 button.disabled=true;input.disabled=true;
 try{const result=await api('mikasa/chat',{method:'POST',body:JSON.stringify({data:{message}})});$('#mikasa-chat-pending')?.remove();history.insertAdjacentHTML('beforeend',`<div class="mikasa-chat-message assistant"><span>Mikasa 💗</span><p dir="auto">${formatMikasaMessage(result.reply||'')}</p></div>`);history.scrollTop=history.scrollHeight;input.value='';}
 catch(error){$('#mikasa-chat-pending')?.remove();history.insertAdjacentHTML('beforeend',`<div class="mikasa-chat-message assistant error"><span>Mikasa</span><p dir="auto">${esc(error.message)}</p></div>`);history.scrollTop=history.scrollHeight}
 finally{button.disabled=false;input.disabled=false;input.focus()}
}
$('#mikasa-chat-form')?.addEventListener('submit',event=>{event.preventDefault();sendMikasaChat($('#mikasa-chat-input').value)});
$('#mikasa-chat-input')?.addEventListener('keydown',event=>{if(event.key==='Enter'&&!event.shiftKey){event.preventDefault();$('#mikasa-chat-form').requestSubmit()}});
$$('[data-mikasa-prompt]').forEach(button=>button.addEventListener('click',()=>sendMikasaChat(button.dataset.mikasaPrompt)));
$('#mikasa-context-refresh')?.addEventListener('click',loadMikasaContextPreview);
async function loadMikasaContextPreview(){
 const host=$('#mikasa-context-sources'),weight=$('#mikasa-context-weight');if(!host)return;
 try{
  const data=await api('mikasa/context-preview');mikasaConversationTotal=Number(data.conversation_count||0);
  host.innerHTML=(data.domains||[]).map(item=>`<div class="mikasa-context-source"><span>${esc(String(item.resource||'').replaceAll('_',' '))}</span><b>${Number(item.count||0).toLocaleString('en-GB')}</b></div>`).join('');
  const progress=data.weight_progress||{};
  if(!progress.latest){weight.textContent='Weight trend: no saved weigh-ins yet.'}
  else if(!progress.previous){weight.textContent=`Latest weigh-in: ${Number(progress.latest.kg).toFixed(2)} kg · one entry saved, so no comparison is available yet.`}
  else{const change=Number(progress.change_kg||0),direction=progress.direction==='increased'?'increased':progress.direction==='decreased'?'decreased':'unchanged';const overall=progress.first&&Number.isFinite(Number(progress.all_time_change_kg))?` · since first record ${progress.all_time_change_kg>0?'up':progress.all_time_change_kg<0?'down':'unchanged'} ${Math.abs(Number(progress.all_time_change_kg)).toFixed(2)} kg (${progress.first.date} → ${progress.latest.date})`:'';weight.textContent=`Weight awareness: ${direction} by ${Math.abs(change).toFixed(2)} kg · latest ${Number(progress.latest.kg).toFixed(2)} kg · previous ${Number(progress.previous.kg).toFixed(2)} kg${overall}.`}
 }catch(error){host.textContent=`Could not load data access summary: ${error.message}`}
}
async function loadMikasaMemory(){
 const list=$('#mikasa-memory-list'),stats=$('#mikasa-coaching-stats'),feed=$('#mikasa-progress-feed');
 if(!list)return;
 list.innerHTML='<p class="muted">Loading local memories…</p>';
 try{
  const data=await api('mikasa/memory');
  const items=Array.isArray(data.items)?data.items:[];
  const count=$('#mikasa-memory-count');if(count)count.textContent=`${Number(data.count||items.length)} saved`;
  if(!items.length){list.innerHTML='<div class="mikasa-memory-empty">No saved memories yet. Add a preference or useful detail above, or tell Mikasa “remember that …” in chat.</div>'}
  else list.innerHTML=items.map(item=>`<article class="mikasa-memory-card"><div class="mikasa-memory-copy"><span class="tag">${esc(String(item.category||'context').replaceAll('_',' '))}</span><p>${esc(item.content||'')}</p><small>Saved ${esc(String(item.updated_at||item.created_at||'').replace('T',' ').slice(0,16))} · ${esc(item.source||'local')}</small></div><button class="mini-btn danger-btn" type="button" data-delete-memory="${Number(item.id)}" aria-label="Delete saved memory">Delete</button></article>`).join('');
 }catch(error){
  list.innerHTML=`<div class="mikasa-memory-empty">Could not load saved memory: ${esc(error.message)}</div>`;
  if(stats)stats.textContent='Progress snapshot unavailable.';
  if(feed)feed.textContent='Progress feed unavailable.';
  return;
 }
 try{
  const context=await api('mikasa/context-preview');
  const c=context.consistency||{};
  const weight=c.weight_progress||context.weight_progress||{};
  const latest=weight.latest?`${Number(weight.latest.kg).toFixed(2)} kg`:'No weigh-in';
  const weightTrend=weight.previous?`${weight.direction==='decreased'?'↓':weight.direction==='increased'?'↑':'→'} ${Math.abs(Number(weight.change_kg||0)).toFixed(2)} kg vs previous`:'Not enough entries to compare';
  if(stats)stats.innerHTML=[
   ['Training days',`${Number(c.training_days||0)} / 7`],['Treadmill',`${Number(c.treadmill_minutes||0)} min`],['Gym sessions',Number(c.gym_sessions||0)],['Tasks completed',Number(c.tasks_completed||0)],['Routines checked',Number(c.routines_completed||0)],['Training streak',`${Number(c.training_streak_days||0)} day(s)`],['Latest weight',latest],['Weight trend',weightTrend]
  ].map(([label,value])=>`<div class="mikasa-coaching-stat"><span>${esc(label)}</span><b>${esc(String(value))}</b></div>`).join('');
  const events=Array.isArray(context.pending_progress)?context.pending_progress:[];
  if(feed)feed.innerHTML=events.length?events.map(item=>`<div class="mikasa-progress-item"><b>${esc(item.title||item.event_type||'Progress')}</b><small>${esc(item.event_date||'')}</small><p>${esc(item.event_type==='task'?'Task completed':item.event_type==='treadmill'?'Treadmill session logged':item.event_type==='weight'?'Weight recorded':item.event_type==='routine'?'Routine completed':'Activity logged')}</p></div>`).join(''):'<span class="muted">No unacknowledged progress events. New records will appear here until Mikasa notices them.</span>';
 }catch(error){
  if(stats)stats.textContent=`Progress snapshot unavailable: ${error.message}`;
  if(feed)feed.textContent='Progress feed unavailable.';
 }
}
$('#mikasa-memory-form')?.addEventListener('submit',async event=>{
 event.preventDefault();const form=event.currentTarget,button=$('#mikasa-memory-save');if(button.disabled)return;
 const data=new FormData(form),content=String(data.get('content')||'').trim(),category=String(data.get('category')||'context');
 button.disabled=true;button.textContent='Saving…';
 try{await api('mikasa/memory',{method:'POST',body:JSON.stringify({data:{content,category}})});form.elements.content.value='';toast('Memory saved locally');await loadMikasaMemory()}
 catch(error){toast(error.message)}finally{button.disabled=false;button.textContent='＋ Save memory'}
});
$('#mikasa-memory-list')?.addEventListener('click',async event=>{
 const button=event.target.closest('[data-delete-memory]');if(!button)return;
 const id=Number(button.dataset.deleteMemory);if(!Number.isInteger(id)||id<1)return;
 if(!confirm('Delete this saved memory? Mikasa will no longer use it.'))return;
 try{await api(`mikasa/memory/${id}`,{method:'DELETE'});toast('Memory deleted');await loadMikasaMemory()}catch(error){toast(error.message)}
});
$('#mikasa-memory-refresh')?.addEventListener('click',loadMikasaMemory);
$('#mikasa-memory-clear')?.addEventListener('click',async()=>{
 if(!confirm('Delete every saved conversational memory? Your weights, workouts, tasks, routines and all other XROB records will remain untouched.'))return;
 try{await api('mikasa/memory',{method:'DELETE',body:JSON.stringify({data:{confirm:'DELETE ALL'}})});toast('Saved memories cleared');await loadMikasaMemory()}catch(error){toast(error.message)}
});

async function loadMikasaChatHistory(){
 const host=$('#mikasa-chat-history');if(!host)return;
 try{
  const items=await api('mikasa/conversations?limit=60');
  if(!items.length){host.innerHTML='<div class="mikasa-chat-empty">Mikasa is ready. Ask about your day, weight, tasks, routines, meals, bills or any information saved in XROB.</div>';return}
  host.innerHTML=[...items].reverse().map(item=>`<div class="mikasa-chat-message user"><span>You · ${esc(String(item.created_at||'').replace('T',' ').slice(0,16))}</span><p dir="auto">${esc(item.user_text||'')}</p></div><div class="mikasa-chat-message assistant"><span>Mikasa 💗</span><p dir="auto">${esc(item.reply_text||'')}</p></div>`).join('');
  host.scrollTop=host.scrollHeight;
 }catch(error){host.innerHTML=`<div class="mikasa-chat-empty">Chat history unavailable: ${esc(error.message)}</div>`}
}


async function loadMikasaStudio(){
 if(mikasaStudioPromise)return mikasaStudioPromise;
 mikasaStudioPromise=(async()=>{await Promise.allSettled([loadMikasaChatHistory(),loadMikasaActivity(),loadMikasaContextPreview(),loadMikasaMemory(),loadMikasaBrain()]);})().finally(()=>{mikasaStudioPromise=null});
 return mikasaStudioPromise;
}

async function loadSystemDiagnostics(){
 const host=$('#system-diagnostics'),tag=$('#system-health-tag'),backupStatus=$('#system-backup-status');
 if(!host)return;
 try{
  const data=await api('system/diagnostics');
  const healthy=data.database_status==='healthy';
  if(tag){tag.textContent=healthy?'All systems operational':'Attention required';tag.className=`tag ${healthy?'good':'warn'}`}
  const free=data.free_disk_bytes==null?'Unavailable':humanBytes(data.free_disk_bytes);
  const cards=[
   ['Application',`XROB ${esc(data.app_version)} · ${esc(data.release_channel)}`],
   ['Mikasa',`${esc(data.persona_version)} · ${esc(data.persona_source)}`],
   ['Database',`${healthy?'Healthy':'Check needed'} · ${esc(data.database_integrity)}`],
   ['Database size',humanBytes(data.database_size_bytes)],
   ['SQLite',esc(data.sqlite_version)],
   ['Free storage',free],
   ['Backups',`${Number(data.backup_count||0)} saved`],
   ['Latest snapshot',esc(data.latest_backup_modified||'Not created yet')],
   ['Telegram',data.telegram_configured?'Configured':'Not configured']
  ];
  host.innerHTML=cards.map(([label,value])=>`<div class="system-diagnostic-item"><small>${label}</small><b>${value}</b></div>`).join('');
  if(backupStatus)backupStatus.textContent=data.latest_backup?`Latest snapshot: ${data.latest_backup} · ${Number(data.backup_count||0)} retained (up to 14). Stored privately on add-on disk.`:'No database backup yet. Create one before making major changes.';
 }catch(error){
  if(tag){tag.textContent='Status unavailable';tag.className='tag warn'}
  host.textContent=`Could not load system diagnostics: ${error.message}`;
  if(backupStatus)backupStatus.textContent='Backup status unavailable.';
 }
}
$('#system-backup-create')?.addEventListener('click',async()=>{
 const button=$('#system-backup-create'),status=$('#system-backup-status');
 button.disabled=true;button.textContent='Creating backup…';
 if(status)status.textContent='Creating a consistent SQLite snapshot…';
 try{
  const result=await api('system/backup',{method:'POST',body:JSON.stringify({data:{}})});
  if(status)status.textContent=`Backup created · ${result.filename} · ${humanBytes(result.size_bytes)}`;
  toast('Database backup created');
  await loadSystemDiagnostics();
 }catch(error){if(status)status.textContent=error.message;toast(error.message)}
 finally{button.disabled=false;button.textContent='Create database backup'}
});
// Persistent calorie and activity intensity settings.
function syncAppSettingsLabels(lightValue=appSettings.meal_intensity_light_max_kcal,mediumValue=appSettings.meal_intensity_medium_max_kcal){
 const light=Number(lightValue),medium=Number(mediumValue);
 const put=(id,value)=>{const node=$(id);if(node)node.textContent=value};
 put('#meal-light-limit',`Light ≤${light} kcal`);put('#meal-medium-limit',`Medium ${light+1}–${medium} kcal`);put('#meal-high-limit',`High >${medium} kcal`);
 put('#settings-meal-light-preview',`Light ≤${light} kcal`);put('#settings-meal-medium-preview',`Medium ${light+1}–${medium} kcal`);put('#settings-meal-high-preview',`High >${medium} kcal`);
}
async function loadAppSettings(){
 try{const data=await api('app-settings');appSettings={...appSettings,...data};
  for(const [key,id] of Object.entries({'meal_intensity_light_max_kcal':'#settings-light-kcal','meal_intensity_medium_max_kcal':'#settings-medium-kcal','treadmill_heat_red_max_minutes':'#settings-treadmill-red','treadmill_heat_green_min_minutes':'#settings-treadmill-green','gym_heat_red_max_sessions':'#settings-gym-red','gym_heat_green_min_sessions':'#settings-gym-green'})){const node=$(id);if(node)node.value=appSettings[key]}
  syncAppSettingsLabels();if(cache.treadmill)renderHeatmap('#treadmill-activity',cache.treadmill,'minutes');if(cache.workouts)renderHeatmap('#gym-activity',cache.workouts,'sessions');if(cache.recipes)renderMeals();
 }catch(error){const status=$('#app-settings-status');if(status)status.textContent=`Could not load settings: ${error.message}`}
}
$('#app-settings-form')?.addEventListener('input',()=>{
 const read=(id,fallback)=>Number($(id)?.value??fallback);
 const light=read('#settings-light-kcal',400),medium=read('#settings-medium-kcal',700);
 syncAppSettingsLabels(light,medium);
});
$('#app-settings-form')?.addEventListener('submit',async event=>{
 event.preventDefault();const form=event.currentTarget,button=$('#app-settings-save'),status=$('#app-settings-status');button.disabled=true;button.textContent='Saving…';
 try{const data={meal_intensity_light_max_kcal:Number($('#settings-light-kcal').value),meal_intensity_medium_max_kcal:Number($('#settings-medium-kcal').value),treadmill_heat_red_max_minutes:Number($('#settings-treadmill-red').value),treadmill_heat_green_min_minutes:Number($('#settings-treadmill-green').value),gym_heat_red_max_sessions:Number($('#settings-gym-red').value),gym_heat_green_min_sessions:Number($('#settings-gym-green').value)};
  const result=await api('app-settings',{method:'POST',body:JSON.stringify({data})});appSettings={...appSettings,...result};syncAppSettingsLabels();if(cache.treadmill)renderHeatmap('#treadmill-activity',cache.treadmill,'minutes');if(cache.workouts)renderHeatmap('#gym-activity',cache.workouts,'sessions');if(cache.recipes)renderMeals();if(status)status.textContent='Saved. Calorie bands and activity heatmaps now use these values.';toast('Intensity settings saved');
 }catch(error){if(status)status.textContent=error.message;toast(error.message)}finally{button.disabled=false;button.textContent='Save intensity settings'}
});

// Telegram-sourced Mikasa avatar shared by every conversation surface.
const MIKASA_AVATAR_URL='/api/mikasa/avatar';
const MIKASA_AVATAR_FALLBACK='data:image/svg+xml,%3Csvg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 96 96"%3E%3Cdefs%3E%3ClinearGradient id="g" x1="0" y1="0" x2="1" y2="1"%3E%3Cstop stop-color="%23384760"/%3E%3Cstop offset="1" stop-color="%23121d30"/%3E%3C/linearGradient%3E%3C/defs%3E%3Ccircle cx="48" cy="48" r="48" fill="url(%23g)"/%3E%3Ctext x="48" y="62" text-anchor="middle" font-family="Arial,sans-serif" font-size="42" font-weight="700" fill="%23eaf1fb"%3EM%3C/text%3E%3C/svg%3E';
let mikasaAvatarVersion='';
function mikasaAvatarUrl(){return `${MIKASA_AVATAR_URL}?v=${encodeURIComponent(mikasaAvatarVersion||Date.now())}`}
function setMikasaAvatarImage(image){
 if(!image)return;
 image.dataset.mikasaAvatar='1';
 image.onerror=()=>{image.onerror=null;image.src=MIKASA_AVATAR_FALLBACK;image.classList.add('mikasa-avatar-fallback')};
 image.src=mikasaAvatarUrl();
}
function refreshMikasaAvatarImages(){const url=mikasaAvatarUrl();document.documentElement.style.setProperty('--mikasa-avatar-image',`url("${url}")`);document.querySelectorAll('img[data-mikasa-avatar]').forEach(setMikasaAvatarImage)}
async function checkMikasaAvatarVersion(){
 try{const state=await api('mikasa/avatar/status');if(state?.version&&state.version!==mikasaAvatarVersion){mikasaAvatarVersion=state.version;refreshMikasaAvatarImages()}}
 catch(error){console.debug('Mikasa avatar sync check unavailable:',error.message)}
}
refreshMikasaAvatarImages();
checkMikasaAvatarVersion();
setInterval(checkMikasaAvatarVersion,15000);

// Always-available floating Mikasa assistant, separate from the full workspace.
function appendMikasaWidgetMessage(role,message){
 const host=$('#mikasa-widget-history');if(!host)return;
 const row=document.createElement('div');row.className=`mikasa-widget-message ${role}`;
 if(role==='assistant'){const avatar=document.createElement('img');avatar.className='mikasa-message-avatar';avatar.alt='Mikasa';row.append(avatar);setMikasaAvatarImage(avatar)}
 const label=document.createElement('span');label.textContent=role==='assistant'?'Mikasa':'You';
 const body=document.createElement('p');body.textContent=String(message||'');row.append(label,body);host.appendChild(row);host.scrollTop=host.scrollHeight;
}
function showMikasaWidgetReply(message){
 const panel=$('#mikasa-widget-panel'),toggle=$('#mikasa-widget-toggle');if(!panel||!toggle)return;
 panel.hidden=false;toggle.setAttribute('aria-expanded','true');appendMikasaWidgetMessage('assistant',message);$('#mikasa-widget-input')?.focus();
}
$('#mikasa-widget-toggle')?.addEventListener('click',()=>{const panel=$('#mikasa-widget-panel'),button=$('#mikasa-widget-toggle');panel.hidden=!panel.hidden;button.setAttribute('aria-expanded',String(!panel.hidden));if(!panel.hidden)$('#mikasa-widget-input')?.focus()});
$('#mikasa-widget-close')?.addEventListener('click',()=>{$('#mikasa-widget-panel').hidden=true;$('#mikasa-widget-toggle').setAttribute('aria-expanded','false')});
$('#mikasa-widget-form')?.addEventListener('submit',async event=>{
 event.preventDefault();const input=$('#mikasa-widget-input'),button=$('#mikasa-widget-send'),message=input.value.trim();if(!message)return;
 appendMikasaWidgetMessage('user',message);input.value='';button.disabled=true;button.textContent='…';
 try{const result=await api('mikasa/chat',{method:'POST',body:JSON.stringify({data:{message}})});appendMikasaWidgetMessage('assistant',result.reply||result.message||'I could not understand that message. Please try again.');}
 catch(error){appendMikasaWidgetMessage('assistant',`I couldn't reach Mikasa: ${error.message}`)}finally{button.disabled=false;button.textContent='Send';input.focus()}
});
document.addEventListener('keydown',event=>{if(event.key==='Escape'&&!$('#mikasa-widget-panel')?.hidden){$('#mikasa-widget-panel').hidden=true;$('#mikasa-widget-toggle')?.setAttribute('aria-expanded','false')}});
$('#boot-retry')?.addEventListener('click',()=>{const panel=$('#boot-error');if(panel)panel.hidden=true;$('#api-status').textContent='Connecting…';refresh()});
$('#api-status')?.addEventListener('click',()=>refresh());
$('#api-status')?.addEventListener('keydown',event=>{if(event.key==='Enter'||event.key===' '){event.preventDefault();refresh()}});

loadMikasaPreferences();
loadMikasaUpdateStatus();
loadMikasaPhotos();
loadAppSettings();
$$('.date-entry').forEach(x=>{if(!x.value)x.value=displayDateInput(today)});$('#treadmill-form [name="duration_min"]').addEventListener('input',updateTreadmillPreview);document.addEventListener('visibilitychange',()=>{if(!document.hidden){refresh();if($('#settings')?.classList.contains('active')){loadMikasaPhotos();loadMikasaUpdateStatus()}if($('#app-info')?.classList.contains('active')){loadSystemDiagnostics();loadMikasaUpdateStatus()}if($('#mikasa')?.classList.contains('active'))loadMikasaStudio()}});window.addEventListener('focus',()=>{refresh();if($('#settings')?.classList.contains('active')){loadMikasaPhotos();loadMikasaUpdateStatus()}if($('#app-info')?.classList.contains('active')){loadSystemDiagnostics();loadMikasaUpdateStatus()}if($('#mikasa')?.classList.contains('active'))loadMikasaStudio()});refresh();setInterval(refresh,60000);setInterval(()=>{if($('#settings')?.classList.contains('active')){loadMikasaPhotos();loadMikasaUpdateStatus()}if($('#app-info')?.classList.contains('active')){loadSystemDiagnostics();loadMikasaUpdateStatus()}if($('#mikasa')?.classList.contains('active'))loadMikasaStudio()},60000);

// Guarded actions for routine deletion, bill-series deletion and finance CRUD.
document.addEventListener('click',async event=>{
 const routineDelete=event.target.closest('[data-delete-routine]');
 if(routineDelete){const id=Number(routineDelete.dataset.deleteRoutine);if(!Number.isInteger(id)||!confirm('Delete this routine and its completion history? This cannot be undone.'))return;try{await api(`routines/${id}`,{method:'DELETE'});toast('Routine deleted');refresh()}catch(error){toast(error.message)}return}
 const billDelete=event.target.closest('[data-delete-bill]');
 if(billDelete){const id=Number(billDelete.dataset.deleteBill),series=billDelete.dataset.billSeries==='true';const message=series?'Delete this entire recurring bill series, including payment history and future occurrences? Related finance entries will also be removed. This cannot be undone.':'Delete this bill and its linked finance entry? This cannot be undone.';if(!confirm(message))return;try{await api(`bills/${id}${series?'?delete_series=true':''}`,{method:'DELETE'});toast(series?'Bill series deleted':'Bill deleted');refresh();if($('#finance')?.classList.contains('active'))loadFinance()}catch(error){toast(error.message)}return}
 const runHa=event.target.closest('[data-run-ha]');
 if(runHa){const id=Number(runHa.dataset.runHa);if(!confirm('Run this routine’s configured Home Assistant action now?'))return;runHa.disabled=true;try{const result=await api(`routines/${id}/ha-action`,{method:'POST'});toast(`Home Assistant action ran: ${result.entity_id||'routine action'}`)}catch(error){toast(error.message)}finally{runHa.disabled=false}return}
 const financeAction=event.target.closest('[data-finance-action]');
 if(financeAction){try{await openFinanceModal(financeAction.dataset.financeAction)}catch(error){toast(error.message)}return}
 const financeEdit=event.target.closest('[data-finance-edit-transaction]');
 if(financeEdit){const item=financeCache.transactions.find(x=>Number(x.id)===Number(financeEdit.dataset.financeEditTransaction));if(item)openFinanceModal('transaction',item).catch(error=>toast(error.message));return}
 const financeDelete=event.target.closest('[data-finance-delete-transaction]');
 if(financeDelete){const id=Number(financeDelete.dataset.financeDeleteTransaction);if(!confirm('Delete this transaction? Account balances and reports will be recalculated.'))return;try{await api(`finance/transactions/${id}`,{method:'DELETE'});toast('Transaction deleted');loadFinance()}catch(error){toast(error.message)}return}
 const accountEdit=event.target.closest('[data-finance-edit-account]');
 if(accountEdit){const account=financeCache.overview?.accounts?.find(x=>Number(x.id)===Number(accountEdit.dataset.financeEditAccount));if(account)openFinanceModal('account',account).catch(error=>toast(error.message));return}
 const accountArchive=event.target.closest('[data-finance-archive-account]');
 if(accountArchive){const id=Number(accountArchive.dataset.financeArchiveAccount);if(!confirm('Archive this account? Its old transactions remain in your history, but it will no longer be available for new transactions.'))return;try{await api(`finance/accounts/${id}/archive`,{method:'POST'});toast('Account archived');loadFinance()}catch(error){toast(error.message)}return}
 const budgetEdit=event.target.closest('[data-finance-edit-budget]');
 if(budgetEdit){const budget=financeCache.overview?.budgets?.find(x=>Number(x.id)===Number(budgetEdit.dataset.financeEditBudget));if(budget)openFinanceModal('budget',budget).catch(error=>toast(error.message));return}
 const budgetDelete=event.target.closest('[data-finance-delete-budget]');
 if(budgetDelete){const id=Number(budgetDelete.dataset.financeDeleteBudget);if(!confirm('Delete this monthly budget? Transaction history will remain unchanged.'))return;try{await api(`finance/budgets/${id}`,{method:'DELETE'});toast('Budget deleted');loadFinance()}catch(error){toast(error.message)}return}
});
window.__xrobAppReady=true;
if(window.__xrobBootTimer)clearTimeout(window.__xrobBootTimer);
