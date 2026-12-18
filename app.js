/* SU:ON — Full-stack integrated client (Supabase Backend Auth, Signup Page, Career Popover, Program States, Todos, Records & Files, Guides). */
(() => {
  'use strict';
  const D = window.SuonData, $ = s => document.querySelector(s), KEY = 'suon.prototype.v1';
  const { getAuth, CAREER_KEY } = window.SuonAuth;
  const isLocalHost = ['127.0.0.1', 'localhost'].includes(window.location.hostname);
  const API_BASE = isLocalHost && window.location.port !== '8000'
    ? 'http://127.0.0.1:8000/api/v1'
    : `${window.location.origin}/api/v1`;
  const clone = o => JSON.parse(JSON.stringify(o));
  const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const pad = n => String(n).padStart(2, '0');
  const iso = d => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
  const parse = s => new Date(`${s}T12:00:00`);
  const short = s => s.slice(5).replace('-', '.');
  const full = s => s.replaceAll('-', '.');
  const range = (a, b) => a === b ? full(a) : `${full(a)} – ${full(b)}`;
  const monthKey = d => `${d.getFullYear()}-${pad(d.getMonth() + 1)}`;

  const isLoggedInSession = () => Boolean(sessionStorage.getItem('suon_token'));
  let today = D.today, storageOK = true, state = clone(D.initialState);

  if (!isLoggedInSession()) {
    window.SuonMyPage?.resetMyPageState?.();
    state = clone(D.initialState);
    try { localStorage.setItem(KEY, JSON.stringify(state)); } catch { storageOK = false; }
  } else {
    try {
      const saved = JSON.parse(localStorage.getItem(KEY) || 'null');
      if (saved?.version === 1 && ['liked', 'applied', 'stars', 'completed', 'todos'].every(k => Array.isArray(saved[k])) && saved.notes && typeof saved.notes === 'object') state = { ...state, ...saved };
      localStorage.setItem(KEY, JSON.stringify(state));
    } catch { storageOK = false; }
  }
  let catalogState = 'loading', stateFilter = '';
  const programsPerPage = 10;
  let programPage = 1;
  let page = 'home', tab = 'liked', query = '', selectedKeywords = [], orMode = false, sort = 'newest', showLiked = false, allGuides = false, guideQuery = '', onlyStars = false;
  let showAllKeywords = false;
  let calendarMonth = new Date(parse(today).getFullYear(), parse(today).getMonth(), 1), miniMonth = new Date(calendarMonth), selectedDay = today, miniDay = today;
  let modal = null, toastTimer, lastFocus = null, recordDirty = false;
  let fileDB = null, filePersistent = false, attachments = [];
  const uid = () => globalThis.crypto?.randomUUID?.() || `${Date.now()}-${Math.random().toString(36).slice(2)}`;
  const paths = { home: '<path d="m3 10 9-7 9 7v10a1 1 0 0 1-1 1h-5v-7H9v7H4a1 1 0 0 1-1-1z"/>', programs: '<rect x="4" y="4" width="16" height="17" rx="2"/><path d="M8 2v4m8-4v4M8 11h8m-8 4h6"/>', calendar: '<rect x="3" y="5" width="18" height="16" rx="2"/><path d="M7 3v4m10-4v4M3 10h18m-13 4h1m4 0h1m-6 3h1m4 0h1"/>', guides: '<path d="M12 5C8 2 4 3 2 4v15c4-2 7-1 10 1 3-2 6-3 10-1V4c-3-1-7-2-10 1v15"/>', roadmap: '<path d="M5 4h12a3 3 0 0 1 0 6H8a3 3 0 0 0 0 6h11M5 2v4m14 8v6"/><circle cx="5" cy="4" r="2"/><circle cx="19" cy="18" r="2"/>', search: '<circle cx="10.5" cy="10.5" r="6.5"/><path d="m16 16 5 5"/>', eye: '<path d="M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12"/><circle cx="12" cy="12" r="3"/>', check: '<path d="m5 12 4 4L19 6"/>', bell: '<path d="M5 16h14l-2-3V8a5 5 0 0 0-10 0v5zm5 4h4"/>' };
  const icon = name => `<svg class="icon" viewBox="0 0 24 24" aria-hidden="true">${paths[name] || paths.home}</svg>`;
  const pages = [['home', '홈'], ['programs', '나의 프로그램'], ['calendar', '캘린더'], ['guides', '전공 가이드북'], ['roadmap', '비교과 로드맵']];
  const getProgram = id => D.programs.find(p => p.id === Number(id));
  const has = (key, id) => state[key].includes(Number(id));
  const isRoadmapAvailable = p => has('applied', p.id) && (!p.hasExactProgramPeriod || p.start <= today);

  let majorRevision = 0;
  const normalizeMajor = value => String(value ?? '').normalize('NFKC').replace(/\s+/g, '').toLowerCase();
  const majorOptions = [...D.guides, ...(D.unpublishedMajors || [])];
  const majorColleges = new Map(D.guides.map(guide => [guide.collegeId, guide.collegeName]));
  const majorKeys = major => [major.id, major.name, ...(major.aliases || [])].filter(Boolean);
  function resolveMajor(value) {
    const key = normalizeMajor(value);
    if (!key) return null;
    const matches = majorOptions.filter(major => majorKeys(major).some(name => normalizeMajor(name) === key));
    return matches.length === 1 ? matches[0] : null;
  }
  function resetGuideScope() { allGuides = false; guideQuery = ''; }
  function storeMajor(value) {
    majorRevision++;
    const major = typeof value === 'string' ? value.trim() : '';
    if (major && major !== '선택 안됨') sessionStorage.setItem('suon_major', major);
    else sessionStorage.removeItem('suon_major');
  }
  function clearAuth() {
    for (const key of ['suon_token', 'suon_student_id', 'suon_display_name', 'suon_grade', 'suon_career', 'suon_major']) sessionStorage.removeItem(key);
    window.SuonMyPage?.resetMyPageState?.();
    resetGuideScope();
  }

  function syncAuthUI() {
    const auth = getAuth();
    const isLoggedIn = Boolean(auth.token);
    const savedGrade = sessionStorage.getItem('suon_grade') || window.SuonMyPage?.getProfileMeta?.()?.grade || auth.grade || '';
    const savedMajor = sessionStorage.getItem('suon_major') || window.SuonMyPage?.getProfileMeta?.()?.major || auth.major || '';
    const savedName = sessionStorage.getItem('suon_display_name') || auth.name || '';
    const savedCareer = sessionStorage.getItem('suon_career') || auth.career || '';

    const displayName = isLoggedIn ? (savedName || '사용자') : '';
    const gradeText = isLoggedIn ? (savedGrade || '선택 안됨') : '';
    const majorText = isLoggedIn ? (resolveMajor(savedMajor)?.name || savedMajor || '선택 안됨') : '';
    const careerText = isLoggedIn ? (savedCareer || '선택 안됨') : '';

    const profileEl = $('#sidebar-profile') || $('.sidebar .profile');
    const profileTitle = $('#sidebar-profile-title');
    const profileSub = $('#sidebar-profile-sub');
    const careerEl = $('#sidebar-career');
    const careerBox = careerEl?.closest('.career-box') || careerEl;
    const loginBtn = $('#login-button');
    const statusPill = $('#auth-status-pill');

    if (profileEl) {
      profileEl.hidden = !isLoggedIn;
      profileEl.style.display = isLoggedIn ? '' : 'none';
    }
    if (profileTitle && isLoggedIn) {
      profileTitle.innerHTML = `${esc(displayName)} <span style="white-space:nowrap;flex-shrink:0;display:inline-block;">${esc(gradeText)}</span>`;
    }
    if (profileSub && isLoggedIn) profileSub.textContent = majorText;
    if (careerBox) {
      careerBox.hidden = !isLoggedIn;
      careerBox.style.display = isLoggedIn ? '' : 'none';
    }
    if (careerEl) {
      careerEl.hidden = !isLoggedIn;
      careerEl.style.display = isLoggedIn ? '' : 'none';
      careerEl.style.cursor = 'default';
      if (isLoggedIn) careerEl.innerHTML = `<span>나의 목표 진로</span><strong>${esc(careerText)} </strong>`;
    }

    if (statusPill) {
      statusPill.hidden = false;
      statusPill.style.display = '';
      if (isLoggedIn) {
        statusPill.innerHTML = '<i style="background:#ffd447;box-shadow:0 0 0 3px rgba(255,212,71,0.28);"></i> <span style="color:#ffd447;font-weight:700;">로그인됨</span>';
        statusPill.style.borderColor = 'rgba(255,212,71,0.55)';
        statusPill.style.background = 'rgba(255,212,71,0.12)';
      } else {
        statusPill.innerHTML = '<i style="background:#94a3b8;"></i> <span style="color:#cbd5e1;">비로그인</span>';
        statusPill.style.borderColor = '';
        statusPill.style.background = '';
      }
    }

    if (loginBtn) {
      if (isLoggedIn) {
        loginBtn.textContent = '로그아웃';
        loginBtn.style.background = 'rgba(255, 255, 255, 0.14)';
        loginBtn.style.color = '#ffffff';
        loginBtn.style.borderColor = 'rgba(255, 255, 255, 0.45)';
        loginBtn.style.fontWeight = '600';
      } else {
        loginBtn.textContent = '로그인';
        loginBtn.style.background = '#ffd447';
        loginBtn.style.color = '#142d4e';
        loginBtn.style.borderColor = '#ffd447';
        loginBtn.style.fontWeight = '700';
      }
    }
  }
  window.syncAuthUI = syncAuthUI;

  function closeCareerPopover() {
    const pop = $('#career-popover');
    const btn = $('#sidebar-career');
    if (pop) pop.hidden = true;
    if (btn) btn.setAttribute('aria-expanded', 'false');
  }

  function toggleCareerPopover() {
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

  async function apiFetch(path, options = {}, responseType = 'json') {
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
      if (token && getAuth().token === token) {
        clearAuth();
        if (page === 'guides') render();
        else syncAuthUI();
      }
      throw new Error('로그인이 만료되었습니다. 다시 로그인해 주세요.');
    }
    if (res.status === 204) return null;
    if (res.ok && responseType === 'blob') {
      if (!res.headers.get('Content-Disposition')?.startsWith('attachment')) {
        throw new Error('서버에서 첨부파일을 받지 못했습니다.');
      }
      return res.blob();
    }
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
    } catch { }
  }

  async function refreshProfile() {
    const { token, major } = getAuth();
    if (!token) return;
    const revision = majorRevision;
    const me = await apiFetch('/users/me');
    if (getAuth().token !== token) return;
    if (me.name) sessionStorage.setItem('suon_display_name', me.name);
    if (me.grade) sessionStorage.setItem('suon_grade', me.grade);
    if (me.career) sessionStorage.setItem('suon_career', me.career);
    window.SuonAuth?.saveProfileMeta?.({
      grade: me.grade || getAuth().grade || '선택 안됨',
      major: me.major || major || '선택 안됨'
    });
    if (majorRevision === revision && (me.major || '') !== major) {
      storeMajor(me.major);
      resetGuideScope();
      if (page === 'guides') render();
    }
    syncAuthUI();
  }

  async function loadRemoteUserData() {
    const { token } = getAuth();
    if (!token) return;
    try {
      const [, remoteStates, remoteTodos, remoteRecords] = await Promise.all([
        refreshProfile(),
        apiFetch('/me/programs/states'),
        apiFetch('/me/todos'),
        apiFetch('/me/records')
      ]);
      if (getAuth().token !== token) return;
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

  function save() { try { localStorage.setItem(KEY, JSON.stringify(state)); storageOK = true; } catch { storageOK = false; toast('브라우저 저장이 제한되어 이번 실행 중에만 유지됩니다.'); } }
  function toast(message) {
    const el = $('#toast');
    if (!el) return;
    const openDialog = document.querySelector('dialog[open]');
    const host = openDialog || document.body;
    if (el.parentElement !== host) host.appendChild(el);
    el.textContent = message;
    el.classList.add('visible');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => {
      el.classList.remove('visible');
      if (el.parentElement !== document.body) document.body.appendChild(el);
    }, 3600);
  }
  async function copyText(text) {
    try {
      if (navigator.clipboard && window.isSecureContext) {
        await navigator.clipboard.writeText(text);
        return true;
      }
    } catch { }
    const ta = document.createElement('textarea');
    ta.value = text;
    ta.style.position = 'fixed';
    ta.style.opacity = '0';
    document.body.appendChild(ta);
    ta.select();
    let ok = false;
    try { ok = document.execCommand('copy'); } catch { }
    document.body.removeChild(ta);
    return ok;
  }
  function heading(eyebrow, title, description, extra = '') { return `<div class="page-heading"><div><div class="eyebrow">${eyebrow}</div><h1>${title}</h1><p>${description}</p></div>${extra}</div>`; }
  function empty(title, description, reset = false) { return `<div class="empty"><strong>${title}</strong><p>${description}</p>${reset ? '<button class="secondary-button" data-action="reset-search">검색 조건 초기화</button>' : ''}</div>`; }
  function tags(tags) { return `<div class="card-tags">${tags.map(t => `<span># ${esc(t)}</span>`).join('')}</div>`; }
  function status(p) {
    if (has('completed', p.id)) return '이수 완료 · 직접 표시';
    if (!p.hasExactProgramPeriod) return '일정 미확인 · 이수 확인 전';
    const label = { UPCOMING: '운영 예정', ONGOING: '운영 중', COMPLETED: '운영 종료', CANCELLED: '운영 취소' }[p.activityStatus] || '운영 상태 미확인';
    return label + ' · 이수 확인 전';
  }
  function displayedPeriod(start, end) {
    if (!start && !end) return '미확인';
    return start && end ? range(start, end) : `${start ? full(start) : '미확인'} – ${end ? full(end) : '미확인'}`;
  }
  function formatRecruitText(p) { return p.recruitmentPeriodConflict ? '출처별 모집 기간이 달라 원본 공지 확인이 필요합니다.' : displayedPeriod(p.recruitStart, p.deadline); }
  function formatRunText(p) { return displayedPeriod(p.start, p.end); }
  const closesToday = p => p.isOpen && ['DEADLINE_TODAY', 'DEADLINE_TODAY_TIME_UNKNOWN'].includes(p.recruitmentDisplay);
  function deadline(p) {
    const labels = { CANCELLED: '모집 취소', CLOSED: '모집 마감', OPEN: '모집 중', UNKNOWN: '확인 필요', FIRST_COME: '선착순 모집', ALWAYS_OPEN: '상시 모집', UPCOMING: '모집 예정' };
    const state = closesToday(p) ? '오늘 마감' : labels[p.recruitmentStatus] || '모집 상태 미확인';
    const clock = closesToday(p) && p.recruitmentDisplay === 'DEADLINE_TODAY_TIME_UNKNOWN' ? '<small>마감 시각 미확인</small>' : '';
    const detail = p.recruitmentStatus === 'FIRST_COME' ? '<small>잔여 인원 미확인</small>' : '';
    const kind = p.noticeKind === 'UPDATE' ? '변경 공지' : p.noticeKind === 'REVIEW' ? '정보 확인 필요' : '';
    const tone = closesToday(p) ? 'is-today' : p.isOpen ? 'is-open' : p.recruitmentStatus === 'UNKNOWN' ? 'is-unknown' : p.recruitmentStatus === 'CLOSED' ? 'is-closed' : p.isClosed ? 'closed' : '';
    return `<span class="recruitment-badges"><span class="deadline ${tone}">${state}</span>${clock}${detail}${kind ? `<small>${kind}</small>` : ''}</span>`;
  }
  function programCard(p) {
    return `<article class="program-card"><div class="card-top"><div class="program-mark ${p.color}" aria-hidden="true">${p.mark}</div><div class="card-top-right">${deadline(p)}<button class="heart-button ${has('liked', p.id) ? 'active' : ''}" data-action="like" data-id="${p.id}" aria-label="${esc(p.title)} ${has('liked', p.id) ? '찜 해제' : '찜하기'}" aria-pressed="${has('liked', p.id)}">${has('liked', p.id) ? '♥' : '♡'}</button></div></div><div class="program-org">${esc(p.org)}</div><button class="program-title" data-action="detail" data-id="${p.id}">${esc(p.title)}</button><p class="program-description">${esc(p.description)}</p><div class="program-dates"><div><span>모집 기간</span>${formatRecruitText(p)}</div><div><span>운영 기간</span>${formatRunText(p)}</div></div>${tags(p.tags)}<div class="card-bottom"><button class="apply-button ${has('applied', p.id) ? 'active' : ''}" data-action="apply" data-id="${p.id}" aria-pressed="${has('applied', p.id)}">${has('applied', p.id) ? '✓ 신청 완료로 표시됨' : '＋ 신청 완료로 표시'}</button></div></article>`;
  }
  function filteredPrograms() {
    const q = query.trim().toLocaleLowerCase();
    const priority = p => closesToday(p) ? 0 : p.isOpen ? 1 : p.recruitmentStatus === 'UNKNOWN' ? 2 : p.recruitmentStatus === 'CLOSED' ? 3 : 4;
    return D.programs
      .filter(p => p.explorable && (!stateFilter || (stateFilter === 'OPEN' ? p.isOpen : p.recruitmentStatus === stateFilter)) && (!q || `${p.title} ${p.description} ${p.org} ${p.target} ${p.searchText} ${p.tags.join(' ')}`.toLocaleLowerCase().includes(q)) && (!selectedKeywords.length || (orMode ? selectedKeywords.some(t => p.tags.includes(t)) : selectedKeywords.every(t => p.tags.includes(t)))))
      .sort((a, b) => {
        const statusDiff = priority(a) - priority(b);
        if (statusDiff) return statusDiff;
        const generalDiff = Number(a.noticeKind !== 'GENERAL') - Number(b.noticeKind !== 'GENERAL');
        if (generalDiff) return generalDiff;
        if (sort === 'newest') return b.created.localeCompare(a.created) || (a.orderIndex ?? 0) - (b.orderIndex ?? 0);
        return (a.deadline || '9999').localeCompare(b.deadline || '9999');
      });
  }

  let recruitmentTimer, recruitmentRefreshAt = 0, refreshingRecruitment = false;
  function scheduleRecruitmentRefresh(retry = false) {
    clearTimeout(recruitmentTimer);
    const now = Date.now();
    const midnight = Date.parse(`${D.todayInSeoul()}T00:00:00+09:00`) + 86400000;
    const transitions = D.programs.map(p => Date.parse(p.recruitmentRefreshAt)).filter(t => t > now);
    recruitmentRefreshAt = retry ? now + 30000 : Math.min(midnight, ...transitions);
    recruitmentTimer = setTimeout(refreshRecruitment, Math.max(0, recruitmentRefreshAt - now) + 100);
  }
  async function refreshRecruitment() {
    if (refreshingRecruitment) return;
    refreshingRecruitment = true;
    const nextDay = D.todayInSeoul();
    const dayChanged = nextDay !== today;
    today = nextDay;
    try {
      D.programs = await D.fetchPrograms(API_BASE);
      catalogState = 'ready';
      const open = modal?.kind === 'detail' && getProgram(modal.id);
      const badge = $('#dialog-content .modal-content > .recruitment-badges');
      if (open && badge) badge.outerHTML = deadline(open);
      if (page === 'home' && $('#program-results') && !dayChanged) $('#program-results').innerHTML = results();
      else render();
      scheduleRecruitmentRefresh();
    } catch {
      scheduleRecruitmentRefresh(true);
    } finally {
      refreshingRecruitment = false;
    }
  }
  async function loadPrograms() {
    catalogState = 'loading';
    render();
    try {
      D.programs = await D.fetchPrograms(API_BASE);
      catalogState = 'ready';
      scheduleRecruitmentRefresh();
    } catch {
      catalogState = 'error';
    }
    if (!modal) render();
  }
  function catalogMessage() {
    if (catalogState === 'loading') return empty('프로그램을 불러오는 중이에요', '');
    if (catalogState === 'error') return empty('프로그램을 불러오지 못했어요', '서버 연결을 확인하고 다시 시도해 주세요.') + '<button class="secondary-button" data-action="retry-programs">다시 시도</button>';
    return '';
  }
  function programPagination(totalPages) {
    if (totalPages <= 1) return '';
    const button = (number, label, ariaLabel, disabled = false, current = false) =>
      `<button type="button" data-action="program-page" data-page="${number}" aria-label="${ariaLabel}"${disabled ? ' disabled' : ''}${current ? ' aria-current="page"' : ''}>${label}</button>`;
    const pages = [1];
    const firstMiddle = Math.max(2, Math.min(programPage - 1, totalPages - 3));
    const lastMiddle = Math.min(totalPages - 1, Math.max(programPage + 1, 4));
    for (let number = firstMiddle; number <= lastMiddle; number++) pages.push(number);
    pages.push(totalPages);
    const numbers = pages.map((number, index) => {
      const gap = index > 0 && number - pages[index - 1] > 1;
      return (gap ? '<span aria-hidden="true">...</span>' : '') + button(number, number, `${number}페이지`, false, number === programPage);
    }).join('');
    return `<nav class="program-pagination" aria-label="프로그램 탐색 페이지">${button(programPage - 1, '이전', '이전 페이지', programPage === 1)}${numbers}${button(programPage + 1, '다음', '다음 페이지', programPage === totalPages)}</nav>`;
  }

  function results() {
    if (catalogState !== 'ready') return catalogMessage();
    if (!D.programs.length) return empty('등록된 프로그램이 없어요', '');
    const items = filteredPrograms();
    const totalPages = Math.ceil(items.length / programsPerPage);
    programPage = Math.min(programPage, Math.max(1, totalPages));
    const start = (programPage - 1) * programsPerPage;
    const end = Math.min(start + programsPerPage, items.length);
    const options = (values, current) => Object.entries(values).map(([key, label]) => `<option value="${esc(key)}" ${key === current ? 'selected' : ''}>${esc(label)}</option>`).join('');
    return `<div class="section-toolbar"><h2 id="program-results-title" tabindex="-1">프로그램 탐색 <span class="count">${items.length}</span></h2><div>
   <select id="recruit-filter" aria-label="모집 상태">${options({ '': '전체 모집 상태', OPEN: '모집 중', UNKNOWN: '확인 필요', UPCOMING: '예정', CANCELLED: '취소' }, stateFilter)}</select>
   <select id="sort" aria-label="검색 결과 정렬">${options({ newest: '등록일순', deadline: '마감일 빠른순' }, sort)}</select>
   </div></div><div class="program-grid">${items.length ? items.slice(start, end).map(programCard).join('') : empty('조건에 맞는 프로그램이 없어요', '검색이나 필터를 조정해 보세요.', true)}</div>
   ${items.length ? `<div class="program-pagination-footer">${programPagination(totalPages)}<p>전체 ${items.length}개 중 ${start + 1}~${end}개 표시</p></div>` : ''}`;
  }

  function resetProgramPage() {
    programPage = 1;
    $('#program-results').innerHTML = results();
  }

  function keywordUI() {
    const first = D.keywords.slice(0, 4);
    const visible = showAllKeywords
      ? D.keywords
      : [
        ...first,
        ...selectedKeywords.filter(k => !first.includes(k))
      ];

    const hiddenCount = D.keywords.length - first.length;

    return `
    <div class="keyword-title">
      <span>관심 키워드</span>
      <button class="text-button" data-action="clear-keywords">
        전체 삭제
      </button>
    </div>

    <div class="keywords ${showAllKeywords ? 'is-expanded' : 'is-collapsed'}">
      ${visible.map(k => {
      const i = D.keywords.indexOf(k);
      return `
          <button class="keyword ${selectedKeywords.includes(k) ? 'selected' : ''}"
            data-action="keyword"
            data-index="${i}"
            aria-pressed="${selectedKeywords.includes(k)}">
            ${k}
          </button>
        `;
    }).join('')}
    </div>

    ${hiddenCount > 0 ? `
      <button class="keyword-more-button"
        data-action="toggle-keywords"
        aria-expanded="${showAllKeywords}">
        ${showAllKeywords ? '접기 ↑' : `전체 키워드 더보기 +${hiddenCount} ↓`}
      </button>
    ` : ''}

    ${selectedKeywords.length ? `
      <div class="selected-keywords">
        ${selectedKeywords.map(k => `
          <span class="selected-tag">
            ${k}
            <button data-action="keyword"
              data-index="${D.keywords.indexOf(k)}"
              aria-label="${k} 삭제">×</button>
          </span>
        `).join('')}
      </div>
    ` : ''}

    <div class="search-options">
      <label>
        <input type="checkbox" id="or-mode" ${orMode ? 'checked' : ''}>
        선택한 키워드 중 하나라도 포함 시 표시
      </label>
    </div>
  `;
  }

  function homeNextStep() {
    const hasExperience =
      state.completed.length > 0 ||
      Object.values(state.notes || {}).some(note => String(note || '').trim()) ||
      attachments.length > 0 ||
      D.programs.some(isRoadmapAvailable);

    const hasSavedPrograms =
      state.liked.length > 0 || state.applied.length > 0;

    if (hasExperience) {
      return `
      <section class="next-step-card" aria-label="다음 추천 행동">
        <div class="next-step-copy">
          <span class="next-step-eyebrow">YOUR GROWTH</span>
          <h2>쌓아온 경험을 돌아볼까요?</h2>
          <p>참여한 프로그램과 기록을 한곳에서 확인해 보세요.</p>
        </div>
        <a class="next-step-button" href="#roadmap">
          성장 기록 확인하기 <span aria-hidden="true">↗</span>
        </a>
      </section>
    `;
    }

    if (hasSavedPrograms) {
      return `
      <section class="next-step-card" aria-label="다음 추천 행동">
        <div class="next-step-copy">
          <span class="next-step-eyebrow">YOUR PROGRAMS</span>
          <h2>관심 있는 프로그램을 모아두었어요.</h2>
          <p>찜하거나 신청 완료로 표시한 프로그램을 확인해 보세요.</p>
        </div>
        <a class="next-step-button" href="#programs">
          나의 프로그램 확인하기 <span aria-hidden="true">↗</span>
        </a>
      </section>
    `;
    }

    return `
    <section class="next-step-card" aria-label="다음 추천 행동">
      <div class="next-step-copy">
        <span class="next-step-eyebrow">START YOUR NEXT STEP</span>
        <h2>관심 있는 활동부터 찾아볼까요?</h2>
        <p>나에게 맞는 비교과 프로그램을 찾아 새로운 경험을 시작해 보세요.</p>
      </div>
      <button class="next-step-button" type="button" data-action="explore-programs">
        관심 프로그램 둘러보기 <span aria-hidden="true">↘</span>
      </button>
    </section>
  `;
  }


  function home() {
    const auth = getAuth();
    const isLoggedIn = Boolean(auth.token);
    const userName = auth.name || '사용자';

    const homeTitle = isLoggedIn
      ? `${esc(userName)}님, 오늘은 어떤 경험을 쌓아볼까요?`
      : '환영합니다, 오늘은 어떤 경험을 쌓아볼까요?';

    const bannerSub = isLoggedIn
      ? `${esc(userName)}님의 다음 한 걸음, SU:ON이 함께할게요.`
      : 'SU:ON과 함께 나만의 다음 한 걸음을 시작해 보세요.';

    const reminderBanner = isLoggedIn
      ? (window.SuonMyPage?.renderDeadlineBanner?.(state, today) || '')
      : '';

    return heading(
      'MY NEXT STEP',
      homeTitle,
      '나에게 맞는 비교과 프로그램을 찾고, 새로운 가능성을 만나보세요.'

    ) + reminderBanner + `
    <div class="home-layout">

      <section class="content-column" aria-label="프로그램 탐색">

        <div class="welcome-banner">
          <div class="eyebrow">MAKE YOUR OWN POSSIBILITY</div>
          <h2>작은 도전이 만드는<br>나만의 가능성.</h2>
          <div class="banner-art" aria-hidden="true">
            <svg viewBox="0 0 160 160" width="100%" height="100%" style="display:block;overflow:visible;">
              <ellipse cx="80" cy="80" rx="65" ry="65" fill="none" stroke="rgba(20, 45, 78, 0.53)" stroke-width="1" transform="rotate(-25 80 80)"/>
              <ellipse cx="80" cy="80" rx="77" ry="40" fill="none" stroke="rgba(20, 45, 78, 0.53)" stroke-width="1" transform="rotate(45 80 80)"/>
              <circle cx="14" cy="39" r="7" fill="#FFD447"/>
              <g transform="translate(83, 83) rotate(12)">
                <path d="M-3 -34 H3 V34 H-3 Z M-29.4 -17 L29.4 17 L26.4 22.2 L-32.4 -11.8 Z M29.4 -17 L-29.4 17 L-26.4 22.2 L32.4 -11.8 Z" fill="rgba(20, 45, 78, 0.13)" transform="translate(4, 5)"/>
                <path d="M-3 -34 H3 V34 H-3 Z M-29.4 -17 L29.4 17 L26.4 22.2 L-32.4 -11.8 Z M29.4 -17 L-29.4 17 L-26.4 22.2 L32.4 -11.8 Z" fill="#52647a"/>
              </g>
            </svg>
          </div>
        </div>

                ${homeNextStep()}

        <div class="panel search-panel">
          <form class="search-box" id="search-form">
            ${icon('search')}
            <input
              id="program-search"
              type="search"
              value="${esc(query)}"
              placeholder="어떤 프로그램을 찾고 있나요?"
              aria-label="프로그램명 또는 키워드 검색"
            >
            <button class="primary-button" type="submit">검색</button>
          </form>
          <div id="keyword-controls">${keywordUI()}</div>
        </div>

        <div id="program-results" aria-live="polite">
          ${results()}
        </div>
      </section>

      <aside class="right-column" aria-label="일정 및 할 일">

        <section class="panel mini-calendar" id="mini-calendar">
          ${miniCalendar()}
        </section>

        <section class="panel" aria-label="관련 사이트 바로가기" style="padding:18px 20px;">
          <div class="panel-title" style="margin-bottom:10px;">
            <h2>관련 사이트 바로가기</h2>
          </div>

          <div style="display:grid;gap:8px;">

            <a href="https://www.suwon.ac.kr" target="_blank" rel="noopener noreferrer" style="display:flex;justify-content:space-between;align-items:center;text-decoration:none;padding:9px 12px;font-size:13px;color:#142d4e;background:#f8fafc;border:1px solid #e2e8f0;border-radius:10px;font-weight:500;">
              <span>수원대학교 홈페이지</span><span>↗</span>
            </a>

            <a href="https://portal.suwon.ac.kr" target="_blank" rel="noopener noreferrer" style="display:flex;justify-content:space-between;align-items:center;text-decoration:none;padding:9px 12px;font-size:13px;color:#142d4e;background:#f8fafc;border:1px solid #e2e8f0;border-radius:10px;font-weight:500;">
              <span>수원대 통합정보시스템(포털)</span><span>↗</span>
            </a>

            <a href="https://canvas.suwon.ac.kr" target="_blank" rel="noopener noreferrer" style="display:flex;justify-content:space-between;align-items:center;text-decoration:none;padding:9px 12px;font-size:13px;color:#142d4e;background:#f8fafc;border:1px solid #e2e8f0;border-radius:10px;font-weight:500;">
              <span>수원대 이러닝 (Canvas)</span><span>↗</span>
            </a>

            <a href="https://lib.suwon.ac.kr" target="_blank" rel="noopener noreferrer" style="display:flex;justify-content:space-between;align-items:center;text-decoration:none;padding:9px 12px;font-size:13px;color:#142d4e;background:#f8fafc;border:1px solid #e2e8f0;border-radius:10px;font-weight:500;">
              <span>수원대학교 중앙도서관</span><span>↗</span>
            </a>

          </div>
        </section>

        <section class="tip-panel">
          <div class="eyebrow">A LITTLE REMINDER</div>
          <strong>경험을 기록하면, 성장도 보여요 ✧</strong>
          <p>참여한 프로그램의 메모와 파일을<br>비교과 로드맵에 차곡차곡 모아보세요.</p>
          <button class="text-button" data-action="go-roadmap">
            나의 로드맵 보러 가기 ↗
          </button>
        </section>

      </aside>
    </div>
  `;
  }


  function signupPage() {
    const majors = window.SuonMyPage?.SUWON_MAJORS || ['컴퓨터공학과', '경영학과', '간호학과', '자유전공학부'];
    return heading('SIGN UP', 'SU:ON 회원가입', '학번과 기본 프로필을 입력하면 나만의 비교과 관리와 맞춤 진로 추천을 바로 이용할 수 있어요.') + `
     <section class="panel" style="max-width:560px;margin:0 auto;padding:28px 30px;">
       <form id="signup-form" style="display:grid;gap:14px;">
         <div>
           <label class="form-label" for="signup-student-id">학번 <span style="color:#b91c1c;">*</span></label>
           <input class="form-input" id="signup-student-id" name="student_id" inputmode="numeric" pattern="[0-9]+" maxlength="15" required placeholder="예: 202612345">
         </div>
         <div>
           <label class="form-label" for="signup-password">비밀번호 <span style="color:#b91c1c;">*</span></label>
           <input class="form-input" type="password" id="signup-password" name="password" minlength="4" maxlength="50" required placeholder="비밀번호를 입력해 주세요">
         </div>
         <div>
           <label class="form-label" for="signup-name">이름 <span style="color:#b91c1c;">*</span></label>
           <input class="form-input" id="signup-name" name="name" maxlength="20" required placeholder="예: 김수온">
         </div>
         <div style="display:grid;grid-template-columns:1fr 1fr;gap:12px;">
           <div>
             <label class="form-label" for="signup-grade">학년</label>
             <select class="form-input" id="signup-grade" name="grade">
               <option value="선택 안됨">선택 안됨</option>
               <option value="1학년">1학년</option>
               <option value="2학년">2학년</option>
               <option value="3학년">3학년</option>
               <option value="4학년">4학년</option>
             </select>
           </div>
           <div style="position:relative;">
             <label class="form-label" for="signup-major">학과 · 학부</label>
             <input class="form-input" id="signup-major" name="major" autocomplete="off" maxlength="50" placeholder="클릭하거나 학과명을 입력하세요 (예: 컴퓨터공학과)">
             <div id="signup-major-dropdown" hidden style="position:absolute;top:100%;left:0;right:0;z-index:30;max-height:220px;overflow-y:auto;margin-top:4px;background:#fff;border:1px solid #cbd5e1;border-radius:10px;box-shadow:0 10px 24px rgba(15,23,42,.12);"></div>
           </div>
         </div>
         <div>
           <label class="form-label" for="signup-career">목표 진로</label>
           <input class="form-input" id="signup-career" name="career" maxlength="100" placeholder="예: 프론트엔드 개발자 (나중에 마이페이지에서도 설정 가능)">
         </div>
         <p id="signup-error" role="alert" hidden style="margin:0;padding:10px 12px;border-radius:8px;background:#fef2f2;border:1px solid #fecaca;font-size:13px;font-weight:600;color:#dc2626;"></p>

         <div style="display:flex;justify-content:flex-end;gap:8px;margin-top:8px;flex-wrap:wrap;">
          <button type="button" class="secondary-button" data-action="go-home">홈으로 돌아가기</button>
          <button type="button" class="secondary-button" data-action="open-login">이미 계정이 있어요 (로그인)</button>
          <button type="submit" class="primary-button">회원가입 완료</button>
         </div>
       </form>
     </section>
   `;
  }
  function gridDates(month) { const first = new Date(month.getFullYear(), month.getMonth(), 1), length = new Date(month.getFullYear(), month.getMonth() + 1, 0).getDate(); const slots = Math.ceil((first.getDay() + length) / 7) * 7; return Array.from({ length: slots }, (_, i) => new Date(month.getFullYear(), month.getMonth(), i - first.getDay() + 1)); }
  const weekdays = ['일', '월', '화', '수', '목', '금', '토'];
  function monthNav(month, type) { return `<div class="month-nav"><strong>${month.getFullYear()}년 ${month.getMonth() + 1}월</strong><div class="month-arrows"><button data-action="${type}-prev" aria-label="이전 달">‹</button><button data-action="${type}-next" aria-label="다음 달">›</button></div></div>`; }
  function eventsFor(day, includeLiked = false) { return D.programs.filter(p => p.hasExactProgramPeriod && (has('applied', p.id) || (includeLiked && has('liked', p.id))) && p.start <= day && p.end >= day); }
  function miniCalendar() {
    const dayPrograms = eventsFor(miniDay);
    const dayTodos = state.todos.filter(t => t.date === miniDay);
    const openCount = dayTodos.filter(t => !t.done).length;
    const isEmpty = dayPrograms.length === 0 && dayTodos.length === 0;
    const todoHeading = miniDay === today ? '오늘의 할 일' : `${short(miniDay)} 할 일`;
    const emptyTodoMsg = miniDay === today
      ? '오늘의 작은 목표를 하나 적어볼까요?'
      : '이 날의 할 일을 미리 추가해 보세요.';

    return `
    <div class="panel-title">
      <h2>나의 일정</h2>
      <button
        type="button"
        class="calendar-open-button"
        data-action="go-calendar"
        aria-label="전체 캘린더 보기"
        title="전체 캘린더 보기"
      >
        ${icon('calendar')}
      </button>
    </div>

    ${monthNav(miniMonth, 'mini')}

    <div class="mini-weekdays">
      ${weekdays.map(w => `<span>${w}</span>`).join('')}
    </div>

    <div class="mini-days">
      ${gridDates(miniMonth).map(d => {
      const day = iso(d);
      const event = eventsFor(day).length || state.todos.some(t => t.date === day);

      return `
          <button
            type="button"
            class="mini-day ${d.getMonth() !== miniMonth.getMonth() ? 'outside' : ''} ${day === today ? 'today' : ''} ${day === miniDay ? 'selected' : ''}"
            data-action="mini-day"
            data-date="${day}"
            aria-label="${full(day)}${event ? ' 일정 있음' : ''}"
            aria-pressed="${day === miniDay}"
          >
            ${d.getDate()}
            ${event ? '<i class="event-dot"></i>' : ''}
          </button>
        `;
    }).join('')}
    </div>

    <div class="calendar-legend">
      <span><i class="legend-dot"></i>일정 · 할 일</span>
    </div>

    <div class="mini-selection" style="margin-top:8px;">
      ${dayPrograms.length ? `
        <div class="selection-header" style="margin-bottom:6px;">
          <strong>${short(miniDay)} 일정</strong>
        </div>
        ${dayPrograms.map(p => `
          <button type="button" class="mini-event" data-action="detail" data-id="${p.id}">
            ${esc(p.title)}
          </button>
        `).join('')}
      ` : ''}

      <div class="mini-todos" style="margin-top:${dayPrograms.length ? '14px' : '12px'};">
        <div class="panel-title" style="margin-bottom:6px;">
          <h3>${todoHeading} <span class="count">${openCount}</span></h3>
        </div>
        ${dayTodos.length
        ? todoRows(dayTodos)
        : `<p class="subtle" style="margin:0 0 14px;line-height:1.5;">${isEmpty ? emptyTodoMsg : '등록된 할 일이 없어요.'}</p>`}
        <button type="button" class="add-todo" data-action="add-todo" data-date="${miniDay}" style="margin-top:4px;">
          ＋ 할 일 추가
        </button>
      </div>
    </div>
  `;
  }

  function todoRows(todos, dates = false) { return todos.length ? `<div class="todo-list">${todos.map(t => `<div class="todo-row"><input type="checkbox" data-todo="${esc(t.id)}" aria-label="${esc(t.text)} 완료" ${t.done ? 'checked' : ''}><div class="todo-body"><span class="todo-text ${t.done ? 'done' : ''}">${esc(t.text)}</span>${dates ? `<span class="todo-date">${full(t.date)}</span>` : ''}</div><div class="todo-actions"><button class="tiny-button" data-action="edit-todo" data-id="${esc(t.id)}" aria-label="${esc(t.text)} 수정">✎</button><button class="tiny-button" data-action="delete-todo" data-id="${esc(t.id)}" aria-label="${esc(t.text)} 삭제">×</button></div></div>`).join('')}</div>` : '<p class="subtle" style="margin:22px 0">할 일이 없어요. 새로운 목표를 적어볼까요?</p>'; }
  function homeTodos() { const todos = state.todos.filter(t => t.date === today); return `<div class="panel-title"><h2>오늘의 할 일 <span class="count">${todos.filter(t => !t.done).length}</span></h2>${icon('bell')}</div><span class="subtle">${parse(today).toLocaleDateString('ko-KR', { month: 'long', day: 'numeric', weekday: 'long' })}</span>${todoRows(todos)}<button class="add-todo" data-action="add-todo" data-date="${today}">＋ 새로운 할 일 추가</button>`; }
  function myPrograms() { const ids = state[tab]; const items = D.programs.filter(p => ids.includes(p.id)); return heading('MY PROGRAMS', '나의 프로그램', '관심 있는 경험부터 신청한 프로그램까지, 한곳에서 관리하세요.') + `<div class="tabs" role="tablist" aria-label="프로그램 분류"><button class="tab ${tab === 'liked' ? 'active' : ''}" role="tab" aria-selected="${tab === 'liked'}" data-action="tab" data-tab="liked">찜한 프로그램 <span>${state.liked.length}</span></button><button class="tab ${tab === 'applied' ? 'active' : ''}" role="tab" aria-selected="${tab === 'applied'}" data-action="tab" data-tab="applied">신청 완료 프로그램 <span>${state.applied.length}</span></button></div><p class="info-note">${tab === 'liked' ? '마음에 드는 프로그램을 모아두었어요. 하트를 누르면 찜 목록에서 해제됩니다.' : '신청 완료는 개인 관리용 표시입니다. 실제 신청은 진행되지 않으며, 시작일이 된 프로그램(일정 미확인 공지 포함)은 로드맵에 표시됩니다.'}</p><div class="program-grid wide-grid" role="tabpanel">${items.length ? items.map(programCard).join('') : empty(tab === 'liked' ? '아직 찜한 프로그램이 없어요' : '아직 신청 완료로 표시한 프로그램이 없어요', '홈에서 관심 있는 프로그램을 찾아보세요.')}</div>`; }
  function calendar() {
    const allEvents = D.programs.filter(p => p.hasExactProgramPeriod && (has('applied', p.id) || (showLiked && has('liked', p.id)))).sort((a, b) => a.start.localeCompare(b.start) || a.id - b.id); const dates = gridDates(calendarMonth); let cells = '';
    for (let week = 0; week < dates.length / 7; week++) {
      const weekStart = iso(dates[week * 7]), weekEnd = iso(dates[week * 7 + 6]);
      const weekly = allEvents.filter(p => p.start <= weekEnd && p.end >= weekStart);
      for (let dow = 0; dow < 7; dow++) {
        const d = dates[week * 7 + dow], day = iso(d), todos = state.todos.filter(t => t.date === day);
        // Keep multi-day events aligned, but skip empty rows after the last event of the day.
        const lastEvent = weekly.findLastIndex(p => p.start <= day && p.end >= day);
        cells += `<div class="calendar-cell ${d.getMonth() !== calendarMonth.getMonth() ? 'outside' : ''} ${day === selectedDay ? 'selected' : ''}"><button class="date-button ${day === today ? 'today' : ''}" data-action="calendar-day" data-date="${day}" aria-label="${full(day)} 선택" aria-pressed="${day === selectedDay}">${d.getDate()}</button>${weekly.slice(0, lastEvent + 1).map(p => p.start <= day && p.end >= day ? `<button class="calendar-event ${has('applied', p.id) ? 'applied' : 'liked'} ${day === p.start || dow === 0 ? 'start' : ''} ${day === p.end || dow === 6 ? 'end' : ''}" data-action="detail" data-id="${p.id}" title="${esc(p.title)} · ${range(p.start, p.end)}" aria-label="${full(day)} ${esc(p.title)} ${has('applied', p.id) ? '신청 완료' : '찜한 프로그램'}">${has('applied', p.id) ? '' : '| '}${esc(p.title)}</button>` : '<div class="event-slot"></div>').join('')}${todos.length ? `<button class="todo-dot" data-action="date-todos" data-date="${day}" title="${esc(todos.map(t => t.text).join(', '))}">· 할 일 ${todos.length}개</button>` : ''}</div>`;
      }
    }
    const unknown = D.programs.filter(p => !p.hasExactProgramPeriod && (has('applied', p.id) || (showLiked && has('liked', p.id))));
    const monthTodos = state.todos.filter(t => t.date.startsWith(monthKey(calendarMonth))).sort((a, b) => a.date.localeCompare(b.date) || a.id.localeCompare(b.id));
    return heading('MY SCHEDULE', '캘린더', '프로그램 일정과 작은 할 일, 놓치지 않도록 한눈에 모았어요.') + `<div class="calendar-layout"><section class="panel big-calendar" aria-label="월간 캘린더"><div class="calendar-toolbar">${monthNav(calendarMonth, 'calendar')}<div class="calendar-controls"><label><input type="checkbox" id="show-liked" ${showLiked ? 'checked' : ''}>찜한 프로그램도 표시</label><button class="secondary-button" data-action="calendar-today">오늘</button></div></div><div class="big-weekdays">${weekdays.map(w => `<span>${w}</span>`).join('')}</div><div class="big-days">${cells}</div><div class="calendar-key"><span>신청 완료 프로그램</span><span>| 찜한 프로그램</span><span>· 개인 할 일</span></div>${unknown.length ? `<div class="calendar-unknown"><p class="info-note">운영 일정 미확인 ${unknown.length}건</p><div class="calendar-unknown-list">${unknown.map(p => `<button type="button" class="calendar-unknown-item" data-action="detail" data-id="${p.id}">${esc(p.title)} ↗</button>`).join('')}</div></div>` : ''}</section><aside class="panel month-todos" id="month-todos"><div class="panel-title"><h2>${calendarMonth.getMonth() + 1}월의 리마인더 <span class="count">${monthTodos.filter(t => !t.done).length}</span></h2>${icon('bell')}</div><span class="subtle">이번 달에 해야 할 일들을 모았어요.</span><div class="selection-label">선택한 날짜 · ${full(selectedDay)} <button class="text-button" data-action="add-todo" data-date="${selectedDay}">＋ 추가</button></div>${todoRows(monthTodos, true)}<button class="add-todo" data-action="add-todo" data-date="${selectedDay}">＋ 새로운 할 일 추가</button></aside></div>`;
  }
  function guideScope() {
    const auth = getAuth();
    const major = resolveMajor(auth.major);
    const college = D.guides.find(guide => guide.collegeId === major?.collegeId);
    const mine = major?.pageUrl ? major : null;
    const scoped = !allGuides && Boolean(college);
    const items = scoped ? D.guides.filter(guide => guide.collegeId === college.collegeId) : D.guides;
    const ordered = mine ? [mine, ...items.filter(guide => guide.id !== mine.id)] : items;
    return { auth, major, college, mine, scoped, ordered };
  }

  function guideIllustration(g) {
    const name = `${g.name} ${g.en || ''}`.toLowerCase();

    if (/컴퓨터|소프트웨어|computer|software|코딩/.test(name)) {
      return `<svg viewBox="0 0 120 100" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round">
      <rect x="17" y="13" width="86" height="58" rx="6"/>
      <path d="M43 88h34M60 71v17M43 35l-10 8 10 8M77 35l10 8-10 8M67 32l-14 23"/>
    </svg>`;
    }

    if (/보안|정보보호|security/.test(name)) {
      return `<svg viewBox="0 0 120 100" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round">
      <path d="M60 10 96 24v24c0 22-15 34-36 44C39 82 24 70 24 48V24L60 10Z"/>
      <rect x="43" y="43" width="34" height="25" rx="5"/>
      <path d="M50 43v-7a10 10 0 0 1 20 0v7M60 53v7"/>
    </svg>`;
    }

    if (/ai|인공지능|데이터|통계/.test(name)) {
      return `<svg viewBox="0 0 120 100" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round">
      <path d="M20 80V20M20 80h82"/>
      <rect x="32" y="52" width="13" height="28" rx="3"/>
      <rect x="54" y="37" width="13" height="43" rx="3"/>
      <rect x="76" y="19" width="13" height="61" rx="3"/>
      <path d="m31 40 24-16 18 8 22-19"/>
      <circle cx="31" cy="40" r="3"/><circle cx="55" cy="24" r="3"/><circle cx="73" cy="32" r="3"/><circle cx="95" cy="13" r="3"/>
    </svg>`;
    }

    if (/반도체|semiconductor/.test(name)) {
      return `<svg viewBox="0 0 120 100" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round">
      <rect x="34" y="24" width="52" height="52" rx="7"/>
      <rect x="47" y="37" width="26" height="26" rx="3"/>
      <path d="M44 12v12M60 12v12M76 12v12M44 76v12M60 76v12M76 76v12M22 34h12M22 50h12M22 66h12M86 34h12M86 50h12M86 66h12"/>
    </svg>`;
    }

    if (/전기|전자|정보통신|electrical|electronics|telecom|communication/.test(name)) {
      return `<svg viewBox="0 0 120 100" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round">
      <path d="M66 14 34 55h24l-4 31 32-41H62l4-30Z"/>
      <path d="M22 32a46 46 0 0 1 12-10M86 78a46 46 0 0 0 12-10"/>
    </svg>`;
    }

    if (/기계|신소재|mechanical|materials/.test(name)) {
      return `<svg viewBox="0 0 120 100" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round">
      <circle cx="60" cy="50" r="14"/>
      <path d="M60 18v10M60 72v10M28 50h10M82 50h10M37 27l7 7M76 66l7 7M83 27l-7 7M44 66l-7 7"/>
      <circle cx="60" cy="50" r="24" stroke-dasharray="6 6"/>
    </svg>`;
    }

    if (/화학|바이오|환경|에너지|chemical|bio|environment|energy/.test(name)) {
      return `<svg viewBox="0 0 120 100" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round">
      <path d="M46 18h28M51 18v21L27 77a8 8 0 0 0 7 12h52a8 8 0 0 0 7-12L69 39V18"/>
      <path d="M39 67c8-4 14 4 21 0s13-4 21 0"/>
    </svg>`;
    }

    if (/건축|실내|공간|건설|도시|부동산|architecture|civil|urban/.test(name)) {
      return `<svg viewBox="0 0 120 100" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round">
      <path d="M15 85V38l28-19v66M43 85V30l31-17v72M74 85V44l31-17v58"/>
      <path d="M25 48h8M25 61h8M54 42h9M54 57h9M84 54h9M84 68h9M12 85h96"/>
    </svg>`;
    }

    if (/경영|경제|무역|회계|금융|비즈니스|business|management|economics|finance|accounting/.test(name)) {
      return `<svg viewBox="0 0 120 100" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round">
      <rect x="15" y="31" width="90" height="57" rx="7"/>
      <path d="M43 31v-9h34v9M15 51h90M50 51v9h20v-9"/>
      <path d="m35 75 13-10 12 5 23-19"/>
      <path d="M74 51h9v9"/>
    </svg>`;
    }

    if (/법학|행정|소방|law|public|fire/.test(name)) {
      return `<svg viewBox="0 0 120 100" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round">
      <path d="M60 16v68M32 32h56M32 32 20 56h24L32 32Zm56 0-12 24h24L88 32ZM38 84h44"/>
    </svg>`;
    }

    if (/미디어|커뮤니케이션|media|communication/.test(name)) {
      return `<svg viewBox="0 0 120 100" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round">
      <rect x="18" y="25" width="62" height="50" rx="7"/>
      <path d="m80 42 22-12v40L80 58V42Z"/>
      <circle cx="46" cy="50" r="10"/>
    </svg>`;
    }

    if (/헤리티지|heritage|호텔|관광|외식|hospitality|tourism/.test(name)) {
      return `<svg viewBox="0 0 120 100" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round">
      <path d="M22 84V44a38 38 0 0 1 76 0v40M14 84h92M42 84V56a18 18 0 0 1 36 0v28"/>
    </svg>`;
    }

    if (/의류|clothing|textile/.test(name)) {
      return `<svg viewBox="0 0 120 100" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round">
      <path d="M38 22l22 14 22-14 18 14-10 20-10-5v37H44V51l-10 5-10-20 14-14Z"/>
    </svg>`;
    }

    if (/아동|가족|복지|식품|영양|welfare|food|nutrition/.test(name)) {
      return `<svg viewBox="0 0 120 100" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round">
      <circle cx="46" cy="36" r="11"/>
      <circle cx="76" cy="42" r="9"/>
      <path d="M24 82c0-14 10-24 22-24s22 10 22 24M66 82c2-11 10-18 19-18 9 0 16 7 18 18"/>
    </svg>`;
    }

    if (/언어|문화|language|literature|korean|english|japanese|chinese|russian/.test(name)) {
      return `<svg viewBox="0 0 120 100" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round">
      <path d="M60 24C44 16 29 18 18 23v56c11-5 26-7 42 1 16-8 31-6 42-1V23c-11-5-26-7-42 1v56"/>
    </svg>`;
    }

    return `<svg viewBox="0 0 120 100" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round">
      <path d="m60 18 10 22 24 2-18 16 5 24-21-12-21 12 5-24-18-16 24-2 10-22Z"/>
    </svg>`;
  }

  function guideCover(g) {
    if (g.image) {
      return `<div class="guide-image-cover"><img class="cover-image" src="${esc(g.image)}" alt="${esc(g.name)} 가이드북 표지"></div>`;
    }

    return `<div class="guide-cover ${esc(g.color)}">
    <small>SU:ON<br>MAJOR GUIDEBOOK</small>
    <span class="guide-illustration" aria-hidden="true">${guideIllustration(g)}</span>
    <strong>${esc(g.name)}<span class="cover-footer">${esc(g.en)}</span></strong>
  </div>`;
  }

  function guideCards(scope = guideScope()) {
    const q = normalizeMajor(guideQuery);
    const items = scope.ordered.filter(g => [g.name, g.en, g.collegeName, ...(g.aliases || [])].some(value => normalizeMajor(value).includes(q)));
    if (!items.length) return empty('검색한 전공을 찾지 못했어요', '전공명, 영문명 또는 단과대학명으로 다시 검색해 보세요.');
    return items.map(g => {
      const isMine = g.id === scope.mine?.id;
      const description = isMine ? `${esc(scope.auth.name || '수온')}님의 전공 가이드북` : '전공별 진로와 추천 활동';
      return `<article class="guide-card">${guideCover(g)}<div class="guide-meta"><div><h3>${esc(g.name)}</h3><p>${description}</p></div><button type="button" data-action="guide" data-id="${esc(g.id)}">가이드북 보기 ↗</button></div></article>`;
    }).join('');
  }
  function guides() {
    const scope = guideScope();
    const { auth, major, college, scoped } = scope;
    const collapseButton = '<button type="button" class="secondary-button" data-action="less-guides" aria-controls="guide-results" aria-expanded="true">전체 가이드북 접기 ↑</button>';
    const intro = scoped
      ? `<div class="guide-intro"><div><h2>${esc(college.collegeName)} 전공 가이드북</h2><p>소속 단과대학의 공개 가이드북을 확인할 수 있어요.</p></div></div>`
      : college ? `<div class="guide-intro">${collapseButton}</div>` : '';
    const unpublished = auth.token && major && !major.pageUrl ? '<p class="info-note">나의 전공 가이드북은 아직 공개되지 않았어요.</p>' : '';
    return heading('MAJOR GUIDEBOOK', '전공 가이드북', '전공의 이해부터 진로 탐색까지, 나에게 필요한 방향을 찾아보세요.') +
      `${intro}
     <form class="search-box guide-search" id="guide-search-form">${icon('search')}<input type="search" id="guide-search" aria-label="전공 또는 단과대학 검색" placeholder="전공명, 영문명 또는 단과대학명 검색" value="${esc(guideQuery)}"><button class="primary-button">검색</button></form>
     <p class="info-note">전공별 교육과정, 진로 로드맵 및 관련 자격증 정보를 확인해 보세요.</p>${unpublished}
     <div class="guide-grid" id="guide-results" aria-live="polite">${guideCards(scope)}</div>
     ${college ? `<div class="more-guides">${scoped
       ? `<button type="button" class="secondary-button" data-action="more-guides" aria-controls="guide-results" aria-expanded="false">전체 가이드북 보기 <span class="count">${D.guides.length}</span> ↓</button>`
       : collapseButton}</div>` : ''}`;
  }
  const roadPrograms = () => D.programs.filter(isRoadmapAvailable).sort((a, b) => {
    if (a.hasExactProgramPeriod !== b.hasExactProgramPeriod) return a.hasExactProgramPeriod ? -1 : 1;
    return a.start.localeCompare(b.start) || a.id - b.id;
  });
  function roadmap() {
    const all = roadPrograms(), items = all.filter(p => !onlyStars || has('stars', p.id));
    let lastGroup = '';
    return heading('MY GROWTH JOURNEY', '비교과 로드맵', '하나씩 쌓아온 경험을 연결하고, 나만의 성장 이야기를 기록하세요.')
      + `<div class="roadmap-stats"><div class="stat"><span>시작한 프로그램</span><strong>${all.length}<small>개</small></strong></div><div class="stat"><span>이수 완료로 표시</span><strong>${all.filter(p => has('completed', p.id)).length}<small>개</small></strong></div><div class="stat"><span>기록한 경험</span><strong>${all.filter(p => state.notes[p.id] || attachments.some(f => f.programId === p.id)).length}<small>개</small></strong></div></div>`
      + `<p class="info-note">신청 완료로 표시한 프로그램은 운영 시작일부터 자동으로 나타납니다(일정 미확인 공지는 즉시 표시). 이수 여부는 자동 변경되지 않으며 상세 기록에서 직접 표시할 수 있습니다.</p>`
      + `<div class="section-toolbar"><h2>나의 경험 타임라인 <span class="count">${items.length}</span></h2><button class="secondary-button ${onlyStars ? 'selected' : ''}" data-action="only-stars" aria-pressed="${onlyStars}">${onlyStars ? '★' : '☆'} 즐겨찾기만 보기</button></div>`
      + `<div class="timeline">${items.length ? items.map(p => {
        const groupKey = p.hasExactProgramPeriod ? p.start.slice(0, 7) : 'unknown';
        const groupTitle = p.hasExactProgramPeriod ? `${groupKey.slice(0, 4)}년 ${Number(groupKey.slice(5))}월` : '일정 미확인 공지';
        const month = groupKey !== lastGroup ? `<h3 class="timeline-month">${groupTitle}</h3>` : '';
        lastGroup = groupKey;
        const files = attachments.filter(f => f.programId === p.id);
        const dateLabel = p.hasExactProgramPeriod ? `시작일 ${full(p.start)}` : '운영 일정 공지 확인';
        return `${month}<article class="timeline-card ${has('stars', p.id) ? 'starred' : ''}"><div class="program-mark ${p.color}" aria-hidden="true">${p.mark}</div><div class="timeline-main"><span class="program-org">${esc(p.org)}</span><button class="program-title" data-action="record" data-id="${p.id}">${esc(p.title)} ↗</button><div class="timeline-meta"><span>${dateLabel}</span><span class="status-pill">${status(p)}</span></div>${state.notes[p.id] ? `<p class="notes-preview">${esc(state.notes[p.id])}</p>` : ''}<div class="record-flags"><span>${state.notes[p.id] ? '▤ 메모 있음' : '메모 없음'}</span><span>⌁ 첨부파일 ${files.length}개</span></div></div><button class="star-button ${has('stars', p.id) ? 'active' : ''}" data-action="star" data-id="${p.id}" aria-label="${esc(p.title)} 즐겨찾기 ${has('stars', p.id) ? '해제' : '등록'}" aria-pressed="${has('stars', p.id)}">${has('stars', p.id) ? '★' : '☆'}</button></article>`;
      }).join('') : empty(onlyStars ? '즐겨찾기한 경험이 없어요' : '아직 시작한 프로그램이 없어요', onlyStars ? '타임라인의 별 버튼을 눌러 중요한 경험을 모아보세요.' : '신청 완료로 표시한 프로그램은 운영 시작일에 여기에 나타나요.')}</div>`;
  }
  function render() {
    $('#navigation').innerHTML = pages.map(([id, name]) => `<a href="#${id}" class="${id === page ? 'active' : ''}" ${id === page ? 'aria-current="page"' : ''}><span class="nav-icon">${icon(id)}</span>${name}</a>`).join('');
    const foundPage = pages.find(p => p[0] === page);
    const name = page === 'mypage' ? '마이페이지' : page === 'signup' ? '회원가입' : (foundPage ? foundPage[1] : '홈');
    $('#breadcrumb').textContent = name;
    document.title = `${name} · SU:ON`;
    const pageView = page === 'mypage' && window.SuonMyPage
      ? () => window.SuonMyPage.render({ state, attachments, render })
      : ({ home, programs: myPrograms, calendar, guides, roadmap, signup: signupPage }[page] || home);
    $('#main').innerHTML = (!storageOK ? '<div class="storage-warning" role="status">이 브라우저는 로컬 저장을 허용하지 않습니다. 변경 내용은 현재 실행 중에만 유지됩니다.</div>' : '') + (['programs', 'calendar', 'roadmap'].includes(page) ? catalogMessage() : '') + pageView();
    syncAuthUI();
  }
  function syncSidebar() { const open = $('#sidebar').classList.contains('open'); $('#sidebar').inert = window.matchMedia('(max-width:700px)').matches && !open; $('#menu-toggle').setAttribute('aria-expanded', String(open)); $('#menu-toggle').setAttribute('aria-label', open ? '메뉴 닫기' : '메뉴 열기'); }
  function navigate() {
    const next = location.hash.slice(1) || 'home';
    if (next === 'signup' && getAuth().token) {
      toast('이미 가입된 회원입니다.');
      location.hash = '#home';
      return;
    }
    page = pages.some(p => p[0] === next || next === 'mypage' || next === 'signup') ? next : 'home';
    closeModal(true); closeCareerPopover(); $('#sidebar').classList.remove('open'); syncSidebar(); render(); window.scrollTo(0, 0);
  }
  function openModal(kind, id, content, title) { closeCareerPopover(); lastFocus = document.activeElement; modal = { kind, id }; $('#dialog-content').innerHTML = `<div class="modal-header"><h2 id="modal-title">${title}</h2><button class="icon-button" data-action="close-modal" aria-label="닫기">×</button></div><div class="modal-content">${content}</div>`; $('#detail-dialog').setAttribute('aria-labelledby', 'modal-title'); if (!$('#detail-dialog').open) $('#detail-dialog').showModal(); }

  async function syncNoteToServer(programId, noteValue) {
    const token = getAuth().token;
    if (!token) return;
    try {
      await apiFetch(`/me/records/${Number(programId)}/note`, {
        method: 'PUT',
        body: JSON.stringify({ note: noteValue })
      });
    } catch (err) {
      toast(err.message);
    }
  }

  function saveDraft() {
    if (modal?.kind === 'record' && recordDirty) {
      const field = $('#record-note');
      if (field) {
        const progId = modal.id;
        const val = field.value;
        state.notes[progId] = val;
        save();
        recordDirty = false;
        syncNoteToServer(progId, val);
      }
    }
  }

  function closeModal(force = false) { if (!$('#detail-dialog').open) return; if ($('#poster-dialog').open) $('#poster-dialog').close(); saveDraft(); $('#detail-dialog').close(); modal = null; if (!force) { render(); lastFocus?.isConnected && lastFocus.focus(); } }
  const detailRequests = new Map();
  function publicLink(url, label) {
    try {
      const link = new URL(url);
      if (!['https:', 'http:'].includes(link.protocol) || link.username || link.password) return '';
      return `<a class="program-source-link" href="${esc(link.href)}" target="_blank" rel="noopener noreferrer">${esc(label)} ↗</a>`;
    } catch { return ''; }
  }
  function detailFields(p, d) {
    const f = d?.source_fields || {}, states = d?.field_states || {}, courses = d?.courses || [];
    const canvas = p.site === 'Canvas 비교과 과정', career = p.site === '취창업지원처';
    const list = items => items?.length ? '<ul>' + items.map(item => '<li>' + esc(item) + '</li>').join('') + '</ul>' : '';
    const valid = value => value != null && String(value).trim() !== '' && !/^(미확인|확인 필요|미정|-)$/.test(String(value).trim());
    const plain = value => valid(value) ? esc(value) : '';
    const hidden = new Set(['SOURCE_ABSENT', 'NOT_APPLICABLE', 'REDUNDANT']);
    const warning = key => {
      const state = states[key];
      const parts = state?.claims?.map(x => x.label + ' · ' + x.text) || [];
      return '<span class="detail-review">확인 필요 · 원본 공지를 확인하세요.</span>' + list(parts);
    };
    const line = (label, value, key, important = false) => {
      const status = states[key]?.status;
      if (hidden.has(status)) return '';
      if (!important && ['UNDETERMINED', 'COLLECTION_FAILURE', 'ANALYSIS_FAILURE', 'VALIDATION_FAILURE'].includes(status)) return '';
      if (d && (status === 'CONFLICT' || important && (!value || ['COLLECTION_FAILURE', 'ANALYSIS_FAILURE', 'VALIDATION_FAILURE'].includes(status)))) value = warning(key);
      return value ? '<dt>' + esc(label) + '</dt><dd>' + value + '</dd>' : '';
    };
    const kst = new Intl.DateTimeFormat('sv-SE', { timeZone: 'Asia/Seoul', year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' });
    const dateText = value => {
      if (!value) return '';
      if (!(/[zZ]$|[+-]\d\d:\d\d$/.test(value))) return value.replace('T', ' ').slice(0, 16);
      const date = new Date(value);
      return Number.isNaN(date.getTime()) ? '' : kst.format(date).slice(0, 16);
    };
    const period = (start, end) => {
      const a = dateText(start), b = dateText(end);
      return a && b ? (a === b ? a : a + ' – ' + b) : a ? '시작 ' + a : b ? '마감 ' + b : '';
    };
    const combine = (date, time) => date && time ? date + ' ' + time.slice(0, 5) : date;
    const application = canvas && (f.application_start || f.application_end) ? period(f.application_start, f.application_end) :
      period(combine(p.recruitStart, d?.apply_start_time), combine(p.deadline, d?.apply_end_time));
    const learning = canvas && (f.learning_start || f.learning_end) ? period(f.learning_start, f.learning_end) : period(p.start, p.end);
    const scheduleLabels = {
      program_start: '개강·활동 시작', program_session: '운영 회차', education: '교육 일정', apply_session: '회차별 신청',
      orientation: '오리엔테이션', interview: '면접', result: '결과 발표', document: '제출 마감', deliverable: '결과물 제출',
      presentation: '발표', award: '시상', round: '대회 일정', event: '행사 일정'
    };
    const schedules = [...new Set((d?.schedule_details || []).filter(item => !courses.some(course => {
      const applying = item.kind === 'apply_session', educating = item.kind === 'education';
      if (!applying && !educating) return false;
      const prefix = applying ? 'application' : 'education';
      return item.start && item.start === course[prefix + '_start']?.slice(0, 10)
        && item.end === course[prefix + '_end']?.slice(0, 10);
    })).map(item => [scheduleLabels[item.kind] || '세부 일정', item.session,
    period(combine(item.start, item.start_time), combine(item.end, item.end_time))].filter(Boolean).join(' · ')))];
    const benefits = d?.benefit_details?.length ? d.benefit_details.map(({ text, condition }) =>
      condition && !text.replace(/\s/g, '').includes(condition.replace(/\s/g, '')) ? text + ' (적용 조건: ' + condition + ')' : text) : d?.benefits;
    const files = (d?.attachments || []).map(item => '<li>' + (publicLink(item.url, item.filename) || esc(item.filename) + ' · 원본 공지에서 확인') + '</li>');
    const institution = f.provider && f.provider === d?.organizer ? '' : plain(d?.organizer);
    const method = plain(d?.application_method || f.application_method) || publicLink(p.applicationUrl, '신청 페이지');
    const teamRequirement = /겨울\s*방학.*AI.*스타트업.*참가자\s*모집/i.test(p.title)
      && /^[O0]7H\s*팀\s*\),\s*개인 신청 가능$/i.test(d?.team_requirement?.trim())
      ? '팀, 개인 신청 가능' : d?.team_requirement;
    const info = [
      line(canvas ? '신청 기간' : '모집 기간', p.recruitmentPeriodConflict ? warning('application_period') : plain(application), 'application_period', true),
      line(canvas ? '학습 기간' : '활동 기간', plain(learning), 'learning_period', canvas || Boolean(learning)),
      line('세부 일정', list(schedules)), line('지원 대상', plain(p.target || f.target), 'target', true),
      line('지원 가능 학년', plain(d?.grade_requirement) === plain(p.target) ? '' : plain(d?.grade_requirement)),
      line('지원 가능 전공', plain(d?.department_requirement)), line('지원 제외 대상', plain(f.excluded_audience)),
      line('필수 지원조건', list(d?.requirements), 'requirements'), line('우대조건', list(d?.preferred_qualifications)),
      line('팀 구성', plain(teamRequirement)), line('선발 방식', plain(f.selection_method)),
      canvas ? line('제공 기관', plain(f.provider)) + line('강좌 유형', plain(f.course_type)) +
        line('신청 인원', plain(f.enrolled_count != null ? f.enrolled_count + '명 승인' + (f.pending_count > 0 ? ' · 대기 ' + f.pending_count + '명' : '') : null)) +
        line('모집 정원', plain(f.unlimited === 1 ? '무제한' : f.enrollment_limit != null ? f.enrollment_limit + '명' : null)) +
        line('이수증', plain(f.certificate === 1 ? '제공' : f.certificate === 0 ? '미제공' : null)) :
        line('모집 인원', plain(p.capacity), 'capacity') + line('프로그램 유형', plain(f.program_type)),
      line('운영 기관', institution), line('운영 장소 및 방식', plain([p.location || f.location, f.delivery_mode].filter(valid).join(' · ')), 'location'),
      line('참가 비용', plain(d?.cost)), line('참가 혜택', list(benefits), 'benefits'),
      line('신청 방법', method, 'application_method', true), d?.application_method ? line('신청 링크', publicLink(p.applicationUrl, '신청 페이지')) : '',
      line('주역량', plain(f.primary_competency)), line('부역량', plain(f.secondary_competency)), line('수료 조건', plain(f.completion_requirements)),
      line('준비물', plain(f.materials)), line('주의사항', plain(f.cautions)),
      line('문의처', plain(d?.contact)), line('첨부파일', files.length ? '<ul>' + files.join('') + '</ul>' : '')
    ].join('');
    const classes = career && courses.length ? '<div class="program-detail-courses"><h5>개별 신청 교육 과정</h5>' + courses.map(c => {
      const rows = [
        line('신청 기간', plain(period(c.application_start, c.application_end))), line('교육 기간', plain(period(c.education_start, c.education_end))),
        line('교육 시간', plain(c.education_time)), line('총 교육 시간', plain(c.total_education_hours != null ? c.total_education_hours + '시간' : null)),
        line('신청 인원', plain(c.applied_count != null ? c.applied_count + '명' : null)), line('정원', plain(c.capacity > 0 ? c.capacity + '명' : null)),
        line('수집 당시 신청 상태', plain(c.application_available === 1 ? '신청 가능' : c.application_available === 0 ? '신청 마감' : null)),
        line('장소', plain(c.location)), line('운영 방식', plain(c.delivery_mode)), line('교육 내용', plain(c.content))
      ].join('');
      return '<div class="program-detail-course"><h6>' + esc(c.title) + '</h6><dl class="detail-grid">' + rows + '</dl></div>';
    }).join('') + '</div>' : '';
    const intro = valid(f.introduction) && f.introduction.replace(/\s/g, '') !== p.description.replace(/\s/g, '') ?
      '<details class="program-source-intro"><summary>강좌 소개</summary><p>' + esc(f.introduction) + '</p></details>' : '';
    return (info ? '<dl class="detail-grid program-detail-grid">' + info + '</dl>' : '') + classes + intro;
  }

  function detailContent(p, d, feedback = '') {
    const posterFigure = (url, alt) => {
      const safe = publicLink(url, '포스터');
      const inline = /^data:image\/(png|jpeg|gif|webp);base64,[a-z0-9+/]+={0,2}$/i.test(url);
      return safe || inline ? `<figure class="program-poster"><button type="button" data-action="zoom-poster"><img src="${esc(url)}" alt="${esc(alt)} 확대"></button></figure>` : '';
    };
    const detailPosters = (d?.detail_posters || []).map((url, index) => posterFigure(url, `${p.title} 상세 포스터 ${index + 1}`)).join('');
    const poster = posterFigure(p.posterUrl, `${p.title} 포스터`);
    return `<div class="program-mark ${p.color}" aria-hidden="true">${p.mark}</div>
   <div class="program-org">${esc(p.org)}</div><h3>${esc(p.title)}</h3>${tags(p.tags)}${deadline(p)}
   <section aria-label="핵심 요약" class="program-detail-summary"><h4>핵심 요약</h4>${p.description ? `<p>${esc(p.description)}</p>` : ''}</section>
   <section aria-label="포스터"><h4>포스터</h4>${poster}${detailPosters}${!poster && !detailPosters ? `<p>${d?.poster_collection_status === 'FAILED' ? '원본 포스터를 불러오지 못했습니다.' : d?.poster_collection_status === 'NO_POSTER' ? '원본 공지에 포스터가 없습니다.' : '등록된 포스터가 없습니다.'}</p>` : ''}</section>
   ${feedback}
   <section aria-label="상세 내용"><h4>상세 내용</h4>
   ${detailFields(p, d)}
   </section>
   <div class="modal-actions">${publicLink(p.link, '원본 공지 보기')}
   <button class="secondary-button" data-action="like" data-id="${p.id}" aria-pressed="${has('liked', p.id)}">${has('liked', p.id) ? '♥ 찜 해제' : '♡ 찜하기'}</button>
   <button class="primary-button" data-action="apply" data-id="${p.id}" aria-pressed="${has('applied', p.id)}">${has('applied', p.id) ? '신청 완료 표시 해제' : '신청 완료로 표시'}</button>
   ${isRoadmapAvailable(p) ? `<button class="secondary-button" data-action="record" data-id="${p.id}">나의 상세 기록 ↗</button>` : ''}</div>`;
  }
  async function detail(id) {
    const p = getProgram(id); if (!p) return;
    openModal('detail', p.id, detailContent(p, null, '<p role="status">상세 정보를 불러오는 중이에요.</p>'), '프로그램 상세');
    const opened = modal;
    if (!detailRequests.has(p.id)) {
      detailRequests.set(p.id, apiFetch(`/programs/${p.id}`, { cache: 'no-store' }).finally(() => detailRequests.delete(p.id)));
    }
    try {
      const data = await detailRequests.get(p.id);
      if (modal === opened) $('#dialog-content .modal-content').innerHTML = detailContent(D.mapProgram(data, p.orderIndex), data);
    } catch {
      if (modal === opened) $('#dialog-content .modal-content').innerHTML = detailContent(p, null,
        `<p role="status">상세 정보를 불러오지 못했어요. <button class="text-button" data-action="detail" data-id="${p.id}">다시 시도</button></p>`);
    }
  }
  function todoForm(id, date) { const t = state.todos.find(t => t.id === id); openModal('todo', id || null, `<form id="todo-form"><label class="form-label" for="todo-text">할 일</label><input class="form-input" id="todo-text" name="text" maxlength="180" required value="${esc(t?.text || '')}" placeholder="작은 목표를 적어보세요"><label class="form-label" for="todo-date">날짜</label><input class="form-input" type="date" id="todo-date" name="date" required value="${esc(t?.date || date || today)}"><p class="demo-notice">홈에는 오늘의 할 일이, 캘린더에는 선택한 월의 할 일이 함께 표시됩니다.</p><div class="modal-actions"><button type="button" class="secondary-button" data-action="close-modal">취소</button><button class="primary-button" type="submit">${t ? '변경 내용 저장' : '할 일 추가'}</button></div></form>`, t ? '할 일 수정' : '새로운 할 일'); setTimeout(() => $('#todo-text')?.focus(), 30); }

  function guideDetail(id) {
    const g = D.guides.find(g => g.id === id);
    if (!g) return;
    const detailMediaHtml = g.detailImage
      ? `<div style="margin:18px 0;text-align:center;"><img src="${esc(g.detailImage)}" alt="${esc(g.name)} 상세 가이드북" style="max-width:100%;border-radius:10px;border:1px solid #e5e9f0;"></div>`
      : `<div class="guide-placeholder">운영자가 등록한 가이드북 상세 이미지가 표시되는 영역입니다.</div>`;
    openModal('guide', id, `<div class="guide-modal-cover ${g.color}" ${g.image ? `style="background-image:url('${esc(g.image)}');background-size:cover;background-position:center;"` : ''}><small>MAJOR GUIDEBOOK</small><h3>${g.name}</h3>${g.image ? '' : `<span class="guide-illustration" aria-hidden="true">${guideIllustration(g)}</span>`}</div><h4>무엇을 배우나요?</h4><p>${g.subjects}</p><h4>어떤 진로로 이어질까요?</h4><p>${g.paths}</p><h4>이런 경험을 쌓아보세요</h4><ul class="modal-list"><li>전공의 기초를 프로젝트에 적용해 보기</li><li>관심 직무의 현직자와 만나 진로 탐색하기</li><li>협업 과정과 배운 점을 나만의 기록으로 남기기</li></ul>${detailMediaHtml}<button class="primary-button" data-action="guide-programs" data-id="${g.id}">추천 비교과 프로그램 찾기 ↗</button>`, '전공 가이드북');
  }

  async function downloadFile(id) {
    const file = attachments.find(f => f.id === id);
    if (!file) return toast('첨부파일을 찾을 수 없습니다.');
    try {
      const blob = file.blob || await apiFetch(`/me/records/files/${encodeURIComponent(id)}`, {}, 'blob');
      if (blob?.size !== file.size) return toast('파일 크기가 일치하지 않습니다. 원본을 확인해 주세요.');
      const link = document.createElement('a');
      link.download = file.name;
      const url = URL.createObjectURL(blob);
      link.href = url;
      // Keep the URL alive even if the record dialog closes immediately.
      setTimeout(() => URL.revokeObjectURL(url), 60000);
      link.click();
    } catch (err) {
      toast(err instanceof SyntaxError || err instanceof TypeError ? '파일을 내려받지 못했습니다. 서버 연결을 확인해 주세요.' : err.message);
    }
  }

  function fileRows(id) {
    return attachments.filter(f => f.programId === Number(id)).map(f => {
      return `<div class="file-row"><button type="button" class="file-name" data-action="download-file" data-id="${esc(f.id)}" aria-label="${esc(f.name)} 다운로드">↧ ${esc(f.name)}</button><span>${Math.max(1, Math.round(f.size / 1024))} KB</span><button data-action="delete-file" data-id="${esc(f.id)}" aria-label="${esc(f.name)} 삭제">삭제</button></div>`;
    }).join('') || '<span class="subtle">아직 첨부한 파일이 없어요.</span>';
  }

  function record(id) {
    const p = getProgram(id);
    if (!p || !isRoadmapAvailable(p)) return;
    saveDraft();
    recordDirty = false;

    const isServerLoggedIn = Boolean(getAuth().token);
    const storageNotice = isServerLoggedIn
      ? '로그인 상태이므로 경험 메모와 증빙 파일이 서버 데이터베이스에 안전하게 저장됩니다.'
      : (filePersistent ? '첨부파일은 이 브라우저의 IndexedDB에 보관됩니다.' : '이 환경에서는 파일 영구 저장이 지원되지 않습니다.');
    const subMeta = p.hasExactProgramPeriod ? `${esc(p.org)} · ${full(p.start)} 시작` : `${esc(p.org)} · 운영 일정 공지 확인`;
    openModal('record', p.id, `<div class="program-org">${subMeta}</div><h3>${esc(p.title)}</h3><div class="section-toolbar"><span class="status-pill">${status(p)}</span><button class="secondary-button ${has('stars', p.id) ? 'selected' : ''}" data-action="star" data-id="${p.id}" aria-pressed="${has('stars', p.id)}">${has('stars', p.id) ? '★ 즐겨찾기됨' : '☆ 즐겨찾기'}</button></div><label class="inline-check"><input type="checkbox" id="record-completed" data-id="${p.id}" ${has('completed', p.id) ? 'checked' : ''}>이 프로그램을 이수 완료로 표시</label><form id="note-form"><label class="form-label" for="record-note">나의 경험 메모</label><textarea class="form-input" id="record-note" maxlength="20000" placeholder="무엇을 배웠나요? 다음에는 어떤 도전을 하고 싶나요?">${esc(state.notes[p.id] || '')}</textarea><div style="margin-top:10px"><button class="primary-button" type="submit">메모 저장</button><span class="saved-indicator" id="note-indicator">닫을 때도 변경 내용을 저장합니다.</span></div></form><label class="form-label" for="record-files">경험을 증명하는 파일</label><div class="upload-area"><input type="file" id="record-files" multiple><p style="font-size:10px;margin-bottom:0">파일당 최대 10 MB · 전체 최대 40 MB</p></div><div class="file-list" id="record-file-list">${fileRows(p.id)}</div><p class="demo-notice" id="file-storage-note">${storageNotice}</p>`, '나의 상세 기록');
  }

  async function toggle(key, id) {
    id = Number(id);
    const endpointMap = { liked: 'like', applied: 'apply', completed: 'complete', stars: 'star' };
    const token = getAuth().token;
    if (token && endpointMap[key]) {
      try {
        const res = await apiFetch(`/me/programs/${id}/${endpointMap[key]}`, { method: 'POST' });
        const active = Boolean(res[key === 'stars' ? 'starred' : key]);
        state[key] = active ? [...new Set([...state[key], id])] : state[key].filter(x => x !== id);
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

  function refreshState() { const current = modal ? { ...modal } : null; saveDraft(); render(); if (current?.kind === 'detail') detail(current.id); if (current?.kind === 'record') record(current.id); }
  async function initFiles() {
    if (getAuth().token) return;
    try { if (!window.indexedDB) throw Error('unsupported'); fileDB = await new Promise((resolve, reject) => { const request = indexedDB.open('suon-local-files', 1); request.onupgradeneeded = () => request.result.createObjectStore('files', { keyPath: 'id' }); request.onsuccess = () => resolve(request.result); request.onerror = () => reject(request.error); request.onblocked = () => reject(Error('blocked')); }); attachments = await new Promise((resolve, reject) => { const req = fileDB.transaction('files').objectStore('files').getAll(); req.onsuccess = () => resolve(req.result); req.onerror = () => reject(req.error); }); filePersistent = true; fileDB.onversionchange = () => { fileDB.close(); filePersistent = false; }; } catch { filePersistent = false; } if (page === 'roadmap') render(); if (modal?.kind === 'record') { saveDraft(); record(modal.id); }
  }
  async function persistFile(file, remove = false) { if (!filePersistent) return false; return new Promise((resolve, reject) => { const tx = fileDB.transaction('files', 'readwrite'); const store = tx.objectStore('files'); remove ? store.delete(file.id) : store.put(file); tx.oncomplete = () => resolve(true); tx.onerror = () => reject(tx.error); tx.onabort = () => reject(tx.error); }); }

  async function uploadFiles(input) {
    const id = Number(modal?.id);
    if (modal?.kind !== 'record') return;
    const files = Array.from(input.files);
    if (!files.length) return;
    input.disabled = true;
    const token = getAuth().token;

    if (token) {
      let added = 0;
      for (const file of files) {
        if (file.size > 10 * 1024 * 1024) { toast(`${file.name}: 10 MB를 초과했습니다.`); continue; }
        const formData = new FormData();
        formData.append('file', file);
        try {
          const uploaded = await apiFetch(`/me/records/${id}/files`, { method: 'POST', body: formData });
          attachments.push(uploaded);
          added++;
        } catch (err) {
          toast(err.message);
        }
      }
      if (modal?.kind === 'record' && modal.id === id) { saveDraft(); record(id); } else { render(); }
      if (added) toast(`${added}개 파일이 서버에 업로드되었습니다.`);
      return;
    }

    let added = 0;
    for (const file of files) { if (file.size > 10 * 1024 * 1024) { toast(`${file.name}: 10 MB를 초과했습니다.`); continue; } if (attachments.reduce((n, f) => n + f.size, 0) + file.size > 40 * 1024 * 1024) { toast('전체 첨부 용량 40 MB를 초과했습니다.'); continue; } const item = { id: uid(), programId: id, name: file.name, size: file.size, type: file.type, blob: file }; try { await persistFile(item); } catch { filePersistent = false; toast('파일 저장 공간이 부족해 현재 창에서만 유지됩니다.'); } attachments.push(item); added++; } if (modal?.kind === 'record' && modal.id === id) { saveDraft(); record(id); } else render(); if (added) toast(`${added}개 파일 ${filePersistent ? '브라우저에 보관됨' : '이번 실행에 첨부됨'}`);
  }

  async function deleteFile(id) {
    const file = attachments.find(f => f.id === id);
    if (!file) return;
    const token = getAuth().token;

    if (token) {
      try {
        await apiFetch(`/me/records/files/${encodeURIComponent(id)}`, { method: 'DELETE' });
        attachments = attachments.filter(f => f.id !== id);
        if (modal?.kind === 'record') { saveDraft(); $('#record-file-list').innerHTML = fileRows(modal.id); }
        toast('서버에서 첨부파일을 삭제했습니다.');
      } catch (err) {
        toast(err.message);
      }
      return;
    }

    try { await persistFile(file, true); } catch { toast('파일 삭제를 저장하지 못했습니다. 다시 시도해 주세요.'); return; } attachments = attachments.filter(f => f.id !== id); if (modal?.kind === 'record') { saveDraft(); $('#record-file-list').innerHTML = fileRows(modal.id); } toast('첨부파일을 삭제했습니다.');
  }

  function help() { openModal('help', null, `<h3>반가워요, SU:ON입니다.</h3><p>비교과 탐색부터 성장 기록까지 직접 체험하는 캠퍼스 활동 플랫폼입니다.</p><ul class="modal-list"><li>찜·신청 표시: 홈, 나의 프로그램, 캘린더, 로드맵에 연동</li><li>로드맵: 신청 표시 + 운영 시작일이 지난 프로그램(일정 미확인 공지 포함)</li><li>회원가입 또는 로그인 후 마이페이지에서 학년·학과·목표 진로를 설정할 수 있습니다.</li></ul><button class="primary-button" data-action="close-modal">둘러보기 시작</button>`, '이용 안내'); }

  function majorSelectOptions(collegeId, search = '', selected = '') {
    const key = normalizeMajor(search);
    const options = majorOptions.filter(major => major.collegeId === collegeId &&
      majorKeys(major).some(name => normalizeMajor(name).includes(key)));
    return '<option value="">학과를 선택해 주세요</option>' + options.map(major =>
      `<option value="${esc(major.name)}" ${major.name === selected ? 'selected' : ''}>${esc(major.name)}</option>`).join('');
  }

  function openLoginModal() {
    const auth = getAuth();
    openModal('login', null, `
     ${!auth.token ? `
       <div style="display:flex;align-items:center;justify-content:space-between;gap:10px;padding:10px 12px;margin-bottom:14px;border-radius:10px;background:#f0f6ff;border:1px solid #bfdbfe;">
         <span style="font-size:13px;color:#1e3a8a;font-weight:600;">처음 오셨나요? 계정을 먼저 만들어 주세요.</span>
         <button type="button" class="primary-button" data-action="go-signup" style="padding:6px 12px;font-size:13px;white-space:nowrap;">회원가입 →</button>
       </div>
     ` : ''}
     <form id="login-form">
       <label class="form-label" for="login-student-id">학번</label>
       <input class="form-input" id="login-student-id" name="student_id" inputmode="numeric" pattern="[0-9]+" maxlength="15" required value="${esc(auth.studentId)}" placeholder="예: 202612345">
       <label class="form-label" for="login-password">비밀번호</label>
       <input class="form-input" type="password" id="login-password" name="password" required placeholder="비밀번호를 입력해 주세요">
       <p id="login-error" role="alert" hidden style="margin:8px 0 0;font-size:12px;font-weight:600;color:#dc2626;"></p>
       <div class="modal-actions">
      ${auth.token
        ? '<button type="button" class="secondary-button" data-action="major-settings">학과 설정</button><button type="button" class="secondary-button" data-action="logout">로그아웃</button>'
        : ''}
      <button class="primary-button" type="submit">로그인</button>
    </div>
  </form>
`, 'SU:ON 로그인');
    setTimeout(() => $('#login-student-id')?.focus(), 30);
  }

  document.addEventListener('click', async e => {
    const b = e.target.closest('[data-action]'); if (!b) return; const a = b.dataset.action, id = b.dataset.id;
    if (a === 'like' || a === 'apply') { const key = a === 'like' ? 'liked' : 'applied'; await toggle(key, id); refreshState(); toast(a === 'like' ? (has('liked', id) ? '찜한 프로그램에 추가했어요.' : '찜을 해제했어요.') : (has('applied', id) ? '신청 완료로 표시했어요. 실제 신청은 진행되지 않습니다.' : '신청 완료 표시를 해제했어요.')); }
    else if (a === 'open-link') { const p = getProgram(id); if (!p || !p.link) return; const copied = await copyText(p.title); toast(copied ? `제목을 복사했어요! 게시판 검색창에 붙여넣기(Ctrl+V) 하세요.` : '공지 페이지로 이동합니다.'); window.open(p.link, '_blank', 'noopener,noreferrer'); }
    else if (a === 'detail') detail(id);
    else if (a === 'program-page') {
      const nextPage = Number(b.dataset.page);
      if (b.disabled || nextPage === programPage) return;
      programPage = nextPage;
      const container = $('#program-results');
      container.innerHTML = results();
      $('#program-results-title').focus({ preventScroll: true });
      container.scrollIntoView({ block: 'start' });
    }
    else if (a === 'toggle-keywords') {
      showAllKeywords = !showAllKeywords;
      $('#keyword-controls').innerHTML = keywordUI();
    }
    else if (a === 'keyword') { const k = D.keywords[Number(b.dataset.index)]; selectedKeywords = selectedKeywords.includes(k) ? selectedKeywords.filter(t => t !== k) : [...selectedKeywords, k]; $('#keyword-controls').innerHTML = keywordUI(); resetProgramPage(); }
    else if (a === 'clear-keywords') { selectedKeywords = []; $('#keyword-controls').innerHTML = keywordUI(); resetProgramPage(); }
    else if (a === 'retry-programs') loadPrograms();
    else if (a === 'reset-search') { query = ''; selectedKeywords = []; orMode = false; stateFilter = ''; programPage = 1; render(); }
    else if (a === 'tab') { tab = b.dataset.tab; render(); }
    else if (a === 'mini-prev' || a === 'mini-next') { miniMonth = new Date(miniMonth.getFullYear(), miniMonth.getMonth() + (a === 'mini-prev' ? -1 : 1), 1); miniDay = iso(miniMonth); $('#mini-calendar').innerHTML = miniCalendar(); }
    else if (a === 'mini-day') { miniDay = b.dataset.date; miniMonth = new Date(parse(miniDay).getFullYear(), parse(miniDay).getMonth(), 1); $('#mini-calendar').innerHTML = miniCalendar(); }
    else if (a === 'calendar-prev' || a === 'calendar-next') { calendarMonth = new Date(calendarMonth.getFullYear(), calendarMonth.getMonth() + (a === 'calendar-prev' ? -1 : 1), 1); selectedDay = iso(calendarMonth); render(); }
    else if (a === 'calendar-today') { calendarMonth = new Date(parse(today).getFullYear(), parse(today).getMonth(), 1); selectedDay = today; render(); }
    else if (a === 'calendar-day' || a === 'date-todos') { selectedDay = b.dataset.date; calendarMonth = new Date(parse(selectedDay).getFullYear(), parse(selectedDay).getMonth(), 1); render(); if (a === 'date-todos') $('#month-todos').scrollIntoView({ block: 'nearest' }); }
    else if (a === 'go-calendar') { calendarMonth = new Date(miniMonth); selectedDay = miniDay; location.hash = 'calendar'; }
    else if (a === 'go-roadmap') location.hash = 'roadmap';
    else if (a === 'explore-programs') {
      const target = document.querySelector('#program-results');
      const title = document.querySelector('#program-results-title');

      target?.scrollIntoView({
        behavior: 'smooth',
        block: 'start'
      });

      title?.focus({ preventScroll: true });
    }
    else if (a === 'go-signup') { closeModal(true); location.hash = 'signup'; }
    else if (a === 'open-login') openLoginModal();
    else if (a === 'add-todo') todoForm(null, b.dataset.date);
    else if (a === 'edit-todo') todoForm(id);
    else if (a === 'delete-todo') {
      const token = getAuth().token;
      if (token) {
        try { await apiFetch(`/me/todos/${encodeURIComponent(id)}`, { method: 'DELETE' }); }
        catch (err) { toast(err.message); return; }
      }
      state.todos = state.todos.filter(t => t.id !== id);
      save(); render(); toast('할 일을 삭제했습니다.');
    }
    else if (a === 'close-modal') closeModal();
    else if (a === 'zoom-poster') {
      const dialog = $('#poster-dialog'), thumb = b.querySelector('img'), image = dialog.querySelector('img');
      if (thumb.naturalHeight) image.style.setProperty('--poster-ratio', thumb.naturalWidth / thumb.naturalHeight);
      image.src = thumb.currentSrc || thumb.src;
      image.alt = thumb.alt;
      if (!dialog.open) dialog.showModal();
    }
    else if (a === 'major-settings') openMajorModal();
    else if (a === 'more-guides') { allGuides = true; guideQuery = ''; render(); }
    else if (a === 'less-guides') { resetGuideScope(); render(); window.scrollTo(0, 0); }
    else if (a === 'guide') {
      const guide = D.guides.find(g => g.id === id);
      if (guide?.pageUrl) location.assign(guide.pageUrl);
      else guideDetail(id);
    }
    else if (a === 'guide-programs') { const g = D.guides.find(g => g.id === id); selectedKeywords = []; orMode = false; query = g.name; stateFilter = ''; programPage = 1; closeModal(true); location.hash = 'home'; if (page === 'home') render(); }
    else if (a === 'only-stars') { onlyStars = !onlyStars; render(); }
    else if (a === 'star') { saveDraft(); await toggle('stars', id); refreshState(); }
    else if (a === 'record') record(id);
    else if (a === 'download-file') await downloadFile(id);
    else if (a === 'delete-file') await deleteFile(id);
    else if (a === 'close-career-popover') closeCareerPopover();
    else if (a === 'logout') {
      clearAuth();
      state = clone(D.initialState);
      attachments = [];
      save();
      closeModal(true);
      location.hash = '#home';
      page = 'home';
      render();
      toast('로그아웃되어 홈 화면으로 돌아왔습니다.');
    }
  });

  function renderSignupMajorDropdown(keyword = '') {
    const input = document.getElementById('signup-major');
    const box = document.getElementById('signup-major-dropdown');
    if (!input || !box) return;

    const majors = window.SuonMyPage?.SUWON_MAJORS || ['컴퓨터공학과', '경영학과', '간호학과', '자유전공학부'];
    const q = keyword.trim().toLowerCase();
    const filtered = q ? majors.filter(m => m.toLowerCase().includes(q)) : majors;

    if (filtered.length === 0) {
      box.innerHTML = `<div style="padding:10px 12px;font-size:13px;color:#64748b;">일치하는 학과가 없습니다. 직접 입력해 주세요.</div>`;
    } else {
      box.innerHTML = filtered.map(m => `
      <button type="button" data-signup-major-item="${esc(m)}" style="display:block;width:100%;text-align:left;padding:9px 12px;border:0;background:transparent;font-size:14px;color:#0f172a;cursor:pointer;">
        ${esc(m)}
      </button>
    `).join('');
    }
    box.hidden = false;
  }

  document.addEventListener('focusin', e => {
    if (e.target && e.target.id === 'signup-major') {
      renderSignupMajorDropdown(e.target.value);
    }
  });

  document.addEventListener('input', e => {
    if (e.target && e.target.id === 'signup-major') {
      renderSignupMajorDropdown(e.target.value);
    }
  });

  document.addEventListener('click', e => {
    const item = e.target.closest('[data-signup-major-item]');
    if (item) {
      const input = document.getElementById('signup-major');
      const box = document.getElementById('signup-major-dropdown');
      if (input) input.value = item.getAttribute('data-signup-major-item') || '';
      if (box) box.hidden = true;
      return;
    }
    if (!e.target.closest('#signup-major') && !e.target.closest('#signup-major-dropdown')) {
      const box = document.getElementById('signup-major-dropdown');
      if (box) box.hidden = true;
    }
  });

  document.addEventListener('submit', async e => {
    const form = e.target; if (form.id === 'search-form') { e.preventDefault(); query = $('#program-search').value; resetProgramPage(); }
    else if (form.id === 'guide-search-form') { e.preventDefault(); guideQuery = $('#guide-search').value; $('#guide-results').innerHTML = guideCards(); }
    else if (form.id === 'todo-form') {
      e.preventDefault();
      const text = $('#todo-text').value.trim(), date = $('#todo-date').value;
      if (!text) { $('#todo-text').setCustomValidity('할 일을 입력해 주세요.'); $('#todo-text').reportValidity(); return; }
      if (!/^\d{4}-\d{2}-\d{2}$/.test(date)) return;

      const token = getAuth().token;
      if (token) {
        try {
          if (modal.id) {
            const updated = await apiFetch(`/me/todos/${encodeURIComponent(modal.id)}`, {
              method: 'PATCH', body: JSON.stringify({ text, date })
            });
            const idx = state.todos.findIndex(t => t.id === modal.id);
            if (idx !== -1) state.todos[idx] = updated;
          } else {
            const created = await apiFetch('/me/todos', { method: 'POST', body: JSON.stringify({ text, date }) });
            state.todos.push(created);
          }
          save(); closeModal(); if (page === 'home' || page === 'calendar') render(); toast('할 일을 저장했습니다.');
          return;
        } catch (err) { toast(err.message); return; }
      }

      const existing = state.todos.find(t => t.id === modal.id);
      if (existing) { existing.text = text; existing.date = date; } else state.todos.push({ id: uid(), text, date, done: false });
      save(); closeModal(); if (page === 'home' || page === 'calendar') render(); toast('할 일을 저장했습니다.');
    }
    else if (form.id === 'note-form') {
      e.preventDefault();
      const noteVal = $('#record-note').value;
      const progId = modal.id;
      const token = getAuth().token;
      if (token) {
        try {
          await apiFetch(`/me/records/${Number(progId)}/note`, { method: 'PUT', body: JSON.stringify({ note: noteVal }) });
          state.notes[progId] = noteVal; save(); recordDirty = false;
          $('#note-indicator').textContent = '서버에 저장했어요.';
          toast('메모를 서버에 저장했습니다.'); return;
        } catch (err) { toast(err.message); return; }
      }
      state.notes[progId] = noteVal; save(); recordDirty = false; $('#note-indicator').textContent = storageOK ? '이 브라우저에 저장했어요.' : '이번 실행 중에만 보관됩니다.'; toast('메모를 저장했습니다.');
    }
    else if (form.id === 'career-popover-form') {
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

      try { localStorage.setItem(CAREER_KEY, career); } catch { }
      syncAuthUI();
      closeCareerPopover();
      toast(`희망 직업이 '${career}'(으)로 저장되었습니다.`);
    }
    else if (form.id === 'major-form') {
      e.preventDefault();
      const major = $('#major-choice').value;
      const { token } = getAuth();
      const collegeId = $('#major-college').value;
      const submit = form.querySelector('[type=submit]');
      if (!token || submit.disabled || !majorOptions.some(item => item.name === major && item.collegeId === collegeId)) return;
      const error = form.querySelector('#major-error');
      error.hidden = true; submit.disabled = true;
      try {
        const user = await apiFetch('/users/me/profile', { method: 'PATCH', body: JSON.stringify({ major }) });
        if (getAuth().token !== token) return;
        storeMajor(user.major);
        window.SuonAuth?.saveProfileMeta?.({ grade: getAuth().grade || '선택 안됨', major: user.major || major });
        resetGuideScope();
        const modalWasOpen = form.isConnected && $('#detail-dialog').open;
        if (modalWasOpen) closeModal(true);
        render();
        if (modalWasOpen) $('#main [data-action="major-settings"]')?.focus();
        toast('소속 학과를 저장했습니다.');
      } catch (err) {
        if (form.isConnected && $('#detail-dialog').open) { error.textContent = err.message; error.hidden = false; }
        else toast(err.message);
      }
      finally { submit.disabled = false; }
    }
    else if (form.id === 'signup-form') {
      e.preventDefault();
      const errorEl = $('#signup-error');
      if (errorEl) { errorEl.hidden = true; errorEl.textContent = ''; }
      if (getAuth().token) {
        toast('이미 가입된 회원입니다.');
        location.hash = '#home';
        return;
      }
      const studentId = $('#signup-student-id').value.trim();
      const password = $('#signup-password').value;
      const displayName = $('#signup-name').value.trim();
      const grade = $('#signup-grade').value || '선택 안됨';
      const major = $('#signup-major').value.trim() || '선택 안됨';
      const career = $('#signup-career').value.trim() || '선택 안됨';

      const submitBtn = form.querySelector('[type="submit"]');
      if (submitBtn) submitBtn.disabled = true;

      try {
        const res = await fetch(`${API_BASE}/auth/register`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            student_id: studentId,
            password,
            name: displayName
          })
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || '회원가입에 실패했습니다.');

        sessionStorage.setItem('suon_token', data.access_token);
        sessionStorage.setItem('suon_student_id', data.user?.student_id || studentId);

        const profilePayload = {};
        if (displayName) profilePayload.name = displayName;
        if (grade !== '선택 안됨') profilePayload.grade = grade;
        if (major !== '선택 안됨') profilePayload.major = major;
        if (career !== '선택 안됨') profilePayload.career = career;

        let finalName = data.user?.name || displayName || '사용자';
        let finalMajor = data.user?.major || major;
        let finalGrade = data.user?.grade || grade;
        let finalCareer = data.user?.career || career;

        if (Object.keys(profilePayload).length > 0) {
          try {
            const profRes = await fetch(`${API_BASE}/users/me/profile`, {
              method: 'PATCH',
              headers: {
                'Content-Type': 'application/json',
                'Authorization': `Bearer ${data.access_token}`
              },
              body: JSON.stringify(profilePayload)
            });
            if (profRes.ok) {
              const updatedUser = await profRes.json();
              finalName = updatedUser.name || finalName;
              finalMajor = updatedUser.major || finalMajor;
              finalGrade = updatedUser.grade || finalGrade;
              finalCareer = updatedUser.career || finalCareer;
            }
          } catch { }
        }

        window.SuonAuth?.saveProfileMeta?.({ grade: finalGrade, major: finalMajor });
        sessionStorage.setItem('suon_display_name', finalName);
        sessionStorage.setItem('suon_grade', finalGrade);
        sessionStorage.setItem('suon_career', finalCareer);
        storeMajor(finalMajor);
        resetGuideScope();
        location.hash = '#home';
        page = 'home';
        render();
        await loadRemoteUserData();
        toast(`${finalName}님, 회원가입이 완료되었습니다!`);
      } catch (err) {
        const msg = err.message || '회원가입 처리 중 오류가 발생했습니다.';
        if (errorEl) { errorEl.textContent = msg; errorEl.hidden = false; }
        toast(msg);
      } finally {
        if (submitBtn) submitBtn.disabled = false;
      }
    }
    else if (form.id === 'login-form') {
      e.preventDefault();
      const studentId = $('#login-student-id').value.trim();
      const password = $('#login-password').value;
      const errorEl = $('#login-error');
      if (errorEl) { errorEl.hidden = true; errorEl.textContent = ''; }

      const submitBtn = form.querySelector('[type="submit"]');
      if (submitBtn) submitBtn.disabled = true;

      try {
        const res = await fetch(`${API_BASE}/auth/login`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            student_id: studentId,
            password
          })
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || '비밀번호를 다시 입력해주세요.');

        const savedMeta = window.SuonAuth?.getProfileMeta?.() || {};
        const grade = data.user?.grade || savedMeta.grade || '선택 안됨';
        const major = data.user?.major || savedMeta.major || '선택 안됨';
        const career = data.user?.career || '선택 안됨';
        const finalName = data.user?.name || sessionStorage.getItem('suon_display_name') || '사용자';

        window.SuonAuth?.saveProfileMeta?.({ grade, major });
        sessionStorage.setItem('suon_token', data.access_token);
        sessionStorage.setItem('suon_student_id', data.user?.student_id || studentId);
        sessionStorage.setItem('suon_display_name', finalName);
        sessionStorage.setItem('suon_grade', grade);
        sessionStorage.setItem('suon_career', career);
        storeMajor(major);
        resetGuideScope();
        render();
        await loadRemoteUserData();
        closeModal(true);
        toast(`${finalName}님 환영합니다!`);
      } catch (err) {
        const msg = err.message || '비밀번호를 다시 입력해주세요.';
        if (errorEl) { errorEl.textContent = msg; errorEl.hidden = false; }
        toast(msg);
      } finally {
        if (submitBtn) submitBtn.disabled = false;
      }
    }
  });

  document.addEventListener('input', e => { if (e.target.id === 'program-search') { query = e.target.value; resetProgramPage(); } else if (e.target.id === 'major-search') { const select = $('#major-choice'); select.innerHTML = majorSelectOptions($('#major-college').value, e.target.value, select.value); } else if (e.target.id === 'guide-search') { guideQuery = e.target.value; $('#guide-results').innerHTML = guideCards(); } else if (e.target.id === 'record-note') { recordDirty = true; $('#note-indicator').textContent = '아직 저장하지 않은 변경 내용'; } else if (e.target.id === 'todo-text') e.target.setCustomValidity(''); else if (e.target.id === 'login-student-id' || e.target.id === 'login-password') { const err = $('#login-error'); if (err) { err.hidden = true; err.textContent = ''; } } else if (e.target.closest('#signup-form')) { const err = $('#signup-error'); if (err) { err.hidden = true; err.textContent = ''; } } });
  document.addEventListener('change', async e => {
    const el = e.target; if (el.id === 'or-mode') { orMode = el.checked; $('#keyword-controls').innerHTML = keywordUI(); resetProgramPage(); }
    else if (el.id === 'recruit-filter') { stateFilter = el.value; resetProgramPage(); }
    else if (el.id === 'sort') { sort = el.value; resetProgramPage(); }
    else if (el.id === 'major-college') {
      const search = $('#major-search'), select = $('#major-choice');
      search.value = ''; search.disabled = select.disabled = !el.value; select.innerHTML = majorSelectOptions(el.value);
    }
    else if (el.id === 'show-liked') { showLiked = el.checked; render(); }
    else if (el.dataset.todo) {
      const todoId = el.dataset.todo;
      const done = el.checked;
      const t = state.todos.find(t => t.id === todoId);
      if (!t) return;
      const token = getAuth().token;
      if (token) {
        try {
          const updated = await apiFetch(`/me/todos/${encodeURIComponent(todoId)}`, { method: 'PATCH', body: JSON.stringify({ done }) });
          t.done = updated.done; save(); render(); return;
        } catch (err) { el.checked = !done; toast(err.message); return; }
      }
      t.done = done; save(); render();
    }
    else if (el.id === 'record-completed') { saveDraft(); await toggle('completed', el.dataset.id); record(el.dataset.id); }
    else if (el.id === 'record-files') await uploadFiles(el);
  });
  $('#menu-toggle').addEventListener('click', () => { $('#sidebar').classList.toggle('open'); syncSidebar(); });
  window.matchMedia('(max-width:700px)').addEventListener('change', syncSidebar);
  document.addEventListener('click', e => {
    if (!e.target.closest('.career-box')) closeCareerPopover();
    if (!e.target.closest('.sidebar') && !e.target.closest('#menu-toggle')) { $('#sidebar').classList.remove('open'); syncSidebar(); }
  });
  document.addEventListener('keydown', e => {
    if (e.key === 'Escape') {
      if ($('#poster-dialog').open) return;
      if ($('#career-popover') && !$('#career-popover').hidden) { closeCareerPopover(); $('#sidebar-career')?.focus(); return; }
      if ($('#sidebar').classList.contains('open')) { $('#sidebar').classList.remove('open'); syncSidebar(); $('#menu-toggle').focus(); }
    }
  });
  $('#login-button')?.addEventListener('click', () => {
    if (getAuth().token) {
      clearAuth();
      state = clone(D.initialState);
      attachments = [];
      save();
      location.hash = '#home';
      page = 'home';
      render();
      toast('로그아웃되어 홈 화면으로 돌아왔습니다.');
    } else {
      openLoginModal();
    }
  });
  $('#help-button').addEventListener('click', help);
  $('#detail-dialog').addEventListener('cancel', e => { e.preventDefault(); closeModal(); });
  $('#poster-dialog').addEventListener('click', e => { if (e.target === e.currentTarget) e.currentTarget.close(); });
  $('#poster-dialog > img').addEventListener('load', e => { const img = e.currentTarget; img.style.setProperty('--poster-ratio', img.naturalWidth / img.naturalHeight); });
  $('#detail-dialog').addEventListener('click', e => { if (e.target === $('#detail-dialog')) { const r = e.target.getBoundingClientRect(); if (e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom) closeModal(); } });
  window.addEventListener('hashchange', navigate);
  window.addEventListener('pageshow', event => { if (event.persisted) { render(); refreshProfile().catch(err => toast(err.message)); } });
  window.addEventListener('beforeunload', saveDraft);
  document.addEventListener('visibilitychange', () => {
    if (document.hidden) saveDraft();
    else if (D.todayInSeoul() !== today || (recruitmentRefreshAt && Date.now() >= recruitmentRefreshAt)) refreshRecruitment();
  });
  $('#header-date').textContent = parse(today).toLocaleDateString('ko-KR', { year: 'numeric', month: 'long', day: 'numeric', weekday: 'short' });
  window.SuonMyPage?.bindEvents?.(() => ({ state, attachments, render }));
  navigate(); loadPrograms(); initFiles(); loadRemoteGuides(); loadRemoteUserData();
})();

