/* Исполняем JS диалога в Node без браузера, сети и настоящего Orca Host. */
const assert=require("node:assert/strict");
const fs=require("node:fs");
const path=require("node:path");
const vm=require("node:vm");
const read=file=>fs.readFileSync(path.join(__dirname,"..","ui",file),"utf8");

class Element{
 constructor(tag){this.tag=tag;this.children=[]}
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
const ctx=vm.createContext({
 window:{addEventListener(){}},
 document:{getElementById:()=>dialog,createElement:t=>new Element(t),createElementNS:(_,t)=>new Element(t),
           addEventListener(){},querySelectorAll:()=>[]},
 messages:{ru:JSON.parse(read("locales/ru.json")),en:JSON.parse(read("locales/en.json"))},
 setInterval(){},setTimeout(){},orca:{postMessage:msg=>sent.push(msg)}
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
}
