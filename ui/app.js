"use strict";
// Исполнитель хранит подтверждённые связи. До нажатия «Синхронизировать» выбор остаётся на странице.
const $=id=>document.getElementById(id);
const sections=['overview','profiles','history','trash','log','settings'];
const kinds=['machine','filament','process'];
const groupNames={machine:'machines',process:'processes',filament:'filaments'};
const colors={machine:'blue',process:'purple',filament:'green'};
const paths={
 overview:'M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z',
 profiles:'M12 3 2 8l10 5 10-5z M2 12l10 5 10-5 M2 16l10 5 10-5',
 history:'M3 5v5h5 M3.5 10a9 9 0 1 1 1 7 M12 7v5l3 2',
 trash:'M3 6h18 M9 6V3h6v3 M5 6l1 15h12l1-15 M10 10v7 M14 10v7',
 log:'M5 3h14v18H5z M9 8h6 M9 12h6 M9 16h4',
 settings:'M3 6h9m5 0h4 M3 12h3m5 0h10 M3 18h10m5 0h3 M12 6a2.5 2.5 0 1 0 5 0 2.5 2.5 0 1 0-5 0 M6 12a2.5 2.5 0 1 0 5 0 2.5 2.5 0 1 0-5 0 M13 18a2.5 2.5 0 1 0 5 0 2.5 2.5 0 1 0-5 0',
 sync:'M3 11a9 9 0 0 1 15-6l3 3m0-5v5h-5 M21 13a9 9 0 0 1-15 6l-3-3m0 5v-5h5',
 machine:'M4 3h16v18H4z M7 17h10 M8 3v6h8V3 M10 9l2 3 2-3 M8 14h8',
 process:'M3 6h18M3 12h18M3 18h18M8 3v6M15 9v6M10 15v6',
 filament:'M20 12a8 8 0 1 1-8-8 8 8 0 0 1 8 8v9 M16 12a4 4 0 1 1-8 0 4 4 0 1 1 8 0',
 connection:'M8 3v6m8-6v6M5 9h14v2a7 7 0 0 1-14 0zM12 18v4',
 storage:'M4 6a8 3 0 1 0 16 0 8 3 0 1 0-16 0v12a8 3 0 1 0 16 0V6M4 12a8 3 0 1 0 16 0',
 devices:'M3 4h18v13H3z M12 17v4 M7 21h10',
 check:'m5 12 4 4L19 6',close:'M6 6l12 12M6 18 18 6',
 warning:'M12 3 2 20h20zM12 9v4m0 3v.4',
 clock:'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M12 7v5l3 2',
 up:'M12 16V3m-6 6 6-6 6 6 M4 15v5h16v-5', down:'M12 3v13m-6-6 6 6 6-6 M4 15v5h16v-5',
 right:'m9 6 6 6-6 6',search:'M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0m-2 5 6 6',
 link:'M10 14 14 10M8 12l-2 2a4 4 0 0 0 6 6l3-3M16 12l2-2a4 4 0 0 0-6-6L9 7',
 more:'M5 11h.5v.5H5z M12 11h.5v.5H12z M19 11h.5v.5H19z',
 compare:'M4 7h15l-4-4M20 17H5l4 4', view:'M2 12Q12-3 22 12 12 27 2 12 M15 12a3 3 0 1 1-6 0 3 3 0 1 1 6 0',
 edit:'M4 16 17 3l4 4L8 20l-5 1z M14 6l4 4', plus:'M4 12h16M12 4v16',minus:'M5 12h14'
};
function icon(name){
 const ns='http:/'+'/www.w3.org/2000/svg',s=document.createElementNS(ns,'svg'),p=document.createElementNS(ns,'path');
 for(const [k,v] of Object.entries({class:'icon',viewBox:'0 0 24 24',fill:'none',stroke:'currentColor','stroke-width':1.8,'stroke-linecap':'round','stroke-linejoin':'round','aria-hidden':'true'}))s.setAttribute(k,v);
 p.setAttribute('d',paths[name]||paths.profiles);s.append(p);return s
}
function el(tag,css,...children){
 const n=document.createElement(tag);if(css)n.className=css;
 for(const v of children.flat(Infinity))if(v!==false&&v!=null)n.append(v);
 return n
}
const box=(cls,...args)=>el('div',cls,...args),txt=(v,cls='')=>el('span',cls,v),small=v=>el('small','',v);
const nameOf=k=>k?.split('/').slice(1).join('/')||'—',kindOf=k=>k.split('/')[0];
let lang='en',pref={lang:'auto',theme:'auto'},info={},model={bound:false},section='overview';
let busy=false,request='',poll,timeout,toastTimer,focusBack;
const actionBusy=()=>busy&&request!=='status';
let pf,hf,opened,draft,collapsed,chosen,detail,settings,reviewed;
let syncing=false,exitTimer,exitStamp;
function reset(){
 reviewed=new Set();
 exitStamp=null;syncing=false;
 profileFilters(false);hf={pid:'',device:'',time:''};
 opened=null;draft=new Map();chosen=[];detail={mode:'params',q:'',diff:false};settings=null;
}
reset();
const t=k=>(info.native&&messages[lang]['native_'+k])||
 (info.installed&&messages[lang]['installed_'+k])||messages[lang][k]||k;
const locale=()=>lang==='ru'?'ru-RU':'en-GB';
const iso=at=>at?new Date(at*1000).toLocaleString(locale(),{day:'2-digit',month:'2-digit',year:'2-digit',hour:'2-digit',minute:'2-digit'}):'—';
function shortDate(at){
 if(!at)return '—';
 const d=new Date(at*1000),now=new Date(),format=(options)=>d.toLocaleString(locale(),options);
 return d.toDateString()===now.toDateString()?format({hour:'2-digit',minute:'2-digit'}):format({day:'2-digit',month:'short',year:'2-digit'})
}
function translate(v){
 if(!v)return '—';
 return String(v).split(' · ').map(s=>t(s)).join(' · ')
}
function btn(key,ic,fn,cls='',disabled=false){
 const n=el('button',cls,ic&&icon(ic),key&&txt(t(key)));n.disabled=!!disabled;n.onclick=fn;return n
}
function tool(key,ic,fn){
 const b=btn('',ic,fn,'tool');b.title=t(key);b.setAttribute('aria-label',t(key));return b
}
function tag(key,cls,ic){return el('span','badge '+cls,ic&&icon(ic),t(key))}
const statuses={same:['green','check'],different:['amber','compare'],remote:['blue','down'],local:['neutral','devices'],pending:['amber','clock'],queued:['blue','clock'],missing:['red','warning'],error:['red','warning'],conflict:['red','compare'],unverified:['neutral','connection']};
function planLabel(row){
 return t(row.plan)+(row.destination?' → '+nameOf(row.destination):'')
}
function status(row){
 const b=tag(row.state,...statuses[row.state]);if(row.error)b.title=translate(row.error);
 return row.plan?box('plan',b,small(planLabel(row))):b
}
const tile=(ic,color='neutral')=>box('iconbox '+color,icon(ic));
const kv=(k,v)=>box('kv',txt(t(k)),el('b','',v??'—'));
const label=(k,n)=>el('label','',txt(t(k)),n);
function select(key,options,value,fn){
 const n=el('select');n.setAttribute('aria-label',t(key));
 for(const [id,title] of options){const o=el('option','',title);o.value=id;n.append(o)}
 n.value=value;n.onchange=()=>fn(n.value);return n
}
function picker(k,ops,value,fn){return select(k,ops.map(id=>[id,t(id)]),value,fn)}
function input(k,v='',type='text'){
 const n=el('input');n.type=type;n.value=v;n.placeholder=t(k);n.setAttribute('aria-label',t(k));return n
}
function search(k,v,fn){
 const n=input(k,v,'search');n.oninput=()=>fn(n.value);return box('search',icon('search'),n)
}
function check(k,value,handler,disabled=false){
 const n=el('input');n.type='checkbox';n.checked=!!value;n.disabled=disabled;n.setAttribute('aria-label',k);n.onchange=()=>handler(n.checked);return n
}
function empty(key,ic='profiles',action){
 return box('empty',tile(ic),el('h3','',t(key)),action)
}
function table(headers,rows,cls=''){
 return el('table',cls,el('thead','',el('tr','',headers.map(k=>el('th','',t(k))))),el('tbody','',rows))
}
const tr=(...cells)=>el('tr','',cells.map(v=>el('td','',v)));
function title(key,...right){return box('title',el('h1','',t(key)),...right)}
const blocked=()=>!model.online||model.dirty;
const inventoryMissing=()=>model.hasInventory===false;
const revisions=()=>Object.values(model.versions||{}).flat().sort((a,b)=>b.at-a.at||b.depth-a.depth||b.op.localeCompare(a.op));
const deviceName=id=>id==='merge'?t('merge'):model.devices?.[id]?t('pc')+' '+model.devices[id].name:id?.slice(0,8)||'—';
function autoTheme(){
 if(pref.theme!=='auto')return pref.theme;
 const v=getComputedStyle(document.documentElement).getPropertyValue('--orca-bg').trim()||getComputedStyle(document.body).getPropertyValue('--orca-bg').trim();
 if(v){
  const n=el('span');n.style.color=v;document.body.append(n);
  const c=getComputedStyle(n).color.match(/[0-9.]+/g);n.remove();
  if(c?.length>=3)return c[0]*.299+c[1]*.587+c[2]*.114<135?'dark':'light'
 }
 return matchMedia('(prefers-color-scheme: dark)').matches?'dark':'light'
}
function appearance(){
 lang=pref.lang==='auto'?(info.language?.toLowerCase().startsWith('ru')?'ru':'en'):pref.lang;
 document.documentElement.lang=lang;document.documentElement.dataset.theme=autoTheme()
}
function toast(text,fail=true){
 const f=$('feedback');f.className=fail?'failure':'';f.replaceChildren(icon(fail?'warning':'check'),txt(text),tool('close','close',()=>f.hidden=true));
 f.hidden=false;clearTimeout(toastTimer);toastTimer=setTimeout(()=>f.hidden=true,5500)
}
// Обновляем только строку состояния, чтобы не потерять фокус и введённые данные.
function syncStatus(){
 const bar=$('syncStatus');
 if(!info.native||!bar)return;
 bar.replaceChildren();
 if(!model.bound)return;
 if(syncing){
  bar.append(box('notice exchanging',icon('sync'),txt(t('syncRunning'),'flex')));return
 }
 if(!model.pending)return;
 const checked=exitStamp&&exitStamp===model.stamp;
 const reason=!model.online?'restartOffline':model.dirty?'dirty':checked?'exitChecked':'restartNeeded';
 const details=btn('profiles','right',()=>filtered('pending'),'flat');
 const check=!checked&&!model.dirty&&btn('checkExit','sync',()=>send('manual'),'primary');
 if(check){check.dataset.sync='';check.disabled=actionBusy()}
 bar.append(box('notice'+(checked?' verified':''),icon(checked?'check':'clock'),
  box('flex',el('strong','',t('pending')+' · '+model.pending),box('',t(reason))),details,check))
}
function syncStarted(action,confirmed){
 if(!info.native||!model.bound||action!=='manual'&&!confirmed)return;
 exitStamp=null;syncing=true;syncStatus()
}
function syncFinished(msg){
 const visible=syncing;syncing=false;
 if(!info.native)return;
 const clean=msg.online&&msg.pending&&!msg.dirty&&!msg.queued&&
  !Object.keys(msg.errors||{}).length&&!Object.keys(msg.reviews||{}).length;
 if(!clean||msg.stamp!==exitStamp)exitStamp=null;
 if(request==='manual'&&msg.exitChecked&&clean){
  exitStamp=msg.stamp;clearTimeout(exitTimer);
  exitTimer=setTimeout(()=>{exitStamp=null;syncStatus()},12000)
 }
 if(visible||msg.error)syncStatus()
}
let deferred,requestId=0,connecting;
function send(action,fields={}){
 if(busy){
  if(info.native&&action==='connect')return;
  if(request==='status'&&action!=='status')deferred={action,fields,vault:model.vault,generation:model.generation,stamp:model.stamp};
  return
 }
 busy=true;request=action;syncStarted(action,fields.confirmed);
 const id=info.native&&action!=='hello'?{requestId:++requestId}:{};
 if(actionBusy())document.querySelectorAll('[data-sync]').forEach(n=>n.disabled=true);
 document.querySelectorAll('[data-connect]').forEach(n=>n.disabled=true);
 poll=setInterval(()=>orca.postMessage({action:'poll'}),150);
 timeout=setTimeout(()=>receive({error:'timeout',...id}),20000);
 orca.postMessage({action,generation:model.generation??0,stamp:model.stamp??'',...fields,...id})
}
function receive({requestId:id,...msg}){
 const lost=info.native&&msg.error==='cloudAccount';
 const expected=busy&&id===(request==='hello'?undefined:requestId);
 if(info.native&&!expected&&!(lost&&id===undefined))return;
 clearTimeout(timeout);clearInterval(poll);busy=false;syncFinished(msg);
 const waiting=deferred;deferred=null;
 const target=connecting;connecting=null;
 document.querySelectorAll('[data-sync]').forEach(n=>n.disabled=!model.bound);
 document.querySelectorAll('[data-connect]').forEach(n=>n.disabled=false);
 if(lost){
  $('dialog').close();$('dialog').replaceChildren();hideMenu();focusBack=null;
  $('feedback').hidden=true;$('feedback').replaceChildren();$('detail').replaceChildren();
  info={native:true,installed:true,language:info.language,disabled:msg.error};
  reset();model={bound:false};section='overview';render();return
 }
 if(msg.error){
  if(info.native&&request==='connect'&&settings){
   settings.error=/HTTP (401|403)$/.test(msg.error)?'authDenied':msg.error==='timeout'?'connectTimeout':msg.error;
   render()
  }else toast(translate(msg.error));
  if(request==='resolve'&&['Данные изменились. Обновите список','Ветки изменились. Сравните снова'].includes(msg.error)){
   send('manual')
  }else if(!['status','hello'].includes(request))send('status');
  return
 }
 if(msg.hello){
  info=msg;appearance();
  if(info.native){reset();model={bound:false};render()}
  if(info.disabled)return;
  send('status');return
 }
 if(msg.createRequired){confirmVault(msg,target);return}
 const switched=info.active!==msg.active||info.native&&info.detected!==msg.detected||
  model.bound&&(model.vault!==msg.vault||model.generation!==msg.generation);
 const before=JSON.stringify(model);
 if(switched||model.stamp!==msg.stamp){$('dialog').close();hideMenu()}
 if(switched){reset();$('feedback').hidden=true}
 if(settings&&model.limit!==msg.limit)delete settings.limit;
 if(msg.hasInventory&&pf.state==='unverified'){pf.state='';resetGroups()}
 model=msg;info={...info,active:msg.active,detected:msg.detected,slot:msg.slot,language:msg.language||info.language};
 pref=msg.prefs||pref;appearance();
 if(waiting&&!switched&&waiting.vault===msg.vault&&waiting.generation===msg.generation){
  if(waiting.stamp===msg.stamp||!waiting.fields.confirmed)queueMicrotask(()=>send(waiting.action,waiting.fields));
  else toast(t('Данные изменились. Обновите список'))
 }
 if(switched||!msg.bound&&section!=='settings'&&!(section==='profiles'&&msg.rows))section='overview';
 if(request==='status'&&!switched&&before===JSON.stringify(msg))return;
 if(request==='connect'&&msg.online){settings=null;toast(t('connected'),false);section='overview'}
 if(request==='selection')draft.clear();
 // Не переносим намерение на другую привязку с тем же именем после фоновой сверки.
 if(draft.size){
  const rows=new Map(msg.rows.map(r=>[r.key,r]));
  for(const [key,pid] of draft)if(rows.get(key)?.pid!==pid||!rows.has(key))draft.delete(key)
 }
 if(request==='limit')settings=null;
 render();
 if(!msg.bound||blocked()||$('dialog').open||settings||waiting)return;
 const pending=msg.rows?.find(row=>{
  const c=msg.conflicts?.[row.pid];
  return c?.before&&(request==='manual'||(c.mine&&!reviewed.has(c.refs.join('/'))))
 });
 if(pending)resolve(pending)
}
function approve(action,fields){send(action,{...fields,confirmed:true})}
function go(name){section=name;opened=null;hideMenu();render();$('main').scrollTop=0}
function syncSelection(){
 if(!draft.size||!model.online){send('manual');return}
 const rows=model.rows.filter(r=>draft.has(r.key));
 if(model.dirty||rows.some(lockedRow)){toast(t('Проверьте связь, правки и подтверждение'));return}
 const additions=rows.filter(r=>!r.pid),removals=rows.filter(r=>r.pid);
 const [one]=additions;
 if(rows.length===1&&one?.local&&!one.remote&&!one.code.local.length&&section==='profiles'&&
    visibleProfiles(profileGroups()).includes(one)&&
    forActive(one)&&!baseProfile(one,one.local)){
  approve('selection',{keys:[one.key],detach:{}});return
 }
 plan(additions,null,removals)
}
function syncButton(){
 const b=btn('sync','sync',syncSelection,'primary',!model.bound||actionBusy());
 b.dataset.sync='';b.title=t('sync');b.setAttribute('aria-label',t('sync'));
 if(draft.size)b.append(el('b','count',draft.size));
 return b
}
function clearCredentials(){
 document.querySelectorAll('input[type=password]').forEach(n=>n.value='')
}
document.addEventListener('visibilitychange',()=>{if(document.hidden)clearCredentials()});
function render(){
 clearCredentials();
 const nav=$('nav');
 nav.replaceChildren(...sections.map(k=>{
  const b=btn(k,k,()=>go(k),'flat');b.title=t(k);b.setAttribute('aria-label',t(k));
  if(section===k)b.setAttribute('aria-current','page');return b
 }));
 $('build').replaceChildren(tag('sim','neutral'),box('small','v__VERSION__'));
 const state=!model.bound?tag('unbound','neutral','connection'):model.online?tag('online','green','check'):tag('offline','red','warning');
 $('head').replaceChildren(tile('machine'),box('ell',el('strong','',info.active||'—'),box('ell',small(model.bound?'Moonraker · '+model.address:'Moonraker'))),state,syncButton());
 syncStatus();
 const notes=$('alerts');notes.replaceChildren();
 const notice=(v,...a)=>notes.append(box('notice',icon('warning'),txt(v,'flex'),...a));
 if(model.bound){
  if(!model.online&&model.hasInventory)notice(t('lastInventory'));
  if(model.dirty&&(!info.native||!model.pending||!model.online))notice(t('dirty'));
  if(!inventoryMissing()&&model.writeLimit){
   const full=Object.values(model.errors).includes('Не хватает места для новой версии');
   if(full||model.bytes>=model.writeLimit*.8)
    notice(t(full?'capacityBlocked':'nearCapacity'),btn('settings','settings',()=>go('settings'),'flat'))
  }
  const missing=model.rows.filter(r=>r.missing);
  const matches=missing.filter(r=>r.renameTarget);
  for(const row of matches)notice(t('possibleRename')+' · '+renamePair(row),renameButton(row));
  if(missing.length>matches.length)
   notice(t('removeReason')+' · '+(missing.length-matches.length),btn('profiles','right',()=>filtered('missing'),'flat'));
  for(const [pid,r] of Object.entries(model.reviews||{}))
   notice(r.name+' · '+t('review_code'),btn('review_code','compare',()=>reviewCode(pid),'link',blocked()));
  if(model.pending&&!info.native)notice(t('pending')+' · '+model.pending+'. '+t('restart'),btn('profiles','right',()=>filtered('pending'),'flat'));
  for(const [id,name] of Object.entries(model.offers)){
   const list=model.rows.filter(r=>!r.pid&&nameOf(r.key)===name);
   if(list.length===1&&matches.some(r=>r.renameTarget===list[0].key))continue;
   if(list.length===1&&draft.has(list[0].key))continue;
   notice(t('offer')+' '+name+'?',list.length===1&&btn('selectOffer','plus',()=>{
    stage(list[0],true);filtered('',!forActive(list[0]))
   },'link',blocked()||lockedRow(list[0])),btn('dismiss','close',()=>send('dismiss',{id}),'flat'))
  }
  for(const [k,v] of Object.entries(model.errors)){
   if(v==='networkPermission')notice(t('permissionSync'));
   else if(!model.rows.some(r=>r.key===k))notice(translate(k)+' · '+translate(v))
  }
 }
 const main=$('main');main.replaceChildren();$('detail').hidden=true;
 if(info.disabled){
  main.append(box('card empty',tile('warning','amber'),el('h2','',t(info.disabled==='cloudAccount'?'syncPaused':'setupFailed')),
   el('p','muted',translate(info.disabled)),btn('retry','sync',()=>send('hello'),'primary')));return
 }
 if(!model.bound&&section!=='settings'&&!(section==='profiles'&&model.rows)){
  if(info.native){main.append(title(section),nativeConnection());return}
  main.append(title(section),box('card empty',tile('connection','green'),el('h2','',t('start')),el('p','muted',t('startNote')),btn('connect','connection',()=>send('connect',{mode:'orca'}),'primary',!info.slot),btn('settings','settings',()=>go('settings'),'link')));return
 }
 const draw={overview,profiles,history:historyView,trash:trashView,log:logView,settings:settingsView};
 draw[section](main)
}
function profileFilters(library,state=''){
 pf={search:'',type:'',state,library};
 resetGroups()
}
function resetGroups(){
 collapsed=new Set(pf.search||pf.type||pf.state?[]:['vaultOnly'])
}
function filtered(state,library=!!state){profileFilters(library,state);go('profiles')}
const forActive=r=>r.availability==='activePrinter'||r.availability==='compatible';
function overview(main){
 const dash=box('dash');main.append(title('overview'),dash);
 function card(id,ic,...children){
  const n=box('card block '+id,el('h2','row',icon(ic),t(id)),...children);n.dataset.block=id;dash.append(n);return n
 }
 card('connection','connection',box('split',el('strong','ell',info.active),model.online?tag('online','green','check'):tag('offline','red','warning')),
  kv('Moonraker',model.address),small('UUID · '+model.vault));
 card('exchange','sync',kv('last',iso(model.last)),kv('next',iso(model.next)),btn('sync','sync',syncSelection,'link'));
 const stats=box('statsbox');
 kinds.forEach(kind=>{
  const rows=model.rows.filter(r=>forActive(r)&&kindOf(r.key)===kind),count=rows.filter(r=>r.pid).length;
  const bar=box(colors[kind]);bar.style.width=(100*count/(rows.length||1))+'%';
  stats.append(box('stat',box('row',tile(kind,colors[kind]),txt(t(groupNames[kind]))),box('',el('strong','',count),small(' / '+rows.length)),box('track',bar)))
 });
 card('stats','profiles',stats);
 const alerts=card('attention','warning');
 for(const [key,state,ic] of [['conflicts','conflict','compare'],['errors','error','warning'],['queue','queued','clock']]){
  const n=model.rows.filter(r=>matchState(r,state)).length;
  const b=btn(key,ic,()=>filtered(state),'flat');b.append(el('b','',key==='queue'?model.queued:n),icon('right'));alerts.append(b)
 }
 const recent=card('recent','history');
 if(inventoryMissing()){
  recent.append(empty('historyUnavailable','history'));
  card('devices','devices',small(t('inventoryUnavailable')));
  card('storage','storage',small(t('inventoryUnavailable')));
  return
 }
 const items=revisions().slice(0,5);
 if(!items.length)recent.append(empty('noVersions','history'));
 for(const r of items){
  const b=btn('','right',()=>forProfile(r.pid),'tool');b.setAttribute('aria-label',t('history')+' '+r.name);
  recent.append(box('item',tile(r.kind,colors[r.kind]),box('flex ell',el('strong','',r.name),box('muted small',eventName(r.event)+' · '+deviceName(r.device))),small('v'+r.depth),small(iso(r.at)),b))
 }
 recent.append(btn('fullhistory','right',()=>go('history'),'link'));
 const devices=card('devices','devices');
 for(const [id,d] of Object.entries(model.devices)){
  devices.append(box('item',tile('devices'),box('flex',el('strong','',deviceName(id)),box('small muted',iso(d.at))),id===model.device&&small(t('thisPC'))))
 }
 if(!Object.keys(model.devices).length)devices.append(small(t('empty')));
 const storage=card('storage','storage');
 if(model.writeLimit){
  const percent=Math.floor(100*model.bytes/model.writeLimit);
  const bar=box(percent>=80?'amber':'green');bar.style.width=Math.min(percent,100)+'%';
  const mib=bytes=>(bytes/1048576).toLocaleString(locale(),{maximumFractionDigits:2});
  storage.append(kv('writeLimit',percent+'%'),box('track',bar),small(mib(model.bytes)+' / '+mib(model.writeLimit)+' '+t('mib')))
 }else storage.append(kv('data',(model.bytes/1024).toLocaleString(locale(),{maximumFractionDigits:1})+' '+t('kb')));
 storage.append(kv('revs',revisions().length),kv('recycle',model.trash.length))
}
function matchState(r,s){
 if(!s)return true;
 if(s==='error')return !!r.error||['error','missing'].includes(r.state);
 if(s==='pending')return !!r.plan||r.state===s;
 if(s==='missing')return !!r.missing;
 return r.state===s
}
const parentKey=r=>kindOf(r.key)+'/'+((r.local||r.remote)?.inherits||'');
function baseProfile(row,payload){
 if(!payload?.inherits)return;
 const key=kindOf(row.key)+'/'+payload.inherits;
 return model.dependencies?.[key]||model.rows.find(r=>r.key===key)
}
const lockedRow=r=>r.locked||['conflict','error','queued','missing','pending'].includes(r.state)||
 (!r.local&&!r.remote);
const marked=r=>draft.has(r.key)?!r.pid:!!r.pid;
function stage(r,checked){
 if(checked===!!r.pid)draft.delete(r.key);
 else draft.set(r.key,r.pid)
}
function printers(){
 return [{id:'current',name:info.active},...Object.keys(model.previews||{}).map(id=>({id,name:nameOf(id)}))]
}
function printerBadge(id){
 return id==='current'?tag('chosenInOrca','green','check'):tag('otherPrinter','neutral')
}
function profileGroups(){
 const query=pf.search.trim().toLowerCase(),matches=name=>name.toLowerCase().includes(query);
 const candidates=model.rows.filter(r=>(!pf.type||pf.type===kindOf(r.key))&&matchState(r,pf.state));
 const rows=candidates.filter(r=>matches(nameOf(r.key)));
 const groups=[];
 function add(id,icon,label,items,printer=null,nested=false){
  const preview=!model.bound||(printer!==null&&printer!=='current');
  if(items.length)groups.push({id,icon,label,items,printer,nested,preview,folded:collapsed.has(id)})
 }
 if(pf.library){
  for(const kind of kinds)add(kind,kind,t(groupNames[kind]),rows.filter(r=>kindOf(r.key)===kind))
 }else{
  for(const {id,name} of printers()){
   const active=id==='current';
   if(!active&&pf.state)continue;
   const source=name&&matches(name)?candidates:rows;
   const items=source.filter(active?forActive:r=>r.key===id||Object.hasOwn(model.previews[id],r.key));
   add(id,'machine',name,items,id);
   if(collapsed.has(id))continue;
   for(const kind of ['filament','process']){
    add(active?kind:kind+'/'+id,kind,t(groupNames[kind]),items.filter(r=>kindOf(r.key)===kind),id,true)
   }
  }
  add('vaultOnly','storage',t('vaultOnly'),rows.filter(r=>!r.local&&r.remote&&!r.missing))
 }
 return groups
}
const groupRows=g=>g.printer&&!g.nested?g.items.filter(r=>kindOf(r.key)==='machine'):g.items;
const visibleProfiles=groups=>groups.flatMap(g=>g.folded||g.preview?[]:groupRows(g));
function profiles(main){
 const filterChange=()=>{resetGroups();opened=null;$('detail').hidden=true;grid()};
 const filter=(label,ops,k)=>select(label,[['',t(label)],...ops.map(o=>[o,t(o)])],pf[k],v=>{pf[k]=v;filterChange()});
 const states=Object.keys(statuses).filter(k=>k!=='unverified'||inventoryMissing());
 const scope=box('');scope.id='scope';const sheet=box('');sheet.id='sheet';
 const views=box('segment views');
 for(const library of [false,true]){
  const active=pf.library===library;
  const button=btn(library?'library':'byPrinter',library?'profiles':'machine',()=>filtered('',library),'flat'+(active?' chosen':''));
  button.setAttribute('aria-pressed',String(active));views.append(button)
 }
 main.append(title('profiles',views),
  box('tools',search('search',pf.search,v=>{pf.search=v;filterChange()}),filter('allTypes',kinds,'type'),
   model.bound&&filter('allStates',states,'state')),scope,sheet);
 grid();if(opened)showDetail()
}
function selectionControls(rows){
 if(!model.bound){$('scope').replaceChildren(small(t('localHint')));return}
 const editable=rows.filter(r=>!lockedRow(r));
 const changeAll=checked=>{
  if(actionBusy())return;
  for(const r of editable)stage(r,checked);
  grid()
 };
 const scope=$('scope');
 scope.replaceChildren(btn('selectAll',null,()=>changeAll(true),'link',blocked()||editable.every(marked)),
  btn('clear',null,()=>changeAll(false),'flat',blocked()||!editable.some(marked)),
  txt(t('selected')+' · '+rows.filter(marked).length+' '+t('of')+' '+rows.length,'muted small'));
 if(draft.size){
  scope.append(txt(t('draftCount')+' · '+draft.size,'push accent'),
   btn('discard',null,()=>{if(!actionBusy()){draft.clear();grid()}},'flat'))
 }else scope.append(txt(t('draftNote'),'push small muted'));
 $('head').querySelector('[data-sync]').replaceWith(syncButton())
}
function grid(){
 const groups=profileGroups(),sheet=$('sheet');
 selectionControls(visibleProfiles(groups));
 if(!groups.length){
  const filtering=pf.search||pf.type||pf.state;
  const action=filtering?btn('reset',null,()=>filtered('',pf.library),'link'):!pf.library&&btn('library','profiles',()=>filtered('',true),'link');
  sheet.className='card';sheet.replaceChildren(empty(model.rows.length?'noMatch':'noProfile','search',action));return
 }
 const cells=[];
 for(const group of groups){
  const {id,icon,label,items,nested,folded}=group;
  const toggle=btn('','right',()=>{
   if(folded)collapsed.delete(id);else collapsed.add(id);
   grid();[...$('profiles').querySelectorAll('[data-group]')].find(b=>b.dataset.group===id)?.focus({preventScroll:true})
  },'flat');
  toggle.dataset.group=id;toggle.setAttribute('aria-expanded',String(!folded));
  const count=group.preview?items.length:items.filter(marked).length+' / '+items.length;
  toggle.append(tile(icon,colors[icon]),txt(label,'groupTitle'),small(count));
  if(group.printer&&!nested){
   toggle.append(printerBadge(id));
   if(group.preview)toggle.append(txt(t('previewOnly'),'push small'))
  }
  const heading=tr(toggle);heading.className='heading'+(nested?' nested':'');heading.cells[0].colSpan=8;
  cells.push(heading);
  if(!folded)cells.push(...profileTree(group))
 }
 const node=table(['linked','name','availability','pc','printer','revision','when','status'],cells);node.id='profiles';
 node.tHead.rows[0].cells[2].title=t('compatibilityNote');
 const {scrollTop,scrollLeft}=sheet;
 sheet.className='card scroll sheet';sheet.replaceChildren(node);
 sheet.scrollTop=scrollTop;sheet.scrollLeft=scrollLeft
}
function profileTree(group){
 const rows=groupRows(group);
 const children=new Map(),remaining=new Set(rows.map(r=>r.key)),result=[];
 for(const row of rows){
  const parent=parentKey(row);
  if(!children.has(parent))children.set(parent,[]);
  children.get(parent).push(row)
 }
 function add(row,depth){
  if(!remaining.delete(row.key))return;
  result.push(profileRow(row,depth,group));
  for(const child of children.get(row.key)||[])add(child,depth+1)
 }
 const roots=rows.filter(r=>!remaining.has(parentKey(r)));
 for(const root of roots)add(root,0);
 // Даже при цикле наследования проблемные профили остаются видимыми.
 for(const row of rows)if(remaining.has(row.key))add(row,0);
 return result
}
function previewStatus(r,printer){
 return model.previews?.[printer]?.[r.key]||r.availability
}
function openProfile(key,preview=null){
 opened=key;detail={mode:'params',q:'',diff:false,preview};grid();showDetail()
}
function profileRow(r,depth,group){
  const k=r.key,name=group.printer&&!group.nested?t('printerProfile'):nameOf(k);
  const presence=exists=>txt(t(exists?'yes':'no'),exists?'present':'absent');
  const availability=previewStatus(r,group.printer);
  const available=txt(t(availability),['activePrinter','compatible'].includes(availability)?'present':'muted');
  const title=box('name',group.id==='vaultOnly'&&icon(kindOf(k)),el('b','',name));
  if(depth){
   title.classList.add('child');
   title.style.paddingLeft=Math.min(depth,3)*14+'px';
   title.title=t('parent')+' · '+nameOf(parentKey(r))
  }
  if(group.preview){
   const printer=group.printer||'library';
   const row=tr(icon('view'),title,available,presence(true),null);
   row.cells[4].colSpan=4;row.tabIndex=0;
   row.dataset.preview=k;row.dataset.printer=printer;
   row.classList.toggle('nested',group.nested);
   row.classList.toggle('active',opened===k&&detail.preview===printer);
   row.title=t(model.bound?'previewHint':'localHint');
   row.onclick=()=>openProfile(k,printer);
   row.onkeydown=e=>{
    if(e.key==='Enter'||e.key===' '){e.preventDefault();openProfile(k,printer);focusRow(k,printer)}
   };
   return row
  }
  const toggle=()=>{
   if(mark.disabled||actionBusy()){mark.checked=marked(r);return}
   stage(r,!marked(r));grid();focusRow(k)
  };
  const mark=check(t('linked')+' '+name,marked(r),toggle,lockedRow(r)||blocked());
  mark.onclick=e=>e.stopPropagation();
  const menu=tool('actions','more',e=>{e.stopPropagation();const b=e.currentTarget.getBoundingClientRect();menuFor(r,b.left,b.bottom,e.currentTarget)});
  menu.setAttribute('aria-haspopup','menu');
  if(r.locked){
   const dep=el('span','small dependency',icon('link'));dep.title=t('required');dep.setAttribute('aria-label',dep.title);title.prepend(dep)
  }
  title.append(menu);
  const remote=inventoryMissing()?txt('—','absent'):presence(r.remote);
  if(inventoryMissing())remote.title=t('unknown');
  const action=draft.has(k)?txt(t(r.pid?'toDetach':'toEnable'),r.pid?'removeMark small':'accent small'):null;
  const row=tr(mark,box('',title,action),available,presence(r.local),remote,r.version?'v'+r.version:'—',shortDate(r.at),status(r));
  row.cells[6].title=iso(r.at);row.tabIndex=0;row.dataset.key=k;
  if(group.nested)row.classList.add('nested');
  row.classList.toggle('selected',draft.has(k));row.classList.toggle('removing',draft.has(k)&&!!r.pid);
  row.classList.toggle('active',opened===k&&!detail.preview);
  row.setAttribute('aria-selected',String(marked(r)));
  row.onclick=e=>e.ctrlKey||e.metaKey?toggle():openProfile(k);
  row.oncontextmenu=e=>{e.preventDefault();menuFor(r,e.clientX,e.clientY,row)};
  row.onkeydown=e=>{
   if(e.target!==row)return;
   if(e.key==='Enter'){e.preventDefault();openProfile(k);focusRow(k)}
   if(e.key===' '){e.preventDefault();toggle()}
   if(e.key==='ContextMenu'||e.shiftKey&&e.key==='F10'){
    e.preventDefault();const p=row.getBoundingClientRect();menuFor(r,p.left+100,p.top,row)
   }
  };
  return row
}
function focusRow(k,preview){
 const row=[...document.querySelectorAll('#profiles tr')].find(({dataset:d})=>
  preview?d.preview===k&&d.printer===preview:d.key===k);
 row?.focus({preventScroll:true})
}
function hideMenu(back=false){
 const popup=$('popup');popup.hidden=true;popup.replaceChildren();
 if(back&&focusBack?.isConnected)focusBack.focus()
}
function menuFor(row,x,y,trigger){
 const p=$('popup');hideMenu();focusBack=trigger;p.hidden=false;
 const item=(key,ic,fn,disabled=false,danger=false)=>{
  const b=btn(key,ic,()=>{hideMenu(true);fn()},'flat'+(danger?' danger':''),disabled);b.setAttribute('role','menuitem');p.append(b)
 };
 const id=row.history, revisions=model.versions[id]||[],prior=revisions.slice(1).find(r=>r.payload);
 const blockedRow=blocked()||['conflict','queued','error'].includes(row.state);
 item('inspect','view',()=>openProfile(row.key));
 item('comparePC','compare',()=>comparePC(row),!row.local||!row.remote);
 item('upload','up',()=>direction(row,'upload'),blockedRow||!row.local);
 item('download','down',()=>direction(row,'download'),blockedRow||!row.remote||row.missing);
 item('history','history',()=>forProfile(id),!id);
 item('restore','sync',()=>recover(prior),!canRestore(prior)||blockedRow||!row.ref);
 item('rename','edit',()=>rename(row),blockedRow||!row.pid||!row.local||!row.ref);
 if(model.conflicts[row.pid])item('resolve','compare',()=>resolve(row),blocked());
 if(row.missing){
  item('keep','check',()=>removePlan([row],'keep'),blocked());
  item('drop','trash',()=>removePlan([row],'drop'),blocked(),true)
 }else item('remove','trash',()=>removePlan([row],row.pid?'detach':'remove_remote'),blockedRow||row.locked||!row.remote,true);
 p.style.left=Math.max(6,Math.min(x,innerWidth-p.offsetWidth-8))+'px';p.style.top=Math.max(6,Math.min(y,innerHeight-p.offsetHeight-8))+'px';
 p.querySelector('button').focus({preventScroll:true})
}
// WebPanel сначала открывает blank.html. Возврат туда выгружает весь интерфейс Pages.
function guardWebView(){
 const mouse=e=>{if(e.button===3||e.button===4)e.preventDefault()};
 for(const type of ['mousedown','mouseup','auxclick'])window.addEventListener(type,mouse,true);
 window.addEventListener('keydown',e=>{
  const altArrow=e.altKey&&!e.ctrlKey&&!e.metaKey&&['ArrowLeft','ArrowRight'].includes(e.key);
  if(altArrow||e.key==='BrowserBack'||e.key==='BrowserForward')e.preventDefault()
 },true);

 // Драйвер может передать команду непосредственно WebView2, минуя события мыши.
 const h=window.history;
 if(h.length<2)return;
 try{
  if(!h.state)h.replaceState({orcavault:'start'},'');
  if(h.state?.orcavault==='start')h.pushState({orcavault:'active'},'')
 }catch{return}
 const restore=()=>{if(h.state?.orcavault==='start')h.forward()};
 window.addEventListener('popstate',()=>{
  if(h.state?.orcavault!=='start')return;
  h.forward();
  // Несколько команд подряд могут отменить предыдущий переход WebView2.
  setTimeout(restore,100)
 })
}
if(window.chrome?.webview&&window.location.href==='about:blank')guardWebView();
document.addEventListener('pointerdown',e=>{if(!$('popup').contains(e.target))hideMenu()});
document.addEventListener('keydown',e=>{
 if(!$('popup').hidden){
  if(e.key==='Escape'||e.key==='Tab'){hideMenu(true);return}
  if(e.key==='ArrowDown'||e.key==='ArrowUp'){
   e.preventDefault();const list=[...$('popup').querySelectorAll('button:enabled')];
   list[(list.indexOf(document.activeElement)+(e.key==='ArrowDown'?1:-1)+list.length)%list.length].focus()
  }
 }else if(e.key==='Escape'&&!$('dialog').open&&opened)closePanel()
});
function closePanel(){const old=opened;opened=null;$('detail').hidden=true;grid();focusRow(old,detail.preview)}
const metaKeys=new Set(['name','inherits','from','version','print_settings_id','printer_settings_id','filament_settings_id']);
function fields(data){return Object.keys(data||{}).filter(k=>!metaKeys.has(k))}
const json=v=>JSON.stringify(v,null,2);
function normalize(v){
 if(v==null)return null;
 const parts=(Array.isArray(v)?v:String(v).split(',')).map(s=>s!==''&&Number.isFinite(Number(s))?String(Number(s)):String(s));
 return [...new Set(parts)].length===1?parts[0]:JSON.stringify(parts)
}
function fmt(k,v){
 if(v==null)return '—';
 const unit=['layer_height','z_offset','nozzle_diameter','printable_height'].includes(k)?' '+t('mm'):k==='nozzle_temperature'?' °C':'';
 return (Array.isArray(v)?v.join(', '):typeof v==='object'?json(v):String(v))+unit
}
function showDetail(){
 const panel=$('detail'),row=model.rows.find(r=>r.key===opened),preview=detail.preview;
 const other=preview?.startsWith('machine/');
 const branch=other&&model.previews?.[preview];
 const removed=other&&(!branch||opened!==preview&&!Object.hasOwn(branch,opened));
 if(!row||removed||(preview&&!row.local)){
  opened=null;panel.hidden=true;return
 }
 const data=row.local||row.remote||{},kind=kindOf(opened);
 panel.hidden=false;panel.setAttribute('aria-label',t('details'));
 const change=v=>{detail.mode=v;showDetail()};
 const content=box('stack');content.id='values';
 const modes=box('segment',...['params','json'].map(k=>btn(k,null,()=>change(k),'flat'+(detail.mode===k?' chosen':''))));
 function values(){
  content.replaceChildren();const diff=detail.diff;
  const query=detail.q.toLowerCase();
  const match=k=>(k+' '+t(k)+' '+fmt(k,data[k])).toLowerCase().includes(query)&&(!diff||!metaKeys.has(k)&&normalize(data[k])!==normalize(row.parent[k]));
  if(detail.mode==='json'){
   const keys=Object.keys(data).filter(match);
   content.append(keys.length?el('pre','',json(Object.fromEntries(keys.map(k=>[k,data[k]])))):empty(diff?'noDiff':'noMatch','search'));return
  }
  const groups={quality:[],material:[],hardware:[],advanced:[]};
  for(const k of fields(data).filter(match)){
   const category=['layer_height','wall_loops'].includes(k)?'quality':k.startsWith('filament')||k.includes('temperature')?'material':kind==='machine'?'hardware':'advanced';
   const n=kv(k,fmt(k,data[k]));n.title=k;
   if(diff&&k in row.parent)n.lastChild.prepend(small(fmt(k,row.parent[k])+' → '));
   groups[category].push(n)
  }
  for(const [key,items] of Object.entries(groups))if(items.length)content.append(box('',box('category',t(key)),...items));
  if(!content.children.length)content.append(empty(diff?'noDiff':'noMatch','search'))
 }
 panel.replaceChildren(box('stack',
  box('split',small(t('readOnly')),tool('close','close',closePanel)),
  box('row',tile(kind,colors[kind]),el('h2','',nameOf(row.key))),
  preview?box('row',icon('machine'),txt(other?nameOf(preview):info.active,'break')):
   box('wrap',status(row),(row.local||row.remote)&&small(t('source')+' · '+t(row.local?'pc':'printer'))),
  !preview&&row.error&&box('notice',translate(row.error)),
  kv('availability',t(previewStatus(row,preview))),kind!=='machine'&&small(t(other?'previewNote':'compatibilityNote')),
  kv('parent',data.inherits||'—'),modes,search('paramSearch',detail.q,v=>{detail.q=v;values()}),
  el('label','row small',check(t('diffOnly'),detail.diff,v=>{detail.diff=v;values()}),t('diffOnly')),content,
  preview?small(t(model.bound?'previewHint':'localHint')):detailActions(row)));
 values()
}
function detailActions(row){
 const tools=box('wrap');
 if(row.renameTarget)tools.append(renameButton(row));
 if(row.missing)tools.append(btn('keep',null,()=>removePlan([row],'keep'),'',blocked()),btn('drop',null,()=>removePlan([row],'drop'),'danger',blocked()));
 if(model.conflicts[row.pid])tools.append(btn('resolve','compare',()=>resolve(row),'primary',blocked()));
 if(model.reviews?.[row.pid])tools.append(btn('review_code','compare',()=>reviewCode(row.pid),'primary',blocked()));
 if(row.history)tools.append(btn('history','history',()=>forProfile(row.history)));
 if(row.local&&row.remote)tools.append(btn('compare','compare',()=>comparePC(row)));
 return tools
}
function ask(heading,body,fn,danger=false,confirmKey='confirm'){
 const dialog=$('dialog'),cancel=btn(fn?'cancel':'close',null,()=>dialog.close());
 const ok=btn(confirmKey,'check',()=>{
  if(busy)return;
  if(fn()!==false)dialog.close()
 },danger?'danger':'primary');
 dialog.replaceChildren(el('header','',el('h2','break',heading),tool('close','close',()=>dialog.close())),
  el('section','stack',body),el('footer','',cancel,fn&&ok));
 if(!dialog.open)dialog.showModal();
 cancel.focus();return ok
}
function diffTable(a,b,left,right,only=false){
 const rows=[];
 for(const k of [...new Set([...Object.keys(a),...Object.keys(b)])].sort()){
  const change=!(k in a)?'added':!(k in b)?'removed':json(a[k])!==json(b[k])?'changed':'';
  if(!change&&only)continue;
  const [cls,ic]={added:['green','plus'],removed:['red','minus'],changed:['amber','compare']}[change]||[];
  const row=tr(box('break',t(k),change&&tag(change,cls,ic)),fmt(k,a[k]),fmt(k,b[k]));
  if(change)row.dataset.change=change;
  rows.push(row)
 }
 return rows.length?table(['field',left,right],rows,'diff'):empty('noDiff','compare')
}
function comparePC(row){ask(nameOf(row.key)+' · '+t('compare'),diffTable(row.local,row.remote,'pc','printer'))}
function codeText(code){
 return box('stack',...Object.entries(code).map(([field,text])=>box('',small(field),
  el('pre','',typeof text==='string'?text:json(text)))))
}
function reviewCode(pid){
 const review=model.reviews[pid],rev=model.versions[pid].find(r=>r.op===review.op);
 ask(t('review_code')+' · '+review.name,box('stack',
  small([model.address,model.vault,deviceName(rev?.device),review.op].join(' · ')),
  box('notice',t('codeWarning')),el('b','',t('pc')),codeText(review.before),
  el('b','',t('printer')),codeText(review.after)),
  ()=>approve('review_code',{pid,token:review.token}))
}
function summary(up,down,del){
 return box('wrap',tag(t('uploads')+' · '+up,'green','up'),tag(t('downloads')+' · '+down,'blue','down'),tag(t('deletions')+' · '+del,del?'red':'neutral','trash'))
}
function plan(rows,dir=null,removals=[]){
 const keys=rows.map(r=>r.key),choices={},body=box('stack'),counter=box(''),entries=box('stack');
 const detach=Object.fromEntries(removals.map(r=>[r.pid,r.ref]));
 if(!dir&&draft.size){
  const visible=new Set(visibleProfiles(profileGroups()));
  if([...rows,...removals].some(r=>!visible.has(r)))body.append(small(t('selectScope')))
 }
 body.append(counter,entries);
 if(removals.length){
  body.append(box('notice',icon('warning'),txt(t('warning'),'flex')));
  for(const row of removals)body.append(box('row',icon(kindOf(row.key)),el('b','break',nameOf(row.key)),txt(t('toDetach'),'push removeMark')))
 }
 function build(){
  let up=0,down=0,unresolved=false,overwrite=false,required=false;
  entries.replaceChildren();const seen=new Set();
  function add(row){
   if(row.pid in detach)required=true;
   if(row.pid||seen.has(row.key))return;
   seen.add(row.key);
   const conflict=row.local&&row.remote&&row.state!=='same';
   if(keys.includes(row.key)&&dir&&conflict)choices[row.key]=dir==='upload'?'local':'remote';
   const source=choices[row.key]==='remote'?row.remote:row.local||row.remote;
   const parent=baseProfile(row,source);
   if(parent)add(parent);
   let action=row.local?(row.remote?'match':'upload'):'download';
   const line=box('stack',box('row',!keys.includes(row.key)&&icon('link'),el('b','break',nameOf(row.key)),small(t(kindOf(row.key)))));
   if(conflict){
    overwrite=true;
    action={local:'upload',remote:'download'}[choices[row.key]];
    line.append(diffTable(row.local,row.remote,'pc','printer',true));
    if(!dir||!keys.includes(row.key))line.append(select('choose',[['',t('choose')],['local',t('uploadNote')],['remote',t('downloadNote')]],choices[row.key]||'',v=>{choices[row.key]=v;build()}));
    if(!action)unresolved=true
   }
   if(action==='upload')up++;if(action==='download')down++;
   const side=action==='upload'?'local':'remote',keysWithCode=row.code?.[side];
   if(keysWithCode?.length){
    const code=Object.fromEntries(keysWithCode.map(k=>[k,row[side][k]]));
    line.append(el('details','',el('summary','',t('review_code')),codeText(code)))
   }
   if(row.availability==='incompatible')line.append(small(t('incompatible')+' · '+info.active));
   if(action)line.firstChild.append(txt(t(action),'push small muted'));entries.append(line)
  }
  rows.forEach(add);
  if(down)entries.append(small(t('restart')));
  counter.replaceChildren(summary(up,down,removals.length));
  if(overwrite)counter.append(box('notice',t('overwrite')));
  if(required)counter.append(box('notice',t('needsParent')));
  ok.disabled=unresolved||required
 }
 const ok=ask(t('plan'),body,()=>dir?approve('enable',{keys,choices}):approve('selection',{keys,choices,detach}),removals.length>0);
 build()
}
function direction(row,action){
 if(!row.pid){plan([row],action);return}
 if(row.state==='same'){send('manual');return}
 ask(t(action)+' · '+nameOf(row.key),box('stack',box('notice',t('overwrite')),diffTable(row.local||{},row.remote||{},'pc','printer'),
  action==='download'&&small(t('restart'))),()=>approve(action,{pid:row.pid,op:row.ref}))
}
function removePlan(rows,action){
 const keep=action==='keep';
 const body=box('stack',summary(0,0,keep?0:rows.length),
  box('notice',t(({drop:'dropNote',keep:'keepNote'})[action]||'warning')));
 for(const r of rows)body.append(box('row',icon(kindOf(r.key)),txt(nameOf(r.key),'break')));
 const fields=action==='remove_remote'?{pid:rows[0].history,op:rows[0].ref}:{pids:rows.map(r=>r.pid),expected:Object.fromEntries(rows.map(r=>[r.pid,r.ref]))};
 ask(t(action==='remove_remote'?'remove':action),body,()=>approve(action,fields),!keep)
}
function renamePair(row){
 return t(kindOf(row.key))+' · '+nameOf(row.key)+' → '+nameOf(row.renameTarget)
}
function renameButton(row){
 return btn('linkRename','link',()=>{
  ask(t('linkRename'),box('stack',el('b','break',renamePair(row)),small(t('linkRenameNote'))),
   ()=>approve('link_rename',{pid:row.pid,op:row.ref,target:row.renameTarget}))
 },'flat',blocked())
}
function rename(row){
 const n=input('newName',nameOf(row.key));n.maxLength=180;
 ask(t('rename'),box('stack',small(t('renameNote')),label('newName',n)),()=>approve('rename',{pid:row.pid,op:row.ref,name:n.value.trim()}))
}
function reviewCopy(row,c){
 const choices={},fields=Object.keys(c.fields);
 const keys=new Set([c.before,c.ours,c.theirs].flatMap(obj=>Object.keys(obj)));
 const changed=[...keys].filter(k=>json(c.before[k])!==json(c.ours[k])||json(c.before[k])!==json(c.theirs[k]));
 const ready=()=>fields.every(k=>choices[k]);
 const rows=changed.sort((a,b)=>Number(fields.includes(b))-Number(fields.includes(a))).map(k=>{
  const show=obj=>Object.hasOwn(obj,k)?fmt(k,obj[k]):'∅';
  const result=txt(show(c.result));
  const item=tr(t(k),show(c.before),show(c.ours),show(c.theirs),result);
  if(fields.includes(k)){
   item.dataset.change='changed';
   result.replaceChildren(select(k,[['',t('choose')],['left',t('yourCopy')],['right',t('printer')]],'',value=>{
    choices[k]=value;ok.disabled=!ready();
    selected.replaceChildren(value?show(value==='left'?c.ours:c.theirs):'')
   }));
   const selected=el('b','');
   result.append(selected)
  }
  return item
 });
 const body=box('stack',small(t(fields.length?'checkCopy':'checkMerged')),
  table(['field','was','yourCopy','printer','mergeResult'],rows,'diff merge-preview'));
 const ok=ask(t('staleCopy')+' · '+nameOf(row.key),body,
  ()=>approve('resolve',{pid:row.pid,refs:c.refs,choices}),false,'mergeSend');
 ok.disabled=!ready();
 reviewed.add(c.refs.join('/'))
}
function resolve(row){
 if(model.conflicts[row.pid].before)return reviewCopy(row,model.conflicts[row.pid]);
 const c=model.conflicts[row.pid],body=box('stack',small(t('choiceNote'))),choices={};
 const ok=ask(t('resolve')+' · '+nameOf(row.key),body,()=>approve('resolve',{pid:row.pid,refs:c.refs,choices}));ok.disabled=true;
 for(const [field,values] of Object.entries(c.fields)){
  const show=k=>values[k].present?fmt(field,values[k].value):'∅';
  body.append(el('b','',t(field==='*'?'whole':field)),kv('base',show('base')),kv(t('branch')+' A',show('left')),kv(t('branch')+' B',show('right')),
   select('choose',[['',t('choose')],['left',t('branch')+' A'],['right',t('branch')+' B']],'',v=>{choices[field]=v;ok.disabled=Object.keys(c.fields).some(k=>!choices[k])}))
 }
}
function canRestore(r){
 return !!r?.payload&&!blocked()&&!model.conflicts[r.pid]&&!model.reviews?.[r.pid]
}
function recover(r){
 if(!canRestore(r))return;
 const head=model.versions[r.pid][0];
 ask(t('restore')+' · '+r.name,box('stack',el('p','',t('restoreNote')),small('v'+r.depth+' · '+iso(r.at)),el('pre','',json(r.payload))),
  ()=>approve('restore',{pid:r.pid,op:r.op,expected:head.op}))
}
function eventName(k){return t(({detach:'reasonDetach',drop:'reasonDrop'})[k]||k)}
function forProfile(pid){hf={pid,device:'',time:''};chosen=[];go('history')}
function historyView(main){
 if(inventoryMissing()){
  main.append(title('history'),box('card',empty('historyUnavailable','history')));
  return
 }
 const items=revisions(),ids=Object.keys(model.versions),byDevice=[...new Set(items.map(r=>r.device))];
 const since=hf.time==='1'?new Date().setHours(0,0,0,0)/1000:Date.now()/1000-86400*Number(hf.time);
 const versions=items.filter(r=>(!hf.pid||r.pid===hf.pid)&&(!hf.device||r.device===hf.device)&&(!hf.time||r.at>=since));
 chosen=chosen.filter(k=>versions.some(v=>v.op===k));
 function pick(k){return v=>{hf[k]=v;chosen=[];render()}}
 const selectors=box('tools',
  select('allProfiles',[['',t('allProfiles')],...ids.map(id=>[id,model.versions[id][0].name])],hf.pid,pick('pid')),
  select('allDevices',[['',t('allDevices')],...byDevice.map(id=>[id,deviceName(id)])],hf.device,pick('device')),
  select('allTime',[['',t('allTime')],['1',t('today')],['7',t('week')],['30',t('month')]],hf.time,pick('time')),
  btn('reset',null,()=>forProfile(''),'link'));
 function compare(){
  const [a,b]=versions.filter(r=>chosen.includes(r.op)).sort((a,b)=>a.at-b.at||a.depth-b.depth);
  ask(t('compare'),diffTable(a.payload||{},b.payload||{},a.name+' · v'+a.depth,b.name+' · v'+b.depth,true))
 }
 const compareBtn=btn(t('compare')+' · '+chosen.length+'/2','compare',compare,'primary',chosen.length!==2);
 main.append(title('history',compareBtn),selectors);
 if(!versions.length){main.append(box('card',empty(items.length?'noMatch':'noVersions','history')));return}
 main.append(box('tools',small(t('activatePair'))));
 const rows=versions.map(r=>{
  const marked=chosen.includes(r.op),id=r.pid,head=model.versions[id][0];
  const mark=check(t('selectRevision')+' '+r.name+' v'+r.depth,marked,v=>{chosen=v?[...chosen,r.op]:chosen.filter(op=>op!==r.op);render()},!marked&&chosen.length>=2);
  const title=r.name+' · v'+r.depth;
  const inspect=btn(title,null,()=>ask(title,el('pre','',json(r.payload||{event:eventName(r.event)}))),'link');
  const restore=btn('restore','sync',()=>recover(r),'flat',!canRestore(r)||head.op===r.op);
  const row=tr(mark,inspect,iso(r.at),deviceName(r.device),eventName(r.event),restore);row.dataset.op=r.op;
  if(marked)row.className='green';return row
 });
 main.append(box('card scroll',table(['','profile','time','device','operation',''],rows)))
}
function trashView(main){
 if(inventoryMissing()){
  main.append(title('trash'),box('card',empty('inventoryUnavailable','trash')));
  return
 }
 main.append(title('trash',small(t('total')+' · '+model.trash.length)),box('tools',small(t(model.compact===false?'retentionOff':'retention'))));
 if(!model.trash.length){main.append(box('card',empty('noTrash','trash')));return}
 const rows=[...model.trash].sort((a,b)=>b.at-a.at).map(r=>{
  const rev=model.versions[r.pid].find(v=>v.payload);
  return tr(box('row',icon(r.kind),el('b','break',r.name)),eventName(r.event),iso(r.at),iso(r.at+30*86400),
   box('wrap',btn('history','history',()=>forProfile(r.pid),'flat'),btn('restore','sync',()=>recover(rev),'',!canRestore(rev))))
 });
 main.append(box('card scroll',table(['profile','reason','deletedAt','expiry',''],rows)))
}
function logEntries(){
 const entries=[];
 for(const [at,event,subject,notice] of model.log){
  // В старом журнале записывался запуск таймера без результата проверки.
  const last=entries.at(-1);
  if(event==='Проверка · timer'&&last?.event===event){last.count++;continue}
  const quiet=event==='Синхронизация без изменений';
  entries.push({at,event,notice,subject:quiet?'':subject,count:quiet?Number(subject):1})
 }
 return entries
}
function logView(main){
 const entries=logEntries();
 main.append(title('log',small(t('total')+' · '+entries.length)));
 if(!entries.length){main.append(box('card',empty('empty','log')));return}
 const rows=entries.map(({at,event,subject,notice,count})=>{
  const [group,code]=event.split(' · '),reason=model.errors[subject];
  const error=group==='Ошибка'?event.slice('Ошибка · '.length):notice&&reason===event?event:'';
  const profile=subject?.includes('/')?nameOf(subject):error?'—':translate(subject);
  if(error)return tr(iso(at),t('Синхронизация'),profile,tag('error','red','warning'),translate(error),
   reason===error?btn('retry','sync',()=>send('manual'),'link'):'');
  const op=code?translate(group)+' · '+t(({manual:'sync',host:'host',enable:'enable'})[code]||code):translate(event);
  const result=group==='В очереди'?tag('queued','blue','clock'):
   event==='Ожидает перезапуска'?tag('pending','blue','clock'):
   notice&&event!=='Связь восстановлена'?tag('notice','amber','warning'):tag('ok','green','check');
  return tr(iso(at),count>1?op+' × '+count:op,profile,result,'—','')
 });
 main.append(box('card scroll',table(['time','operation','profile','result','reason',''],rows)))
}
function endpoint(value){
 let address=value.trim().toLowerCase();
 if(!address.includes('://'))address='http://'+address;
 // Отбрасываем userinfo, пути и параметры до передачи сообщения Host.
 return /^https?:\/\/(?:[a-z0-9][a-z0-9.-]*|\[[a-f0-9:]+\])(?::\d+)?\/?$/.test(address)?address.replace(/\/$/,''):''
}
function confirmVault(msg,target){
 if(!target||target.active!==msg.active||target.address!==msg.address||target.active!==info.active){
  toast(t('Подключение сменилось'));send('status');return
 }
 const expires=Date.now()+55000,token=requestId;
 ask(t('createVault'),box('stack',kv('printer',target.active),kv('address',target.address),small(t('createNote'))),()=>{
  if(Date.now()>=expires||requestId!==token||info.active!==target.active||!$('dialog').open){
   toast(t('checkAgain'));return
  }
  send('connect',{...target,create:true})
 })
 // При отказе сразу освобождаем временные реквизиты в сервисе.
 if(target.auth!=='trusted')$('dialog').addEventListener('close',()=>{
  if(requestId===token&&!busy)send('status')
 },{once:true})
}
function nativeConnection(){
 const detected=info.detected,card=box('card block stack settings',
  el('h2','row',icon('connection'),t(model.bound?'connection':'start')));
 if(model.mismatch){card.append(box('notice',t('invalidHost')));return card}
 settings??={};
 const addr=input('address',settings.address??(model.address||detected||''));
 addr.placeholder='printer.local';addr.spellcheck=false;
 const secret=input('credential','','password');
 secret.autocomplete='off';secret.spellcheck=false;secret.maxLength=4096;
 const field=label('credential',secret),hint=small('');
 const issue=box('notice');issue.setAttribute('role','alert');
 const auth=picker('auth',['trusted','api-key','jwt'],settings.auth||model.auth||'trusted',value=>{
  settings.auth=value;clearIssue();update()
 });
 function clearIssue(){
  delete settings.error;issue.hidden=true;issue.replaceChildren();
  submit.replaceChildren(icon('connection'),txt(t('connect')))
 }
 function update(){
  secret.value='';field.hidden=auth.value==='trusted';
  hint.replaceChildren(t(field.hidden?'profileChoice':'sessionOnly'))
 }
 function connect(){
  if(busy)return;
  const address=endpoint(addr.value),mode=address===detected?'orca':'manual';
  if(!address){secret.value='';toast(t('invalidAddress'));addr.focus();return}
  const credentials={};
  if(auth.value!=='trusted'){
   if(!/^https:|^http:\/\/(?:127\.0\.0\.1|\[::1\])(?::\d+)?$/.test(address)){
    secret.value='';toast(t('requireHttps'));return
   }
   if(!secret.value){toast(t('needCredential'));secret.focus();return}
   credentials.secret=secret.value;secret.value=''
  }
  settings.address=address;settings.auth=auth.value;
  clearIssue();
  connecting={active:info.active,address,mode,auth:auth.value,detected};
  if(model.address&&address!==model.address)connecting.previous=model.address;
  send('connect',{...connecting,...credentials})
 }
 addr.oninput=()=>{settings.address=addr.value;secret.value='';clearIssue()};
 secret.oninput=clearIssue;
 secret.onkeydown=e=>{if(e.key==='Escape')secret.value=''};
 const submit=btn(settings.error?'retry':'connect','connection',connect,'primary',busy);
 issue.hidden=!settings.error;
 if(settings.error)issue.append(icon('warning'),txt(translate(settings.error),'flex'));
 submit.dataset.connect='';update();
 card.append(small(t(detected?'host':'manual')+' · '+info.active),
  box('wrap',label('address',addr),label('auth',auth),field),issue,box('wrap',submit,hint));
 if(model.resolvedIp)card.append(kv('resolvedIp',model.resolvedIp));
 if(detected){
  const restore=btn('useProfileAddress','machine',()=>{
   addr.value=detected;addr.oninput();addr.focus()
  },'link');
  card.append(box('wrap',small(t('profileAddress')+' · '+detected),restore))
 }
 return card
}
function legacyConnection(){
 const method=picker('mode',['host','manual'],settings.mode,v=>{settings.mode=v;render()});
 const addr=input('address',settings.mode==='host'?info.addresses[info.slot]||'':settings.address);
 addr.disabled=settings.mode==='host';addr.oninput=()=>settings.address=addr.value;
 const connect=btn('check','connection',()=>send('connect',{mode:settings.mode==='host'?'orca':'manual',address:addr.value.trim()}),'primary');
 return box('card block stack',el('h2','row',icon('connection'),t('connection')),box('wrap',label('mode',method),label('address',addr)),box('wrap',connect,small(t('onlyLocal'))))
}
function printerList(){
 const list=box('card block stack printerList',el('h2','row',icon('machine'),t('machines')));
 const all=printers();
 for(const {id,name} of all){
  const show=btn('',null,()=>{
   profileFilters(false);
   for(const printer of all)if(printer.id!==id)collapsed.add(printer.id);
   go('profiles')
  },'flat');
  show.append(txt(name,'flex break'),printerBadge(id),icon('right'));list.append(show)
 }
 list.append(small(t('printerHint')));
 return list
}
function settingsView(main){
 settings??={mode:info.slot?'host':'manual',address:model.address||info.addresses?.[info.slot]||''};
 const container=box('stack settings');
 const connection=info.native?nativeConnection():legacyConnection();
 function change(k,v){send('prefs',{...pref,[k]:v})}
 const langChoice=select('lang',[['auto',t('auto')],['ru',t('languageRu')],['en',t('languageEn')]],pref.lang,v=>change('lang',v));
 const themeChoice=picker('theme',['auto','light','dark'],pref.theme,v=>change('theme',v));
 const appearance=box('card block stack',el('h2','row',icon('settings'),t('appearance')),box('wrap',label('lang',langChoice),label('theme',themeChoice)));
 container.append(connection);
 if(model.rows)container.append(printerList());
 container.append(appearance);
 if(model.bound&&inventoryMissing()){
  container.append(box('card block stack',el('h2','row',icon('history'),t('history')),small(t('inventoryUnavailable'))))
 }else if(model.bound&&model.compact===false&&!model.supportsLimit){
  container.append(box('card block stack',el('h2','row',icon('history'),t('history')),small(t('retentionOff'))))
 }else if(model.bound){
  settings.limit??=String(model.limit??25);
  const limit=select('limit',[10,25,50,100,0].map(n=>[n+'',n||t('noLimit')]),settings.limit,v=>settings.limit=v);
  const migrate=model.compact===false;
  const apply=btn(migrate?'enableCleanup':'apply','check',()=>{
   const limit=Number(settings.limit);
   ask(t('limit')+' · '+(limit||t('noLimit')),el('p','',t(migrate?'enableCleanupConfirm':'limitConfirm')),
    ()=>approve('limit',{limit,cleanup:migrate}),migrate||limit>0)
  },'',blocked());
  container.append(box('card block stack',el('h2','row',icon('history'),t('history')),small(t('limitNote')),
   small(t(migrate?'retentionOff':'retention')),box('wrap',txt(t('limit')),limit,apply)))
 }
 main.append(title('settings'),container)
}
window.addEventListener('load',()=>{
 orca.onMessage(receive);send('hello');
 setInterval(()=>{
  const focus=document.activeElement;
  const editing=focus?.tagName==='SELECT'||(focus?.tagName==='INPUT'&&focus.type!=='checkbox');
  if(busy||info.disabled)return;
  if(!document.hidden&&!$('dialog').open&&$('popup').hidden&&!editing)send('status');
  else if(info.native&&model.bound)orca.postMessage({action:'observe'})
 },4000);
 setInterval(()=>{if(pref.theme==='auto')document.documentElement.dataset.theme=autoTheme()},1200)
});
