// node tests/cha-save.cjs — run the actual page script against two isolated tabs and a shared fake database.
const vm=require('node:vm');
const assert=require('node:assert/strict');
const html=require('node:fs').readFileSync(__dirname+'/../webapp/cha.html','utf8');
const script=new vm.Script(html.split('<script>')[1].split('</script>')[0]);
const key='jamwon-tea-comparison-v6', stateKey='jamwon-tea-ledger-inputs-v3';
const db=new Map([[key,{key,value:[],updated_at:'2025-01-01T00:00:00Z'}]]);
const writes=[];
let fail='', block, failLoad=false;
function storage(){
 const map=new Map();
 return {getItem:k=>map.get(k)??null,setItem:(k,v)=>map.set(k,v)};
}
const localStorage=storage();
function dbClient(){
 const a={};
 return {
   select(){return this},
   in(){return failLoad?{error:{}}:{data:[...db.values()]}},
   insert(payload){a.insert=true;a.key=payload.key;a.payload=payload;return this},
   update(payload){a.payload=payload;return this},
   eq(k,v){a[k]=v;return this},is(k,v){return this.eq(k,v)},
   async maybeSingle(){
     writes.push(a);
     if(block) await block;
     if(fail===a.key) return {error:{code:'503'}};
     const prev=db.get(a.key);
     if(a.insert && prev) return {error:{code:'23505'}};
     if(!a.insert && prev?.updated_at!==a.updated_at) return {data:null};
     db.set(a.key,{key:a.key,...a.payload});
     return {data:{updated_at:a.payload.updated_at}};
   }
 };
}
async function open(){
 const noop=()=>{};
 function element(){
   return {value:'',dataset:{},style:{setProperty:noop},classList:{toggle:noop,add:noop,remove:noop,contains:()=>false},
     addEventListener(name,fn){this[name]=fn},appendChild:noop,append:noop,children:[],
     getBoundingClientRect:()=>({height:0}),querySelectorAll:()=>[],querySelector:element,
     setAttribute:noop,getAttribute:()=>'',closest:element,hidden:false,disabled:true};
 }
 const elements=new Map();
 function get(id){
   if(!elements.has(id)) elements.set(id,element());
   return elements.get(id);
 }
 const context=vm.createContext({
   console,localStorage,sessionStorage:storage(),setTimeout:noop,setInterval:noop,clearTimeout:noop,
   document:{...element(),getElementById:get,createElement:element,body:element(),documentElement:element(),querySelector:get},
   supabase:{createClient:()=>({from:dbClient})},addEventListener:noop,requestAnimationFrame:noop,
   location:{reload:noop},alert:msg=>{throw Error(msg)},prompt:()=>1,confirm:()=>true
 });
 context.window=context;
 await script.runInContext(context);
 return code=>vm.runInContext(code,context);
}
(async()=>{
 const a=await open(), b=await open();
 assert.equal(a('ready'),true);
 assert.equal(a('compareRows.length'),0);
 await a('manualSaveBtn.click()');
 assert.equal(writes.length,0);
 await a("compareRows.push({id:'a'});scheduleCompareSave();flushAllSaves()");
 assert.equal(writes.length,1);
 await b("compareRows.push({id:'b'});scheduleCompareSave();flushAllSaves()");
 assert.match(b("$('saveWarning').textContent"),/다른 곳/);
 assert.equal(db.get(key).value[0].id,'a');
 fail=key;
 await a("compareRows[0].name='A';scheduleCompareSave();scheduleSave();manualSaveBtn.click()");
 assert.match(a("$('saveWarning').textContent"),/저장 실패/);
 assert.ok(db.has(stateKey));
 assert.equal(a('manualSaveBtn.textContent'),'⚠ 미저장');
 fail='';
 let unlock;
 block=new Promise(r=>{unlock=r});
 const count=writes.length;
 const pending=a("flushAllSaves();compareRows[0].name='B';scheduleCompareSave();flushAllSaves()");
 unlock();block=null;
 await pending;
 assert.equal(writes.length,count+2);
 assert.equal(db.get(key).value[0].name,'B');
 assert.ok(a("$('saveAlert').hidden"));
 await a("$('undoSave').onclick()");
 assert.equal(db.get(key).value[0].name,'A');
 await b('scheduleSave();flushAllSaves()');
 assert.match(b("$('saveWarning').textContent"),/운영설정/);
 failLoad=true;
 const c=await open();
 assert.equal(c('ready'),false);
 assert.equal(c('manualSaveBtn.disabled'),true);
 console.log('PASS load failure, empty rows, clean save, stale update/insert, partial failure, retry, overlapping edits, undo');
})().catch(e=>{console.error(e);process.exitCode=1});
