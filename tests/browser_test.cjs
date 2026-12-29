// Тест развёрнутой страницы без пользовательского профиля браузера.
const {chromium}=require('playwright');
const {spawn}=require('node:child_process');
const readline=require('node:readline');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const dir=path.join(__dirname,'evidence','web');
fs.mkdirSync(dir,{recursive:true});
async function run(){
 const proc=spawn(process.argv[2]||'python',['-B','-X','utf8','-m','tests.web_host'],{cwd:path.join(__dirname,'..'),stdio:['pipe','pipe','inherit'],windowsHide:true});
 const lines=readline.createInterface({input:proc.stdout,crlfDelay:Infinity})[Symbol.asyncIterator]();
 let browser;
 try{
  const html=JSON.parse((await lines.next()).value);
  browser=await chromium.launch({channel:'msedge',headless:true});
  const p=await browser.newPage({viewport:{width:1480,height:900},locale:'ru-RU',offline:true});
  p.setDefaultTimeout(4500);
  const errors=[];
  const commands=[];
  p.on('pageerror',e=>{errors.push(e.message);console.error(String(e),e.stack)});
  await p.exposeFunction('requestToHost',async req=>{
    if(!['status','hello'].includes(req.action))commands.push(req.action);
    proc.stdin.write(JSON.stringify(req)+'\n');
    return JSON.parse((await lines.next()).value)
  });
  await p.evaluate(()=>{
   // Как у WebPanel в Windows, перед HTML плагина в истории есть пустая страница.
   window.chrome??={};
   window.chrome.webview={};
   history.pushState({bootstrap:true},'');
   history.pushState(null,'');
   let cb;
   window.orca={onMessage(fn){cb=fn},async postMessage(req){
    if(req.action==='poll')return;
    cb(await window.requestToHost(req))
   }}
  });
  const loc=s=>p.locator(s);
  const click=async (text,s='#main')=>loc(s).getByRole('button',{name:text,exact:true}).click();
  const nav=async k=>click(k,'#nav');
  const idle=async()=>p.waitForFunction(()=>!busy);
  const shot=async n=>{
   await idle(); await p.mouse.move(1,1);
   await p.screenshot({path:path.join(dir,n+'.png')})
  };
  await p.setContent(html);
  await loc('.dash').waitFor();
  // Встроенная страница может получить светлые стили Orca поверх своей тёмной темы.
  await p.addStyleTag({content:`
   h1,h2,h3,th{color:#333}
   th,td{border-bottom-color:#eee}
   button{background:#009688;color:white}
  `});
  const checkPalette=async(selector,property,token)=>{
   const mismatch=await loc(selector).evaluateAll((nodes,{property,token})=>{
    if(!nodes.length)return 'missing';
    const ref=document.createElement('span');
    ref.style.color='var(--'+token+')';
    document.body.append(ref);
    const expected=getComputedStyle(ref).color;
    ref.remove();
    return nodes.map(n=>getComputedStyle(n)[property]).filter(color=>color!==expected)
   },{property,token});
   assert.deepEqual(mismatch,[],selector+' '+property+' should use --'+token)
  };
  assert.equal(await loc('#nav button').count(),6);
  assert.equal(await loc('[data-block]').count(),7);
  assert.equal(await loc('.recent .item').count(),5);
  assert.equal(await loc('.devices .item').count(),2);
  await shot('01-overview-ru');
  const network=async (offline,restart=false)=>{
   await p.evaluate(opts=>send('network_test',opts),{offline,restart});
   await idle()
  };
  await network(true);
  assert.equal(await loc('.recent .item').count(),5);
  assert.match(await loc('#alerts').innerText(),/последней проверки/);
  assert.doesNotMatch(await loc('#alerts').innerText(),/сохранены в очереди/);
  await network(true,true);
  assert.match(await loc('.recent').innerText(),/после подключения/);
  assert.equal(await loc('.storage .kv').count(),0);
  await shot('07-offline-ru');
  await nav('История');
  assert.match(await loc('#main').innerText(),/после подключения/);
  await nav('Корзина');
  assert.match(await loc('#main').innerText(),/после подключения/);
  await nav('Профили');
  const unknown=loc('[data-key="process/OV Child"]');
  const printer=unknown.locator('td').nth(4);
  assert.equal(await printer.innerText(),'—');
  assert.equal(await printer.locator('span').getAttribute('title'),'Неизвестно');
  assert.match(await unknown.innerText(),/Не проверено/);
  assert.equal(await unknown.locator('input').isDisabled(),true);
  await loc('#main select').nth(1).selectOption('unverified');
  await p.setViewportSize({width:1100,height:760});
  await shot('08-offline-profiles-ru');
  await p.setViewportSize({width:1480,height:900});
  await network(false);
  assert.equal(await loc('#main select').nth(1).inputValue(),'');
  assert.equal(await loc('option[value="unverified"]').count(),0);
  assert.equal(await printer.innerText(),'Есть');
  await nav('Журнал');
  for(let i=0;i<2;i++){
   await loc('#head [data-sync]').click();
   await idle()
  }
  const journal=loc('#main tbody tr');
  assert.match(await journal.first().innerText(),/Синхронизация без изменений × 2/);
  assert.match(await journal.nth(1).innerText(),/Связь восстановлена/);
  assert.match(await journal.nth(2).innerText(),/Ошибка/);
  await shot('10-journal-ru');
  await nav('История');
  assert.ok(await loc('#main tbody tr').count()>0);
  console.log('Offline startup, cached history and reconnect OK');
  await nav('Профили');
  assert.equal(await loc('#profiles th').count(),8);
  assert.ok(await loc('#profiles .dependency svg.icon').count());
  const row=loc('[data-key="process/OV Child"]');
  const group=loc('#profiles .groupTitle');
  const keys=()=>loc('#profiles [data-key]').evaluateAll(rs=>rs.map(r=>r.dataset.key));
  const activeKeys=['machine/OV Machine','filament/OV PETG','process/OV Parent','process/OV Child','process/OV Spare'];
  assert.deepEqual(await keys(),activeKeys);
  const previewKeys=()=>loc('#profiles [data-preview]').evaluateAll(rs=>rs.map(r=>r.dataset.preview));
  assert.deepEqual(await group.allTextContents(),['OV Machine','Филаменты','Профили печати','OV Alt','Филаменты','Профили печати','Только в хранилище']);
  assert.match(await loc('[data-group="current"]').innerText(),/Выбран в Orca/);
  assert.match(await loc('[data-group="machine/OV Alt"]').innerText(),/Не выбран/);
  const altKeys=['machine/OV Alt','filament/OV ABS','filament/OV PETG','process/OV Parent','process/OV Child','process/OV Spare',
    'process/OV Высокая детализация для тонкостенных деталей'];
  assert.deepEqual(await previewKeys(),altKeys);
  assert.equal(await loc('[data-preview] input').count(),0);
  assert.equal(await loc('[data-preview] button').count(),0);
  commands.length=0;
  await loc('[data-preview="filament/OV ABS"]').click();
  assert.match(await loc('#detail').innerText(),/OV Alt/);
  assert.doesNotMatch(await loc('#detail').innerText(),/Не подходит/);
  await click('JSON','#detail');
  assert.match(await loc('#values pre').innerText(),/nozzle_temperature/);
  await p.keyboard.press('Escape');
  await group.nth(4).click();
  assert.equal(await loc('[data-preview="filament/OV ABS"]').count(),0);
  assert.equal(await loc('[data-key="filament/OV PETG"]').count(),1);
  await group.nth(4).click();
  await nav('Настройки');
  assert.equal(await loc('.printerList button').count(),2);
  assert.match(await loc('.printerList').innerText(),/Выбран в Orca/);
  await loc('.printerList button').last().click();
  assert.deepEqual(await keys(),[]);
  assert.deepEqual(await previewKeys(),altKeys);
  assert.match(await loc('#head').innerText(),/OV Machine/);
  await click('По принтерам');
  assert.deepEqual(commands,[]);
  assert.doesNotMatch(await loc('#workspace').innerText(),/Фигурки/);
  assert.match(await loc('[data-key="machine/OV Machine"]').innerText(),/Профиль принтера/);
  assert.match(await row.innerText(),/Подходит/);
  assert.equal(await row.evaluate(r=>r.previousElementSibling.dataset.key),'process/OV Parent');
  assert.equal(await row.locator('.name').getAttribute('title'),'Базовый профиль · OV Parent');
  const left=async selector=>(await loc(selector).boundingBox()).x;
  const nameLeft=key=>left('[data-key="'+key+'"] .name b');
  for(const width of [2300,960,1480]){
   await p.setViewportSize({width,height:900});
   const filament=await left('[data-group="filament"] .groupTitle');
   const process=await left('[data-group="process"] .groupTitle');
   assert.equal(await nameLeft('filament/OV PETG'),filament);
   assert.equal(await nameLeft('process/OV Parent'),process);
   assert.equal(await nameLeft('process/OV Spare'),process);
   assert.ok(await nameLeft('process/OV Child')>process);
   assert.ok(await nameLeft('machine/OV Machine')<filament);
   assert.equal(await left('[data-key="filament/OV PETG"] input'),await left('[data-key="machine/OV Machine"] input'));
  }
  await shot('02-printer-ru');
  await group.first().click();
  assert.deepEqual(await keys(),[]);
  await group.first().click();
  await group.nth(2).click();
  assert.equal(await row.isVisible(),false);
  await group.nth(2).click();
  await click('Выбрать всё');
  assert.equal(await loc('#profiles tr.selected').count(),2);
  assert.deepEqual(await previewKeys(),altKeys);
  assert.equal(await loc('[data-preview].selected').count(),0);
  await group.last().click();
  assert.equal(await loc('[data-key="process/OV Draft"] input').isChecked(),false);
  await click('Отменить изменения');
  await click('Вся библиотека');
  assert.equal(await nameLeft('filament/OV PETG'),await nameLeft('machine/OV Machine'));
  assert.match(await loc('[data-key="filament/OV ABS"]').innerText(),/Не подходит/);
  assert.doesNotMatch(await loc('#workspace').innerText(),/Фигурки/);
  assert.equal(await loc('#profiles [data-key]').count(),9);
  await shot('02-groups-ru');
  await row.locator('.name b').click();
  await loc('#detail').waitFor();
  assert.match(await loc('#detail').innerText(),/0.16/);
  const draw=async width=>{
   await p.setViewportSize({width,height:820});
   const measure=await p.evaluate(()=>{
    const s=document.querySelector('#sheet'),panel=document.querySelector('#detail'),grid=document.querySelector('#profiles');
    const before=panel.getBoundingClientRect();
    s.scrollLeft=s.scrollWidth;
    const end=grid.getBoundingClientRect().right<=s.getBoundingClientRect().right+1;s.scrollLeft=0;
    const version=grid.querySelector('th:nth-child(6)');
    const range=document.createRange();range.selectNodeContents(version);
    return {viewport:innerWidth,versionLines:range.getClientRects().length,table:grid.offsetWidth,area:s.clientWidth,panel:panel.clientWidth,end,overflow:document.documentElement.scrollWidth>innerWidth,
     overlap:s.getBoundingClientRect().right>before.left+1,
     clipped:[...document.querySelectorAll('#profiles td,#profiles th')].filter(e=>e.scrollWidth>e.clientWidth+1).length}
   });
   console.log(JSON.stringify(measure));assert(!measure.overflow&&measure.end&&!measure.clipped);
   assert.equal(measure.versionLines,1);
   if(width>=940)assert(!measure.overlap)
  };
  for(const width of [1480,1280,1188,1100,960,800,1480])await draw(width);
  await shot('02-profiles-ru');
  await loc('#detail input[type=checkbox]').check();
  await loc('#detail input[type=search]').fill('высота');
  assert.match(await loc('#values').innerText(),/0.16/);
  await click('JSON','#detail');
  assert.match(await loc('#values pre').innerText(),/layer_height/);
  await loc('#detail input[type=search]').fill('нет поля');
  assert.equal(await loc('#values pre').count(),0);
  await p.keyboard.press('Escape');
  await row.click({button:'right'});
  assert.equal(await loc('#popup button').count(),8);
  await shot('03-context-ru');
  await loc('#popup').getByRole('menuitem',{name:'Сравнить ПК и принтер'}).click();
  assert(await loc('#dialog .diff').isVisible());
  await p.keyboard.press('Escape');await row.focus();await p.keyboard.press('Shift+F10');
  assert(await loc('#popup').isVisible());await p.keyboard.press('Escape');
  const before=await loc('#profiles input:checked').count();
  const sync=async()=>loc('#head [data-sync]').click();
  commands.length=0;
  await loc('#main select').first().selectOption('process');
  await loc('#main input[type=search]').fill('OV');
  await click('Выбрать всё');
  assert.equal(await loc('#profiles tr.selected').count(),3);
  assert.equal(await loc('#profiles input:checked').count(),5);
  await click('Снять все отметки');
  assert.equal(await loc('#profiles input:checked').count(),1,'required parent stays selected');
  assert.equal(await loc('#dialog').isVisible(),false);
  await sync();
  assert.match(await loc('#dialog').innerText(),/30 дней/);
  await click('Отмена','#dialog');
  await click('Отменить изменения');
  assert.equal(await loc('#profiles input:checked').count(),2);
  await loc('#main select').nth(1).selectOption('local');
  assert.equal(await loc('#profiles [data-key]').count(),2);
  await click('Выбрать всё');
  await sync();
  assert.match(await loc('#dialog').innerText(),/На принтер · 2/);
  assert.match(await loc('#dialog').innerText(),/На ПК · 0/);
  assert.match(await loc('#dialog').innerText(),/В корзину · 0/);
  await click('Отмена','#dialog');
  await nav('Журнал');assert(await loc('#main tbody tr').count()>0);
  assert.doesNotMatch(await loc('#main').innerText(),/Фигурки/);
  await nav('Профили');assert.equal(await loc('#main select').first().inputValue(),'process');
  assert.equal(await loc('#main select').nth(1).inputValue(),'local');
  await loc('#main input[type=search]').fill('нет совпадений');
  await shot('04-empty-ru');
  await click('Сбросить фильтры');assert.equal(await loc('#profiles input:checked').count(),before+2);
  await loc('[data-key="filament/OV ABS"] input').click();
  assert.equal(await loc('#dialog').isVisible(),false);
  await p.evaluate(()=>send('status'));await idle();
  assert.equal(await loc('#profiles tr.selected').count(),3);
  await shot('02-draft-ru');
  await sync();
  assert.match(await loc('#dialog').innerText(),/В корзину · 1/);
  await shot('02-plan-ru');
  await click('Отмена','#dialog');
  assert.deepEqual(commands,[]);
  await click('Отменить изменения');
  assert.equal(await loc('#profiles input:checked').count(),before);
  console.log('T11 OK · seven blocks, eight columns, selection scope, cancel, filters');
  await nav('Корзина');assert.equal(await loc('#main tbody tr').count(),1);
  await click('Восстановить');await click('Отмена','#dialog');
  await nav('Настройки');
  await loc('select[aria-label="Тема"]').selectOption('dark');await idle();
  assert.equal(await loc('html').getAttribute('data-theme'),'dark');
  await checkPalette('#main h1','color','ink');
  await checkPalette('#main h2','color','ink');
  await loc('select[aria-label="Язык"]').selectOption('en');await idle();
  await nav('History');
  const history=loc('#main select').first();
  const pid=await history.locator('option',{hasText:'OV ABS'}).getAttribute('value');
  const second=loc('#main select').nth(1),time=loc('#main select').nth(2);
  const b=await second.locator('option',{hasText:'PC B'}).getAttribute('value');
  await second.selectOption(b);assert.equal(await loc('#main tbody tr').count(),1);
  await second.selectOption('');await time.selectOption('7');
  await history.selectOption(pid);
  assert.equal(await loc('#main tbody tr').count(),3);
  await loc('#main tbody input').nth(0).click();await loc('#main tbody input').nth(2).click();
  await loc('#main .title button').click();
  for(const k of ['added','removed','changed'])assert(await loc('[data-change='+k+']').count()>0);
  await checkPalette('#dialog h2','color','ink');
  await checkPalette('#dialog th','color','muted');
  await shot('05-compare-en-dark');await p.keyboard.press('Escape');
  await nav('Profiles');
  await checkPalette('#profiles th','color','muted');
  await checkPalette('#profiles tbody tr:first-child td','borderBottomColor','line');
  await click('Select all');
  await checkPalette('#scope .muted','color','muted');
  await click('Discard changes');
  await loc('[data-key="filament/OV ABS"] .name b').click();
  await click('JSON','#detail');await shot('06-json-en-dark');
  await nav('Settings');await loc('select[aria-label="Language"]').selectOption('auto');await idle();
  await loc('select[aria-label="Versions per profile"]').selectOption("50");
  await click('Apply');await click('Confirm','#dialog');await idle();
  assert.equal(await p.evaluate(()=>model.limit),50);
  await loc('select[aria-label="Theme"]').selectOption('auto');await idle();
  await p.evaluate(()=>document.documentElement.style.setProperty('--orca-bg','#121212'));
  await p.waitForFunction(()=>document.documentElement.dataset.theme==='dark');
  assert.equal(await loc('html').getAttribute('lang'),'en');
  console.log('T12 OK · mouse, keyboard, JSON, parent differences, v1/v3, locales and themes');
  await nav('Profiles');
  await loc('[data-key="filament/OV PETG"] input').click();
  await p.evaluate(()=>send('switch_test',{slot:'two'}));await idle();
  assert.match(await loc('#head').innerText(),/OV Alt/);
  await nav('History');assert.equal(await loc('#main tbody tr').count(),0);
  await nav('Trash');assert.equal(await loc('#main tbody tr').count(),0);
  await nav('Profiles');assert.equal(await loc('#profiles input:checked').count(),0);
  assert.equal(await group.first().innerText(),'OV Alt');
  assert.deepEqual(await keys(),altKeys);
  assert.ok(!(await previewKeys()).includes('filament/OV ABS'));
  assert.ok((await previewKeys()).includes('machine/OV Machine'));
  await p.evaluate(()=>send('switch_test',{slot:'one'}));await idle();
  await nav('Profiles');assert.deepEqual(await keys(),activeKeys);
  await click('Full library');
  assert.equal(await loc('#profiles input:checked').count(),before);
  commands.length=0;
  await loc('[data-key="process/OV Draft"] input').click();
  await loc('[data-key="filament/OV PETG"] input').click();
  await loc('[data-key="filament/OV ABS"] input').click();
  assert.deepEqual(commands,[]);
  await sync();await click('Confirm','#dialog');await idle();
  assert.deepEqual(commands,['selection']);
  assert.equal(await loc('#profiles tr.selected').count(),0);
  assert.equal(await loc('[data-key="filament/OV ABS"] input').isChecked(),false);
  assert.match(await loc('[data-key="filament/OV PETG"]').innerText(),/In sync/);
  assert.match(await loc('[data-key="process/OV Draft"]').innerText(),/Pending restart/);
  assert.match(await loc('[data-key="process/OV Draft"] .plan').innerText(),/Create file/);
  commands.length=0;
  const spare=loc('[data-key="process/OV Spare"] input');
  await spare.click();
  await loc('#main select').first().selectOption('filament');
  await sync();
  assert.equal(await loc('#dialog').isVisible(),true,'Review even a single upload hidden by a filter');
  assert.match(await loc('#dialog').innerText(),/OV Spare/);
  await click('Cancel','#dialog');
  assert.deepEqual(commands,[]);
  await loc('#main select').first().selectOption('process');
  await sync();await idle();
  assert.deepEqual(commands,['selection']);
  assert.match(await loc('[data-key="process/OV Spare"]').innerText(),/In sync/);
  // Имитируем первый диалог сетевого доступа в Pages, без реального сетевого узла.
  await p.evaluate(()=>{
   const state={...model,writeLimit:15.5*1024*1024,bytes:13*1024*1024,detected:"",auth:"trusted"};
   const start={active:info.active,detected:"http://printer.local",auth:"trusted",bound:false,language:"en"};
   let attempts=0;
   orca.postMessage=req=>{
    if(req.action==='poll'||req.action==='observe')return;
    if(req.action==='connect'){
     if(req.mode!=='manual'||req.detected!==start.detected||req.address!=='http://192.0.2.1:7125')
      throw new Error('Wrong manual endpoint');
     attempts++
    }
    if(req.action==='manual'){
     setTimeout(()=>receive({...state,exitChecked:true,requestId:req.requestId}),1200);
     return
    }
    const reply=attempts>=2?state:req.action==='connect'?{error:'networkPermission'}:start;
    queueMicrotask(()=>receive({...reply,requestId:req.requestId}))
   };
   receive({hello:true,native:true,installed:true,...start})
  });
  const address=loc('#main input[type=text]');
  assert.equal(await address.inputValue(),'http://printer.local');
  await address.fill('192.0.2.1:7125');
  await click('Use profile address');
  assert.equal(await address.inputValue(),'http://printer.local');
  await address.fill('192.0.2.1:7125');
  await click('Connect');
  await loc('#main [role=alert]').waitFor();
  await p.waitForTimeout(5800);
  assert.match(await loc('#main [role=alert]').innerText(),/Orca blocked network access/);
  assert.equal(await address.inputValue(),'http://192.0.2.1:7125');
  await shot('07-permission');
  await click('Retry');
  await loc('.storage').waitFor();
  assert.match(await loc('.storage').innerText(),/83%/);
  assert.match(await loc('#alerts').innerText(),/80%/);
  assert.equal(await loc('#main [role=alert]').count(),0);
  await shot('08-budget');
  // Задерживаем ответ Pages, чтобы нажать кнопку во время фонового опроса.
  await p.evaluate(()=>{
   const post=orca.postMessage;
   orca.postMessage=req=>{
    if(req.action!=='status')return post(req);
    orca.postMessage=post;
    window.finishPoll=()=>post(req)
   };
   send('status')
  });
  assert.ok(await loc('#head [data-sync]').isEnabled());
  assert.ok(await loc('#syncStatus [data-sync]').isEnabled());
  await click('Check before closing','#syncStatus');
  await p.evaluate(()=>window.finishPoll());
  await loc('#syncStatus .exchanging').waitFor();
  assert.ok(await loc('#head [data-sync]').isDisabled());
  assert.match(await loc('#syncStatus').innerText(),/Sync in progress/);
  await shot('09-check-complete');
  assert.match(await loc('#syncStatus').innerText(),/Check complete/);
  assert.match(await loc('#syncStatus').innerText(),/Close Orca from this tab/);
  console.log('RC6 OK · check before closing, busy indicator and restart instructions');
  await click('Settings','#alerts');
  await loc('select[aria-label="Versions per profile"]').waitFor();
  await p.evaluate(()=>{
   lang='ru';
   model.conflicts.example={
    before:{layer_height:"0.20",wall_loops:"3",sparse_infill_density:"15%"},
    ours:{layer_height:"0.20",wall_loops:"5",sparse_infill_density:"20%"},
    theirs:{layer_height:"0.16",wall_loops:"4",sparse_infill_density:"15%"},
    result:{layer_height:"0.16",sparse_infill_density:"20%"},
    fields:{wall_loops:{}},refs:["copy","head"]
   };
   resolve({pid:"example",key:"process/Standard"})
  });
  const submit=loc('#dialog footer .primary');
  assert.ok(await submit.isDisabled());
  assert.ok(await loc('#dialog .merge-preview select').evaluate(s=>{
   const ctx=document.createElement('canvas').getContext('2d');ctx.font=getComputedStyle(s).font;
   return [...s.options].every(o=>ctx.measureText(o.text).width+32<=s.clientWidth)
  }));
  await loc('#dialog .merge-preview select').selectOption('left');
  assert.ok(await submit.isEnabled());
  assert.deepEqual(await loc('#dialog tbody td:last-child b').allTextContents(),['5']);
  const entries=await p.evaluate(()=>history.length);
  assert.equal(await p.evaluate(()=>history.state?.orcavault),'active');
  for(let i=0;i<3;i++){
   await p.goBack();
   await p.waitForFunction(()=>history.state?.bootstrap||history.state?.orcavault==='active');
   assert.ok(!await p.evaluate(()=>history.state?.bootstrap),"Back reached the blank bootstrap page");
   assert.equal(await p.evaluate(()=>history.length),entries);
   assert.equal(await loc('#dialog .merge-preview select').inputValue(),'left');
   assert.ok(await submit.isEnabled());
  }
  await shot('10-merge-ru');
  await click('Отмена','#dialog');
  await p.evaluate(()=>{lang='en'; resolve({pid:"example",key:"process/Standard"})});
  await loc('#dialog .merge-preview select').selectOption('right');
  assert.deepEqual(await loc('#dialog tbody td:last-child b').allTextContents(),['4']);
  await click('Cancel','#dialog');
  assert.deepEqual(errors,[]);
  console.log('T09 OK · two vaults, separate history, selection and trash. Browser',browser.version());
 }finally{
  proc.stdin.end();
  if(browser)await browser.close()
 }
}
run().catch(e=>{console.error(e);process.exitCode=1});
