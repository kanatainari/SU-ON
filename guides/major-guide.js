// Shared layout and header-aware connection routing derived from the Computer Science guide.
(() => {
'use strict';
const guide=window.SuonMajorGuide;
const college=guide.college||"지능형SW융합대학";
const S=guide.semesters, RECS=guide.recommendations;
const names=Object.keys(RECS);
const C=Object.fromEntries(names.map(name=>[name,Object.keys(RECS[name])]));
const courseNames=new Map(S.flat().map(({id,name})=>[id,name]));
const total=courseNames.size;
const stages=['기초','발전','심화','전문화'];
const LEVEL={core:'핵심 과목',base:'기초 과목',extra:'보조 과목'};
const certificates=new Map(
  [...window.SuonComputerScienceCertifications,...window.SuonMajorGuideCertifications]
    .map(record=>[record.id,record])
);
let career='',year=0,query='',only=false,levelFilter='all';
const $=id=>document.getElementById(id);
const esc=value=>String(value).replace(/[&<>"']/g,char=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'})[char]);
const btn=(label,action,value,active=false)=>`<button type="button" class="gchip ${active?'active':''}" data-action="${action}" data-value="${esc(value)}" aria-pressed="${active}">${esc(label)}</button>`;
const legend=()=>`<div class="legend-row"><span class="core">핵심 · 직무 직접 관련</span><span class="base">기초 · 기반 지식</span><span class="extra">보조 · 추가 역량</span></div>`;

document.body.insertAdjacentHTML('afterbegin', `<aside class="sidebar" id="sidebar"><a class="brand" href="../index.html#home">SU<span>:</span>ON<i></i></a><div class="brand-caption">나의 가능성을 켜다</div><div class="profile"><div class="avatar">☺</div><div><strong id="profile-title">김수온 <span>3학년</span></strong><p id="profile-sub">컴퓨터공학과</p></div></div><div class="career-box"><div class="career"><span>나의 목표 진로 · 탐색</span><strong id="goal">진로 탐색 중</strong></div></div><div class="nav-label">MY CAMPUS</div><nav aria-label="페이지 메뉴"><a href="../index.html#home"><span class="nav-icon"><svg class="icon" viewBox="0 0 24 24"><path d="m3 10 9-7 9 7v10H4V10"/></svg></span>홈</a><a href="../index.html#programs"><span class="nav-icon"><svg class="icon" viewBox="0 0 24 24"><rect x="4" y="4" width="16" height="17" rx="2"/><path d="M8 2v4m8-4v4M8 11h8m-8 4h6"/></svg></span>나의 프로그램</a><a href="../index.html#calendar"><span class="nav-icon"><svg class="icon" viewBox="0 0 24 24"><rect x="3" y="5" width="18" height="16" rx="2"/><path d="M7 3v4m10-4v4M3 10h18"/></svg></span>캘린더</a><a class="active" aria-current="location" href="../index.html#guides"><span class="nav-icon"><svg class="icon" viewBox="0 0 24 24"><path d="M12 5C8 2 4 3 2 4v15c4-2 7-1 10 1 3-2 6-3 10-1V4c-3-1-7-2-10 1v15"/></svg></span>전공 가이드북</a><a href="../index.html#roadmap"><span class="nav-icon"><svg class="icon" viewBox="0 0 24 24"><path d="M5 4h12a3 3 0 0 1 0 6H8a3 3 0 0 0 0 6h11"/></svg></span>비교과 로드맵</a></nav><div class="sidebar-bottom"><div class="small-spark">✧</div><strong>작은 경험이 모여,<br>더 큰 나의 내일로.</strong><p>오늘의 한 걸음을 기록해 보세요.</p><span class="version">SU:ON · INTERACTIVE DEMO</span></div></aside><div class="app-shell"><header class="topbar"><div class="top-left"><button type="button" class="icon-button mobile-menu" id="menu-toggle" aria-label="메뉴 열기" aria-expanded="false" aria-controls="sidebar">☰</button><span class="breadcrumb">마이 캠퍼스 <span>/</span> <strong>전공 가이드북</strong></span></div><div class="top-right"><span class="demo-pill" id="auth-status"><i></i> 비로그인</span></div></header><main id="main"><div class="page-heading"><div><div class="eyebrow">MAJOR GUIDEBOOK</div><h1>전공 가이드북</h1><p>전공의 이해부터 진로 탐색까지, 나에게 필요한 방향을 찾아보세요.</p></div><span class="heading-chip"><strong>교과목 중심</strong></span></div><section class="demo-hero"><div><div class="eyebrow">${esc(college)}</div><h2>${esc(guide.name)}</h2><p>${esc(guide.description)}</p><div class="gtools"><span class="heading-chip">기초 → 발전 → 심화 → 전문화</span></div></div><div class="demo-mark" aria-hidden="true">${esc(guide.mark)}</div></section><div class="gtools"><input id="search" class="gsearch" type="search" placeholder="교과목 검색" aria-label="교과목 검색"><span class="muted" style="align-self:center">교과목명으로 검색</span></div><div id="workspace"></div><p class="gfoot">출처: 수원대학교 전공 가이드북 ${esc(college)} ${esc(guide.pages)}쪽. 직무별 등급 및 연결 근거는 SU-ON의 임시 추천이며 학교 공식 분류나 수강 조건이 아닙니다. 학기별 편성은 실제 수강신청 전 확인하세요.</p></main><footer>SU:ON <span>오늘의 경험이 내일의 가능성이 됩니다.</span><span>전공 가이드북</span></footer></div>`);

function semester(i){
  const list=S[i].filter(course=>{
    const rec=RECS[career]?.[course.id];
    return course.name.toLowerCase().includes(query.trim().toLowerCase())
      && (!only||rec) && (levelFilter==='all'||rec?.level===levelFilter);
  });
  const buttons=list.map(({id,name})=>{
    const rec=RECS[career]?.[id];
    const style=career ? (rec ? 'match '+rec.level : 'dim') : '';
    return `<button type="button" class="course ${style}" aria-pressed="false" data-action="course" data-value="${esc(id)}">${esc(name)}</button>`;
  }).join('');
  return `<section class="semester"><header>${Math.floor(i/2)+1}학년 ${i%2+1}학기 <small>${stages[Math.floor(i/2)]} · ${list.length}과목</small></header>${buttons||'<div class="gempty">해당 과목 없음</div>'}</section>`;
}
function careerList(){return names.map(n=>`<button class="gitem ${career===n?'active':''}" data-action="career" data-value="${esc(n)}" aria-pressed="${career===n}"><span><strong>${esc(n)}</strong><small class="muted">관련 과목 ${C[n].length}개</small></span><span>↗</span></button>`).join('')}
function panel(title,sub,body){return `<section class="panel gpanel"><h2>${title}</h2><div class="muted">${sub}</div><div class="gitems" style="margin-top:14px">${body}</div></section>`}
function filters(){return `<div class="gtools">${btn('전체','year','0',year===0)}${[1,2,3,4].map(y=>btn(y+'학년','year',y,year===y)).join('')}<label><input id="only" type="checkbox" ${only?'checked':''} ${career?'':'disabled'}> 관련 과목만</label></div>${career?`<div class="gtools">${btn('모든 등급','level','all',levelFilter==='all')}${Object.entries(LEVEL).map(([k,v])=>btn(v,'level',k,levelFilter===k)).join('')}</div>`:''}` }
function road(){return `<div class="gheader"><h2>교과목 로드맵</h2><span class="muted">${total}개 교과목 · ${S.length}학기</span></div><p class="muted">학교 공식 가이드북의 학기별 편성 · 직무별 강조 색상은 SU-ON 자체 추천입니다.</p><p class="muted">과목을 선택하면 원본 로드맵에서 직접 연결된 과목을 표시합니다. 연결선은 참고용이며 선수과목이나 필수 수강 조건을 뜻하지 않습니다.</p><p id="course-link-status" class="muted" role="status"></p>${legend()}${filters()}<div class="ggrid">${S.map((_,i)=>!year||Math.floor(i/2)+1===year?semester(i):'').join('')}<svg class="course-links" aria-hidden="true"></svg></div>`}
function selected(){return career?`<div class="gfocus"><strong>${esc(career)}</strong><p class="muted">SU-ON 자체 추천 · ${C[career].length}개 교과목</p><div class="legend-row">${Object.entries(LEVEL).map(([k,v])=>`<span class="${k}">${v} ${Object.values(RECS[career]).filter(r=>r.level===k).length}</span>`).join('')}</div></div>`:'<p class="muted">관심 직무를 선택하면 관련 과목이 등급별로 강조됩니다.</p>'}
const certifications=window.SuonCertifications.create($('workspace'),guide.certificationIds.map(id=>certificates.get(id)));
const sidebar=$('sidebar'), menuToggle=$('menu-toggle');
function syncProfile(){
  const auth=window.SuonAuth.getAuth();
  const title=$('profile-title');
  title.firstChild.textContent=(auth.name||'김수온')+' ';
  $('profile-sub').textContent=auth.studentId ? '학번 '+auth.studentId : '컴퓨터공학과';
  $('auth-status').lastChild.textContent=auth.token ? ' '+auth.studentId+' 로그인됨' : ' 비로그인';
  $('goal').textContent=career||auth.career;
}
function update(){ syncProfile();render(); }
window.addEventListener('pageshow',syncProfile);

function setMenuOpen(open){
  sidebar.classList.toggle('open',open);
  menuToggle.setAttribute('aria-expanded',String(open));
  menuToggle.setAttribute('aria-label',open?'메뉴 닫기':'메뉴 열기');
}
menuToggle.addEventListener('click',()=>setMenuOpen(!sidebar.classList.contains('open')));
document.addEventListener('click',event=>{
  if(!sidebar.contains(event.target)&&!menuToggle.contains(event.target)) setMenuOpen(false);
});
document.addEventListener('keydown',event=>{
  if(event.key==='Escape'&&!certifications.isOpen()&&sidebar.classList.contains('open')){
    setMenuOpen(false);
    menuToggle.focus();
  }
});
document.addEventListener('click',e=>{const b=e.target.closest('[data-action]');if(!b)return;const a=b.dataset.action,v=b.dataset.value;if(a==='course'){selectedCourse=selectedCourse===v?'':v;drawCourseLinks()}if(a==='career'){career=career===v?'':v;only=false;levelFilter='all';update()}if(a==='level'){levelFilter=v;update()}if(a==='year'){year=Number(v);update()}if(a==='reset'){selectedCourse='';career='';year=0;query='';only=false;levelFilter='all';if($('search'))$('search').value='';update()}});document.addEventListener('change',e=>{if(e.target.id==='only'){only=e.target.checked;update()}});$('search')?.addEventListener('input',e=>{query=e.target.value;update()});
let selectedCourse='';
const courseConnections=new Map();
for(const [from,to] of guide.connections){
  for(const [course,neighbor] of [[from,to],[to,from]]){
    if(!courseConnections.has(course)) courseConnections.set(course,new Set());
    courseConnections.get(course).add(neighbor);
  }
}

const roadmapResize=new ResizeObserver(drawCourseLinks);

// Intersect the parameter intervals where the segment lies within each axis of the box.
function crossesHeader(a,b,box,padding=0){
  let enter=0, exit=1;
  for(const [axis,size] of [['x','width'],['y','height']]){
    const min=box[axis]-padding, max=box[axis]+box[size]+padding;
    const delta=b[axis]-a[axis];
    if(!delta){
      if(a[axis]<min||a[axis]>max) return false;
      continue;
    }
    const first=(min-a[axis])/delta, last=(max-a[axis])/delta;
    enter=Math.max(enter,Math.min(first,last));
    exit=Math.min(exit,Math.max(first,last));
    if(enter>exit) return false;
  }
  return true;
}

const pathDistance=(a,b)=>Math.abs(a.x-b.x)+Math.abs(a.y-b.y);

function sharedDistance(a,b,c,d){
  const axis=a.x===b.x ? 'x' : 'y';
  if(a[axis]!==c[axis]||a[axis]!==d[axis]) return 0;
  const along=axis==='x' ? 'y' : 'x';
  return Math.max(0,Math.min(Math.max(a[along],b[along]),Math.max(c[along],d[along]))
    -Math.max(Math.min(a[along],b[along]),Math.min(c[along],d[along])));
}

function routeAroundHeaders(start,end,headers,bounds,vertical,clearance,usedSegments){
  const axis=vertical ? 'y' : 'x', across=vertical ? 'x' : 'y';
  const stub=Math.min(clearance===2 ? 3 : 10,Math.max(2,(end[axis]-start[axis])/3));
  const entry={...start,[axis]:start[axis]+stub};
  const exit={...end,[axis]:end[axis]-stub};
  const blocked=(a,b)=>headers.some(box=>crossesHeader(a,b,box,clearance-0.01));
  if(blocked(start,entry)||blocked(exit,end)) return null;

  // Title edges supply corridor coordinates, including the gutters on either side.
  const coordinates=(axis,size,min,max)=>[...new Set([
    entry[axis],exit[axis],min,max,
    ...headers.flatMap(box=>[box[axis]-clearance,box[axis]+box[size]+clearance])
  ])].filter(value=>value>=min&&value<=max);
  const xs=coordinates('x','width',1,bounds.width-1);
  const ys=coordinates('y','height',1,bounds.height-1);
  const nodes=ys.flatMap(y=>xs.map(x=>({x,y}))).filter(point=>!blocked(point,point));
  const first=nodes.find(node=>node.x===entry.x&&node.y===entry.y);
  const last=nodes.find(node=>node.x===exit.x&&node.y===exit.y);
  if(!first||!last) return null;

  // Shortest visible orthogonal route, with small costs for extra legs and shared tracks.
  const remaining=new Set(nodes), costs=new Map([[first,0]]), previous=new Map();
  while(remaining.size){
    let current, best=Infinity;
    for(const node of remaining){
      const cost=costs.get(node);
      if(cost<best){current=node;best=cost;}
    }
    if(!current) return null;
    if(current===last){
      const points=[end];
      for(let node=last;node;node=previous.get(node)) points.push(node);
      points.push(start);
      return points.reverse().filter((point,index,route)=>{
        const prev=route[index-1], next=route[index+1];
        if(!prev||!next) return true;
        const monotonic=(axis)=>point[axis]>=Math.min(prev[axis],next[axis])
          && point[axis]<=Math.max(prev[axis],next[axis]);
        return !(prev.x===point.x&&point.x===next.x&&monotonic('y'))
          && !(prev.y===point.y&&point.y===next.y&&monotonic('x'));
      });
    }
    remaining.delete(current);
    for(const next of remaining){
      if((next.x!==current.x&&next.y!==current.y)||blocked(current,next)) continue;
      // Preserve the facing direction at both button edges.
      const wrongEntry=current===first&&next[axis]<entry[axis]&&next[across]===entry[across];
      const wrongExit=next===last&&current[axis]>exit[axis]&&current[across]===exit[across];
      if(wrongEntry||wrongExit) continue;
      const overlap=usedSegments.reduce((sum,[a,b])=>sum+sharedDistance(current,next,a,b),0);
      const cost=best+pathDistance(current,next)+6+overlap*0.45;
      if(cost<(costs.get(next)??Infinity)){
        costs.set(next,cost);
        previous.set(next,current);
      }
    }
  }
  return null;
}

function roundedLink(points,headers){
  const commands=[`M ${points[0].x} ${points[0].y}`];
  const towards=(a,b,distance)=>{
    const fraction=distance/pathDistance(a,b);
    return {x:a.x+(b.x-a.x)*fraction,y:a.y+(b.y-a.y)*fraction};
  };
  for(let i=1;i<points.length-1;i++){
    const corner=points[i], prev=points[i-1], next=points[i+1];
    let radius=Math.min(10,pathDistance(prev,corner)/2,pathDistance(corner,next)/2);
    while(radius>=1){
      const a=towards(corner,prev,radius), b=towards(corner,next,radius);
      // A quadratic curve stays inside the bounds of its endpoints and control point.
      const left=Math.min(a.x,b.x,corner.x), right=Math.max(a.x,b.x,corner.x);
      const top=Math.min(a.y,b.y,corner.y), bottom=Math.max(a.y,b.y,corner.y);
      const clear=headers.every(box=>right<box.x-1||left>box.x+box.width+1
        ||bottom<box.y-1||top>box.y+box.height+1);
      if(clear){
        commands.push(`L ${a.x} ${a.y} Q ${corner.x} ${corner.y} ${b.x} ${b.y}`);
        break;
      }
      radius/=2;
    }
    if(radius<1) commands.push(`L ${corner.x} ${corner.y}`);
  }
  const end=points.at(-1);
  commands.push(`L ${end.x} ${end.y}`);
  return commands.join(' ');
}

function drawCourseLinks(){
  const grid=$('workspace').querySelector('.ggrid');
  const overlay=grid.querySelector('.course-links');
  const cards=[...grid.querySelectorAll('.course')];
  const source=cards.find(card=>card.dataset.value===selectedCourse);
  const neighbors=source && courseConnections.get(selectedCourse);
  const targets=cards.filter(card=>neighbors?.has(card.dataset.value));
  for(const card of cards){
    const isSelected=card===source;
    const isConnected=targets.includes(card);
    card.setAttribute('aria-pressed',String(isSelected));
    card.classList.toggle('is-connected',isConnected);
    card.classList.toggle('is-unrelated',Boolean(source)&&!isSelected&&!isConnected);
  }

  const status=$('course-link-status');
  const message=source
    ? (targets.length ? `${courseNames.get(selectedCourse)} 연결 과목 · ${targets.map(card=>courseNames.get(card.dataset.value)).join(', ')}`
      : `${courseNames.get(selectedCourse)} · ${neighbors ? '현재 필터에서 볼 수 있는 연결 과목이 없습니다.' : '원본 로드맵에 표시된 연결 과목이 없습니다.'}`)
    : '';
  if(status.textContent!==message) status.textContent=message;
  overlay.replaceChildren();
  if(!targets.length) return;

  const bounds=overlay.getBoundingClientRect();
  const boxOf=element=>{
    const {left,top,width,height}=element.getBoundingClientRect();
    return {x:left-bounds.left,y:top-bounds.top,width,height};
  };
  const boxes=new Map([source,...targets].map(card=>[card,boxOf(card)]));
  const svg=(tag,attributes)=>{
    const element=document.createElementNS('http://www.w3.org/2000/svg',tag);
    for(const [name,value] of Object.entries(attributes)) element.setAttribute(name,value);
    return element;
  };

  // Mask only highlighted buttons. Title clearance comes from the path itself.
  const mask=svg('mask',{id:'course-link-mask',maskUnits:'userSpaceOnUse',maskContentUnits:'userSpaceOnUse',x:0,y:0,width:bounds.width,height:bounds.height});
  mask.append(svg('rect',{width:bounds.width,height:bounds.height,fill:'white'}));
  for(const box of boxes.values()) mask.append(svg('rect',{...box,rx:8,fill:'black'}));
  const headers=[...grid.querySelectorAll('.semester header')].map(boxOf);
  const lines=svg('g',{mask:'url(#course-link-mask)'});
  const from=boxes.get(source);
  const usedSegments=[];
  let routed=0;
  for(const target of targets){
    const to=boxes.get(target);
    const vertical=from.x===to.x;
    const [first,last]=(vertical ? from.y<to.y : from.x<to.x) ? [from,to] : [to,from];
    const start=vertical
      ? {x:first.x+first.width/2,y:first.y+first.height}
      : {x:first.x+first.width,y:first.y+first.height/2};
    const end=vertical
      ? {x:last.x+last.width/2,y:last.y}
      : {x:last.x,y:last.y+last.height/2};
    let points=[start,end];
    if(headers.some(box=>crossesHeader(start,end,box,1))){
      const clearance=7+2*(routed++%3);
      points=routeAroundHeaders(start,end,headers,bounds,vertical,clearance,usedSegments)
        ??routeAroundHeaders(start,end,headers,bounds,vertical,2,usedSegments);
      if(!points) continue;
      for(let i=1;i<points.length;i++) usedSegments.push([points[i-1],points[i]]);
    }
    lines.append(svg('path',{d:roundedLink(points,headers)}));
  }
  overlay.append(mask,lines);
}

function render(){$('workspace').innerHTML=`<div class="gcols"><section class="panel gpanel">${road()}</section><aside class="gdrawer">${panel('관심 진로 · SU-ON 추천','직무별 필요 역량에 따른 임시 분류',selected()+`<button class="secondary-button" data-action="reset">선택 초기화</button>`+careerList())}</aside></div>${panel('관련 자격증','전공 가이드북 수록 목록',certifications.list())}`;
  roadmapResize.disconnect();
  roadmapResize.observe($('workspace').querySelector('.ggrid'));
  drawCourseLinks();
}
update();
})();
