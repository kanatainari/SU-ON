/* SU:ON — Full-stack integrated client (Auth, Program States, Career Popover, Todos, Records & Files, Guides). */
(() => {
 'use strict';
 const D=window.SuonData, $=s=>document.querySelector(s), KEY='suon.prototype.v1';
 const { getAuth, CAREER_KEY } = window.SuonAuth;
 const API_BASE='http://localhost:8000/api/v1';
 const clone=o=>JSON.parse(JSON.stringify(o));
 const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
 const pad=n=>String(n).padStart(2,'0');
 const iso=d=>`${d.getFullYear()}-${pad(d.getMonth()+1)}-${pad(d.getDate())}`;
 const parse=s=>new Date(`${s}T12:00:00`);
 const short=s=>s.slice(5).replace('-','.');
 const full=s=>s.replaceAll('-','.');
 const range=(a,b)=>a===b?full(a):`${full(a)} – ${full(b)}`;
 const monthKey=d=>`${d.getFullYear()}-${pad(d.getMonth()+1)}`;
 let today=D.today, storageOK=true, state=clone(D.initialState);
 try {
   const saved=JSON.parse(localStorage.getItem(KEY)||'null');
   if(saved?.version===1 && ['liked','applied','stars','completed','todos'].every(k=>Array.isArray(saved[k])) && saved.notes && typeof saved.notes==='object') state={...state,...saved};
   localStorage.setItem(KEY,JSON.stringify(state));
 } catch {storageOK=false;}
 let page='home', tab='liked', query='', selectedKeywords=[], orMode=false, sort='newest', showLiked=false, allGuides=false, guideQuery='', onlyStars=false;
 let calendarMonth=new Date(parse(today).getFullYear(),parse(today).getMonth(),1), miniMonth=new Date(calendarMonth), selectedDay=today, miniDay=today;
 let modal=null, toastTimer, lastFocus=null, recordDirty=false;
 let fileDB=null, filePersistent=false, attachments=[], objectURLs=[];
 const uid=()=>globalThis.crypto?.randomUUID?.()||`${Date.now()}-${Math.random().toString(36).slice(2)}`;
 const paths={home:'<path d="m3 10 9-7 9 7v10a1 1 0 0 1-1 1h-5v-7H9v7H4a1 1 0 0 1-1-1z"/>',programs:'<rect x="4" y="4" width="16" height="17" rx="2"/><path d="M8 2v4m8-4v4M8 11h8m-8 4h6"/>',calendar:'<rect x="3" y="5" width="18" height="16" rx="2"/><path d="M7 3v4m10-4v4M3 10h18m-13 4h1m4 0h1m-6 3h1m4 0h1"/>',guides:'<path d="M12 5C8 2 4 3 2 4v15c4-2 7-1 10 1 3-2 6-3 10-1V4c-3-1-7-2-10 1v15"/>',roadmap:'<path d="M5 4h12a3 3 0 0 1 0 6H8a3 3 0 0 0 0 6h11M5 2v4m14 8v6"/><circle cx="5" cy="4" r="2"/><circle cx="19" cy="18" r="2"/>',search:'<circle cx="10.5" cy="10.5" r="6.5"/><path d="m16 16 5 5"/>',eye:'<path d="M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12"/><circle cx="12" cy="12" r="3"/>',check:'<path d="m5 12 4 4L19 6"/>',bell:'<path d="M5 16h14l-2-3V8a5 5 0 0 0-10 0v5zm5 4h4"/>'};
 const icon=name=>`<svg class="icon" viewBox="0 0 24 24" aria-hidden="true">${paths[name]||paths.home}</svg>`;
 const pages=[['home','홈'],['programs','나의 프로그램'],['calendar','캘린더'],['guides','전공 가이드북'],['roadmap','비교과 로드맵']];
 const getProgram=id=>D.programs.find(p=>p.id===Number(id));
 const has=(key,id)=>state[key].includes(Number(id));
 const isRoadmapAvailable=p=>has('applied',p.id)&&(!p.hasExactProgramPeriod||p.start<=today);

 let majorRevision=0;
 const normalizeMajor=value=>String(value??'').normalize('NFKC').replace(/\s+/g,'').toLowerCase();
 const majorOptions=[...D.guides,...D.unpublishedMajors];
 const majorColleges=new Map(D.guides.map(guide=>[guide.collegeId,guide.collegeName]));
 const majorKeys=major=>[major.id,major.name,...major.aliases].filter(Boolean);
 function resolveMajor(value){
   const key=normalizeMajor(value);
   if(!key)return null;
   const matches=majorOptions.filter(major=>majorKeys(major).some(name=>normalizeMajor(name)===key));
   return matches.length===1?matches[0]:null;
 }
 function resetGuideScope(){allGuides=false;guideQuery='';}
 function storeMajor(value){
   majorRevision++;
   const major=typeof value==='string'?value.trim():'';
   if(major)sessionStorage.setItem('suon_major',major);
   else sessionStorage.removeItem('suon_major');
 }
 function clearAuth(){
   for(const key of ['suon_token','suon_student_id','suon_display_name','suon_career'])sessionStorage.removeItem(key);
   storeMajor('');
   resetGuideScope();
 }

 function syncAuthUI(){
   const auth = getAuth();
   const displayName = auth.name || '김수온';
   const careerText = auth.career || '프론트엔드 개발자';
   const profileTitle = $('#sidebar-profile-title');
   const profileSub = $('#sidebar-profile-sub');
   const careerEl = $('#sidebar-career');
   const loginBtn = $('#login-button');
   const statusPill = $('#auth-status-pill');

   if (profileTitle) profileTitle.innerHTML = `${esc(displayName)} <span>3학년</span>`;
   if (profileSub) {
     const majorName=resolveMajor(auth.major)?.name || auth.major;
     profileSub.textContent=auth.studentId
       ? `학번 ${auth.studentId} · ${majorName || '학과 미설정'}`
       : '학과 미설정';
   }
   if (careerEl) careerEl.innerHTML = `<span>나의 목표 진로</span><strong>${esc(careerText)} ↗</strong>`;
   if (loginBtn) loginBtn.textContent = auth.token ? `${displayName}님 (변경/로그아웃)` : '로그인';
   if (statusPill) statusPill.innerHTML = auth.token ? `<i></i> ${esc(auth.studentId)} 로그인됨` : '<i></i> 비로그인';
 }

 function closeCareerPopover(){
   const pop = $('#career-popover');
   const btn = $('#sidebar-career');
   if (pop) pop.hidden = true;
   if (btn) btn.setAttribute('aria-expanded', 'false');
 }

 function toggleCareerPopover(){
   const pop = $('#career-popover');
   const btn = $('#sidebar-career');
   const input = $('#career-popover-input');
   if (!pop || !btn) return;
   const willOpen = pop.hidden;
   pop.hidden = !willOpen;
   btn.setAttribute('aria-expanded', String(willOpen));
   if (willOpen && input) {
     input.value = getAuth().career || '';
     setTimeout(() => { input.focus(); input.select(); }, 10);
   }
 }

 async function apiFetch(path, options = {}) {
   const { token } = getAuth();
   const headers = { ...(options.headers || {}) };
   if (options.body && !(options.body instanceof FormData)) {
     headers['Content-Type'] = 'application/json';
   }
   if (token) {
     headers['Authorization'] = `Bearer ${token}`;
   }
   const res = await fetch(`${API_BASE}${path}`, { ...options, headers });
   if (res.status === 401) {
     if(token && getAuth().token===token){
       clearAuth();
       if(page==='guides')render();
       else syncAuthUI();
     }
     throw new Error('로그인이 만료되었습니다. 다시 로그인해 주세요.');
   }
   if (res.status === 204) return null;
   const data = await res.json();
   if (!res.ok) throw new Error(data.detail || '요청 처리 중 오류가 발생했습니다.');
   return data;
 }

 async function loadRemoteGuides() {
   try {
     const remoteGuides = await apiFetch('/guides');
     if (Array.isArray(remoteGuides)) {
       for (const rg of remoteGuides) {
         const target = D.guides.find(g => g.id === rg.id);
         if (target) {
           if (rg.image) target.image = rg.image;
           if (rg.detailImage) target.detailImage = rg.detailImage;
         }
       }
       if (page === 'guides') render();
       if (modal?.kind === 'guide') guideDetail(modal.id);
     }
   } catch {
     // 백엔드 미실행 시 기본 샘플 가이드북 유지
   }
 }

 async function refreshProfile(){
   const {token,major}=getAuth();
   if(!token)return;
   const revision=majorRevision;
   const me=await apiFetch('/users/me');
   if(getAuth().token!==token)return;
   if(me.career)sessionStorage.setItem('suon_career',me.career);
   if(majorRevision===revision && (me.major||'')!==major){
     storeMajor(me.major);
     resetGuideScope();
     if(page==='guides')render();
   }
   syncAuthUI();
 }

 async function loadRemoteUserData() {
   const {token}=getAuth();
   if(!token)return;
   try {
     const [, remoteStates, remoteTodos, remoteRecords] = await Promise.all([
       refreshProfile(),
       apiFetch('/me/programs/states'),
       apiFetch('/me/todos'),
       apiFetch('/me/records')
     ]);
     if(getAuth().token!==token)return;
     state.liked = remoteStates.liked || [];
     state.applied = remoteStates.applied || [];
     state.completed = remoteStates.completed || [];
     state.stars = remoteStates.stars || [];
     state.todos = Array.isArray(remoteTodos) ? remoteTodos : [];
     state.notes = remoteRecords?.notes || {};
     attachments = Array.isArray(remoteRecords?.files) ? remoteRecords.files : [];
     save();
     render();
   } catch (err) {
     toast(err.message);
   }
 }

 function save(){try{localStorage.setItem(KEY,JSON.stringify(state));storageOK=true;}catch{storageOK=false;toast('브라우저 저장이 제한되어 이번 실행 중에만 유지됩니다.');}}
 function toast(message){$('#toast').textContent=message;$('#toast').classList.add('visible');clearTimeout(toastTimer);toastTimer=setTimeout(()=>$('#toast').classList.remove('visible'),3600);}
 async function copyText(text){
   try {
     if(navigator.clipboard && window.isSecureContext) {
       await navigator.clipboard.writeText(text);
       return true;
     }
   } catch {}
   const ta=document.createElement('textarea');
   ta.value=text;
   ta.style.position='fixed';
   ta.style.opacity='0';
   document.body.appendChild(ta);
   ta.select();
   let ok=false;
   try { ok=document.execCommand('copy'); } catch {}
   document.body.removeChild(ta);
   return ok;
 }
 function heading(eyebrow,title,description,extra=''){return `<div class="page-heading"><div><div class="eyebrow">${eyebrow}</div><h1>${title}</h1><p>${description}</p></div>${extra}</div>`;}
 function empty(title,description,reset=false){return `<div class="empty"><strong>${title}</strong><p>${description}</p>${reset?'<button class="secondary-button" data-action="reset-search">검색 조건 초기화</button>':''}</div>`;}
 function tags(tags){return `<div class="card-tags">${tags.map(t=>`<span># ${esc(t)}</span>`).join('')}</div>`;}
 function status(p){
   if(has('completed',p.id))return '이수 완료 · 직접 표시';
   if(!p.hasExactProgramPeriod)return '일정 미확인 · 이수 확인 전';
   return p.end<today?'운영 종료 · 이수 확인 전':'참여 중 · 이수 확인 전';
 }
 function formatRecruitText(p){
   if(!p.hasApplyPeriod && p.hasExactProgramPeriod) return '별도 신청 없음';
   if(p.hasExactDeadline) return range(p.recruitStart||p.created, p.deadline);
   if(p.recruitStart) return `${full(p.recruitStart)} ~ 공지 확인`;
   return '공지 본문 참고';
 }
 function formatRunText(p){
   return p.hasExactProgramPeriod ? range(p.start, p.end) : '상세 공지 확인';
 }
 function deadline(p){
   if(p.isClosed) return `<span class="deadline closed">종료/마감</span>`;
   if(p.needsCheck) return `<span class="deadline">공지 확인</span>`;
   if(!p.hasApplyPeriod && p.hasExactProgramPeriod){
     const days=Math.round((parse(p.start)-parse(today))/86400000);
     return `<span class="deadline">${days===0?'오늘 진행':days>0?`개최 D-${days}`:'진행중'}</span>`;
   }
   if(!p.hasExactDeadline) return `<span class="deadline">진행중</span>`;
   const days=Math.round((parse(p.deadline)-parse(today))/86400000);
   return `<span class="deadline ${days<0?'closed':''}">${days<0?'모집 마감':days===0?'오늘 마감':`D-${days}`}</span>`;
 }
 function programCard(p){
   return `<article class="program-card"><div class="card-top"><div class="program-mark ${p.color}" aria-hidden="true">${p.mark}</div><div class="card-top-right">${deadline(p)}<button class="heart-button ${has('liked',p.id)?'active':''}" data-action="like" data-id="${p.id}" aria-label="${esc(p.title)} ${has('liked',p.id)?'찜 해제':'찜하기'}" aria-pressed="${has('liked',p.id)}">${has('liked',p.id)?'♥':'♡'}</button></div></div><div class="program-org">${p.org}</div><button class="program-title" data-action="detail" data-id="${p.id}">${p.title}</button><p class="program-description">${esc(p.description)}</p><div class="program-dates"><div><span>모집 기간</span>${formatRecruitText(p)}</div><div><span>운영 기간</span>${formatRunText(p)}</div></div>${tags(p.tags)}<div class="card-bottom"><span class="views">${icon('eye')} ${p.views.toLocaleString()}</span><button class="apply-button ${has('applied',p.id)?'active':''}" data-action="apply" data-id="${p.id}" aria-pressed="${has('applied',p.id)}">${has('applied',p.id)?'✓ 신청 완료로 표시됨':'＋ 신청 완료로 표시'}</button></div></article>`;
 }
 function filteredPrograms(){
   const q=query.trim().toLocaleLowerCase();
   const isOpen=p=>!p.isClosed;
   return D.programs
     .filter(p => (!q || `${p.title} ${p.description} ${p.org} ${p.tags.join(' ')}`.toLocaleLowerCase().includes(q)) && (!selectedKeywords.length || (orMode ? selectedKeywords.some(t => p.tags.includes(t)) : selectedKeywords.every(t => p.tags.includes(t)))))
     .sort((a,b) => {
       const openDiff = (isOpen(a) ? 0 : 1) - (isOpen(b) ? 0 : 1);
       if (openDiff !== 0) return openDiff;
       if (sort === 'views') return b.views - a.views;
       if (sort === 'newest') return b.created.localeCompare(a.created) || (a.orderIndex ?? 0) - (b.orderIndex ?? 0);
       return a.deadline.localeCompare(b.deadline);
     });
 }
 function results(){const items=filteredPrograms();return `<div class="section-toolbar"><h2>프로그램 탐색 <span class="count">${items.length}</span></h2><select id="sort" aria-label="검색 결과 정렬"><option value="newest" ${sort==='newest'?'selected':''}>등록일순</option><option value="deadline" ${sort==='deadline'?'selected':''}>마감일 빠른순</option><option value="views" ${sort==='views'?'selected':''}>조회순</option></select></div><div class="program-grid">${items.length?items.map(programCard).join(''):empty('조건에 맞는 프로그램이 없어요','키워드를 줄이거나 OR 검색을 사용해 보세요.',true)}</div>`;}
 function keywordUI(){return `<div class="keyword-title"><span>관심 키워드로 찾아보세요</span><button class="text-button" data-action="clear-keywords">전체 삭제</button></div><div class="keywords">${D.keywords.map((k,i)=>`<button class="keyword ${selectedKeywords.includes(k)?'selected':''}" data-action="keyword" data-index="${i}" aria-pressed="${selectedKeywords.includes(k)}">${k}</button>`).join('')}</div>${selectedKeywords.length?`<div class="selected-keywords" aria-label="선택한 키워드">${selectedKeywords.map(k=>`<span class="selected-tag">${k}<button data-action="keyword" data-index="${D.keywords.indexOf(k)}" aria-label="${k} 삭제">×</button></span>`).join('')}</div>`:''}<div class="search-options"><label><input type="checkbox" id="or-mode" ${orMode?'checked':''}>선택한 키워드 중 하나 이상 포함 <small>${orMode?'OR 검색 · 하나라도 포함하면 표시':'AND 검색 · 기본값은 모든 키워드를 포함'}</small></label></div>`;}
 function home(){
   const userName = getAuth().name || '수온';
   const reminderBanner = window.SuonMyPage?.renderDeadlineBanner?.(state, today) || '';
   return heading('MY NEXT STEP',`${esc(userName)}님, 오늘은 어떤 경험을 쌓아볼까요?`,'나에게 맞는 비교과 프로그램을 찾고, 새로운 가능성을 만나보세요.',`<div class="heading-chip">나의 관심 분야 <strong>IT · 개발 ↗</strong></div>`)+`<div class="home-layout"><section class="content-column" aria-label="프로그램 탐색"><div class="welcome-banner"><div class="eyebrow">MAKE YOUR OWN POSSIBILITY</div><h2>오늘의 작은 도전이,<br>내일의 나를 만드니까.</h2><p>${esc(userName)}님의 다음 한 걸음, SU:ON이 함께할게요.</p><div class="banner-art" aria-hidden="true"><div class="orbit"></div><div class="orbit two"></div><span class="banner-star">✳</span><i class="banner-dot"></i></div></div><div class="panel search-panel"><form class="search-box" id="search-form">${icon('search')}<input id="program-search" type="search" value="${esc(query)}" placeholder="어떤 프로그램을 찾고 있나요?" aria-label="프로그램명 또는 키워드 검색"><button class="primary-button" type="submit">검색</button></form><div id="keyword-controls">${keywordUI()}</div></div><div id="program-results" aria-live="polite">${results()}</div></section><aside class="right-column" aria-label="일정 및 할 일"><section class="panel mini-calendar" id="mini-calendar">${miniCalendar()}</section><section class="panel todo-panel" id="home-todos">${homeTodos()}</section><section class="tip-panel"><div class="eyebrow">A LITTLE REMINDER</div><strong>경험을 기록하면, 성장도 보여요 ✧</strong><p>참여한 프로그램의 메모와 파일을<br>비교과 로드맵에 차곡차곡 모아보세요.</p><button class="text-button" data-action="go-roadmap">나의 로드맵 보러 가기 ↗</button></section></aside></div>`;
 }
 function gridDates(month){const first=new Date(month.getFullYear(),month.getMonth(),1),length=new Date(month.getFullYear(),month.getMonth()+1,0).getDate();const slots=Math.ceil((first.getDay()+length)/7)*7;return Array.from({length:slots},(_,i)=>new Date(month.getFullYear(),month.getMonth(),i-first.getDay()+1));}
 const weekdays=['일','월','화','수','목','금','토'];
 function monthNav(month,type){return `<div class="month-nav"><strong>${month.getFullYear()}년 ${month.getMonth()+1}월</strong><div class="month-arrows"><button data-action="${type}-prev" aria-label="이전 달">‹</button><button data-action="${type}-next" aria-label="다음 달">›</button></div></div>`;}
 function eventsFor(day,includeLiked=false){return D.programs.filter(p=>p.hasExactProgramPeriod&&(has('applied',p.id)||(includeLiked&&has('liked',p.id)))&&p.start<=day&&p.end>=day);}
 function miniCalendar(){return `<div class="panel-title"><h2>나의 일정</h2>${icon('calendar')}</div>${monthNav(miniMonth,'mini')}<div class="mini-weekdays">${weekdays.map(w=>`<span>${w}</span>`).join('')}</div><div class="mini-days">${gridDates(miniMonth).map(d=>{const day=iso(d),event=eventsFor(day).length||state.todos.some(t=>t.date===day);return `<button class="mini-day ${d.getMonth()!==miniMonth.getMonth()?'outside':''} ${day===today?'today':''} ${day===miniDay?'selected':''}" data-action="mini-day" data-date="${day}" aria-label="${full(day)}${event?' 일정 있음':''}" aria-pressed="${day===miniDay}">${d.getDate()}${event?'<i class="event-dot"></i>':''}</button>`;}).join('')}</div><div class="calendar-legend"><span><i class="legend-dot"></i>신청 프로그램 · 할 일</span><button class="text-button" data-action="go-calendar">전체 보기 ↗</button></div><div class="mini-selection">${short(miniDay)} 선택한 날짜${eventsFor(miniDay).map(p=>`<button class="mini-event" data-action="detail" data-id="${p.id}">${p.title}</button>`).join('')}${!eventsFor(miniDay).length?'<div class="subtle">신청 프로그램 일정이 없어요.</div>':''}${state.todos.filter(t=>t.date===miniDay).map(t=>`<div class="subtle">${t.done?'✓':'·'} ${esc(t.text)}</div>`).join('')}</div>`;}
 function todoRows(todos,dates=false){return todos.length?`<div class="todo-list">${todos.map(t=>`<div class="todo-row"><input type="checkbox" data-todo="${esc(t.id)}" aria-label="${esc(t.text)} 완료" ${t.done?'checked':''}><div class="todo-body"><span class="todo-text ${t.done?'done':''}">${esc(t.text)}</span>${dates?`<span class="todo-date">${full(t.date)}</span>`:''}</div><div class="todo-actions"><button class="tiny-button" data-action="edit-todo" data-id="${esc(t.id)}" aria-label="${esc(t.text)} 수정">✎</button><button class="tiny-button" data-action="delete-todo" data-id="${esc(t.id)}" aria-label="${esc(t.text)} 삭제">×</button></div></div>`).join('')}</div>`:'<p class="subtle" style="margin:22px 0">할 일이 없어요. 새로운 목표를 적어볼까요?</p>';}
 function homeTodos(){const todos=state.todos.filter(t=>t.date===today);return `<div class="panel-title"><h2>오늘의 할 일 <span class="count">${todos.filter(t=>!t.done).length}</span></h2>${icon('bell')}</div><span class="subtle">${parse(today).toLocaleDateString('ko-KR',{month:'long',day:'numeric',weekday:'long'})}</span>${todoRows(todos)}<button class="add-todo" data-action="add-todo" data-date="${today}">＋ 새로운 할 일 추가</button>`;}
 function myPrograms(){const ids=state[tab];const items=D.programs.filter(p=>ids.includes(p.id));return heading('MY PROGRAMS','나의 프로그램','관심 있는 경험부터 신청한 프로그램까지, 한곳에서 관리하세요.')+`<div class="tabs" role="tablist" aria-label="프로그램 분류"><button class="tab ${tab==='liked'?'active':''}" role="tab" aria-selected="${tab==='liked'}" data-action="tab" data-tab="liked">찜한 프로그램 <span>${state.liked.length}</span></button><button class="tab ${tab==='applied'?'active':''}" role="tab" aria-selected="${tab==='applied'}" data-action="tab" data-tab="applied">신청 완료 프로그램 <span>${state.applied.length}</span></button></div><p class="info-note">${tab==='liked'?'마음에 드는 프로그램을 모아두었어요. 하트를 누르면 찜 목록에서 해제됩니다.':'신청 완료는 개인 관리용 표시입니다. 실제 신청은 진행되지 않으며, 시작일이 된 프로그램(일정 미확인 공지 포함)은 로드맵에 표시됩니다.'}</p><div class="program-grid wide-grid" role="tabpanel">${items.length?items.map(programCard).join(''):empty(tab==='liked'?'아직 찜한 프로그램이 없어요':'아직 신청 완료로 표시한 프로그램이 없어요','홈에서 관심 있는 프로그램을 찾아보세요.')}</div>`;}
 function calendar(){const allEvents=D.programs.filter(p=>p.hasExactProgramPeriod&&(has('applied',p.id)||(showLiked&&has('liked',p.id)))).sort((a,b)=>a.start.localeCompare(b.start)||a.id-b.id);const dates=gridDates(calendarMonth);let cells='';
   for(let week=0;week<dates.length/7;week++){
     const weekStart=iso(dates[week*7]),weekEnd=iso(dates[week*7+6]);
     const weekly=allEvents.filter(p=>p.start<=weekEnd&&p.end>=weekStart);
     for(let dow=0;dow<7;dow++) {const d=dates[week*7+dow],day=iso(d),todos=state.todos.filter(t=>t.date===day);
       cells+=`<div class="calendar-cell ${d.getMonth()!==calendarMonth.getMonth()?'outside':''} ${day===selectedDay?'selected':''}"><button class="date-button ${day===today?'today':''}" data-action="calendar-day" data-date="${day}" aria-label="${full(day)} 선택" aria-pressed="${day===selectedDay}">${d.getDate()}</button>${weekly.map(p=>p.start<=day&&p.end>=day?`<button class="calendar-event ${has('applied',p.id)?'applied':'liked'} ${day===p.start||dow===0?'start':''} ${day===p.end||dow===6?'end':''}" data-action="detail" data-id="${p.id}" title="${esc(p.title)} · ${range(p.start,p.end)}" aria-label="${full(day)} ${esc(p.title)} ${has('applied',p.id)?'신청 완료':'찜한 프로그램'}">${has('applied',p.id)?'':'| '}${p.title}</button>`:'<div class="event-slot"></div>').join('')}${todos.length?`<button class="todo-dot" data-action="date-todos" data-date="${day}" title="${esc(todos.map(t=>t.text).join(', '))}">· 할 일 ${todos.length}개</button>`:''}</div>`;
     }
   }
   const monthTodos=state.todos.filter(t=>t.date.startsWith(monthKey(calendarMonth))).sort((a,b)=>a.date.localeCompare(b.date)||a.id.localeCompare(b.id));
   return heading('MY SCHEDULE','캘린더','프로그램 일정과 작은 할 일, 놓치지 않도록 한눈에 모았어요.')+`<div class="calendar-layout"><section class="panel big-calendar" aria-label="월간 캘린더"><div class="calendar-toolbar">${monthNav(calendarMonth,'calendar')}<div class="calendar-controls"><label><input type="checkbox" id="show-liked" ${showLiked?'checked':''}>찜한 프로그램도 표시</label><button class="secondary-button" data-action="calendar-today">오늘</button></div></div><div class="big-weekdays">${weekdays.map(w=>`<span>${w}</span>`).join('')}</div><div class="big-days">${cells}</div><div class="calendar-key"><span>신청 완료 프로그램</span><span>| 찜한 프로그램</span><span>· 개인 할 일</span></div></section><aside class="panel month-todos" id="month-todos"><div class="panel-title"><h2>${calendarMonth.getMonth()+1}월의 리마인더 <span class="count">${monthTodos.filter(t=>!t.done).length}</span></h2>${icon('bell')}</div><span class="subtle">이번 달에 해야 할 일들을 모았어요.</span><div class="selection-label">선택한 날짜 · ${full(selectedDay)} <button class="text-button" data-action="add-todo" data-date="${selectedDay}">＋ 추가</button></div>${todoRows(monthTodos,true)}<button class="add-todo" data-action="add-todo" data-date="${selectedDay}">＋ 새로운 할 일 추가</button></aside></div>`;
 }
 function guideScope(){
   const auth=getAuth();
   const major=resolveMajor(auth.major);
   const college=D.guides.find(guide=>guide.collegeId===major?.collegeId);
   const mine=major?.pageUrl ? major : null;
   const scoped=!allGuides && Boolean(college);
   const items=scoped ? D.guides.filter(guide=>guide.collegeId===college.collegeId) : D.guides;
   const ordered=mine ? [mine,...items.filter(guide=>guide.id!==mine.id)] : items;
   return {auth,major,college,mine,scoped,ordered};
 }
 function guideCover(g,isMine){
   const badge=isMine?'<span class="major-pill">나의 전공</span>':'';
   if(g.image)return `<div class="guide-image-cover">${badge}<img class="cover-image" src="${esc(g.image)}" alt="${esc(g.name)} 가이드북 표지"></div>`;
   return `<div class="guide-cover ${esc(g.color)}">${badge}<small>SU:ON<br>MAJOR GUIDEBOOK</small><span class="guide-symbol" aria-hidden="true">${esc(g.mark)}</span><strong>${esc(g.name)}<span class="cover-footer">${esc(g.en)}</span></strong></div>`;
 }
 function guideCards(scope=guideScope()){
   const q=normalizeMajor(guideQuery);
   const items=scope.ordered.filter(g=>[g.name,g.en,g.collegeName,...g.aliases].some(value=>normalizeMajor(value).includes(q)));
   if(!items.length)return empty('검색한 전공을 찾지 못했어요','전공명, 영문명 또는 단과대학명으로 다시 검색해 보세요.');
   return items.map(g=>{
     const isMine=g.id===scope.mine?.id;
     const description=isMine?`${esc(scope.auth.name||'수온')}님의 전공 가이드북`:'전공별 진로와 추천 활동';
     return `<article class="guide-card">${guideCover(g,isMine)}<div class="guide-meta"><div><h3>${esc(g.name)}</h3><p>${description}</p></div><button type="button" data-action="guide" data-id="${esc(g.id)}">가이드북 보기 ↗</button></div></article>`;
   }).join('');
 }
 function guides(){
   const scope=guideScope();
   const {auth,major,college,scoped}=scope;
   const title=scoped?`${esc(college.collegeName)} 전공 가이드북`:'전체 전공 가이드북';
   const description=scoped?'소속 단과대학의 공개 가이드북을 확인할 수 있어요.':
     college?'모든 단과대학의 공개 가이드북을 확인할 수 있어요.':'학과를 설정하면 소속 단과대학의 가이드북을 먼저 볼 수 있어요.';
   const scopeButton=!scoped&&college?'<button class="secondary-button" data-action="less-guides">나의 단과대학 가이드북 보기</button>':'';
   const setupButton=!auth.token?'<button class="secondary-button" data-action="major-settings">학과 설정</button>':'';
   const unpublished=auth.token&&major&&!major.pageUrl?'<p class="info-note">나의 전공 가이드북은 아직 공개되지 않았어요.</p>':'';
   const profile=auth.token?`<div class="guide-major-profile panel">
     <div><div class="muted">나의 전공</div><strong>${esc(major?.name||auth.major||'학과 미설정')}</strong>
     <span class="muted">${esc(college?.collegeName||'단과대학 미확인')}</span></div>
     <button type="button" class="secondary-button" data-action="major-settings">${auth.major?'학과 변경':'학과 설정'}</button>
   </div>`:'';
   return heading('MAJOR GUIDEBOOK','전공 가이드북','전공의 이해부터 진로 탐색까지, 나에게 필요한 방향을 찾아보세요.')+
     `${profile}<div class="guide-intro"><div><h2>${title}</h2><p>${description}</p></div>${scopeButton}${setupButton}</div>
     <form class="search-box guide-search" id="guide-search-form">${icon('search')}<input type="search" id="guide-search" aria-label="전공 또는 단과대학 검색" placeholder="전공명, 영문명 또는 단과대학명 검색" value="${esc(guideQuery)}"><button class="primary-button">검색</button></form>
     <p class="info-note">전공별 교육과정, 진로 로드맵 및 관련 자격증 정보를 확인해 보세요.</p>${unpublished}
     <div class="guide-grid" id="guide-results" aria-live="polite">${guideCards(scope)}</div>
     ${scoped?`<div class="more-guides"><button class="secondary-button" data-action="more-guides">전체 가이드북 보기 <span class="count">${D.guides.length}</span> ↓</button></div>`:''}`;
 }
 const roadPrograms=()=>D.programs.filter(isRoadmapAvailable).sort((a,b)=>{
   if (a.hasExactProgramPeriod !== b.hasExactProgramPeriod) return a.hasExactProgramPeriod ? -1 : 1;
   return a.start.localeCompare(b.start) || a.id - b.id;
 });
 function roadmap(){
   const all=roadPrograms(),items=all.filter(p=>!onlyStars||has('stars',p.id));
   let lastGroup='';
   return heading('MY GROWTH JOURNEY','비교과 로드맵','하나씩 쌓아온 경험을 연결하고, 나만의 성장 이야기를 기록하세요.')
     +`<div class="roadmap-stats"><div class="stat"><span>시작한 프로그램</span><strong>${all.length}<small>개</small></strong></div><div class="stat"><span>이수 완료로 표시</span><strong>${all.filter(p=>has('completed',p.id)).length}<small>개</small></strong></div><div class="stat"><span>기록한 경험</span><strong>${all.filter(p=>state.notes[p.id]||attachments.some(f=>f.programId===p.id)).length}<small>개</small></strong></div></div>`
     +`<p class="info-note">신청 완료로 표시한 프로그램은 운영 시작일부터 자동으로 나타납니다(일정 미확인 공지는 즉시 표시). 이수 여부는 자동 변경되지 않으며 상세 기록에서 직접 표시할 수 있습니다.</p>`
     +`<div class="section-toolbar"><h2>나의 경험 타임라인 <span class="count">${items.length}</span></h2><button class="secondary-button ${onlyStars?'selected':''}" data-action="only-stars" aria-pressed="${onlyStars}">${onlyStars?'★':'☆'} 즐겨찾기만 보기</button></div>`
     +`<div class="timeline">${items.length?items.map(p=>{
       const groupKey = p.hasExactProgramPeriod ? p.start.slice(0,7) : 'unknown';
       const groupTitle = p.hasExactProgramPeriod ? `${groupKey.slice(0,4)}년 ${Number(groupKey.slice(5))}월` : '일정 미확인 공지';
       const month = groupKey !== lastGroup ? `<h3 class="timeline-month">${groupTitle}</h3>` : '';
       lastGroup = groupKey;
       const files=attachments.filter(f=>f.programId===p.id);
       const dateLabel = p.hasExactProgramPeriod ? `시작일 ${full(p.start)}` : '운영 일정 공지 확인';
       return `${month}<article class="timeline-card ${has('stars',p.id)?'starred':''}"><div class="program-mark ${p.color}" aria-hidden="true">${p.mark}</div><div class="timeline-main"><span class="program-org">${p.org}</span><button class="program-title" data-action="record" data-id="${p.id}">${p.title} ↗</button><div class="timeline-meta"><span>${dateLabel}</span><span class="status-pill">${status(p)}</span></div>${state.notes[p.id]?`<p class="notes-preview">${esc(state.notes[p.id])}</p>`:''}<div class="record-flags"><span>${state.notes[p.id]?'▤ 메모 있음':'메모 없음'}</span><span>⌁ 첨부파일 ${files.length}개</span></div></div><button class="star-button ${has('stars',p.id)?'active':''}" data-action="star" data-id="${p.id}" aria-label="${esc(p.title)} 즐겨찾기 ${has('stars',p.id)?'해제':'등록'}" aria-pressed="${has('stars',p.id)}">${has('stars',p.id)?'★':'☆'}</button></article>`;
     }).join(''):empty(onlyStars?'즐겨찾기한 경험이 없어요':'아직 시작한 프로그램이 없어요',onlyStars?'타임라인의 별 버튼을 눌러 중요한 경험을 모아보세요.':'신청 완료로 표시한 프로그램은 운영 시작일에 여기에 나타나요.')}</div>`;
 }
 function render(){
  $('#navigation').innerHTML=pages.map(([id,name])=>`<a href="#${id}" class="${id===page?'active':''}" ${id===page?'aria-current="page"':''}><span class="nav-icon">${icon(id)}</span>${name}</a>`).join('');
  const foundPage=pages.find(p=>p[0]===page);
  const name=page==='mypage'?'마이페이지':(foundPage?foundPage[1]:'홈');
  $('#breadcrumb').textContent=name;
  document.title=`${name} · SU:ON`;
  const pageView = page === 'mypage' && window.SuonMyPage
    ? () => window.SuonMyPage.render({ state, attachments, render })
    : ({home,programs:myPrograms,calendar,guides,roadmap}[page]||home);
  $('#main').innerHTML=(!storageOK?'<div class="storage-warning" role="status">이 브라우저는 로컬 저장을 허용하지 않습니다. 변경 내용은 현재 실행 중에만 유지됩니다.</div>':'')+pageView();
  syncAuthUI();
}
 function syncSidebar(){const open=$('#sidebar').classList.contains('open');$('#sidebar').inert=window.matchMedia('(max-width:700px)').matches&&!open;$('#menu-toggle').setAttribute('aria-expanded',String(open));$('#menu-toggle').setAttribute('aria-label',open?'메뉴 닫기':'메뉴 열기');}
 function navigate(){const next=location.hash.slice(1)||'home';page=pages.some(p=>p[0]===next||next==='mypage')?next:'home';closeModal(true);closeCareerPopover();$('#sidebar').classList.remove('open');syncSidebar();render();window.scrollTo(0,0);}
 function openModal(kind,id,content,title){closeCareerPopover();lastFocus=document.activeElement;modal={kind,id};$('#dialog-content').innerHTML=`<div class="modal-header"><h2 id="modal-title">${title}</h2><button class="icon-button" data-action="close-modal" aria-label="닫기">×</button></div><div class="modal-content">${content}</div>`;$('#detail-dialog').setAttribute('aria-labelledby','modal-title');if(!$('#detail-dialog').open)$('#detail-dialog').showModal();}
 function revokeURLs(){objectURLs.forEach(u=>URL.revokeObjectURL(u));objectURLs=[];}

 async function syncNoteToServer(programId, noteValue) {
   if (!getAuth().token) return;
   try {
     await apiFetch(`/me/records/${Number(programId)}/note`, {
       method: 'PUT',
       body: JSON.stringify({ note: noteValue })
     });
   } catch (err) {
     toast(err.message);
   }
 }

 function saveDraft(){
   if(modal?.kind==='record'&&recordDirty){
     const field=$('#record-note');
     if(field){
       const progId = modal.id;
       const val = field.value;
       state.notes[progId] = val;
       save();
       recordDirty = false;
       syncNoteToServer(progId, val);
     }
   }
 }

 function closeModal(force=false){if(!$('#detail-dialog').open)return;saveDraft();$('#detail-dialog').close();modal=null;revokeURLs();if(!force){render();lastFocus?.isConnected&&lastFocus.focus();}}
 function detail(id){
   const p=getProgram(id);if(!p)return;
   const capText=typeof p.capacity==='number'?`${p.capacity}명 · 예시`:esc(p.capacity);
   const posterHtml=p.posterUrl?`<div style="margin:14px 0;text-align:center;"><img src="${esc(p.posterUrl)}" alt="${esc(p.title)} 포스터" style="max-width:100%;max-height:420px;border-radius:10px;border:1px solid #e5e9f0;object-fit:contain;" onerror="this.parentElement.style.display='none'"></div>`:'';
   openModal('detail',p.id,`<div class="program-mark ${p.color}" aria-hidden="true">${p.mark}</div><div class="program-org" style="margin-top:15px">${p.org}</div><h3>${p.title}</h3>${tags(p.tags)}${posterHtml}<p style="white-space:pre-line;background:#f7f8fa;padding:14px;border-radius:8px;color:#142d4e;">${esc(p.description)}</p><dl class="detail-grid"><dt>모집 기간</dt><dd>${formatRecruitText(p)}</dd><dt>운영 기간</dt><dd>${formatRunText(p)}</dd><dt>운영 장소</dt><dd>${p.location}</dd><dt>모집 인원</dt><dd>${capText}</dd><dt>신청 표시</dt><dd>${has('applied',p.id)?'신청 완료로 표시됨':'미표시'}</dd></dl><p class="demo-notice">${p.isBoardList?'‘원본 공지 보기’를 누르면 제목이 클립보드에 자동 복사되며 게시판 목록이 열립니다. 게시판 검색창에 붙여넣기(Ctrl+V)하시면 바로 찾을 수 있어요.':'수원대학교 홈페이지에서 수집된 실제 공지입니다. 아래 버튼을 눌러 원본 상세 페이지로 이동할 수 있습니다.'}</p><div class="modal-actions">${p.link?`<button class="secondary-button" data-action="open-link" data-id="${p.id}">원본 공지 보기 (제목 복사) ↗</button>`:''}<button class="secondary-button" data-action="like" data-id="${p.id}" aria-pressed="${has('liked',p.id)}">${has('liked',p.id)?'♥ 찜 해제':'♡ 찜하기'}</button><button class="primary-button" data-action="apply" data-id="${p.id}" aria-pressed="${has('applied',p.id)}">${has('applied',p.id)?'신청 완료 표시 해제':'신청 완료로 표시'}</button>${isRoadmapAvailable(p)?`<button class="secondary-button" data-action="record" data-id="${p.id}">나의 상세 기록 ↗</button>`:''}</div>`,'프로그램 상세');
 }
 function todoForm(id,date){const t=state.todos.find(t=>t.id===id);openModal('todo',id||null,`<form id="todo-form"><label class="form-label" for="todo-text">할 일</label><input class="form-input" id="todo-text" name="text" maxlength="180" required value="${esc(t?.text||'')}" placeholder="작은 목표를 적어보세요"><label class="form-label" for="todo-date">날짜</label><input class="form-input" type="date" id="todo-date" name="date" required value="${esc(t?.date||date||today)}"><p class="demo-notice">홈에는 오늘의 할 일이, 캘린더에는 선택한 월의 할 일이 함께 표시됩니다.</p><div class="modal-actions"><button type="button" class="secondary-button" data-action="close-modal">취소</button><button class="primary-button" type="submit">${t?'변경 내용 저장':'할 일 추가'}</button></div></form>`,t?'할 일 수정':'새로운 할 일');setTimeout(()=>$('#todo-text')?.focus(),30);}

 function guideDetail(id){
   const g=D.guides.find(g=>g.id===id);
   if(!g)return;
   const detailMediaHtml = g.detailImage
     ? `<div style="margin:18px 0;text-align:center;"><img src="${esc(g.detailImage)}" alt="${esc(g.name)} 상세 가이드북" style="max-width:100%;border-radius:10px;border:1px solid #e5e9f0;"></div>`
     : `<div class="guide-placeholder">운영자가 등록한 가이드북 상세 이미지가 표시되는 영역입니다.</div>`;
   openModal('guide',id,`<div class="guide-modal-cover ${g.color}" ${g.image?`style="background-image:url('${esc(g.image)}');background-size:cover;background-position:center;"`:''}><small>MAJOR GUIDEBOOK</small><h3>${g.name}</h3>${g.image?'':`<span aria-hidden="true">${g.mark}</span>`}</div><h4>무엇을 배우나요?</h4><p>${g.subjects}</p><h4>어떤 진로로 이어질까요?</h4><p>${g.paths}</p><h4>이런 경험을 쌓아보세요</h4><ul class="modal-list"><li>전공의 기초를 프로젝트에 적용해 보기</li><li>관심 직무의 현직자와 만나 진로 탐색하기</li><li>협업 과정과 배운 점을 나만의 기록으로 남기기</li></ul>${detailMediaHtml}<button class="primary-button" data-action="guide-programs" data-id="${g.id}">추천 비교과 프로그램 찾기 ↗</button>`,'전공 가이드북');
 }

 function fileRows(id){
   revokeURLs();
   return attachments.filter(f=>f.programId===Number(id)).map(f=>{
     let href = f.url || '';
     if (!href && f.blob) {
       href = URL.createObjectURL(f.blob);
       objectURLs.push(href);
     }
     return `<div class="file-row"><a href="${esc(href)}" download="${esc(f.name)}" target="_blank" rel="noopener" aria-label="${esc(f.name)} 다운로드">↧ ${esc(f.name)}</a><span>${Math.max(1,Math.round(f.size/1024))} KB</span><button data-action="delete-file" data-id="${esc(f.id)}" aria-label="${esc(f.name)} 삭제">삭제</button></div>`;
   }).join('')||'<span class="subtle">아직 첨부한 파일이 없어요.</span>';
 }

 function record(id){
   const p=getProgram(id);
   if(!p||!isRoadmapAvailable(p))return;
   saveDraft();
   recordDirty=false;
   const isLoggedIn = Boolean(getAuth().token);
   const storageNotice = isLoggedIn
     ? '로그인 상태이므로 경험 메모와 증빙 파일이 백엔드 서버 데이터베이스에 안전하게 저장됩니다.'
     : (filePersistent ? '비로그인 상태이므로 첨부파일은 이 브라우저의 IndexedDB에만 임시 보관됩니다.' : '이 환경에서는 파일 영구 저장이 지원되지 않습니다.');
   const subMeta = p.hasExactProgramPeriod ? `${p.org} · ${full(p.start)} 시작` : `${p.org} · 운영 일정 공지 확인`;
   openModal('record',p.id,`<div class="program-org">${subMeta}</div><h3>${p.title}</h3><div class="section-toolbar"><span class="status-pill">${status(p)}</span><button class="secondary-button ${has('stars',p.id)?'selected':''}" data-action="star" data-id="${p.id}" aria-pressed="${has('stars',p.id)}">${has('stars',p.id)?'★ 즐겨찾기됨':'☆ 즐겨찾기'}</button></div><label class="inline-check"><input type="checkbox" id="record-completed" data-id="${p.id}" ${has('completed',p.id)?'checked':''}>이 프로그램을 이수 완료로 표시</label><form id="note-form"><label class="form-label" for="record-note">나의 경험 메모</label><textarea class="form-input" id="record-note" maxlength="20000" placeholder="무엇을 배웠나요? 다음에는 어떤 도전을 하고 싶나요?">${esc(state.notes[p.id]||'')}</textarea><div style="margin-top:10px"><button class="primary-button" type="submit">메모 저장</button><span class="saved-indicator" id="note-indicator">닫을 때도 변경 내용을 저장합니다.</span></div></form><label class="form-label" for="record-files">경험을 증명하는 파일</label><div class="upload-area"><input type="file" id="record-files" multiple><p style="font-size:10px;margin-bottom:0">파일당 최대 10 MB · 전체 최대 40 MB</p></div><div class="file-list" id="record-file-list">${fileRows(p.id)}</div><p class="demo-notice" id="file-storage-note">${storageNotice}</p>`,'나의 상세 기록');
 }

 async function toggle(key, id) {
   id = Number(id);
   const endpointMap = {
     liked: 'like',
     applied: 'apply',
     completed: 'complete',
     stars: 'star'
   };

   if (getAuth().token && endpointMap[key]) {
     try {
       const res = await apiFetch(`/me/programs/${id}/${endpointMap[key]}`, { method: 'POST' });
       const active = Boolean(res[key === 'stars' ? 'starred' : key]);
       state[key] = active
         ? [...new Set([...state[key], id])]
         : state[key].filter(x => x !== id);
       save();
       return;
     } catch (err) {
       toast(err.message);
       return;
     }
   }

   state[key] = has(key, id) ? state[key].filter(x => x !== id) : [...state[key], id];
   save();
 }

 function refreshState(){const current=modal?{...modal}:null;saveDraft();render();if(current?.kind==='detail')detail(current.id);if(current?.kind==='record')record(current.id);}
 async function initFiles(){
   if (getAuth().token) return;
   try {if(!window.indexedDB)throw Error('unsupported');fileDB=await new Promise((resolve,reject)=>{const request=indexedDB.open('suon-local-files',1);request.onupgradeneeded=()=>request.result.createObjectStore('files',{keyPath:'id'});request.onsuccess=()=>resolve(request.result);request.onerror=()=>reject(request.error);request.onblocked=()=>reject(Error('blocked'));});attachments=await new Promise((resolve,reject)=>{const req=fileDB.transaction('files').objectStore('files').getAll();req.onsuccess=()=>resolve(req.result);req.onerror=()=>reject(req.error);});filePersistent=true;fileDB.onversionchange=()=>{fileDB.close();filePersistent=false;};}catch{filePersistent=false;}if(page==='roadmap')render();if(modal?.kind==='record'){saveDraft();record(modal.id);}
 }
 async function persistFile(file,remove=false){if(!filePersistent)return false;return new Promise((resolve,reject)=>{const tx=fileDB.transaction('files','readwrite');const store=tx.objectStore('files');remove?store.delete(file.id):store.put(file);tx.oncomplete=()=>resolve(true);tx.onerror=()=>reject(tx.error);tx.onabort=()=>reject(tx.error);});}

 async function uploadFiles(input){
   const id=Number(modal?.id);
   if(modal?.kind!=='record')return;
   const files=Array.from(input.files);
   if(!files.length)return;
   input.disabled=true;

   if (getAuth().token) {
     let added = 0;
     for (const file of files) {
       if (file.size > 10 * 1024 * 1024) {
         toast(`${file.name}: 10 MB를 초과했습니다.`);
         continue;
       }
       const formData = new FormData();
       formData.append('file', file);
       try {
         const uploaded = await apiFetch(`/me/records/${id}/files`, {
           method: 'POST',
           body: formData
         });
         attachments.push(uploaded);
         added++;
       } catch (err) {
         toast(err.message);
       }
     }
     if (modal?.kind === 'record' && modal.id === id) {
       saveDraft();
       record(id);
     } else {
       render();
     }
     if (added) toast(`${added}개 파일이 서버에 업로드되었습니다.`);
     return;
   }

   let added=0;
   for(const file of files){if(file.size>10*1024*1024){toast(`${file.name}: 10 MB를 초과했습니다.`);continue;}if(attachments.reduce((n,f)=>n+f.size,0)+file.size>40*1024*1024){toast('전체 첨부 용량 40 MB를 초과했습니다.');continue;}const item={id:uid(),programId:id,name:file.name,size:file.size,type:file.type,blob:file};try{await persistFile(item);}catch{filePersistent=false;toast('파일 저장 공간이 부족해 현재 창에서만 유지됩니다.');}attachments.push(item);added++;}if(modal?.kind==='record'&&modal.id===id){saveDraft();record(id);}else render();if(added)toast(`${added}개 파일 ${filePersistent?'브라우저에 보관됨':'이번 실행에 첨부됨'}`);
 }

 async function deleteFile(id){
   const file=attachments.find(f=>f.id===id);
   if(!file)return;

   if (getAuth().token) {
     try {
       await apiFetch(`/me/records/files/${encodeURIComponent(id)}`, { method: 'DELETE' });
       attachments = attachments.filter(f => f.id !== id);
       if (modal?.kind === 'record') {
         saveDraft();
         $('#record-file-list').innerHTML = fileRows(modal.id);
       }
       toast('서버에서 첨부파일을 삭제했습니다.');
     } catch (err) {
       toast(err.message);
     }
     return;
   }

   try{await persistFile(file,true);}catch{toast('파일 삭제를 저장하지 못했습니다. 다시 시도해 주세요.');return;}attachments=attachments.filter(f=>f.id!==id);if(modal?.kind==='record'){saveDraft();$('#record-file-list').innerHTML=fileRows(modal.id);}toast('첨부파일을 삭제했습니다.');
 }

 function help(){openModal('help',null,`<h3>반가워요, SU:ON입니다.</h3><p>비교과 탐색부터 성장 기록까지 직접 체험하는 캠퍼스 활동 플랫폼입니다.</p><ul class="modal-list"><li>찜·신청 표시: 홈, 나의 프로그램, 캘린더, 로드맵에 연동</li><li>로드맵: 신청 표시 + 운영 시작일이 지난 프로그램(일정 미확인 공지 포함)</li><li>학번 로그인 시: 찜·신청·목표 진로·할 일·메모·증빙 파일이 모두 서버 DB에 저장</li></ul><button class="primary-button" data-action="close-modal">둘러보기 시작</button>`,'이용 안내');}

 function majorSelectOptions(collegeId,search='',selected=''){
   const key=normalizeMajor(search);
   const options=majorOptions.filter(major=>major.collegeId===collegeId &&
     majorKeys(major).some(name=>normalizeMajor(name).includes(key)));
   return '<option value="">학과를 선택해 주세요</option>'+options.map(major=>
     `<option value="${esc(major.name)}" ${major.name===selected?'selected':''}>${esc(major.name)}</option>`).join('');
 }
 function openMajorModal(){
   const auth=getAuth();
   if(!auth.token){openLoginModal();return;}
   const current=resolveMajor(auth.major);
   const collegeId=current?.collegeId||'';
   const collegeOptions=[...majorColleges].map(([id,name])=>
     `<option value="${esc(id)}" ${id===collegeId?'selected':''}>${esc(name)}</option>`).join('');
   openModal('major',null,`<form id="major-form">
     <label class="form-label" for="major-college">단과대학 선택</label>
     <select class="form-input" id="major-college" required><option value="">단과대학을 선택해 주세요</option>${collegeOptions}</select>
     <label class="form-label" for="major-search">학과 검색</label>
     <input class="form-input" type="search" id="major-search" placeholder="학과명으로 검색" autocomplete="off" ${collegeId?'':'disabled'}>
     <label class="form-label" for="major-choice">학과 선택</label>
     <select class="form-input" id="major-choice" required ${collegeId?'':'disabled'}>${majorSelectOptions(collegeId,'',current?.name)}</select>
     <p id="major-error" role="alert" hidden></p>
     <div class="modal-actions"><button class="secondary-button" type="button" data-action="close-modal">취소</button>
     <button class="primary-button" type="submit">${auth.major?'변경하기':'학과 저장'}</button></div></form>`,auth.major?'나의 학과 변경':'소속 학과 설정');
   $('#major-college').focus();
 }

 function openLoginModal(){
   const auth = getAuth();
   openModal('login', null, `
     <form id="login-form">
       <label class="form-label" for="login-student-id">학번</label>
       <input class="form-input" id="login-student-id" name="student_id" inputmode="numeric" pattern="[0-9]+" maxlength="15" required value="${esc(auth.studentId)}" placeholder="예: 202312345">
       <label class="form-label" for="login-name">이름 (화면 표시용)</label>
       <input class="form-input" id="login-name" name="name" maxlength="20" required value="${esc(auth.name)}" placeholder="예: 김수온">
       <p class="demo-notice">입력하신 학번만 데이터베이스에 저장되며, 이름은 현재 화면 표시용으로만 사용되고 서버에 저장되지 않습니다.</p>
       <div class="modal-actions">
         ${auth.token ? '<button type="button" class="secondary-button" data-action="major-settings">학과 설정</button><button type="button" class="secondary-button" data-action="logout">로그아웃</button>' : '<button type="button" class="secondary-button" data-action="close-modal">취소</button>'}
         <button class="primary-button" type="submit">로그인</button>
       </div>
     </form>
   `, 'SU:ON 간편 로그인');
   setTimeout(() => $('#login-student-id')?.focus(), 30);
 }

 document.addEventListener('click',async e=>{const b=e.target.closest('[data-action]');if(!b)return;const a=b.dataset.action,id=b.dataset.id;
   if(a==='like'||a==='apply'){const key=a==='like'?'liked':'applied';await toggle(key,id);refreshState();toast(a==='like'?(has('liked',id)?'찜한 프로그램에 추가했어요.':'찜을 해제했어요.'):(has('applied',id)?'신청 완료로 표시했어요. 실제 신청은 진행되지 않습니다.':'신청 완료 표시를 해제했어요.'));}
   else if(a==='open-link'){const p=getProgram(id);if(!p||!p.link)return;const copied=await copyText(p.title);toast(copied?`제목을 복사했어요! 게시판 검색창에 붙여넣기(Ctrl+V) 하세요.`:'공지 페이지로 이동합니다.');window.open(p.link,'_blank','noopener,noreferrer');}
   else if(a==='detail')detail(id);
   else if(a==='keyword'){const k=D.keywords[Number(b.dataset.index)];selectedKeywords=selectedKeywords.includes(k)?selectedKeywords.filter(t=>t!==k):[...selectedKeywords,k];$('#keyword-controls').innerHTML=keywordUI();$('#program-results').innerHTML=results();}
   else if(a==='clear-keywords'){selectedKeywords=[];$('#keyword-controls').innerHTML=keywordUI();$('#program-results').innerHTML=results();}
   else if(a==='reset-search'){query='';selectedKeywords=[];orMode=false;render();}
   else if(a==='tab'){tab=b.dataset.tab;render();}
   else if(a==='mini-prev'||a==='mini-next'){miniMonth=new Date(miniMonth.getFullYear(),miniMonth.getMonth()+(a==='mini-prev'?-1:1),1);miniDay=iso(miniMonth);$('#mini-calendar').innerHTML=miniCalendar();}
   else if(a==='mini-day'){miniDay=b.dataset.date;miniMonth=new Date(parse(miniDay).getFullYear(),parse(miniDay).getMonth(),1);$('#mini-calendar').innerHTML=miniCalendar();}
   else if(a==='calendar-prev'||a==='calendar-next'){calendarMonth=new Date(calendarMonth.getFullYear(),calendarMonth.getMonth()+(a==='calendar-prev'?-1:1),1);selectedDay=iso(calendarMonth);render();}
   else if(a==='calendar-today'){calendarMonth=new Date(parse(today).getFullYear(),parse(today).getMonth(),1);selectedDay=today;render();}
   else if(a==='calendar-day'||a==='date-todos'){selectedDay=b.dataset.date;calendarMonth=new Date(parse(selectedDay).getFullYear(),parse(selectedDay).getMonth(),1);render();if(a==='date-todos')$('#month-todos').scrollIntoView({block:'nearest'});}
   else if(a==='go-calendar'){calendarMonth=new Date(miniMonth);selectedDay=miniDay;location.hash='calendar';}
   else if(a==='go-roadmap')location.hash='roadmap';
   else if(a==='add-todo')todoForm(null,b.dataset.date);
   else if(a==='edit-todo')todoForm(id);
   else if(a==='delete-todo'){
     if (getAuth().token) {
       try {
         await apiFetch(`/me/todos/${encodeURIComponent(id)}`, { method: 'DELETE' });
       } catch (err) {
         toast(err.message);
         return;
       }
     }
     state.todos=state.todos.filter(t=>t.id!==id);
     save();
     render();
     toast('할 일을 삭제했습니다.');
   }
   else if(a==='close-modal')closeModal();
   else if(a==='major-settings')openMajorModal();
   else if(a==='more-guides'){allGuides=true;guideQuery='';render();}
   else if(a==='less-guides'){allGuides=false;guideQuery='';render();}
   else if(a==='guide'){
     const guide=D.guides.find(g=>g.id===id);
     if(guide?.pageUrl) location.assign(guide.pageUrl);
     else guideDetail(id);
   }
   else if(a==='guide-programs'){const g=D.guides.find(g=>g.id===id);selectedKeywords=[...g.tags];orMode=true;query='';closeModal(true);location.hash='home';if(page==='home')render();}
   else if(a==='only-stars'){onlyStars=!onlyStars;render();}
   else if(a==='star'){saveDraft();await toggle('stars',id);refreshState();}
   else if(a==='record')record(id);
   else if(a==='delete-file')await deleteFile(id);
   else if(a==='toggle-career-popover')toggleCareerPopover();
   else if(a==='close-career-popover')closeCareerPopover();
   else if(a==='logout'){
     clearAuth();
     state = clone(D.initialState);
     attachments = [];
     save();
     closeModal();
     toast('로그아웃되었습니다.');
   }
 });

 document.addEventListener('submit',async e=>{const form=e.target;if(form.id==='search-form'){e.preventDefault();query=$('#program-search').value;$('#program-results').innerHTML=results();}
   else if(form.id==='guide-search-form'){e.preventDefault();guideQuery=$('#guide-search').value;$('#guide-results').innerHTML=guideCards();}
   else if(form.id==='todo-form'){
     e.preventDefault();
     const text=$('#todo-text').value.trim(),date=$('#todo-date').value;
     if(!text){$('#todo-text').setCustomValidity('할 일을 입력해 주세요.');$('#todo-text').reportValidity();return;}
     if(!/^\d{4}-\d{2}-\d{2}$/.test(date))return;

     if (getAuth().token) {
       try {
         if (modal.id) {
           const updated = await apiFetch(`/me/todos/${encodeURIComponent(modal.id)}`, {
             method: 'PATCH',
             body: JSON.stringify({ text, date })
           });
           const idx = state.todos.findIndex(t => t.id === modal.id);
           if (idx !== -1) state.todos[idx] = updated;
         } else {
           const created = await apiFetch('/me/todos', {
             method: 'POST',
             body: JSON.stringify({ text, date })
           });
           state.todos.push(created);
         }
         save();
         closeModal();
         toast('할 일을 저장했습니다.');
         return;
       } catch (err) {
         toast(err.message);
         return;
       }
     }

     const existing=state.todos.find(t=>t.id===modal.id);
     if(existing){existing.text=text;existing.date=date;}else state.todos.push({id:uid(),text,date,done:false});
     save();closeModal();toast('할 일을 저장했습니다.');
   }
   else if(form.id==='note-form'){
     e.preventDefault();
     const noteVal = $('#record-note').value;
     const progId = modal.id;
     if (getAuth().token) {
       try {
         await apiFetch(`/me/records/${Number(progId)}/note`, {
           method: 'PUT',
           body: JSON.stringify({ note: noteVal })
         });
         state.notes[progId] = noteVal;
         save();
         recordDirty = false;
         $('#note-indicator').textContent = '서버에 저장했어요.';
         toast('메모를 서버에 저장했습니다.');
         return;
       } catch (err) {
         toast(err.message);
         return;
       }
     }
     state.notes[progId]=noteVal;save();recordDirty=false;$('#note-indicator').textContent=storageOK?'이 브라우저에 저장했어요.':'이번 실행 중에만 보관됩니다.';toast('메모를 저장했습니다.');
   }
   else if(form.id==='career-popover-form'){
     e.preventDefault();
     const input = $('#career-popover-input');
     const career = input ? input.value.trim() : '';
     if (!career) return;

     if (getAuth().token) {
       try {
         const updatedUser = await apiFetch('/users/me/career', {
           method: 'PATCH',
           body: JSON.stringify({ career })
         });
         sessionStorage.setItem('suon_career', updatedUser.career);
         syncAuthUI();
         closeCareerPopover();
         toast(`희망 직업이 '${updatedUser.career}'(으)로 저장되었습니다.`);
       } catch (err) {
         toast(err.message);
       }
       return;
     }

     try { localStorage.setItem(CAREER_KEY, career); } catch {}
     syncAuthUI();
     closeCareerPopover();
     toast(`희망 직업이 '${career}'(으)로 저장되었습니다.`);
   }
   else if(form.id==='major-form'){
     e.preventDefault();
     const major=$('#major-choice').value;
     const {token}=getAuth();
     const collegeId=$('#major-college').value;
     const submit=form.querySelector('[type=submit]');
     if(!token||submit.disabled||!majorOptions.some(item=>item.name===major&&item.collegeId===collegeId))return;
     const error=form.querySelector('#major-error');
     error.hidden=true;
     submit.disabled=true;
     try{
       const user=await apiFetch('/users/me/profile',{method:'PATCH',body:JSON.stringify({major})});
       if(getAuth().token!==token)return;
       storeMajor(user.major);
       resetGuideScope();
       const modalWasOpen=form.isConnected&&$('#detail-dialog').open;
       if(modalWasOpen)closeModal(true);
       render();
       if(modalWasOpen)$('#main [data-action="major-settings"]')?.focus();
       toast('소속 학과를 저장했습니다.');
     }catch(err){
       if(form.isConnected&&$('#detail-dialog').open){
         error.textContent=err.message;
         error.hidden=false;
       }else toast(err.message);
     }
     finally{submit.disabled=false;}
   }
   else if(form.id==='login-form'){
     e.preventDefault();
     const studentId = $('#login-student-id').value.trim();
     const displayName = $('#login-name').value.trim();
     try {
       const res = await fetch(`${API_BASE}/auth/login`, {
         method: 'POST',
         headers: { 'Content-Type': 'application/json' },
         body: JSON.stringify({ student_id: studentId })
       });
       const data = await res.json();
       if (!res.ok) throw new Error(data.detail || '로그인에 실패했습니다.');
       sessionStorage.setItem('suon_token', data.access_token);
       sessionStorage.setItem('suon_student_id', data.user.student_id);
       sessionStorage.setItem('suon_display_name', displayName);
       sessionStorage.setItem('suon_career', data.user.career || '프론트엔드 개발자');
       storeMajor(data.user.major);
       resetGuideScope();
       render();
       await loadRemoteUserData();
       closeModal();
       toast(`${displayName}님 (${data.user.student_id}) 환영합니다!`);
     } catch (err) {
       toast(err.message || '백엔드 서버(localhost:8000) 연결을 확인해 주세요.');
     }
   }
 });

 document.addEventListener('input',e=>{if(e.target.id==='program-search'){query=e.target.value;$('#program-results').innerHTML=results();}else if(e.target.id==='major-search'){const select=$('#major-choice');select.innerHTML=majorSelectOptions($('#major-college').value,e.target.value,select.value);}else if(e.target.id==='guide-search'){guideQuery=e.target.value;$('#guide-results').innerHTML=guideCards();}else if(e.target.id==='record-note'){recordDirty=true;$('#note-indicator').textContent='아직 저장하지 않은 변경 내용';}else if(e.target.id==='todo-text')e.target.setCustomValidity('');});
 document.addEventListener('change',async e=>{const el=e.target;if(el.id==='or-mode'){orMode=el.checked;$('#keyword-controls').innerHTML=keywordUI();$('#program-results').innerHTML=results();}
   else if(el.id==='sort'){sort=el.value;$('#program-results').innerHTML=results();}
   else if(el.id==='major-college'){
     const search=$('#major-search'), select=$('#major-choice');
     search.value='';
     search.disabled=select.disabled=!el.value;
     select.innerHTML=majorSelectOptions(el.value);
   }
   else if(el.id==='show-liked'){showLiked=el.checked;render();}
   else if(el.dataset.todo){
     const todoId = el.dataset.todo;
     const done = el.checked;
     const t=state.todos.find(t=>t.id===todoId);
     if(!t) return;
     if (getAuth().token) {
       try {
         const updated = await apiFetch(`/me/todos/${encodeURIComponent(todoId)}`, {
           method: 'PATCH',
           body: JSON.stringify({ done })
         });
         t.done = updated.done;
         save();
         render();
         return;
       } catch (err) {
         el.checked = !done;
         toast(err.message);
         return;
       }
     }
     t.done=done;save();render();
   }
   else if(el.id==='record-completed'){saveDraft();await toggle('completed',el.dataset.id);record(el.dataset.id);}
   else if(el.id==='record-files')await uploadFiles(el);
 });
 $('#menu-toggle').addEventListener('click',()=>{$('#sidebar').classList.toggle('open');syncSidebar();});
 window.matchMedia('(max-width:700px)').addEventListener('change',syncSidebar);
 document.addEventListener('click',e=>{
   if(!e.target.closest('.career-box')) closeCareerPopover();
   if(!e.target.closest('.sidebar')&&!e.target.closest('#menu-toggle')){$('#sidebar').classList.remove('open');syncSidebar();}
 });
 document.addEventListener('keydown',e=>{
   if(e.key==='Escape'){
     if($('#career-popover') && !$('#career-popover').hidden) { closeCareerPopover(); $('#sidebar-career')?.focus(); return; }
     if($('#sidebar').classList.contains('open')){$('#sidebar').classList.remove('open');syncSidebar();$('#menu-toggle').focus();}
   }
 });
 $('#login-button')?.addEventListener('click',openLoginModal);
 $('#help-button').addEventListener('click',help);
 $('#detail-dialog').addEventListener('cancel',e=>{e.preventDefault();closeModal();});
 $('#detail-dialog').addEventListener('click',e=>{if(e.target===$('#detail-dialog')){const r=e.target.getBoundingClientRect();if(e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom)closeModal();}});
 window.addEventListener('hashchange',navigate);
 window.addEventListener('pageshow',event=>{if(event.persisted){render();refreshProfile().catch(err=>toast(err.message));}});
 window.addEventListener('beforeunload',saveDraft);
 document.addEventListener('visibilitychange',()=>{if(document.hidden)saveDraft();else {const current=iso(new Date());if(current!==today){today=current;render();}}});
 $('#header-date').textContent=parse(today).toLocaleDateString('ko-KR',{year:'numeric',month:'long',day:'numeric',weekday:'short'});
 window.SuonMyPage?.bindEvents?.(() => ({ state, attachments, render }));
 navigate();initFiles();loadRemoteGuides();loadRemoteUserData();
})();