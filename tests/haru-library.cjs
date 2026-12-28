// node --test tests/haru-library.cjs — no credentials, network or private records.
const test=require('node:test');
const assert=require('node:assert/strict');
const vm=require('node:vm');
const fs=require('node:fs');
const read=file=>fs.readFileSync(__dirname+'/../webapp/'+file,'utf8');
require('../webapp/haru-data.js');
require('../webapp/haru-tasks.js');
require('../webapp/haru-library.js');
const D=global.HaruData,T=global.HaruTasks;
const main=read('index.html').split('<script>')[1].split('</script>')[0];
const cut=(start,end)=>main.slice(main.indexOf(start),main.indexOf(end,main.indexOf(start)+start.length));
const fixture=()=>({
  todos:[{id:'t',project:'티클래스',title:'준비',subs:[{t:'우롱 차'}],done:true,doneat:'2026-11-30T15:00:00Z'}],
  memos:[{id:'a',title:'수업 대본',body:'우롱차 우리기',updated:'2026-10-20'}],
  archive:[{id:'a',title:'다도',tags:'차, 취미',date_added:'2026-12-01'}],
  art_artists:[{id:'z',name:'화가',tags:['수채화']}],
  art_works:[{id:'w',artist_id:'z',title:'찻잔',created:'2026-12-01'}],
  tea:[{id:'sample',name:'홍우롱차',vendor:'다원'}],
  journal:[{id:'j',date:'W2026-12-07',body:'기록'},{id:'m',date:'2026-12',body:'회고'}],
  ledger:[{date:'2026-12-03',amount:900,type:'expense'},{date:'2026-12-02',amount:1200,type:'income'}],
  haru_library:[
    {id:'project:1',kind:'project',payload:{title:'티클래스',links:['memos:a']}},
    {id:'item:2',kind:'item',created_at:'2026-12-02',payload:{title:'차호',quantity:1,location:'서랍 2단',links:['project:1'],tags:['차']}},
    {id:'memos:a',kind:'annotation',payload:{tags:['연습']}}
  ]
});
test('page wiring and source reachability',()=>{
  new vm.Script(main);
  const html=read('index.html');
  for(const [,url] of html.matchAll(/(?:href|src)="\/(haru-[\w.-]+)"/g))assert.ok(read(url).length);
  assert.ok(html.includes('data-tab="library"'));
  assert.ok(!main.includes("select('donelog')"));
});
test('normalization, tags, IDs, bidirectional and implicit project links',()=>{
  const rows=D.cards(fixture());
  assert.equal(D.find(rows,'우 롱 차').length,3);
  assert.equal(D.find(rows,'서랍2')[0].id,'item:2');
  assert.equal(D.find(rows,'','art_works','수채화').length,1);
  assert.deepEqual(D.find(rows,'','','연습').map(r=>r.id),['memos:a']);
  assert.deepEqual(D.tags('#Tea, tea, 차,  차'),['Tea','차']);
  const p=rows.find(r=>r.type==='project');
  assert.deepEqual(D.related(p,rows).map(r=>r.id).sort(),['item:2','memos:a','todos:t']);
  assert.equal(D.find(rows,'','archive')[0].id,'archive:a');
});
test('KST month boundaries, real completions, expenses and day/week/month keys',()=>{
  const t=fixture(),rows=D.cards(t),r=D.report(rows,t,'2026-12');
  assert.equal(r.spending,900);assert.equal(r.counts.todos,1);assert.equal(r.counts.journal,2);
  assert.equal(r.counts.item,1);assert.equal(r.top.find(t=>t.name==='차').n,2);
  assert.equal(D.day('2026-12-31T15:00:00Z'),'2027-01-01');
  assert.equal(D.day('2026-12-31T14:59:59Z'),'2026-12-31');
  assert.equal(D.day(''),'');
  assert.deepEqual(D.revisit(rows,'2026-12-29').map(r=>r.id),['memos:a']);
});
test('paging past 500 and isolating unavailable sources',async()=>{
  const source=Array.from({length:532},(_,id)=>({id}));
  const sb={from(name){return {select(){return this},eq(col,id){
    if(name!=='cha_store'){assert.equal(col,'owner');assert.equal(id,'person')}return this},
    order(){return this},range(a,b){if(name==='art_works')return {error:{}};
      const list=name==='archive'?source:[];return {count:list.length,data:list.slice(a,b+1)}},
    maybeSingle(){return {data:{value:[]}}}}}};
  const {tables,failed}=await D.load(sb,'person');
  assert.equal(tables.archive.length,532);assert.deepEqual(failed,['art_works']);
  await assert.rejects(()=>D.load(sb,null));
});
test('a stale tab cannot replace or delete a newer revision',async()=>{
  const store=new Map();
  const client={from(table){
    assert.equal(table,'haru_library');
    let kind,row,match={};
    return {insert(x){kind='insert';row=x;return this},delete(){kind='delete';return this},
      update(x){kind='update';row=x;return this},eq(k,v){match[k]=v;return this},select(){return this},
      maybeSingle(){
        const id=match.id||row.id, prev=store.get(id);
        if(kind==='insert'&&prev)return {error:{code:'23505'}};
        if(kind!=='insert'&&(!prev||prev.owner!==match.owner||prev.revision!==match.revision))return {data:null};
        if(kind==='delete'){store.delete(id);return {data:prev}}
        const next={revision:1,...prev,...row};store.set(id,next);return {data:next};
      }};
  }};
  const rec=fixture().haru_library[0];
  const a=await D.persist(client,'me',null,rec);
  const b=await D.persist(client,'me',a,rec);
  await assert.rejects(()=>D.persist(client,'me',a,rec),/먼저 변경/);
  await assert.rejects(()=>D.persist(client,'other',b,rec,true));
  await assert.rejects(()=>D.persist(client,'me',a,rec,true));
  assert.equal(store.size,1);
  await D.persist(client,'me',b,rec,true);assert.equal(store.size,0);
});
test('routine save error keeps the due date until successful retry',async()=>{
  const routine={id:'r',kind:'weekday',title:'모의 업무',nextDue:'2026-12-23',weekdays:[3,4],sort:1790662436064};
  const ctx=vm.createContext({state:{todos:[],routines:[routine]},ROUTINE_PERIODIC:['monthly'],uid:()=> 't',
    hasArchive:true,hasSubs:true,hasDep:true,hasEnd:true,hasDoneLog:false,hasMonth:true,hasRemind:true,
    sb:{from:()=>({upsert:r=>{ctx.payload=r;return {error:ctx.fail}}})},fail:true,
    taskWrites:T.queue(f=>ctx.failures=f),renderRoutines:()=>{},putRoutine:()=>{ctx.advanced=true},
    habitNextDue:(r,d)=>T.habitNextDue(r,d,x=>x.toLocaleDateString('sv-SE'))});
  vm.runInContext(cut('function rowT(', 'function fromT(')+cut('function putTodo(', 'function delTodoDB(')+
    cut('function advanceRoutine(', 'function seedRoutines('),ctx);
  ctx.spawnRoutineTodo(routine,routine.nextDue,'2026-12');
  await new Promise(r=>setImmediate(r));
  assert.equal(ctx.failures,1);assert.equal(ctx.payload.sort,1790662436064);
  assert.equal(routine.nextDue,'2026-12-23');assert.ok(!ctx.advanced);
  ctx.fail=false;await ctx.taskWrites.retry();
  assert.equal(ctx.failures,0);assert.equal(routine.nextDue,'2026-12-24');
  assert.equal(ctx.state.todos.length,1);
});
test('queued edits keep the latest write and cancellation drops a stale callback',async()=>{
  let unlock;const actions=[],q=T.queue(()=>{});
  const wait=q.add('t',()=>new Promise(r=>unlock=r),()=>actions.push('advance'));
  q.add('t',()=>actions.push('update'));q.add('t',()=>actions.push('delete'),null);
  unlock({});await wait;assert.deepEqual(actions,['delete']);assert.ok(!q.busy());
});
test('tea cost, loss, volume and pack rounding',()=>{
  const code=read('cha.html');
  const section=(a,b)=>code.slice(code.indexOf(a),code.indexOf(b,code.indexOf(a)+a.length));
  const env=vm.createContext({compareRows:[{id:'a',pricePerKg:20000}],rowKey:r=>r.id,fmt:n=>String(n),
    menuIngRows:[{id:'m',packPrice:5000,packQty:1000,unit:'ml'}]});
  vm.runInContext(section('function packUnitPrice','// ---- 다과 상')+section('function resolveIngredient','function updateMenuItemCard')+
    section('function menuVolumeLabel','function ingNorm'),env);
  const m={servings:5,lossRate:8,items:[{ingId:'cmp:a',qty:5},{ingId:'m',qty:200}]};
  assert.ok(Math.abs(env.computeMenuCost(m)-1188)<0.001);
  assert.match(env.menuVolumeLabel(m),/25g.*1000ml/);
  assert.equal(env.purchaseQtyLabel({packQty:1000},1080),'2개');
  assert.equal(env.packUnitPrice({packQty:0,packPrice:50}),0);
});
test('mock UI flow from project creation to item, tag, links and monthly report',async()=>{
  class Element{
    constructor(tag){this.tag=tag;this.dataset={};this.children=[];this.style={setProperty(){}}}
    setAttribute(k,v){this[k]=v}
    append(...x){this.children.push(...x)}
    replaceChildren(){this.children=[]}
    get childElementCount(){return this.children.length}
    showModal(){this.open=true}
    close(){this.open=false}
    all(){return [this,...this.children.flatMap(e=>e.all())]}
    get(fn){const obj=this.all().find(fn);assert.ok(obj,'element missing '+fn);return obj}
    click(s){return this.get(e=>e.tag==='button'&&e.textContent===s).onclick()}
  }
  global.document={createElement:name=>new Element(name)};
  const root=new Element('section'),tables=fixture();tables.haru_library=[];
  const client={auth:{getUser:async()=>({data:{user:{id:'self'}}})},from(name){
    let item;
    return {select(){return this},eq(){return this},order(){return this},
      range(){const data=tables[name]||[];return {data,count:data.length}},
      insert(x){assert.equal(x.owner,'self');item={...x,revision:1,created_at:new Date().toISOString()};return this},
      maybeSingle(){return {data:item||{value:tables.tea}}}};
  }};
  const view=global.HaruLibrary.mount(root,client,()=>{});
  await view.refresh();
  const dialog=root.get(e=>e.tag==='dialog');
  async function save(){
    dialog.get(e=>e.tag==='form').onsubmit({preventDefault(){}});
    await new Promise(r=>setImmediate(r));
    const err=dialog.all().find(e=>e.className==='hl-error');
    assert.ok(!err,err?.textContent);
  }
  root.click('＋ 프로젝트');
  dialog.get(e=>e.placeholder==='티클래스 준비').value='티클래스';
  dialog.click('＋ 메모 · 수업 대본');await save();
  assert.ok(dialog.all().some(e=>e.textContent.includes('함께 연결한 기록 2')));
  dialog.close();
  root.click('＋ 소장품');
  dialog.get(e=>e.placeholder==='스케치북').value='여행용 차호';
  dialog.get(e=>e.placeholder==='작업실 · 책상 두 번째 서랍').value='2단';
  dialog.get(e=>e.placeholder==='그림, 차, 수업').value='여행용';
  dialog.click('＋ 프로젝트 · 티클래스');await save();
  dialog.click('#여행용');
  assert.ok(root.all().some(e=>e.tag==='strong'&&e.textContent==='여행용 차호'));
  root.click('월간 리포트');
  assert.ok(root.all().some(e=>e.textContent==='새 소장품'));
  root.click('다시 보기');
  assert.ok(root.all().some(e=>e.textContent==='오늘 다시 만나는 기록'));
});
