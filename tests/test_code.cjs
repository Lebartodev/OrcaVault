/* Исполняем JS диалога в Node без браузера, сети и настоящего Orca Host. */
const assert=require("node:assert/strict");
const fs=require("node:fs");
const path=require("node:path");
const vm=require("node:vm");
const read=file=>fs.readFileSync(path.join(__dirname,"..","ui",file),"utf8");

class Element{
 constructor(tag){this.tag=tag;this.children=[];this.dataset={};this.style={}}
 get firstChild(){return this.children[0]}
 setAttribute(){}
 append(...items){this.children.push(...items)}
 replaceChildren(...items){this.children=items}
 focus(){}
 addEventListener(event,fn){assert.equal(event,"close");this.onclose=fn}
 close(){this.open=false;const fn=this.onclose;this.onclose=null;fn?.()}
 showModal(){this.open=true}
 find(tag){return [this,...this.children.filter(n=>n instanceof Element).flatMap(n=>n.find())]
  .filter(n=>!tag||n.tag===tag)}
 set innerHTML(_){assert.fail("Unexpected HTML parsing")}
}
const dialog=new Element("dialog"),sent=[];
let onLoad,refresh;
const ctx=vm.createContext({
 window:{addEventListener(name,fn){if(name==="load")onLoad=fn}},
 document:{getElementById:()=>dialog,createElement:t=>new Element(t),createElementNS:(_,t)=>new Element(t),
           addEventListener(){},querySelectorAll:()=>[]},
 messages:{ru:JSON.parse(read("locales/ru.json")),en:JSON.parse(read("locales/en.json"))},
 setInterval(fn,ms){if(ms===4000)refresh=fn},setTimeout(){},
 orca:{onMessage(){},postMessage:msg=>sent.push(msg)}
});
vm.runInContext(read("app.js"),ctx);
// Кнопки навигации мыши и клавиатуры не должны покидать страницу Pages.
{
 const listeners={};
 const win={chrome:{webview:{}},location:{href:"about:blank"},history:{length:1},
  addEventListener(type,fn){(listeners[type]??=[]).push(fn)}};
 vm.runInNewContext(read("app.js"),{window:win,document:ctx.document,messages:ctx.messages});
 const blocked=(type,data)=>{
  const event={...data,type,preventDefault(){this.defaultPrevented=true}};
  for(const handle of listeners[type]||[])handle(event);
  return !!event.defaultPrevented
 };
 for(const type of ["mousedown","mouseup","auxclick"]){
  for(const button of [0,1,2,3,4])assert.equal(blocked(type,{button}),button>=3,type+" "+button)
 }
 for(const key of ["ArrowLeft","ArrowRight"]){
  assert.equal(blocked("keydown",{key}),false);
  assert.equal(blocked("keydown",{key,altKey:true}),true);
  assert.equal(blocked("keydown",{key,altKey:true,ctrlKey:true}),false)
 }
 for(const key of ["BrowserBack","BrowserForward"])assert.ok(blocked("keydown",{key}));
 for(const key of ["Escape","Backspace","Enter"])assert.equal(blocked("keydown",{key}),false);
 console.log("WebView navigation buttons and regular editing keys OK");
}
for(const language of ["ru","en"]){
 const sample="; synthetic\n</pre><img src=x>";
 ctx.sample=sample;
 ctx.language=language;
 vm.runInContext('busy=false;lang=language;info={installed:true};model={generation:7,stamp:"seen",'+
  'address:"local",vault:"vault",reviews:{p:{name:"Тест",op:"r",token:"proof",'+
  'before:{start_gcode:"; old"},after:{start_gcode:sample}}},versions:{p:[{device:"abc",op:"r"}]}};reviewCode("p")',ctx);
 assert.equal(dialog.open,true);
 assert.deepEqual(dialog.find("pre").map(n=>n.children[0]),["; old",sample]);
 assert.equal(dialog.find("img").length,0);
 assert.equal(sent.length,0);
 const buttons=dialog.find("footer")[0].find("button");
 buttons[0].onclick();
 assert.equal(sent.length,0);
 vm.runInContext('reviewCode("p")',ctx);
 dialog.find("footer")[0].find("button")[1].onclick();
 assert.deepEqual({...sent.pop()},{action:"review_code",pid:"p",token:"proof",confirmed:true,generation:7,stamp:"seen"});
 console.log(language,"text, cancel, confirm OK");

 const local={key:"process/Child",local:{inherits:"Parent"}};
 const parent={key:"process/Parent",remote:{wall_loops:"5"}};
 function checkPlan(rows,restart){
  ctx.rows=rows;
  vm.runInContext("busy=false;model.rows=rows;plan([rows[0]])",ctx);
  const note=ctx.messages[language].installed_restart;
  assert.equal(dialog.find("small").some(n=>n.children[0]===note),restart,
   "Restart instructions require a download, including a parent");
  dialog.close();
 }
 checkPlan([local],false);
 checkPlan([parent],true);
 checkPlan([local,parent],true);
 ctx.hidden={key:"process/Hidden",local:{inherits:"Base"},availability:"compatible",code:{local:[]}};
 vm.runInContext(`
   reset();busy=false;section="profiles";model.online=true;model.rows=[hidden];
   model.dependencies={"process/Base":{key:"process/Base",local:{}}};
   stage(hidden,true);syncSelection()
 `,ctx);
 assert.ok(dialog.open,"A required hidden base always needs review");
 assert.deepEqual(dialog.find("b").map(n=>n.children[0]),["Base","Hidden"]);
 dialog.close();
 vm.runInContext('reset();section="overview"',ctx);
 assert.equal(sent.length,0);
 console.log(language,"restart notice OK");
}

// Повторный показ одной локальной строки у двух принтеров не расширяет массовый выбор.
vm.runInContext(`
 reset();info={active:"A"};model={bound:true,rows:[
  {key:"machine/A",availability:"activePrinter"},{key:"machine/B",availability:"otherPrinter"},
  {key:"filament/PLA",availability:"compatible"},{key:"filament/TPU",availability:"incompatible"}
 ],previews:{"machine/B":{"filament/PLA":"compatible","filament/TPU":"compatible"}}}
`,ctx);
const visibleKeys=()=>vm.runInContext("visibleProfiles(profileGroups()).map(r=>r.key).join(',')",ctx);
assert.equal(visibleKeys(),"machine/A,filament/PLA");
vm.runInContext('pf.search="TPU"',ctx);
assert.equal(visibleKeys(),"");
assert.equal(vm.runInContext("profileGroups().at(-1).items[0].key",ctx),"filament/TPU");
vm.runInContext('pf.search="";model.bound=false',ctx);
assert.equal(visibleKeys(),"");
vm.runInContext("reset();section='overview';info={};model={bound:false}",ctx);

// После отмены диалога WebView возвращает фокус на флажок синхронизации.
const popup={hidden:true},renderView=ctx.render;
ctx.document.getElementById=id=>id==="popup"?popup:dialog;
dialog.close();
vm.runInContext("busy=false",ctx);
onLoad();
assert.equal(sent.pop().action,"hello");
vm.runInContext("busy=false",ctx);
for(const [tagName,type] of [["INPUT","search"],["INPUT","text"],["SELECT","select-one"]]){
 ctx.document.activeElement={tagName,type};
 refresh();
 assert.equal(sent.length,0);
}
ctx.document.activeElement={tagName:"INPUT",type:"checkbox"};
dialog.showModal();
refresh();
assert.equal(sent.length,0);
dialog.close();
refresh();
assert.equal(sent.pop()?.action,"status","Checkbox focus must not suppress the next Host snapshot");
console.log("Host refresh after checkbox cancel OK");

// Пока запрошенный status выполнялся, пользователь открыл подтверждение.
ctx.clearTimeout=ctx.clearInterval=()=>{};
popup.replaceChildren=()=>{};
vm.runInContext(`
 appearance=render=()=>{};
 model={bound:true,active:"A",vault:"one",generation:1,stamp:"old"};
 info={active:"A"};
 ask("Confirm", "old", ()=>approve("enable",{keys:["process/Old"]}));
 receive({...model,stamp:"new"});
`,ctx);
assert.equal(dialog.open,false,"A new snapshot must invalidate an old confirmation");
assert.equal(sent.length,0);
console.log("Late status invalidates stale dialog OK");

// Штатный плагин. Состояние Host и ответы симулируются, доступа к сети нет.
const feedback=new Element("div");
ctx.document.getElementById=id=>({popup,dialog,feedback})[id];
const run=code=>vm.runInContext(code,ctx);
const respond=(req,reply)=>ctx.receive({...reply,requestId:req.requestId});
for(const language of ["ru","en"]){
 ctx.language=language;
 run(`reset();lang=language;busy=false;info={native:true,active:"A"};model={bound:true,online:true,
  active:"A",generation:1,vault:"one",stamp:"old",rows:[{key:"process/Standard",pid:"p"}]};
  send("manual")`);
 const reply=run(`({...model,stamp:"seen",conflicts:{p:{refs:["copy","head"],fields:{wall_loops:{}},
  before:{wall_loops:"3",layer_height:"0.20"},ours:{wall_loops:"5",layer_height:"0.20"},
  theirs:{wall_loops:"4",layer_height:"0.16"},result:{layer_height:"0.16"}}}})`);
 respond(sent.pop(),reply);
 assert.ok(dialog.open,"An outdated save needs a review");
 assert.equal(dialog.find("tr").length,3);
 const ok=dialog.find("footer")[0].find("button")[1];
 assert.ok(ok.disabled);
 const choice=dialog.find("select")[0];
 choice.value="right";choice.onchange();
 assert.ok(!ok.disabled);
 assert.equal(sent.length,0);
 ok.onclick();
 const save=sent.pop();
 assert.equal(save.action,"resolve");
 assert.deepEqual([...save.refs],["copy","head"]);
 assert.equal(save.choices.wall_loops,"right");
 respond(save,{error:"Данные изменились. Обновите список"});
 const refreshReview=sent.pop();
 assert.equal(refreshReview.action,"manual","Refresh the server version before the next confirmation");
 reply.conflicts.p.fields={};
 reply.conflicts.p.ours.wall_loops="3";
 reply.conflicts.p.result.wall_loops="4";
 reply.conflicts.p.refs=["copy2","head"];
 respond(refreshReview,reply);
 assert.ok(dialog.open,"Independent changes also require confirmation");
 assert.equal(dialog.find("select").length,0);
 assert.ok(!dialog.find("footer")[0].find("button")[1].disabled);
 dialog.close();
 run('send("status")');respond(sent.pop(),reply);
 assert.ok(!dialog.open,"A dismissed preview should not reopen on every poll");
 console.log(language,"Review of a stale working copy OK");
}
for(const language of ["ru","en"]){
 ctx.language=language;
 run('busy=false;lang=language;info={native:true,installed:true,active:"A",detected:"http://lab.local"};'+
     'model={bound:false,detected:info.detected};settings=null');
 assert.equal(run("t('restart')"),ctx.messages[language].native_restart);
 const card=run("nativeConnection()");
 assert.ok(!card.find("input")[0].readOnly);
 card.find("button")[0].onclick();
 const req=sent.pop();
 assert.equal(req.mode,"orca");assert.equal(req.address,"http://lab.local");
 assert.equal(req.auth,"trusted");assert.equal(req.secret,undefined);
 assert.ok(Number.isInteger(req.requestId));
 const empty={createRequired:true,address:req.address,active:"A"};
 respond(req,empty);
 assert.equal(dialog.open,true);
 assert.equal(sent.length,0);
 dialog.find("footer")[0].find("button")[0].onclick();
 assert.equal(sent.length,0);

 card.find("button")[0].onclick();
 const retry=sent.pop();
 respond(req,empty);
 assert.equal(dialog.open,false,"An old reply must not start a new confirmation");
 respond(retry,empty);
 assert.equal(dialog.open,true);
 dialog.find("footer")[0].find("button")[1].onclick();
 const create=sent.pop();
 assert.equal(create.create,true);assert.equal(create.address,req.address);
 assert.equal(create.active,"A");assert.equal(create.auth,"trusted");
 respond(create,{bound:false,active:"A",detected:"",auth:"api-key"});

 const manual=run("nativeConnection()");
 const [address,secret]=manual.find("input");
 assert.equal(secret.type,"password");assert.equal(secret.value,"");
 for(const invalid of ["http://lab.invalid","https://user:pass@lab.invalid","https://lab.invalid/?key=unsafe"]){
  address.value=invalid;secret.value="synthetic-key";
  manual.find("button")[0].onclick();
  assert.equal(secret.value,"");
  assert.equal(sent.length,0);
 }
 address.value="https://lab.invalid:7125";
 address.oninput();secret.value="synthetic-key";
 manual.find("button")[0].onclick();
 const auth=sent.pop();
 assert.equal(auth.mode,"manual");assert.equal(auth.auth,"api-key");
 assert.equal(auth.secret,"synthetic-key");assert.equal(secret.value,"");
 assert.ok(!run('JSON.stringify({settings,model,info,deferred})').includes("synthetic-key"));
 respond(auth,{...empty,active:"B",address:auth.address});
 assert.equal(dialog.open,false,"Never create for a different printer");
 assert.ok(sent.every(item=>item.action==="status"));
 sent.length=0;
 console.log(language,"native connection, consent and stale reply OK");
}

run('busy=false;info={native:true,installed:true,active:"A",detected:"http://lab.local"};'+
    'model={bound:false,detected:info.detected};settings=null');
const custom=run("nativeConnection()"), editAddress=custom.find("input")[0];
editAddress.value="192.0.2.1:7125";
editAddress.oninput();
custom.find("button")[0].onclick();
const override=sent.pop();
assert.equal(override.mode,"manual");
assert.equal(override.detected,"http://lab.local");
assert.equal(override.address,"http://192.0.2.1:7125");
respond(override,{error:"networkPermission"});
respond(sent.pop(),{bound:false,active:"A",detected:"http://lab.local"});
assert.equal(run("nativeConnection()").find("input")[0].value,override.address);
run("settings=null;model.address='http://192.0.2.1:7125'");
assert.equal(run("nativeConnection()").find("input")[0].value,override.address);
console.log("Manual Moonraker override, retry and saved endpoint OK");
run('settings=null;model={bound:true,address:info.detected,resolvedIp:"192.0.2.10"}');
const resolved=run("nativeConnection()");
assert.equal(resolved.find("input")[0].value,"http://lab.local");
assert.ok(resolved.find("b").some(b=>b.children[0]==="192.0.2.10"));
console.log("Verified IP leaves the hostname in the address field OK");

const main=new Element("main"),elements={main,popup,dialog,feedback};
ctx.document.getElementById=id=>elements[id]??=new Element(id);
ctx.render=renderView;
const hello={hello:true,native:true,installed:true,active:"A",detected:"",addresses:{}};
run('busy=false;send("hello")');
assert.equal(sent.pop().action,"hello");
ctx.receive({...hello,disabled:"Bootstrap error"});
assert.ok(main.find("p").some(n=>n.children[0]==="Bootstrap error"));
refresh();
assert.equal(sent.length,0);
main.find("button")[0].onclick();
assert.equal(sent.pop().action,"hello");
ctx.receive(hello);
const ready={bound:false,active:"A",detected:"",auth:"jwt",address:"https://lab.invalid"};
respond(sent.pop(),ready);
const [addr]=main.find("input");
assert.equal(addr.value,ready.address);
main.find("input")[1].value="synthetic";
main.find("button")[0].onclick();
const attempt=sent.pop();
assert.equal(attempt.auth,"jwt");
respond(attempt,{error:"timeout"});
const recovery=sent.pop();
assert.equal(recovery.action,"status");
const empty={createRequired:true,address:ready.address,active:"A"};
respond(attempt,empty);
assert.equal(dialog.open,false);
respond(recovery,ready);
main.find("input")[1].value="synthetic";
main.find("button")[0].onclick();
ctx.Date={now:()=>1000};
respond(sent.pop(),empty);
ctx.Date.now=()=>61000;
dialog.find("footer")[0].find("button")[1].onclick();
assert.deepEqual(sent.map(r=>r.action),["status"],"Expired confirmation must only clear the session credential");
respond(sent.pop(),ready);
main.find("input")[1].value="synthetic";
main.find("button")[0].onclick();
respond(sent.pop(),empty);
dialog.find("footer")[0].find("button")[1].onclick();
assert.equal(sent.length,1);
const confirmed=sent.pop();
delete ctx.Date;
assert.equal(confirmed.create,true);assert.equal(confirmed.auth,"jwt");
assert.ok(!("secret" in confirmed),"Do not retain or resend a token after confirmation");
console.log("Native bootstrap retry, credentials and timeouts OK");

// Подсказка остаётся в форме после таймера, опроса и смены раздела.
for(const language of ["ru","en"]){
 ctx.language=language;
 const labels=ctx.messages[language];
 run('busy=false;reset();section="overview";lang=language;info={native:true,active:"A",detected:""};model={bound:false,auth:"trusted"};render()');
 const text=node=>node.find().flatMap(n=>n.children).filter(s=>typeof s==="string");
 const address=main.find("input")[0];
 address.value="lab.local:7125";address.oninput();
 main.find("button")[0].onclick();
 respond(sent.pop(),{error:"networkPermission"});
 feedback.hidden=true;
 const status=sent.pop();
 assert.equal(status.action,"status");
 respond(status,{bound:false,active:"A",detected:"",auth:"trusted"});
 run('go("settings");go("overview")');
 assert.ok(text(main).includes(labels.networkPermission),"Permission guidance stays visible after status");
 assert.equal(main.find("input")[0].value,"http://lab.local:7125");
 assert.ok(text(main).includes(labels.retry));
 assert.ok(!labels.networkPermission.includes(labels.sync),"New connections cannot use Sync yet");
 assert.equal(sent.length,0);
 main.find("button")[0].onclick();
 const second=sent.pop();
 assert.equal(second.address,"http://lab.local:7125");assert.equal(second.create,undefined);
 respond(second,{error:"Доступ к БД · HTTP 401"});
 respond(sent.pop(),{bound:false,active:"A",detected:"",auth:"trusted"});
 assert.ok(text(main).includes(labels.authDenied));
 assert.ok(!text(main).includes(labels.networkPermission));
 main.find("input")[0].oninput();
 assert.ok(!text(main).includes(labels.authDenied));
 run('send("status")');
 respond(sent.pop(),{bound:false,active:"B",detected:"",auth:"trusted"});
 assert.equal(main.find("input")[0].value,"");
 assert.ok(!text(main).includes(labels.retry));
 console.log(language,"persistent permission guidance and explicit retry OK");
}

// При автоподключении hello приходит до первого снимка хранилища.
run('render=()=>{};busy=false;reset();model={bound:false};nativeConnection()');
for(const limit of [25,0,50]){
 run('send("status")');
 respond(sent.pop(),{...ready,bound:true,online:true,vault:"one",generation:1,compact:false,supportsLimit:true,limit});
 main.replaceChildren();
 run('settingsView(document.getElementById("main"))');
 assert.equal(main.find("select").at(-1).value,String(limit));
}
ctx.document.hidden=true;
refresh();
assert.equal(sent.pop().action,"observe");
run('model.conflicts={};model.reviews={p:{}}');
assert.equal(run('canRestore({pid:"p",payload:{}})'),false);
console.log("Restored limit, hidden tab observation and review guard OK");

// После восстановления связи ошибка остаётся отдельной строкой без устаревшей кнопки повтора.
for(const language of ["ru","en"]){
 ctx.language=language;
 const labels=ctx.messages[language];
 run(`lang=language;model={errors:{},log:[
  [9,"Синхронизация без изменений","2",0],
  [7,"Связь восстановлена","",1],
  [6,"Ошибка · Нет связи с Moonraker","HTTP",1],
  [5,"Синхронизация без изменений","3",0],
  [2,"Проверка · timer","",0],[1,"Проверка · timer","",0]
 ]}`);
 const table=new Element("main");
 ctx.logView(table);
 const rows=table.find("tbody")[0].find("tr");
 const text=row=>row.find().flatMap(n=>n.children).filter(s=>typeof s==="string").join(" ");
 assert.equal(rows.length,5);
 assert.ok(text(rows[0]).includes(labels["Синхронизация без изменений"]+" × 2"));
 assert.ok(text(rows[1]).includes(labels.ok));
 assert.ok(text(rows[2]).includes(labels.error));
 assert.ok(!text(rows[2]).includes("HTTP"));
 assert.ok(text(rows[2]).includes(labels["Нет связи с Moonraker"]));
 assert.equal(rows[2].find("button").length,0);
 assert.ok(text(rows[3]).includes("× 3"));
 assert.ok(text(rows[4]).includes(labels.timer+" × 2"));
 console.log(language,"Grouped checks and historical errors OK");
}

// Пока сервер не ответил в этом сеансе, ноль записей и пустая история не подтверждены.
for(const language of ["ru","en"]){
 ctx.language=language;
 const labels=ctx.messages[language];
 const draw=view=>{
  main.replaceChildren();
  run(view+'(document.getElementById("main"))');
  return main.find().flatMap(n=>n.children).filter(v=>typeof v==="string")
 };
 run(`reset();lang=language;info={native:true,active:"A"};model={
  bound:true,online:false,hasInventory:false,versions:{},devices:{},rows:[],trash:[],
  address:"http://lab.local",vault:"one",queued:1,bytes:0,limit:25,supportsLimit:true
 }`);
 assert.ok(!draw("historyView").includes(labels.noVersions));
 assert.ok(draw("historyView").includes(labels.historyUnavailable));
 assert.ok(draw("overview").includes(labels.historyUnavailable));
 assert.ok(!draw("overview").includes(labels.noVersions));
 assert.ok(draw("trashView").includes(labels.inventoryUnavailable));
 assert.ok(!draw("trashView").includes(labels.noTrash));
 assert.ok(draw("settingsView").includes(labels.inventoryUnavailable));
 run('model.hasInventory=true;model.online=true');
 assert.ok(draw("historyView").includes(labels.noVersions));
 assert.ok(draw("trashView").includes(labels.noTrash));
 run('model.online=false;model.versions={p:[{pid:"p",op:"r",name:"OV Child",depth:1,device:"d",event:"save",at:1}]}');
 assert.ok(draw("historyView").includes("OV Child · v1"));
 console.log(language,"offline, empty and cached history OK");
}

// Старое хранилище не меняет режим очистки до отдельного подтверждения.
for(const language of ["ru","en"]){
 ctx.language=language;
 const labels=ctx.messages[language];
 run(`reset();busy=false;lang=language;info={native:true,installed:true,active:"A"};model={
  bound:true,online:true,hasInventory:true,compact:false,supportsLimit:true,
  limit:10,address:"http://lab.local",stamp:"old",generation:1
 }`);
 const apply=()=>{
  main.replaceChildren();
  run('settingsView(document.getElementById("main"))');
  main.find("button").at(-1).onclick();
  return dialog.find("p")[0].children[0]
 };
 assert.equal(apply(),labels.enableCleanupConfirm);
 dialog.find("footer")[0].find("button")[0].onclick();
 assert.equal(sent.length,0);
 apply();
 dialog.find("footer")[0].find("button")[1].onclick();
 const consent=sent.pop();
 assert.deepEqual([consent.action,consent.limit,consent.cleanup,consent.confirmed],["limit",10,true,true]);
 run('busy=false;model.compact=true');
 assert.equal(apply(),labels.limitConfirm);
 dialog.close();
 console.log(language,"cleanup opt-in and cancel OK");
}

ctx.render=renderView;
for(const language of ["ru","en"]){
 ctx.language=language;
 const labels=ctx.messages[language];
 run(`reset();busy=false;section="overview";lang=language;info={native:true,active:"A"};model={
  bound:true,online:true,hasInventory:true,rows:[],offers:{},errors:{},versions:{},devices:{},trash:[],
  bytes:799,writeLimit:1000,limit:25,queued:0,vault:"one",address:"http://lab.local"
 };render()`);
 const alerts=()=>elements.alerts.find().flatMap(n=>n.children).filter(s=>typeof s==="string").join(" ");
 assert.equal(alerts(),"");
 run('model.errors={HTTP:"networkPermission"};model.online=false;render()');
 assert.ok(alerts().includes(labels.permissionSync)&&alerts().includes(labels.sync));
 run('model.errors={};model.online=true;model.bytes=800;render()');
 assert.ok(alerts().includes(labels.nearCapacity),"Warn from 80% of the write budget");
 assert.ok(main.find().some(n=>n.children.includes("80%")));
 run('model.bytes=750;model.errors={file:"Не хватает места для новой версии"};render()');
 assert.ok(alerts().includes(labels.capacityBlocked));
 run('model.hasInventory=false;model.bytes=995;model.errors={};render()');
 assert.equal(alerts(),"");
 run('model.hasInventory=true;model.bytes=0;model.rows=[{key:"process/Old",state:"missing",missing:true}];render()');
 assert.ok(alerts().includes(labels.removeReason));
 assert.ok(run('matchState({state:"error",plan:"planUpdate"},"pending")'));
 assert.ok(run('matchState({state:"queued",error:"limit"},"error")'));
 const plan=run('planLabel({plan:"planRename",destination:"process/Target"})');
 assert.ok(plan.includes(labels.planRename)&&plan.includes("Target"));
 console.log(language,"capacity, missing files and pending plan OK");
}

for(const language of ["ru","en"]){
 ctx.language=language;
 const labels=ctx.messages[language];
 run(`lang=language;busy=false;model.stamp="seen";model.generation=3;
 model.rows=[{key:"filament/Old",state:"missing",missing:true,pid:"pid",ref:"head",renameTarget:"filament/New"},{key:"filament/New"}];
 model.offers={event:"New"};render()`);
 const action=()=>elements.alerts.find("button").find(b=>b.find("span").some(s=>s.children.includes(labels.linkRename)));
 assert.ok(action(),"A matching local copy needs a rename decision");
 assert.ok(!elements.alerts.find("span").some(s=>s.children.includes(labels.enable)));
 action().onclick();
 dialog.find("footer")[0].find("button")[0].onclick();
 assert.equal(sent.length,0);
 action().onclick();
 dialog.find("footer")[0].find("button")[1].onclick();
 const {requestId,...link}=sent.pop();
 assert.ok(Number.isInteger(requestId));
 assert.deepEqual(link,{action:"link_rename",pid:"pid",op:"head",target:"filament/New",generation:3,stamp:"seen",confirmed:true});
 console.log(language,"confirm or cancel a local rename OK");
}

for(const language of ["ru","en"]){
 ctx.language=language;
 const labels=ctx.messages[language];
 run(`reset();busy=false;section="overview";lang=language;
 info={native:true,active:"A",detected:""};model={
  bound:true,active:"A",detected:"",online:true,hasInventory:true,generation:1,stamp:"one",
  rows:[{key:"process/Old",plan:"planUpdate"}],offers:{},errors:{},versions:{},devices:{},trash:[],
  pending:1,queued:0,bytes:500,limit:25,vault:"one",address:"http://lab.local"
 };render()`);
 const state=run('model');
 const status=()=>elements.syncStatus?.find().flatMap(n=>n.children).filter(s=>typeof s==="string").join(" ")||"";
 assert.ok(status().includes(labels.checkExit),"Offer a check before the user closes Orca");
 const sync=elements.head.find("button").find(b=>"sync" in b.dataset);
 const timers=[],tasks=[];
 ctx.document.querySelectorAll=selector=>selector==="[data-sync]"?[sync]:[];
 ctx.queueMicrotask=fn=>tasks.push(fn);
 ctx.setTimeout=(fn,ms)=>{if(ms<2000)timers.push(fn)};
 run('send("status")');
 const background=sent.pop();
 assert.equal(sync.disabled,false,"Status polling must leave the sync button enabled");
 assert.equal(run("syncButton().disabled"),false,"Rebuilding the header during a poll must stay interactive");
 for(const fn of timers)fn();
 assert.ok(!status().includes(labels.syncRunning),"A slow status reply is not a manual sync");
 sync.onclick();
 assert.equal(sent.length,0);
 respond(background,state);
 assert.equal(tasks.length,1);
 tasks.pop()();
 const manual=sent.pop();
 assert.equal(manual.action,"manual");
 assert.equal(sync.disabled,true);
 respond(manual,state);
 assert.equal(sync.disabled,false);
 ctx.document.querySelectorAll=()=>[];
 ctx.setTimeout=()=>{};
 const check=elements.syncStatus.find("button").find(b=>b.find("span").some(s=>s.children.includes(labels.checkExit)));
 check.onclick();
 const req=sent.pop();
 assert.equal(req.action,"manual");
 assert.ok(status().includes(labels.syncRunning));
 respond({...req,requestId:req.requestId-1},state);
 assert.ok(status().includes(labels.syncRunning));
 respond(req,state);
 assert.ok(!status().includes(labels.exitChecked),"A network reply alone cannot clear the exit check");
 run('send("manual")');
 respond(sent.pop(),{...state,exitChecked:true});
 assert.ok(status().includes(labels.exitChecked));
 assert.ok(!status().includes(labels.syncRunning));
 const refreshed=changes=>{run('send("status")');respond(sent.pop(),{...state,...changes})};
 refreshed({});
 assert.ok(status().includes(labels.exitChecked));
 refreshed({stamp:"two"});
 assert.ok(!status().includes(labels.exitChecked));
 refreshed({online:false});
 assert.ok(status().includes(labels.restartOffline));
 refreshed({dirty:true});
 assert.ok(!status().includes(labels.exitChecked));
 run('send("manual")');
 respond(sent.pop(),{error:"timeout"});
 assert.ok(!status().includes(labels.exitChecked));
 respond(sent.pop(),{...state,pending:0,rows:[]});
 assert.equal(status(),"");
 console.log(language,"sync progress, restart check, stale replies and offline status OK");
}

for(const language of ["ru","en"]){
 ctx.language=language;
 run('reset();busy=false;lang=language;info={native:true,active:"A"};model={bound:true,address:"http://lab.local"}');
 run('ask("Old","profile",()=>approve("enable",{keys:["process/Old"]}))');
 ctx.receive({error:"cloudAccount"});
 assert.equal(dialog.open,false);
 assert.equal(run("model.bound"),false);
 assert.ok(!run('JSON.stringify({info,model})').includes('lab.local'));
 assert.ok(main.find("p").some(n=>n.children[0]?.includes("Orca Cloud")));
 main.find("button")[0].onclick();
 assert.equal(sent.pop().action,"hello");
 ctx.receive(hello);
 respond(sent.pop(),ready);
 run('send("status")');
 respond(sent.pop(),{error:"cloudAccount"});
 assert.equal(main.find("input").length,0);
 assert.equal(sent.length,0);
 console.log(language,"lost cloud session, cleared UI and retry OK");
}
