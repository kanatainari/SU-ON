(() => {
  'use strict';

  const PROFILE_KEY = 'suon.profile.meta';
  const REMINDER_KEY = 'suon.deadline.reminder';
  const CAREER_KEY = window.SuonAuth?.CAREER_KEY || 'suon.guest.career';
  const API_BASE = 'http://localhost:8000/api/v1';

  const SUWON_MAJORS = [
    // 컴퓨터 · AI데이터 · 정보보안 · 공학계열
    '컴퓨터공학과',
    '컴퓨터학과',
    '컴퓨터학부',
    '소프트웨어학과',
    'AI데이터과학부',
    '데이터과학과',
    '데이터과학부',
    '정보보안',
    '정보보안학과',
    '보안관리',
    '보안관리학과',
    '정보통신공학',
    '정보통신학과',
    '정보통신학부',
    '반도체공학과',
    '전자공학',
    '전자재료공학과',
    '전자재료공학부',
    '전기공학',
    '전기전자공학과',
    '전기전자공학부',
    '기계공학부',
    '기계공학과',
    '산업공학과',
    '산업 및 기계공학부',
    '화학공학',
    '화학공학과',
    '신소재공학',
    '신소재공학과',
    '화학공학·신소재공학부',
    '건축학',
    '건축학과',
    '도시부동산학',
    '도시부동산학과',
    '건축도시부동산학부',
    '건설환경공학',
    '건설환경공학과',
    '환경에너지공학',
    '에너지공학과',
    '건설환경에너지공학부',
    '바이오공학과',
    '바이오화학산업학부',

    // 경상 · 호텔관광계열
    '경영',
    '경영학과',
    '경영학부',
    '경제금융',
    '경제학과',
    '경제학부',
    '글로벌비즈니스',
    '회계',
    '호텔관광외식',
    '호텔관광학과',
    '호텔관광학부',

    // 인문 · 외국어 · 법정 · 미디어 · 소방 · 헤리티지
    '한국언어문화',
    '국어국문학과',
    '사학과',
    '철학과',
    '인문학부',
    '영미언어문화',
    '영어영문학과',
    '일본언어문화',
    '일어일문학과',
    '중국언어문화',
    '중어중문학과',
    '러시아언어문화',
    '러시아어문학과',
    '프랑스어문학과',
    '외국어학부',
    '법학',
    '법학과',
    '행정학',
    '행정학과',
    '법·행정학부',
    '미디어커뮤니케이션',
    '미디어커뮤니케이션학과',
    '디지털헤리티지',
    '소방행정',
    '소방행정학과',

    // 건강과학 · 생활과학 · 체육
    '간호학과',
    '아동가족복지학과',
    '의류학과',
    '식품영양학과',
    '스포츠과학부',

    // 디자인 · 조형예술 · 음악 · 문화예술 · 자유전공
    '커뮤니케이션디자인과',
    '패션디자인과',
    '공예디자인과',
    '디자인학부',
    '조형예술학과',
    '조형예술학부',
    '아트앤테크놀로지작곡과',
    '성악과',
    '피아노과',
    '관현악과',
    '국악과',
    '문화예술학부',
    '자유전공학부'
  ];

  const MAJOR_CAREERS = {
    '컴퓨터': ['프론트엔드 개발자', '백엔드 개발자', 'AI · 데이터 엔지니어', '정보보안 전문가', 'PM / 서비스 기획자'],
    '소프트웨어': ['웹/앱 개발자', '클라우드 엔지니어', '데이터 사이언티스트', 'QA · 테스트 엔지니어', 'AI 서비스 개발자'],
    '데이터': ['데이터 분석가', '데이터 사이언티스트', 'AI · 머신러닝 엔지니어', 'BI · 데이터 시각화 전문가', '프로덕트 애널리스트'],
    '정보보안': ['모의해킹 · 취약점 분석가', '정보보안 컨설턴트', '보안 관제(SOC) 엔지니어', '클라우드 보안 전문가', '침해사고 대응(CERT) 분석가'],
    '보안관리': ['정보보호 관리체계(ISMS) 심사원', '기업 보안 · 리스크 매니저', '개인정보보호(DPO) 담당자', '보안 정책 · 컴플라이언스 기획자', '융합보안 매니저'],
    '정보통신': ['네트워크 엔지니어', '클라우드 인프라 엔지니어', '임베디드 · IoT 개발자', '통신 시스템 엔지니어', '보안 관제 전문가'],
    '반도체': ['반도체 공정 엔지니어', '반도체 소자 · 설계 연구원', '반도체 장비 · 설비 엔지니어', '품질관리(QA) 엔지니어', '소재 · R&D 엔지니어'],
    '전자': ['반도체 공정 · 설계 엔지니어', '하드웨어 개발자', '디스플레이 · 소자 연구원', '임베디드 시스템 개발자', '품질관리(QA) 엔지니어'],
    '전기': ['전력 시스템 엔지니어', '자동화 · 제어 엔지니어', '반도체 장비 엔지니어', '신재생에너지 엔지니어', '설비 기술자'],
    '기계': ['기계 설계 엔지니어', '생산 · 공정 관리(SCM)', '로봇 · 모빌리티 엔지니어', '품질경영 전문가', '설비 · 플랜트 엔지니어'],
    '산업': ['생산 · 공정 관리(SCM)', '품질경영 · 데이터 분석가', '물류 · 오퍼레이션 매니저', '서비스 · 프로세스 기획자', '제조 시스템 엔지니어'],
    '화학': ['배터리 · 이차전지 연구원', '화학 공정 엔지니어', '신소재 · 고분자 개발자', '품질 분석 연구원', '환경 · 안전 관리자'],
    '신소재': ['반도체 · 디스플레이 소재 연구원', '배터리 소재 개발자', '품질 분석 엔지니어', '공정 기술 엔지니어', 'R&D 연구원'],
    '건축': ['건축 설계사', '도시계획 · 부동산 개발 기획', '건설사업관리(CM)', '공간 · 인테리어 디자이너', '스마트시티 기획자'],
    '도시': ['도시계획 · 개발 기획자', '부동산 자산운용 · 애널리스트', '스마트시티 기획자', '공공기관 도시개발직', '공간 데이터 분석가'],
    '건설': ['토목 · 구조 엔지니어', '환경 플랜트 엔지니어', '신재생에너지 컨설턴트', '안전 · 방재 전문가', '공공기관 기술직'],
    '환경에너지': ['신재생에너지 · 탄소중립 엔지니어', '환경 영향평가 · 컨설턴트', '수처리 · 대기환경 엔지니어', 'ESG · 환경안전 매니저', '공공기관 환경기술직'],
    '바이오': ['바이오 의약품 연구원', '화장품 · 헬스케어 R&D', '품질보증(QA/QC) 전문가', '임상시험 모니터요원(CRA)', '바이오 공정 개발자'],
    '경영': ['브랜드 · 마케팅 매니저', '경영기획 · 사업전략', '재무 · 회계 분석가', '인사(HR) · 조직문화', '창업 · 사업개발(BD)'],
    '경제금융': ['금융 · 자산운용 애널리스트', '은행 · 증권 · 핀테크 기획자', '경제 · 산업 리서치 연구원', '재무 · 리스크 관리 담당자', '금융공기업 · 공공기관'],
    '글로벌비즈니스': ['해외영업 · 글로벌 BD 매니저', '수출입 · 무역 · 물류 매니저', '글로벌 브랜드 마케터', '외국계 기업 운영 매니저', '크로스보더 이커머스 기획자'],
    '회계': ['재무 · 관리회계 담당자', '세무 · 회계 전문가', '내부회계 · 감사 담당자', '경영기획 · 재무분석가', '공공기관 · 금융권 회계직'],
    '호텔관광외식': ['호텔 · 리조트 매니저', '관광 · MICE 콘텐츠 기획자', '외식 · F&B 브랜드 기획자', '항공 · 여행 서비스 매니저', '문화관광 마케터'],
    '인문': ['콘텐츠 에디터 · 작가', '문화기획 · 큐레이터', '출판 · 아카이브 매니저', '기업 홍보 · 커뮤니케이션', '교육 · 연구원'],
    '언어문화': ['콘텐츠 에디터 · 로컬라이제이션', '글로벌 마케팅 · 커뮤니케이션', '교육 · 한국어/외국어 콘텐츠 기획', '문화기획 · 큐레이터', '기업 홍보 · 글로벌 운영'],
    '법': ['공무원 · 공공기관 행정직', '기업 법무 · 컴플라이언스', '노무 · 인사 관리 전문가', '정책 · 입법 보좌 연구원', '로컬 행정 · 기획자'],
    '행정': ['공무원 · 공공기관 행정직', '정책 기획 · 연구원', '기업 대관 · ESG 담당자', '인사 · 총무 관리자', '비영리 · 공공 프로젝트 매니저'],
    '미디어': ['방송 · 영상 PD', '디지털 콘텐츠 마케터', 'PR · 브랜드 커뮤니케이터', '미디어 데이터 분석가', '크리에이터 · 에디터'],
    '디지털헤리티지': ['디지털 아카이브 · 문화유산 기획자', '3D · VR/AR 문화콘텐츠 제작자', '박물관 · 전시 에듀케이터', '문화콘텐츠 기획 · 프로듀서', '디지털 큐레이터'],
    '소방': ['소방공무원 · 재난안전관리자', '산업안전 보건 관리자', '방재 · 안전 컨설턴트', '공공 안전 연구원', '위험물 안전 관리자'],
    '간호': ['임상 간호사', '보건교사 · 보건직 공무원', '전문간호사 · 연구간호사', '의료 품질(QI) 관리자', '헬스케어 서비스 기획자'],
    '아동': ['보육 · 아동상담 전문가', '사회복지사 · 가족상담사', '교육 콘텐츠 기획자', '공공 복지 행정직', '청소년 지도사'],
    '의류': ['패션 MD · 바이어', '패션 디자이너', 'VMD · 브랜드 비주얼 기획', '텍스타일 · 소재 기획자', '패션 이커머스 마케터'],
    '식품': ['임상 영양사', '식품 R&D · 제품 개발자', '식품 위생 · 품질관리(HACCP)', '헬스케어 · 웰니스 기획자', '급식 · 외식 브랜드 매니저'],
    '스포츠': ['스포츠 마케터 · 에이전트', '건강운동관리사 · 트레이너', '스포츠 재활 전문가', '생활체육 지도자', '스포츠 이벤트 기획자'],
    '디자인': ['UI/UX 디자이너', '프로덕트 디자이너', '브랜드 · 그래픽 디자이너', '패션 · 공예 디자이너', '모션 · 인터랙션 디자이너'],
    '조형': ['시각 예술가 · 작가', '전시 기획 · 큐레이터', '아트 디렉터', '공간 · 조형 디자이너', '문화예술 교육가'],
    '음악': ['사운드 디자이너 · 음악 프로듀서', '공연 기획 · 무대 연출', '영상 · 게임 오디오 디렉터', '음악 교육자', '문화예술 콘텐츠 매니저'],
    '작곡': ['사운드 디자이너 · 음악 프로듀서', '영상 · 게임 오디오 디렉터', '공연 기획 · 무대 연출', '음악 콘텐츠 크리에이터', '음악 교육자'],
    '성악': ['성악가 · 연주자', '공연 기획 · 무대 연출', '음악 교육자', '문화예술 콘텐츠 기획자', '예술경영 전문가'],
    '피아노': ['피아니스트 · 연주자', '반주자 · 앙상블 연주자', '음악 교육자', '공연 기획 · 무대 연출', '문화예술 콘텐츠 기획자'],
    '관현악': ['오케스트라 · 앙상블 연주자', '공연 기획 · 무대 연출', '음악 교육자', '문화예술 콘텐츠 기획자', '예술경영 전문가'],
    '국악': ['국악 연주자 · 작편곡가', '전통예술 공연 기획자', '문화예술 교육자', '미디어 · 게임 사운드 제작', '문화예술 행정 · 기획자'],
    '문화예술': ['공연 · 축제 기획자', '문화예술 행정 · 프로듀서', '엔터테인먼트 A&R · 매니저', '스토리텔링 · 콘텐츠 기획자', '예술경영 전문가'],
    '자유전공': ['서비스 · 프로덕트 기획자(PM)', '데이터 분석가', '디지털 마케터', '프로젝트 매니저', '융합형 창업 · 기획자']
  };

  const DEFAULT_CAREERS = ['데이터 분석가', '서비스 · 기획 매니저', '디지털 마케터', '콘텐츠 · 리서치 담당자', '프로젝트 매니저'];

  function getProfileMeta() {
    try {
      const raw = JSON.parse(localStorage.getItem(PROFILE_KEY) || 'null');
      return {
        grade: raw?.grade || '3학년',
        major: raw?.major || '컴퓨터공학과'
      };
    } catch {
      return { grade: '3학년', major: '컴퓨터공학과' };
    }
  }

  function saveProfileMeta(meta) {
    try {
      localStorage.setItem(PROFILE_KEY, JSON.stringify(meta));
    } catch {}
  }

  function isReminderEnabled() {
    try {
      const raw = localStorage.getItem(REMINDER_KEY);
      return raw === null ? true : raw === 'true';
    } catch {
      return true;
    }
  }

  function setReminderEnabled(enabled) {
    try {
      localStorage.setItem(REMINDER_KEY, String(enabled));
    } catch {}
  }

  function esc(v) {
    return String(v ?? '').replace(/[&<>"']/g, c => ({
      '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
    }[c]));
  }

  function getRecommendedCareers(majorText) {
    const clean = String(majorText || '').trim();
    const matchedKey = Object.keys(MAJOR_CAREERS).find(k => clean.includes(k));
    const baseList = matchedKey ? [...MAJOR_CAREERS[matchedKey]] : [...DEFAULT_CAREERS];

    const guides = window.SuonData?.guides || [];
    const matchedGuide = guides.find(g =>
      clean && (g.name.includes(clean) || clean.includes(g.name.replace(/학과|학부/g, '')))
    );

    if (matchedGuide) {
      const pathChips = String(matchedGuide.paths || '')
        .split(/[,/·]/)
        .map(s => s.trim())
        .filter(s => s.length >= 2 && s.length <= 18);
      for (const chip of pathChips) {
        if (!baseList.includes(chip) && baseList.length < 7) {
          baseList.push(chip);
        }
      }
      return {
        careers: baseList,
        sourceLabel: `${matchedGuide.name} 가이드북 · 학과 맞춤 추천`
      };
    }

    return {
      careers: baseList,
      sourceLabel: matchedKey ? '선택한 학과 맞춤 추천' : '전공 공통 추천 키워드'
    };
  }

  function syncSidebarProfile() {
    const auth = window.SuonAuth?.getAuth?.() || {};
    const meta = getProfileMeta();
    const displayName = auth.name || '김수온';
    const titleEl = document.querySelector('#sidebar-profile-title');
    const subEl = document.querySelector('#sidebar-profile-sub');
    if (titleEl) titleEl.innerHTML = `${esc(displayName)} <span>${esc(meta.grade)}</span>`;
    if (subEl) subEl.textContent = auth.studentId ? `${meta.major} · ${auth.studentId}` : meta.major;
  }

  function showToast(msg) {
    const el = document.querySelector('#toast');
    if (!el) return;
    el.textContent = msg;
    el.classList.add('visible');
    clearTimeout(window.__suonMyPageToastTimer);
    window.__suonMyPageToastTimer = setTimeout(() => el.classList.remove('visible'), 3600);
  }

  function renderDeadlineBanner(state, todayStr) {
    if (!isReminderEnabled()) return '';
    const programs = window.SuonData?.programs || [];
    const likedOrApplied = new Set([...(state?.liked || []), ...(state?.applied || [])]);
    const urgent = programs
      .filter(p => {
        if (!likedOrApplied.has(p.id) || p.isClosed || !p.hasExactDeadline || !p.deadline) return false;
        const diff = Math.round((new Date(`${p.deadline}T12:00:00`) - new Date(`${todayStr}T12:00:00`)) / 86400000);
        return diff >= 0 && diff <= 3;
      })
      .sort((a, b) => a.deadline.localeCompare(b.deadline));

    if (!urgent.length) return '';
    const first = urgent[0];
    const diff = Math.round((new Date(`${first.deadline}T12:00:00`) - new Date(`${todayStr}T12:00:00`)) / 86400000);
    const dLabel = diff === 0 ? '오늘 마감' : `D-${diff}`;

    return `
      <div style="margin-bottom:16px;padding:13px 16px;background:#fff9e6;border:1px solid #ffd447;border-radius:12px;display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;">
        <div style="font-size:12px;color:#142d4e;line-height:1.6;">
          <strong>⏰ 마감 임박 알림 (${urgent.length}건)</strong> ·
          <span>[${esc(dLabel)}] ${esc(first.title)}${urgent.length > 1 ? ` 외 ${urgent.length - 1}건` : ''}</span>
        </div>
        <button type="button" class="secondary-button" data-action="detail" data-id="${first.id}" style="padding:5px 10px;font-size:11px;">바로 확인 ↗</button>
      </div>
    `;
  }

  let isEditingProfile = false;
  let draftMajor = '';

  function render(ctx) {
    const auth = window.SuonAuth?.getAuth?.() || {};
    const meta = getProfileMeta();
    const activeMajor = isEditingProfile ? draftMajor : meta.major;
    const displayName = auth.name || '김수온';
    const career = auth.career || '프론트엔드 개발자';
    const isLoggedIn = Boolean(auth.token);

    const state = ctx?.state || {};
    const attachments = ctx?.attachments || [];
    const likedCount = Array.isArray(state.liked) ? state.liked.length : 0;
    const appliedCount = Array.isArray(state.applied) ? state.applied.length : 0;
    const completedCount = Array.isArray(state.completed) ? state.completed.length : 0;
    const notesCount = state.notes && typeof state.notes === 'object'
      ? Object.values(state.notes).filter(v => String(v || '').trim().length > 0).length
      : 0;
    const filesCount = Array.isArray(attachments) ? attachments.length : 0;
    const recordTotal = notesCount + filesCount;

    const { careers: recCareers, sourceLabel } = getRecommendedCareers(activeMajor);
    const reminderOn = isReminderEnabled();

    return `
      <div class="page-heading">
        <div>
          <div class="eyebrow">MY PAGE</div>
          <h1>${esc(displayName)}님의 마이페이지</h1>
          <p>내 학과와 목표 진로를 설정하고, 쌓아온 비교과 활동과 계정 상태를 한눈에 확인하세요.</p>
        </div>
        <div class="heading-chip">${isLoggedIn ? `학번 <strong>${esc(auth.studentId)}</strong>` : '체험 모드 <strong>비로그인</strong>'}</div>
      </div>

      <div class="mypage-layout">
        <div class="mypage-main-col">
          <section class="panel mypage-card" aria-label="내 프로필 및 목표 진로">
            <div class="mypage-card-head">
              <h2>내 프로필 &amp; 목표 진로</h2>
              ${!isEditingProfile
                ? `<button type="button" class="secondary-button" id="mypage-edit-btn">프로필 · 진로 수정</button>`
                : `<button type="button" class="text-button" id="mypage-cancel-btn">닫기</button>`}
            </div>

            <div class="mypage-profile-box">
              <div class="mypage-avatar" aria-hidden="true">☺</div>
              <div class="mypage-profile-info">
                <p class="mypage-profile-name">
                  ${esc(displayName)}
                  <span class="mypage-grade-pill">${esc(meta.grade)}</span>
                </p>
                <p class="mypage-profile-meta">${esc(meta.major)}${auth.studentId ? ` · 학번 ${esc(auth.studentId)}` : ''}</p>
                <span class="mypage-career-tag">목표 진로 · ${esc(career)}</span>
              </div>
            </div>

            ${isEditingProfile ? `
              <form class="mypage-edit-form" id="mypage-profile-form">
                <div class="mypage-field-row">
                  <div>
                    <label class="mypage-label" for="mp-name">이름 (화면 표시용)</label>
                    <input class="mypage-input" id="mp-name" name="name" maxlength="20" required value="${esc(displayName)}">
                  </div>
                  <div>
                    <label class="mypage-label" for="mp-grade">학년</label>
                    <select class="mypage-select" id="mp-grade" name="grade">
                      ${['1학년', '2학년', '3학년', '4학년'].map(g => `<option value="${g}" ${meta.grade === g ? 'selected' : ''}>${g}</option>`).join('')}
                    </select>
                  </div>
                </div>

                <div>
                  <label class="mypage-label" for="mp-major-input">학과 · 학부 검색 (목록에 없으면 직접 입력)</label>
                  <input class="mypage-input" id="mp-major-input" name="major" list="suwon-majors-list" maxlength="50" required value="${esc(activeMajor)}" placeholder="예: 컴퓨터공학과, 경영, 간호학과 등 검색 또는 입력">
                  <datalist id="suwon-majors-list">
                    ${SUWON_MAJORS.map(m => `<option value="${esc(m)}"></option>`).join('')}
                  </datalist>
                  <p class="mypage-hint">입력창을 클릭하거나 학과명을 치면 수원대학교 학과·학부 목록이 자동 추천됩니다.</p>
                </div>

                <div class="mypage-rec-box">
                  <div class="mypage-rec-head">
                    <span class="mypage-rec-title">추천 목표 진로 키워드 (클릭 시 입력)</span>
                    <span class="mypage-rec-source" id="mp-rec-source">${esc(sourceLabel)}</span>
                  </div>
                  <div class="mypage-chip-list" id="mp-career-chips">
                    ${recCareers.map(role => `
                      <button type="button" class="mypage-chip ${career === role ? 'active' : ''}" data-mp-career="${esc(role)}">${esc(role)}</button>
                    `).join('')}
                  </div>
                </div>

                <div>
                  <label class="mypage-label" for="mp-career">나의 목표 진로</label>
                  <input class="mypage-input" id="mp-career" name="career" maxlength="100" required value="${esc(career)}" placeholder="예: 프론트엔드 개발자">
                </div>

                <div class="mypage-form-actions">
                  <button type="button" class="secondary-button" id="mypage-cancel-form">취소</button>
                  <button type="submit" class="primary-button">변경 내용 저장</button>
                </div>
              </form>
            ` : ''}
          </section>

          <section class="panel mypage-card" aria-label="나의 활동 현황 요약">
            <div class="mypage-card-head">
              <h2>나의 활동 현황 요약</h2>
              <span class="subtle">카드를 누르면 해당 페이지로 이동해요</span>
            </div>

            <div class="mypage-stats-grid">
              <button type="button" class="mypage-stat-btn" data-mp-nav="programs">
                <span class="mypage-stat-label">찜한 프로그램</span>
                <span class="mypage-stat-value">${likedCount}<small>개</small></span>
                <span class="mypage-stat-link">나의 프로그램 ↗</span>
              </button>

              <button type="button" class="mypage-stat-btn" data-mp-nav="programs">
                <span class="mypage-stat-label">신청 완료 표시</span>
                <span class="mypage-stat-value">${appliedCount}<small>개</small></span>
                <span class="mypage-stat-link">신청 목록 보기 ↗</span>
              </button>

              <button type="button" class="mypage-stat-btn" data-mp-nav="roadmap">
                <span class="mypage-stat-label">이수 완료 표시</span>
                <span class="mypage-stat-value">${completedCount}<small>개</small></span>
                <span class="mypage-stat-link">로드맵 확인 ↗</span>
              </button>

              <button type="button" class="mypage-stat-btn" data-mp-nav="roadmap">
                <span class="mypage-stat-label">기록 · 첨부파일</span>
                <span class="mypage-stat-value">${recordTotal}<small>건</small></span>
                <span class="mypage-stat-link">메모 ${notesCount} · 파일 ${filesCount} ↗</span>
              </button>
            </div>
          </section>
        </div>

        <aside class="mypage-side-col">
          <section class="panel mypage-card" aria-label="계정 및 저장 상태">
            <div class="mypage-card-head">
              <h2>계정 &amp; 저장 상태</h2>
            </div>

            <div class="mypage-status-box">
              <span class="mypage-status-badge ${isLoggedIn ? 'synced' : ''}">
                ${isLoggedIn ? `● 학번(${esc(auth.studentId)}) 동기화 중` : '○ 현재 기기에만 임시 저장 중'}
              </span>
              <p class="mypage-status-desc">
                ${isLoggedIn
                  ? '목표 진로, 찜·신청·이수 상태, 할 일, 경험 메모와 첨부파일이 계정에 안전하게 보관되고 있습니다.'
                  : '지금은 로그인하지 않은 상태라 이 브라우저에만 기록이 임시 저장됩니다. 다른 기기에서도 이어서 보려면 학번으로 로그인해 주세요.'}
              </p>
            </div>

            <div class="mypage-side-actions">
              <button type="button" class="primary-button mypage-full-btn" id="mp-auth-btn">
                ${isLoggedIn ? '계정 변경 / 로그아웃' : '학번으로 로그인하고 동기화'}
              </button>

              ${!isLoggedIn ? `
                <div class="mypage-reset-wrap">
                  <span class="mypage-reset-note">체험 기록을 처음부터 다시 시작할까요?</span>
                  <button type="button" class="mypage-reset-link" id="mp-reset-guest-btn">임시 기록 초기화</button>
                </div>
              ` : ''}
            </div>
          </section>

          <section class="panel mypage-card" aria-label="사이트 내 알림 설정">
            <div class="mypage-card-head">
              <h2>사이트 내 알림 설정</h2>
              <button type="button" class="secondary-button" id="mp-preview-reminder-btn" style="padding:5px 10px;font-size:11px;">알림 미리보기</button>
            </div>

            <div class="mypage-setting-row">
              <div>
                <strong>마감 임박(D-3 이내) 안내 표시</strong>
                <p>찜하거나 신청 표시한 프로그램 중 마감일이 3일 이내로 다가온 일정이 있을 때 홈 화면 상단에 알림을 표시합니다.</p>
              </div>
              <input type="checkbox" id="mp-reminder-toggle" ${reminderOn ? 'checked' : ''} aria-label="마감 임박 알림 표시">
            </div>
          </section>
        </aside>
      </div>
    `;
  }

  function updateCareerChipsLive(majorText) {
    const { careers, sourceLabel } = getRecommendedCareers(majorText);
    const currentCareer = document.querySelector('#mp-career')?.value.trim() || '';
    const sourceEl = document.querySelector('#mp-rec-source');
    const listEl = document.querySelector('#mp-career-chips');
    if (sourceEl) sourceEl.textContent = sourceLabel;
    if (listEl) {
      listEl.innerHTML = careers.map(role => `
        <button type="button" class="mypage-chip ${currentCareer === role ? 'active' : ''}" data-mp-career="${esc(role)}">${esc(role)}</button>
      `).join('');
    }
  }

  function bindEvents(getCtx) {
    document.addEventListener('click', e => {
      const profileArea = e.target.closest('#sidebar-profile, .sidebar .profile');
      if (profileArea) {
        e.preventDefault();
        if (location.hash !== '#mypage') {
          location.hash = 'mypage';
        }
        setTimeout(() => getCtx()?.render?.(), 0);
        return;
      }

      if (e.target.closest('#mypage-edit-btn')) {
        draftMajor = getProfileMeta().major;
        isEditingProfile = true;
        getCtx()?.render?.();
        return;
      }

      if (e.target.closest('#mypage-cancel-btn') || e.target.closest('#mypage-cancel-form')) {
        isEditingProfile = false;
        draftMajor = '';
        getCtx()?.render?.();
        return;
      }

      const careerChip = e.target.closest('[data-mp-career]');
      if (careerChip) {
        const val = careerChip.dataset.mpCareer || '';
        const input = document.querySelector('#mp-career');
        if (input) input.value = val;
        document.querySelectorAll('[data-mp-career]').forEach(btn => {
          btn.classList.toggle('active', btn.dataset.mpCareer === val);
        });
        return;
      }

      const navBtn = e.target.closest('[data-mp-nav]');
      if (navBtn) {
        const targetPage = navBtn.dataset.mpNav;
        if (targetPage) location.hash = targetPage;
        return;
      }

      if (e.target.closest('#mp-auth-btn')) {
        document.querySelector('#login-button')?.click();
        return;
      }

      if (e.target.closest('#mp-preview-reminder-btn')) {
        if (!isReminderEnabled()) {
          showToast('현재 알림 설정이 꺼져 있어요. 스위치를 켜면 홈 상단에 D-3 마감 안내 배너가 표시됩니다.');
          return;
        }
        const ctx = getCtx() || {};
        const programs = window.SuonData?.programs || [];
        const todayStr = window.SuonData?.today || '';
        const likedOrApplied = new Set([...(ctx.state?.liked || []), ...(ctx.state?.applied || [])]);
        const urgent = programs.filter(p => {
          if (!likedOrApplied.has(p.id) || p.isClosed || !p.hasExactDeadline || !p.deadline) return false;
          const diff = Math.round((new Date(`${p.deadline}T12:00:00`) - new Date(`${todayStr}T12:00:00`)) / 86400000);
          return diff >= 0 && diff <= 3;
        });
        if (urgent.length) {
          showToast(`⏰ 마감 임박 ${urgent.length}건: '${urgent[0].title}' 외 일정을 홈 화면 상단에서 확인하세요!`);
        } else {
          showToast('⏰ [미리보기] 찜/신청한 프로그램 중 D-3 이내 일정이 생기면 홈 화면 상단에 이런 알림 배너가 표시됩니다.');
        }
        return;
      }

      if (e.target.closest('#mp-reset-guest-btn')) {
        const auth = window.SuonAuth?.getAuth?.() || {};
        if (auth.token) {
          showToast('로그인 상태에서는 계정 데이터 보호를 위해 초기화를 지원하지 않습니다.');
          return;
        }
        if (!confirm('비로그인 상태로 이 브라우저에 저장된 찜, 신청 표시, 할 일, 메모, 프로필을 초기화할까요?')) return;
        try {
          localStorage.removeItem('suon.prototype.v1');
          localStorage.removeItem(CAREER_KEY);
          localStorage.removeItem(PROFILE_KEY);
          if (window.indexedDB) indexedDB.deleteDatabase('suon-local-files');
        } catch {}
        location.reload();
      }
    });

    document.addEventListener('input', e => {
      if (e.target.id === 'mp-major-input') {
        draftMajor = e.target.value;
        updateCareerChipsLive(draftMajor);
      }
    });

    document.addEventListener('change', e => {
      if (e.target.id === 'mp-reminder-toggle') {
        setReminderEnabled(e.target.checked);
        showToast(e.target.checked ? '마감 임박(D-3 이내) 안내를 켰습니다.' : '마감 임박 안내를 껐습니다.');
      }
    });

    document.addEventListener('submit', async e => {
      if (e.target.id !== 'mypage-profile-form') return;
      e.preventDefault();

      const nameVal = document.querySelector('#mp-name')?.value.trim() || '김수온';
      const gradeVal = document.querySelector('#mp-grade')?.value || '3학년';
      const majorVal = document.querySelector('#mp-major-input')?.value.trim() || '컴퓨터공학과';
      const careerVal = document.querySelector('#mp-career')?.value.trim() || '프론트엔드 개발자';

      saveProfileMeta({ grade: gradeVal, major: majorVal });
      try { sessionStorage.setItem('suon_display_name', nameVal); } catch {}

      const auth = window.SuonAuth?.getAuth?.() || {};
      if (auth.token) {
        try {
          const res = await fetch(`${API_BASE}/users/me/career`, {
            method: 'PATCH',
            headers: {
              'Content-Type': 'application/json',
              'Authorization': `Bearer ${auth.token}`
            },
            body: JSON.stringify({ career: careerVal })
          });
          if (res.ok) {
            const updated = await res.json();
            sessionStorage.setItem('suon_career', updated.career || careerVal);
          } else {
            sessionStorage.setItem('suon_career', careerVal);
          }
        } catch {
          sessionStorage.setItem('suon_career', careerVal);
        }
      } else {
        try { localStorage.setItem(CAREER_KEY, careerVal); } catch {}
      }

      isEditingProfile = false;
      draftMajor = '';
      syncSidebarProfile();
      getCtx()?.render?.();
      showToast('프로필과 목표 진로를 저장했습니다.');
    });

    window.addEventListener('hashchange', syncSidebarProfile);
    window.addEventListener('DOMContentLoaded', syncSidebarProfile);
  }

  window.SuonMyPage = {
    render,
    bindEvents,
    syncSidebarProfile,
    isReminderEnabled,
    renderDeadlineBanner
  };
})();