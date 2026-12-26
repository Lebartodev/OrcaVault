/* Исполняем JS диалога в Node без браузера, сети и настоящего Orca Host. */
const assert=require("node:assert/strict");
const fs=require("node:fs");
const path=require("node:path");
const vm=require("node:vm");
const read=file=>fs.readFileSync(path.join(__dirname,"..","ui",file),"utf8");

class Element{
 constructor(tag){this.tag=tag;this.children=[]}
 get firstChild(){return this.children[0]}
 setAttribute(){}
 append(...items){this.children.push(...items)}
 replaceChildren(...items){this.children=items}
 focus(){}
 close(){this.open=false}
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
const popup={hidden:true};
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
