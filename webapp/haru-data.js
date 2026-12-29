// 모아보기의 읽기 모델. 원본을 수정하지 않고 종류와 ID로 다시 연결한다.
(function(root){
  'use strict';
  const sources = {
    haru_library:['내 정리','id,kind,payload,revision,created_at'],
    todos:['할 일','id,title,ws,project,subs,created_at,done,doneat,due'],
    memos:['메모','id,title,folder,body,updated,updated_at,linkproject'],
    journal:['저널','id,date,body,goal'],
    log_entries:['하루 로그','id,date,caption,type'],
    observations:['관찰일지','id,occurred_at,content,note'],
    archive:['아카이브','id,title,author,notes,tags,type,date_added,date_completed,status'],
    art_artists:['작가','id,name,note,tags,created'],
    art_works:['그림','id,artist_id,title,note,tags,medium,created'],
    aroma_notes:['향료·차','id,name,kind,origin,description,note_type,created'],
    aroma_recipes:['블렌딩','id,title,purpose,created'],
    links:['링크','id,title,url,grp'],
    ledger:['가계부','id,date,type,amount']
  };
  const labels = {item:'소장품',project:'프로젝트',tea:'찻잎 장부'};
  for(const [key,[label]] of Object.entries(sources)) labels[key]=label;
  const norm=s=>String(s??'').normalize('NFC').toLowerCase().replace(/\s+/g,'');
  function tags(input){
    const out=[], seen=new Set();
    for(const raw of String(input??'').split(/[,，#\n]/)){
      const t=raw.trim();
      if(t && !seen.has(norm(t))){out.push(t);seen.add(norm(t));}
    }
    return out;
  }
  function day(s){
    if(!s) return '';
    if(/^W\d{4}-\d\d-\d\d$/.test(s))return s.slice(1);
    if(/^\d{4}-\d\d$/.test(s))return s+'-01';
    if(/^\d{4}-\d\d-\d\d$/.test(s)) return s;
    if(!/^\d{4}-\d\d-\d\d[T ]/.test(s)) return '';
    const time=Date.parse(s);
    return Number.isFinite(time)?new Date(time+32400000).toISOString().slice(0,10):'';
  }
  function cards(tables){
    const rows=[], meta=new Map(), artists=new Map();
    for(const r of tables.haru_library||[]) meta.set(r.id,r);
    for(const a of tables.art_artists||[]) artists.set(a.id,a);
    function add(type,r,title,fields,date,nativeTags,project,doneDate){
      const id=['item','project'].includes(type)?r.id:type+':'+r.id;
      const saved=meta.get(id), p=saved?.payload||{};
      const body=fields.filter(Boolean).join(' · ');
      const shared=tags([nativeTags,p.tags]);
      const name=String(title||body.slice(0,44)||'제목 없음');
      const links=Array.isArray(p.links)?p.links:[];
      const card={type,id,raw:r.id,label:labels[type],title:name,body,date:day(date),
        doneDate:day(doneDate),tags:shared,project,links,saved,details:p,
        text:norm([name,body,project,labels[type],shared.join(' '),day(date)].join(' '))};
      if(type==='journal')card.journalKey=r.date;
      if(type==='links')card.url=r.url;
      if(type==='archive')card.completed=r.status==='completed';
      rows.push(card);
    }
    for(const row of meta.values()){
      const p=row.payload;
      if(row.kind==='item'||row.kind==='project')
        add(row.kind,row,p.title,[p.category,p.location,p.quantity? p.quantity+'개':'',p.notes],row.created_at);
    }
    for(const r of tables.todos||[]) add('todos',r,r.title,[r.ws,r.project,r.due,r.done?'완료':'미완료',
      Array.isArray(r.subs)?r.subs.map(s=>s.t).join(' · '):''],r.created_at,[],r.project,r.done&&r.doneat);
    for(const r of tables.memos||[]) add('memos',r,r.title,[r.folder,r.body],r.updated||r.updated_at,[],r.linkproject);
    for(const r of tables.journal||[]) if(r.body||r.goal) add('journal',r,(r.date||'').replace(/^W/,'')+' 저널',[r.goal,r.body],r.date);
    for(const r of tables.log_entries||[]) add('log_entries',r,r.caption||r.date+' 하루 로그',[r.type],r.date);
    for(const r of tables.observations||[]) add('observations',r,null,[r.content||r.note],r.occurred_at);
    for(const r of tables.archive||[]) add('archive',r,r.title,[r.author,r.notes,r.status==='completed'?'감상 완료':''],r.date_added,r.tags,null,r.date_completed);
    for(const r of artists.values()) add('art_artists',r,r.name,[r.note],r.created,r.tags);
    for(const r of tables.art_works||[]){
      const a=artists.get(r.artist_id);
      add('art_works',r,r.title,[a?.name,r.medium,r.note],r.created,[a?.tags,r.tags]);
    }
    for(const r of tables.aroma_notes||[]) add('aroma_notes',r,r.name,[r.origin,r.kind,r.description],r.created,r.note_type==='tea'?'차':'향료');
    for(const r of tables.aroma_recipes||[]) add('aroma_recipes',r,r.title,[r.purpose],r.created);
    for(const r of tables.links||[]) add('links',r,r.title,[r.url,r.grp]);
    for(const r of tables.tea||[]) if(r.id) add('tea',r,r.name,[r.vendor,r.category,r.note,r.tastingNote,r.brewMethod],null,['차',r.category]);
    return rows.sort((a,b)=>b.date.localeCompare(a.date)||a.title.localeCompare(b.title,'ko'));
  }
  function find(rows,q='',type='',tag=''){
    const term=norm(q);
    return rows.filter(r=>(!type||type===r.type)&&(!tag||r.tags.some(t=>norm(t)===norm(tag)))&&r.text.includes(term));
  }
  function related(card,rows){
    const ids=new Set(card.links);
    return rows.filter(r=>r.id!==card.id && (ids.has(r.id)||r.links.includes(card.id)||
      (card.type==='project' && r.project && norm(r.project)===norm(card.title))||
      (r.type==='project' && card.project && norm(card.project)===norm(r.title))));
  }
  function revisit(rows,date){
    const stamp=Date.parse(date+'T00:00:00Z')/86400000;
    const older=rows.filter(r=>r.date && stamp-Date.parse(r.date)/86400000>=30);
    const start=stamp%Math.max(1,older.length);
    return older.slice(start).concat(older.slice(0,start)).slice(0,3);
  }
  function report(rows,tables,month){
    const inMonth=d=>d&&d.slice(0,7)===month;
    const activity=rows.filter(r=>inMonth(r.type==='todos'?r.doneDate:r.date))
      .map(r=>r.type==='todos'?{...r,date:r.doneDate}:r).sort((a,b)=>b.date.localeCompare(a.date));
    const spending=(tables.ledger||[]).filter(r=>inMonth(r.date)&&r.type==='expense');
    const counts={}, freq=new Map();
    for(const r of activity){
      counts[r.type]=(counts[r.type]||0)+1;
      for(const t of r.tags){
        const key=norm(t), group=freq.get(key)||{name:t,n:0};
        group.n++;freq.set(key,group);
      }
    }
    return {activity,counts,spending:spending.reduce((n,r)=>n+Number(r.amount||0),0),
      payments:spending.length,top:[...freq.values()].sort((a,b)=>b.n-a.n).slice(0,6)};
  }
  async function load(sb,owner){
    if(!owner) throw Error('로그인이 필요해요.');
    const tables={},failed=[];
    const queue=Object.keys(sources).concat('tea');
    async function worker(){
      while(queue.length){
        const name=queue.shift();
        try{
          if(name==='tea'){
            const res=await sb.from('cha_store').select('value').eq('key','jamwon-tea-comparison-v6').maybeSingle();
            if(res.error || !Array.isArray(res.data?.value)) throw Error();
            tables.tea=res.data.value;
            continue;
          }
          const rows=[];
          let total;
          do{
            const page=await sb.from(name).select(sources[name][1],{count:'exact'})
              .eq('owner',owner).order('id').range(rows.length,rows.length+499);
            if(page.error || !Array.isArray(page.data)||page.count==null||
               (total!==undefined && total!==page.count)) throw Error();
            total=page.count;
            if(!page.data.length&&rows.length<total) throw Error();
            rows.push(...page.data);
          }while(rows.length<total);
          if(rows.length!==total||new Set(rows.map(r=>r.id)).size!==total) throw Error();
          tables[name]=rows;
        }catch(e){failed.push(name);}
      }
    }
    await Promise.all([worker(),worker(),worker()]);
    return {tables,failed};
  }
  async function persist(sb,owner,prior,record,remove=false){
    if(!owner) throw Error('로그인이 필요해요.');
    const t=sb.from('haru_library');
    let q;
    if(!prior){
      if(remove) throw Error('이미 삭제된 기록이에요.');
      q=t.insert({...record,owner});
    }else{
      q=(remove?t.delete():t.update({payload:record.payload,revision:prior.revision+1}))
        .eq('owner',owner).eq('id',prior.id).eq('revision',prior.revision);
    }
    const res=await q.select('id,kind,payload,revision,created_at').maybeSingle();
    if(res.error && res.error.code!=='23505') throw Error('저장하지 못했어요. 인터넷 연결을 확인하고 다시 시도해 주세요.');
    if(!res.data || res.error) throw Error('다른 곳에서 먼저 변경했어요. 입력을 복사한 다음 새로고침해 주세요.');
    return res.data;
  }
  root.HaruData={labels,sources,day,norm,tags,cards,find,related,revisit,report,load,persist};
})(globalThis);
