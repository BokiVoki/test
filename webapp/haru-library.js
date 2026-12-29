// 하루 모아보기. 원본으로 이동할 때만 기존 탭의 상태를 바꾼다.
(function(root){
  'use strict';
  const D=root.HaruData;
  function el(tag,cls='',text=''){
    const e=document.createElement(tag);
    if(cls) e.className=cls;
    if(text!==null) e.textContent=text;
    return e;
  }
  function button(label,fn,cls=''){
    const b=el('button',cls,label);
    b.type='button'; b.onclick=fn;
    return b;
  }
  function input(placeholder,value='',type='text'){
    const x=el('input');
    x.type=type;x.value=value;x.placeholder=placeholder;
    x.setAttribute('aria-label',placeholder);
    return x;
  }
  function mount(panel,sb,go){
    let data={},rows=[],owner='',failed=[],mode='all',limit=30,tag='',epoch=0,loading=false;
    const today=()=>D.day(new Date().toISOString());
    const bar=el('div','hl-bar'),nav=el('div','hl-nav'),actions=el('div','hl-actions');
    const notice=el('div','hl-note'),out=el('div'),dialog=el('dialog','hl-dialog');
    notice.setAttribute('role','status');
    dialog.setAttribute('aria-label','기록 상세');
    const search=input('제목, 내용, 보관 위치, 태그로 찾기','','search');
    const type=el('select'),filters=el('div','hl-filters'),month=input('리포트 월',today().slice(0,7),'month');
    type.setAttribute('aria-label','자료 종류');
    for(const [k,title] of [['','모든 자료'],...Object.entries(D.labels)]){
      if(['haru_library','ledger'].includes(k))continue;
      const option=el('option','',title);option.value=k;type.append(option);
    }
    const tagBtn=button('',()=>{tag='';draw()},'hl-chip');
    const addItem=button('＋ 소장품',()=>edit(null,'item'),'hl-main');
    const addProject=button('＋ 프로젝트',()=>edit(null,'project'));
    const reload=button('새로고침',()=>refresh());
    const modes={all:'통합 검색',item:'소장품',project:'프로젝트',review:'다시 보기',month:'월간 리포트'};
    for(const [id,label] of Object.entries(modes)){
      const b=button(label,()=>select(id));b.dataset.mode=id;nav.append(b);
    }
    actions.append(addItem,addProject,reload);
    bar.append(el('h2','','모아보기'),actions);
    filters.append(search,type,tagBtn);
    panel.append(bar,nav,notice,filters,out,dialog);
    search.oninput=type.onchange=()=>{limit=30;draw()};
    month.onchange=()=>{if(month.value)draw()};
    function select(name,query=''){
      mode=name;limit=30;tag='';type.value='';search.value=query;draw();
    }
    function byTag(t){
      if(dialog.open)dialog.close();
      select('all');tag=t;draw();
    }
    function index(){
      rows=D.cards(data);
      addItem.disabled=addProject.disabled=!data.haru_library;
    }
    async function refresh(query){
      const id=++epoch;
      loading=true;reload.disabled=true;
      addItem.disabled=addProject.disabled=true;
      if(query!==undefined)select('all',query);
      notice.textContent='자료를 불러오는 중…';
      out.replaceChildren();
      try{
        const user=(await sb.auth.getUser()).data?.user;
        if(!user)throw Error();
        const result=await D.load(sb,user.id);
        if(id!==epoch)return;
        owner=user.id;data=result.tables;failed=result.failed;
        index();
        notice.textContent=failed.length?'불러오지 못한 자료 · '+failed.map(k=>D.labels[k]).join(', ')+' — 새로고침해 주세요.':'';
      }catch(e){
        if(id!==epoch)return;
        data={};rows=[];owner='';
        notice.textContent='자료를 불러올 수 없어요. 로그인과 연결을 확인해 주세요.';
      }finally{
        if(id===epoch){loading=false;reload.disabled=false;draw();}
      }
    }
    function section(title,count){
      const h=el('div','hl-line');h.append(el('h3','',title),el('span','hl-note',count));
      out.append(h);
    }
    function list(items){
      if(!items.length){out.append(el('p','hl-empty','표시할 기록이 없어요.'));return;}
      const grid=el('div','hl-grid');
      for(const r of items.slice(0,limit)){
        const b=button('',()=>detail(r),'hl-card');
        b.append(el('span','hl-kicker',r.label+(r.date?'    '+r.date:'')),el('strong','',r.title));
        if(r.body)b.append(el('span','hl-body',r.body.slice(0,160)));
        const bottom=el('span','hl-tags');
        for(const t of r.tags.slice(0,3))bottom.append(el('span','','#'+t));
        if(r.type==='project'||r.type==='item')bottom.append(el('span','','연결 '+D.related(r,rows).length));
        b.append(bottom);grid.append(b);
      }
      out.append(grid);
      if(items.length>limit)out.append(button('더 보기 · '+(items.length-limit)+'개 남음',()=>{limit+=30;draw()},'hl-more'));
    }
    function report(){
      const head=el('div','hl-line');
      head.append(el('h3','','월별 기록'),month);
      out.append(head);
      if(failed.length)out.append(el('p','hl-note','불러오지 못한 자료는 집계에서 제외했어요.'));
      const stats=D.report(rows,data,month.value);
      const metrics=el('div','hl-metrics');
      for(const [key,label] of [['todos','완료한 일'],['journal','저널'],['log_entries','하루 로그'],['item','새 소장품'],['archive','아카이브 추가'],['ledger','기록한 지출']]){
        const value=failed.includes(key==='item'?'haru_library':key)?'—':key==='ledger'?stats.spending.toLocaleString('ko-KR')+'원':String(stats.counts[key]||0);
        const tile=el('div');tile.append(el('span','hl-note',label),el('strong','',value));metrics.append(tile);
      }
      out.append(metrics,el('p','hl-note','할 일은 완료일, 메모는 최근 수정일, 저널은 기록 주·월의 시작일, 나머지는 기록일 또는 등록일 기준이에요. 지출은 가계부에 입력한 금액만 포함해요.'));
      if(stats.top.length){
        section('자주 등장한 태그','기록 수');
        const ranked=el('div','hl-rank');
        for(const t of stats.top){
          const b=button('#'+t.name+' · '+t.n,()=>byTag(t.name));
          b.style.setProperty('--ratio',(t.n/stats.top[0].n*100)+'%');ranked.append(b);
        }
        out.append(ranked);
      }
      section('이달의 활동',stats.activity.length+'건');
      list(stats.activity);
    }
    function draw(){
      for(const b of nav.children)b.setAttribute('aria-pressed',String(mode===b.dataset.mode));
      filters.hidden=['review','month'].includes(mode);
      type.hidden=mode!=='all';tagBtn.hidden=!tag;tagBtn.textContent='#'+tag+' ×';
      out.replaceChildren();
      if(loading||!owner)return;
      if(mode==='month'){report();return;}
      if(mode==='review'){
        const picks=D.revisit(rows,today());
        section('오늘 다시 만나는 기록','30일 이상 지난 기록 중 최대 3개');
        list(picks);
        const unread=rows.filter(r=>r.type==='archive'&&r.date&&r.date<today()&&!r.completed).reverse();
        section('오래전 담아둔 콘텐츠',unread.length+'건');list(unread);return;
      }
      const result=D.find(rows,search.value,mode==='all'?type.value:mode,tag);
      if(mode==='all'&&!search.value&&!tag&&!type.value){
        const tags=new Map();
        for(const r of rows)for(const t of r.tags)tags.set(t,(tags.get(t)||0)+1);
        const box=el('div','hl-suggestions');
        for(const [t] of [...tags].sort((a,b)=>b[1]-a[1]).slice(0,9))box.append(button('#'+t,()=>byTag(t),'hl-chip'));
        out.append(box);
      }
      section(mode==='all'?'기록과 소장품':modes[mode],result.length.toLocaleString('ko-KR')+'건');
      if(mode==='project')out.append(el('p','hl-note','기존 할 일의 프로젝트명과 같은 이름으로 만들면 관련 할 일이 함께 보여요.'));
      if(mode==='item'&&!result.length)out.append(el('p','hl-note','예를 들어 스케치북을 등록하고 보관 위치와 관련 그림을 연결해 보세요.'));
      list(result);
    }
    function modal(title){
      dialog.replaceChildren();
      const top=el('div','hl-line');
      top.append(el('h3','',title),button('닫기',()=>dialog.close()));
      dialog.append(top);if(!dialog.open)dialog.showModal();dialog.scrollTop=0;
    }
    function detail(r){
      modal(r.label);
      dialog.append(el('h2','',r.title),el('div','hl-note',r.date),el('p','hl-full',r.body));
      for(const t of r.tags)dialog.append(button('#'+t,()=>byTag(t),'hl-chip'));
      const actions=el('div','hl-actions');
      if(data.haru_library)actions.append(button(['item','project'].includes(r.type)?'수정 · 연결':'태그 · 연결 편집',()=>edit(r,r.type),'hl-main'));
      if(!['item','project'].includes(r.type)){
        actions.append(button(['tea','log_entries','aroma_notes','aroma_recipes','observations'].includes(r.type)?'해당 화면 열기':'원본으로 이동',()=>{dialog.close();go(r)}));
      }
      dialog.append(actions);
      const related=D.related(r,rows);
      dialog.append(el('h3','','함께 연결한 기록 '+related.length));
      for(const x of related)dialog.append(button(x.label+'  ·  '+x.title,()=>detail(x),'hl-row'));
    }
    function edit(card,kind){
      const own=kind==='project'||kind==='item', p=card?.details||{}, chosen=new Set(p.links||[]);
      const id=card?.id||kind+':'+crypto.randomUUID();
      modal(own?D.labels[kind]+(card?' 수정':' 등록'):'기록 정리');
      const form=el('form'),fields={};
      function field(key,label,hint,multi=false){
        const box=el('label','hl-field',label);
        const x=multi?el('textarea'):input(hint);
        x.value=p[key]??'';x.placeholder=hint;box.append(x);form.append(box);fields[key]=x;
        return x;
      }
      if(own){
        field('title','이름',kind==='project'?'티클래스 준비':'스케치북').required=true;
        if(kind==='item'){
          field('category','분류','미술 재료');
          field('location','보관 위치','작업실 · 책상 두 번째 서랍');
          const qty=field('quantity','수량','1');qty.type='number';qty.min='0';qty.step='1';qty.value=String(p.quantity??1);
        }
        field('notes','메모','사용 기록이나 준비할 일을 적어두세요.',true);
      }else form.append(el('strong','',card.title));
      field('tags','공통 태그','그림, 차, 수업').value=(p.tags||[]).join(', ');
      form.append(el('h3','','관련 자료 연결'));
      const picker=input('프로젝트, 소장품, 기록 찾기','','search'),chips=el('div','hl-suggestions'),options=el('div','hl-options');
      function suggest(){
        options.replaceChildren();chips.replaceChildren();
        const pool=rows.filter(x=>x.id!==id);
        for(const k of chosen){
          const r=pool.find(x=>x.id===k);
          chips.append(button((r?.title||'원본 확인 필요')+' ×',()=>{chosen.delete(k);suggest()},'hl-chip'));
        }
        const matches=D.find(pool,picker.value).filter(x=>!chosen.has(x.id));
        if(!picker.value)matches.sort((a,b)=>Number(['item','project'].includes(b.type))-Number(['item','project'].includes(a.type)));
        for(const x of matches.slice(0,12))options.append(button('＋ '+x.label+' · '+x.title,()=>{chosen.add(x.id);picker.value='';suggest()},'hl-row'));
        if(!options.childElementCount)options.append(el('p','hl-note','연결할 자료가 없어요.'));
      }
      picker.oninput=suggest;
      picker.onkeydown=e=>{if(e.key==='Enter')e.preventDefault()};
      suggest();form.append(chips,picker,options);
      const err=el('p','hl-error');err.setAttribute('role','alert');
      const footer=el('div','hl-actions'),save=el('button','hl-main','저장');
      save.type='submit';footer.append(save);
      if(card?.saved)footer.append(button(own?'삭제':'내 태그와 연결 지우기',()=>{
        if(confirm(own?'이 항목을 삭제할까요? 연결했던 원본 기록은 남아요.':'이 기록에 추가한 공통 태그와 직접 연결만 지울까요?'))submit(true);
      }));
      footer.append(button('취소',()=>card?detail(card):dialog.close()));
      form.append(err,footer);dialog.append(form);
      form.onsubmit=e=>{e.preventDefault();submit(false)};
      async function submit(remove){
        const payload=Object.fromEntries(Object.entries(fields).map(([k,x])=>[k,String(x.value).trim()]));
        if(!remove&&own&&!payload.title){err.textContent='이름을 적어 주세요.';return;}
        if(!remove&&kind==='project'&&rows.some(r=>r.id!==id&&r.type==='project'&&D.norm(r.title)===D.norm(payload.title))){
          err.textContent='같은 이름의 프로젝트가 있어요.';return;
        }
        payload.tags=D.tags(payload.tags);payload.links=[...chosen];
        const record={id,kind:own?kind:'annotation',payload};
        dialog.inert=true;dialog.oncancel=e=>e.preventDefault();save.textContent='저장 중…';
        try{
          const stored=await D.persist(sb,owner,card?.saved,record,remove);
          data.haru_library=data.haru_library.filter(m=>m.id!==id);
          if(!remove)data.haru_library.push(stored);
          index();dialog.close();
          if(own&&!remove)select(kind);else draw();
          if(!remove)detail(rows.find(r=>r.id===id));
        }catch(e){err.textContent=e.message;}
        finally{dialog.inert=false;dialog.oncancel=null;save.textContent='저장';}
      }
    }
    draw();
    return {refresh};
  }
  root.HaruLibrary={mount};
})(globalThis);
