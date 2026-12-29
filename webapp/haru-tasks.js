(function(root){
  'use strict';
  // 같은 항목의 연속 입력은 순서대로 보낸다. 실패 시 마지막 사본과 후속 작업을 유지한다.
  function queue(onStatus){
    const jobs=new Map();
    function status(){
      const failed=[...jobs.values()].filter(j=>j.failed).length;
      onStatus(failed,jobs.size);
    }
    async function run(key,j){
      if(j.running)return;
      j.running=true;j.failed=false;status();
      try{
        while(j.write){
          const write=j.write;
          let result;
          try{result=await write();}catch(e){result={error:true};}
          if(write!==j.write)continue;
          if(result?.error){j.failed=true;return;}
          jobs.delete(key);
          if(j.after)j.after();
          return;
        }
      }finally{j.running=false;status();}
    }
    function add(key,write,after){
      const j=jobs.get(key)||{};
      j.write=write;
      if(after!==undefined)j.after=after;
      jobs.set(key,j);
      return run(key,j);
    }
    function retry(){
      return Promise.all([...jobs].filter(([,j])=>j.failed).map(([key,j])=>run(key,j)));
    }
    return {add,retry,pending:key=>jobs.has(key),busy:()=>jobs.size>0};
  }
  // 체크 후 다음 예정일 계산 — from(오늘) 기준으로 그 주기 뒤 날짜를 돌려줌
  function habitNextDue(h,fromISO,todayISO){
    var from=new Date(fromISO+'T00:00:00');
    if(h.kind==='interval'){
      var d=new Date(from),n=h.n||1;
      if(h.unit==='week')d.setDate(d.getDate()+n*7);
      else if(h.unit==='month')d.setMonth(d.getMonth()+n);
      else d.setDate(d.getDate()+n);
      return todayISO(d);
    }
    if(h.kind==='weekday'){
      var days=(h.weekdays||[]).slice();if(!days.length)return '';
      var d=new Date(from);
      for(var i=1;i<=7;i++){d=new Date(from);d.setDate(from.getDate()+i);if(days.indexOf(d.getDay())>=0)return todayISO(d);}
      return '';
    }
    if(h.kind==='monthday'){
      var day=h.monthday||1;
      var d=new Date(from.getFullYear(),from.getMonth()+1,day);
      return todayISO(d);
    }
    return ''; // daily는 주기 개념 없이 매일 리셋
  }
  function habitDueToday(h,todayISO){
    if(h.kind==='daily')return true;
    if(!h.nextDue)return true; // 처음 만들었을 때 — 바로 보여줌
    return h.nextDue<=todayISO();
  }
  root.HaruTasks={queue,habitNextDue,habitDueToday};
})(globalThis);
