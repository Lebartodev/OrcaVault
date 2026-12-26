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
 assert.equal(sent.length,0);
 console.log(language,"restart notice OK");
}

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
 run('busy=false;lang=language;info={native:true,installed:true,active:"A",detected:"http://lab.local"};'+
     'model={bound:false,detected:info.detected};settings=null');
 assert.equal(run("t('restart')"),ctx.messages[language].native_restart);
 const card=run("nativeConnection()");
 assert.equal(card.find("input")[0].readOnly,true);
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
const [addr,token]=main.find("input");
assert.equal(addr.value,ready.address);
token.value="synthetic";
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
token.value="synthetic";
main.find("button")[0].onclick();
ctx.Date={now:()=>1000};
respond(sent.pop(),empty);
ctx.Date.now=()=>61000;
dialog.find("footer")[0].find("button")[1].onclick();
assert.deepEqual(sent.map(r=>r.action),["status"],"Expired confirmation must only clear the session credential");
respond(sent.pop(),ready);
token.value="synthetic";
main.find("button")[0].onclick();
respond(sent.pop(),empty);
dialog.find("footer")[0].find("button")[1].onclick();
assert.equal(sent.length,1);
const confirmed=sent.pop();
delete ctx.Date;
assert.equal(confirmed.create,true);assert.equal(confirmed.auth,"jwt");
assert.ok(!("secret" in confirmed),"Do not retain or resend a token after confirmation");
console.log("Native bootstrap retry, credentials and timeouts OK");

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
