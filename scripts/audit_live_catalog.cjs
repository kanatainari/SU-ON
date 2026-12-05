// Read-only Edge inspection of the running catalog. Node 22+ supplies WebSocket.
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const {spawn} = require('node:child_process');
const {setTimeout: sleep} = require('node:timers/promises');

const output = path.resolve(process.argv[2] || 'artifacts/catalog-browser');
const phase = process.argv[3] || 'before';
const profile = fs.mkdtempSync(path.join(os.tmpdir(), 'suon-live-edge-'));
const edge = process.env.SUON_EDGE || 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe';
fs.mkdirSync(output, {recursive: true});
const child = spawn(edge, ['--headless', '--disable-gpu', '--disable-background-networking',
  '--remote-debugging-port=0', '--user-data-dir=' + profile, 'about:blank'], {stdio: 'ignore'});
const portFile = path.join(profile, 'DevToolsActivePort');
let socket;
const pending = new Map();
let sequence = 0;

function send(method, params = {}) {
  const id = ++sequence;
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => {pending.delete(id); reject(Error(method + ' timeout'));}, 45000);
    pending.set(id, message => {
      clearTimeout(timer);
      if (message.error) reject(Error(message.error.message));
      else resolve(message.result);
    });
    socket.send(JSON.stringify({id, method, params}));
  });
}

async function evaluate(fn, ...args) {
  const expression = '(' + fn.toString() + ')(...' + JSON.stringify(args) + ')';
  const result = await send('Runtime.evaluate', {expression, awaitPromise: true, returnByValue: true});
  if (result.exceptionDetails) throw Error(result.exceptionDetails.exception?.description || result.exceptionDetails.text);
  return result.result.value;
}

async function screenshot(name) {
  const result = await send('Page.captureScreenshot', {format: 'png', fromSurface: true});
  fs.writeFileSync(path.join(output, phase + '-' + name + '.png'), Buffer.from(result.data, 'base64'));
}

async function main() {
  for (let i = 0; i < 100 && !fs.existsSync(portFile); i++) await sleep(100);
  const port = fs.readFileSync(portFile, 'utf8').split(/\r?\n/)[0];
  const tabs = await (await fetch('http://127.0.0.1:' + port + '/json/list')).json();
  socket = new WebSocket(tabs.find(tab => tab.type === 'page').webSocketDebuggerUrl);
  await new Promise((resolve, reject) => {
    socket.addEventListener('open', resolve, {once: true});
    socket.addEventListener('error', reject, {once: true});
  });
  socket.addEventListener('message', event => {
    const message = JSON.parse(event.data);
    const callback = pending.get(message.id);
    if (callback) {pending.delete(message.id); callback(message);}
  });
  const audit = {};
  if (process.argv[4] === '--status') {
    const preview = process.argv[5];
    const projected = preview ? JSON.parse(fs.readFileSync(preview, 'utf8')).notices : null;
    await send('Emulation.setDeviceMetricsOverride', {width: 1280, height: 900, deviceScaleFactor: 1, mobile: false});
    await send('Page.navigate', {url:'http://127.0.0.1:5500/#home'});
    await sleep(500);
    const result = await evaluate(async projected => {
      const wait = ms => new Promise(resolve => setTimeout(resolve, ms));
      for(let i=0;i<150&&!document.querySelector('.program-card');i++) await wait(100);
      const all=window.SuonData.programs;
      if(projected){
        const byId=new Map(projected.map(row=>[row.id,row]));
        for(const p of all){
          const data=byId.get(p.id);
          if(!data) continue;
          p.recruitmentStatus=data.after_plan;
          p.recruitmentDisplay=data.display;
          p.isOpen=['OPEN','FIRST_COME','ALWAYS_OPEN'].includes(data.after_plan);
          p.isClosed=['CLOSED','CANCELLED'].includes(data.after_plan);
        }
        document.querySelector('#program-search').dispatchEvent(new Event('input',{bubbles:true}));
      }
      const counters={};
      const badges={};
      const mismatches=[];
      const excluded=all.filter(p=>!p.explorable);
      const labels={OPEN:'모집 중',CLOSED:'모집 마감',UPCOMING:'모집 예정',UNKNOWN:'모집 상태 미확인',
                    FIRST_COME:'선착순 모집',ALWAYS_OPEN:'상시 모집',CANCELLED:'모집 취소'};
      for(const p of all){
        counters[p.recruitmentStatus]=(counters[p.recruitmentStatus]||0)+1;
        const title=document.querySelector('.program-title[data-id="'+p.id+'"]');
        if(!p.explorable){
          if(title)mismatches.push(p.id);
          continue;
        }
        const badge=title?.closest('.program-card').querySelector('.deadline')?.textContent.trim();
        badges[badge]=(badges[badge]||0)+1;
        const expected=p.recruitmentDisplay==='DEADLINE_TODAY'?'오늘 마감':
          p.recruitmentDisplay==='DEADLINE_TODAY_TIME_UNKNOWN'?'오늘 마감 · 시간 미확인':labels[p.recruitmentStatus];
        if(badge!==expected)mismatches.push(p.id);
      }
      const checks={};
      for(const status of Object.keys(labels)){
        const filter=document.querySelector('#recruit-filter');
        filter.value=status;filter.dispatchEvent(new Event('change',{bubbles:true}));
        const actual=[...document.querySelectorAll('#program-results .program-title')].map(e=>Number(e.dataset.id));
        const apiExpected=all.filter(p=>status==='OPEN'?p.isOpen:p.recruitmentStatus===status);
        const expected=apiExpected.filter(p=>p.explorable).map(p=>p.id);
        if(projected){
          checks[status]={cards:actual.length,matched:actual.length===expected.length&&actual.every(id=>expected.includes(id))};
          continue;
        }
        const response=await fetch('http://localhost:8000/api/v1/programs?page_size=1&recruitment_status='+status);
        const api=await response.json();
        let pagesMatch = true;
        if(['OPEN','UPCOMING','CLOSED'].includes(status)){
          const pageIds = api.items.map(row=>row.id);
          for(let page=2;page<=api.total;page++){
            const slice=await (await fetch('http://localhost:8000/api/v1/programs?page_size=1&recruitment_status='+status+'&page='+page)).json();
            pageIds.push(...slice.items.map(row=>row.id));
          }
          const expectedIds=new Set(apiExpected.map(p=>p.id));
          pagesMatch = pageIds.length===expectedIds.size&&new Set(pageIds).size===expectedIds.size&&pageIds.every(id=>expectedIds.has(id));
        }
        checks[status]={cards:actual.length,api:api.total,matched:actual.length===expected.length&&
                        apiExpected.length===api.total&&actual.every(id=>expected.includes(id))&&pagesMatch};
      }
      const stateFilter=document.querySelector('#recruit-filter');
      stateFilter.value='';stateFilter.dispatchEvent(new Event('change',{bubbles:true}));
      const noticeFilter=document.querySelector('#notice-filter');
      noticeFilter.value='GENERAL';noticeFilter.dispatchEvent(new Event('change',{bubbles:true}));
      const general=[...document.querySelectorAll('#program-results .program-title')].map(e=>Number(e.dataset.id));
      const expectedGeneral=all.filter(p=>p.explorable&&p.noticeKind==='GENERAL').map(p=>p.id);
      const generalApi=projected?null:await (await fetch('http://localhost:8000/api/v1/programs?page_size=100&notice_kind=GENERAL')).json();
      const generalMatches=general.length===expectedGeneral.length&&general.every(id=>expectedGeneral.includes(id))
        &&(!generalApi||(generalApi.total===expectedGeneral.length&&generalApi.items.every(row=>expectedGeneral.includes(row.id))));
      return {mode:projected?'preview':'live',total:all.length,counters,badges,mismatches,checks,
              excluded:excluded.map(p=>p.id),general:{cards:general.length,api:generalApi?.total,matched:generalMatches}};
    },projected);
    fs.writeFileSync(path.join(output,phase+'.json'),JSON.stringify(result,null,2));
    console.log(JSON.stringify(result));
    return;
  }
  const desired = process.argv[4]?.split(',').filter(Boolean).map(Number);
  for (const viewport of [{name:'pc',width:1280,height:900}, {name:'mobile',width:360,height:800}]) {
    await send('Emulation.setDeviceMetricsOverride', {...viewport, name: undefined, deviceScaleFactor: 1, mobile: viewport.name === 'mobile'});
    await send('Page.navigate', {url:'http://127.0.0.1:5500/#home'});
    await sleep(450);
    const inventory = await evaluate(async () => {
      const pause = ms => new Promise(resolve => setTimeout(resolve, ms));
      for (let i=0;i<150&&!document.querySelector('.program-card');i++) await pause(100);
      const endpoint='http://localhost:8000/api/v1/programs';
      const rows=[];let page=1,total=0;
      do {
        const response=await fetch(endpoint+'?page_size=25&page='+page++);
        if(!response.ok) throw Error('List HTTP '+response.status);
        const data=await response.json();total=data.total;rows.push(...data.items);
      } while(rows.length<total && page<100);
      const cards=()=>[...document.querySelectorAll('#program-results .program-title')].map(b=>Number(b.dataset.id));
      const initial=cards();
      const query=document.querySelector('#program-search');
      const sample=rows.find(row=>row.explorable);
      query.value=sample.title;query.dispatchEvent(new Event('input',{bubbles:true}));
      const search=cards().includes(sample.id);
      query.value='__suon_no_results_probe__';query.dispatchEvent(new Event('input',{bubbles:true}));
      const empty=cards().length===0;
      query.value='';query.dispatchEvent(new Event('input',{bubbles:true}));
      const categoryResults={};
      for(const category of window.SuonData.keywords){
        const expected=window.SuonData.programs.filter(p=>p.explorable&&p.tags.includes(category)).map(p=>p.id);
        const button=[...document.querySelectorAll('.keywords button')].find(b=>b.textContent===category);
        button?.click();
        const filtered=cards();
        categoryResults[category]=Boolean(button)&&filtered.length===expected.length&&filtered.every(id=>expected.includes(id));
        document.querySelector('[data-action=clear-keywords]')?.click();
      }
      const screen=document.documentElement.clientWidth;
      const overflows=[...document.querySelectorAll('#program-results select, #program-results .program-card, #program-results .section-toolbar > *')]
        .filter(el=>el.getBoundingClientRect().right>screen+1||el.getBoundingClientRect().left< -1)
        .map(el=>el.id||el.className);
      return {total,pageCount:page-1,ids:rows.filter(r=>r.explorable).map(r=>r.id),rendered:initial.length,
              missingCards:rows.filter(r=>r.explorable&&!initial.includes(r.id)).map(r=>r.id),search,empty,
              categories:Object.values(categoryResults).every(Boolean),categoryResults,
              screen,documentWidth:document.documentElement.scrollWidth,overflows};
    });
    if(inventory.documentWidth>inventory.screen+1||inventory.overflows.length) await screenshot(viewport.name+'-list');
    const findings=[];
    let captures=0, sample=false;
    for (const id of inventory.ids.filter(id=>!desired?.length || desired.includes(id))) {
      const item=await evaluate(async id=>{
        const delay=ms=>new Promise(r=>setTimeout(r,ms));
        const dialog=document.querySelector('#detail-dialog');
        if(dialog.open) dialog.querySelector('[data-action=close-modal]').click();
        const trigger=document.querySelector('.program-title[data-id="'+id+'"]');
        if(!trigger)return {id,error:'MISSING_CARD'};
        trigger.click();
        const response=await fetch('http://localhost:8000/api/v1/programs/'+id);
        if(!response.ok)return {id,error:'DETAIL_HTTP_'+response.status};
        const api=await response.json();
        for(let i=0;i<100;i++){
          if(dialog.querySelector('.program-detail-grid')&&!dialog.querySelector('[role=status]'))break;
          await delay(35);
        }
        const content=dialog.querySelector('.modal-content');
        if(!content||content.querySelector('[role=status]'))return {id,error:'DETAIL_NOT_RENDERED'};
        const image=content.querySelector('img');
        for(let i=0;image&&!image.complete&&i<20;i++)await delay(50);
        const grid=content.querySelector('.program-detail-grid');
        const labels=Object.fromEntries([...grid.querySelectorAll('dt')].map(el=>[el.textContent,el.nextElementSibling.textContent.trim()]));
        const missing=['apply_start','apply_end','apply_start_time','apply_end_time','program_start','program_end',
          'schedule_details','target','grade_requirement','department_requirement','requirements','preferred_qualifications',
          'team_requirement','capacity','organizer','cost','benefits','location','poster_url','attachments',
          'application_method','application_url','contact','summary','category']
          .filter(key=>!api[key]||Array.isArray(api[key])&&!api[key].length);
        const issues=[];
        if(content.scrollWidth>content.clientWidth+1||dialog.scrollWidth>dialog.clientWidth+1)issues.push('HORIZONTAL_OVERFLOW');
        if(content.querySelector('h3').textContent.trim()!==api.title)issues.push('TITLE_MISMATCH');
        if(api.poster_url&&(!image||image.complete&&!image.naturalWidth))issues.push('POSTER_NOT_DISPLAYED');
        if(image?.naturalWidth){
          const box=image.getBoundingClientRect(),figure=image.closest('figure').getBoundingClientRect();
          if(box.height>401||box.left<figure.left-1||box.right>figure.right+1||
            Math.abs(box.width/box.height-image.naturalWidth/image.naturalHeight)>0.035)issues.push('POSTER_GEOMETRY');
        }
        for(const [field,label] of Object.entries({target:'지원 대상',capacity:'모집 인원',cost:'참가 비용',application_method:'신청 방법',contact:'문의처'})){
          const plain=x=>x.replace(/\s+/g,'');
          if(api[field]&&plain(labels[label]||'')!==plain(api[field]))issues.push('VALUE_MISMATCH:'+field);
        }
        const entries=Object.fromEntries([...grid.querySelectorAll('dt')].map(el=>[el.textContent,el.nextElementSibling]));
        for(const [field,label] of Object.entries({requirements:'필수 지원조건',preferred_qualifications:'우대조건',benefits:'참가 혜택'})){
          const visible=[...(entries[label]?.querySelectorAll('li')||[])].map(item=>item.textContent.trim());
          if(JSON.stringify(api[field]||[])!==JSON.stringify(visible))issues.push('VALUE_MISMATCH:'+field);
        }
        if(api.application_url){
          const url=entries['신청 링크']?.querySelector('a')?.href;
          try {
            if(url!==new URL(api.application_url).href)issues.push('LINK_MISMATCH');
          } catch {issues.push('INVALID_API_LINK');}
        }
        const filenames=api.attachments?.map(item=>item.filename)||[];
        if(filenames.some(name=>!(labels['첨부파일']||'').includes(name)))issues.push('ATTACHMENT_MISMATCH');
        for(const [a,b,label] of [['apply_start','apply_end','모집 기간'],['program_start','program_end','활동 기간']]){
          for(const f of [a,b]) if(api[f]&&!(labels[label]||'').includes(api[f].replaceAll('-','.')))issues.push('DATE_MISMATCH:'+f);
        }
        const clipped=[...grid.querySelectorAll('dt,dd')].some(el=>el.scrollWidth>el.clientWidth+2);
        if(clipped)issues.push('DETAIL_TEXT_OVERFLOW');
        const box=image?.getBoundingClientRect();
        return {id,title:api.title,missing,issues,poster:image?{loaded:image.naturalWidth>0,pending:!image.complete,
          width:Math.round(box.width),height:Math.round(box.height),
          visibleOriginalLink:Boolean(content.querySelector('.program-poster-open')?.getClientRects().length)}:null,
          verticalScroll:content.scrollHeight>content.clientHeight&&getComputedStyle(content).overflowY==='auto'};
      },id);
      findings.push(item);
      if((item.error||item.issues?.length)&&captures<4){
        await screenshot(viewport.name+'-'+id);
        captures++;
      } else if(!sample&&item.poster?.loaded){
        await evaluate(()=>document.querySelector('.program-poster')?.scrollIntoView({block:'center'}));
        await screenshot(viewport.name+'-poster');
        sample=true;
      }
    }
    audit[viewport.name]={inventory,findings};
    const issues={};
    for(const item of findings)for(const code of [item.error,...(item.issues||[])].filter(Boolean))issues[code]=(issues[code]||0)+1;
    console.log(JSON.stringify({viewport:viewport.name,...inventory,ids:undefined,opened:findings.length,issues}));
    fs.writeFileSync(path.join(output,phase+'.json'),JSON.stringify(audit,null,2));
  }
}

main().catch(error=>{console.error(error);process.exitCode=1;}).finally(()=>{
  socket?.close();
  child.kill();
});
