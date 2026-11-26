/* 크롤링된 실제 수원대 데이터를 SU:ON 규격으로 변환하여 공급합니다. */
window.SuonData = (() => {
  const now = new Date();
  const pad = (n) => String(n).padStart(2, '0');
  const formatDate = (d) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
  const addDays = (dateStr, days) => {
    const base = dateStr ? new Date(`${dateStr}T12:00:00`) : new Date(now.getFullYear(), now.getMonth(), now.getDate());
    if (isNaN(base.getTime())) return formatDate(now);
    base.setDate(base.getDate() + days);
    return formatDate(base);
  };
  const date = (offset, day) => formatDate(new Date(now.getFullYear(), now.getMonth() + offset, day));
  const today = formatDate(now);

  const hashId = (str) => {
    let hash = 0;
    for (let i = 0; i < str.length; i++) {
      hash = ((hash << 5) - hash) + str.charCodeAt(i);
      hash |= 0;
    }
    return Math.abs(hash) + 1000;
  };

  const inferTags = (title) => {
    const t = title.toLowerCase();
    const tags = [];
    if (/ai|인공지능|데이터|소프트웨어|sw|코딩|파이썬|해커톤|it|반도체|공정/.test(t)) tags.push('AI·데이터', 'IT·개발');
    if (/취업|채용|면접|특강|공기업|ncs|진로|멘토|인사담당자|직무/.test(t)) tags.push('취업·진로');
    if (/창업|스타트업|기업분석|경진대회|공모전/.test(t)) tags.push('창의·융합', '창업');
    if (/글로벌|영어|해외|국제/.test(t)) tags.push('글로벌');
    if (/봉사|사회공헌/.test(t)) tags.push('봉사');
    if (/탐방|간담회|학술제|세미나/.test(t)) tags.push('소통·협업');
    if (tags.length === 0) tags.push('자기계발');
    return [...new Set(tags)];
  };

  const rawList = [
    ...(window.NOTICES_CAREER || []),
    ...(window.NOTICES_DSML || []),
    ...(window.NOTICES_SUWON || [])
  ];

  const colors = ['mint', 'peach', 'lavender', 'blue', 'sand', 'pink'];
  const marks = ['✳', '↗', '✦', '{ }', '▤', '♡', '◎', '⌘', '⚑'];

  const mappedPrograms = rawList.map((item, idx) => {
    const id = hashId(item.notice_id || `${item.site}_${idx}`);
    const createdDate = item.created_at || today;

    const hasApplyPeriod = Boolean(item.apply_start || item.apply_end);
    const hasExactDeadline = Boolean(item.apply_end);
    const hasExactProgramPeriod = Boolean(item.program_start || item.program_end);

    const recruitStart = item.apply_start || '';
    const deadline = item.apply_end || (item.program_end || item.program_start || (item.status === '마감' ? addDays(createdDate, -1) : addDays(createdDate, 30)));

    const start = item.program_start || recruitStart || createdDate;
    const end = item.program_end && item.program_end >= start ? item.program_end : start;

    // 마감 여부 판단: 1학기 공지(8월 이후 기준), 제목·본문 내 마감 문구, 명시적 '마감' 상태, 또는 접수/행사 종료일이 오늘 이전일 때
    const closedPattern = /(?:모집|접수|신청|행사|프로그램)\s*(?:마감|종료)|마감\s*되었습니다|\(\s*마감\s*\)/;
    const isPastSemester = item.title.includes('1학기') && (now.getMonth() + 1) >= 8;
    const effectiveEndDate = item.apply_end || (hasExactProgramPeriod ? end : '');
    const isClosed =
      isPastSemester ||
      closedPattern.test(item.title) ||
      closedPattern.test(item.summary || '') ||
      (item.status && item.status.includes('마감')) ||
      (Boolean(effectiveEndDate) && effectiveEndDate < today);

    const needsCheck = !isClosed && item.status === '확인필요' && !hasExactDeadline && !hasExactProgramPeriod;

    const orgName = item.department ? `${item.site} · ${item.department}` : item.site;
    const metaParts = [];
    if (item.target) metaParts.push(`모집대상: ${item.target}`);
    if (item.status) metaParts.push(`진행상태: ${isClosed ? '마감' : (needsCheck ? '공지 확인' : item.status)}`);

    const bodyText = item.summary && item.summary.trim()
      ? item.summary.trim()
      : `${item.site}에서 주관하는 비교과 및 공지 프로그램입니다. 자세한 세부 커리큘럼 및 일정은 아래 원본 공지 페이지를 확인해 주세요.`;

    const description = metaParts.length > 0
      ? `[${metaParts.join(' | ')}]\n\n${bodyText}`
      : bodyText;

    const safeLink = item.link || '';
    const isBoardList = Boolean(safeLink) && !safeLink.includes('act=view') && (item.site === 'DSML 학과공지' || item.site === '수원대 통합공지');

    return {
      id,
      title: item.title,
      org: orgName,
      description,
      metaInfo: metaParts.join(' · '),
      tags: inferTags(item.title),
      start,
      end,
      deadline,
      recruitStart,
      hasApplyPeriod,
      hasExactDeadline,
      hasExactProgramPeriod,
      isClosed,
      needsCheck,
      views: 150 + (id % 850),
      created: createdDate,
      orderIndex: idx,
      color: colors[idx % colors.length],
      mark: marks[idx % marks.length],
      location: item.location || (item.site === '취창업지원처' ? '취창업지원처 홈페이지' : '학과/대학 홈페이지 확인'),
      capacity: item.capacity || '제한 없음',
      link: safeLink,
      posterUrl: item.poster_url || '',
      isBoardList
    };
  });

  const p = (id, title, org, description, tags, start, end, deadline, views, created, color, mark) => ({
    id, title, org, description, metaInfo: '', tags, start, end, deadline,
    recruitStart: date(-1, 1), hasApplyPeriod: true, hasExactDeadline: true, hasExactProgramPeriod: true,
    isClosed: deadline < today, needsCheck: false, views, created, orderIndex: id, color, mark,
    location: ['학생회관 302호', '온라인 Zoom', '미래관 실습실'][id % 3],
    capacity: 20 + id * 5,
    link: '',
    posterUrl: '',
    isBoardList: false
  });

  const fallbackPrograms = [
    p(1, '생성형 AI로 만드는 나만의 서비스', '미래교육혁신원', '아이디어부터 프로토타입까지, 생성형 AI를 활용해 나만의 서비스를 완성해 보세요.', ['AI·데이터', 'IT·개발', '창의·융합'], date(0, 12), date(0, 14), date(0, 10), 1248, date(-1, 24), 'mint', '✳')
  ];

  const finalPrograms = mappedPrograms.length > 0 ? mappedPrograms : fallbackPrograms;

  return {
    today,
    user: { name: '김수온', grade: 3, major: '컴퓨터공학과', career: '프론트엔드 개발자' },
    programs: finalPrograms,
    keywords: ['IT·개발', 'AI·데이터', '취업·진로', '창의·융합', '자기계발', '소통·협업', '창업', '글로벌', '봉사'],
    guides: [
      { id: 'cs', name: '컴퓨터공학과', en: 'COMPUTER SCIENCE', mark: '{ }', color: 'mint', subjects: '프로그래밍 · 자료구조 · 소프트웨어 설계', paths: '프론트엔드 개발자, 백엔드 개발자, 데이터 엔지니어', tags: ['IT·개발', 'AI·데이터'] },
      { id: 'business', name: '경영학과', en: 'BUSINESS ADMINISTRATION', mark: '↗', color: 'peach', subjects: '경영전략 · 마케팅 · 재무관리', paths: '마케터, 경영기획자, 창업가', tags: ['창업', '취업·진로'] },
      { id: 'design', name: '시각디자인학과', en: 'VISUAL COMMUNICATION', mark: '✦', color: 'lavender', subjects: '타이포그래피 · UX/UI · 브랜드 디자인', paths: 'UX/UI 디자이너, 브랜드 디자이너', tags: ['창의·융합'] },
      { id: 'media', name: '미디어커뮤니케이션학과', en: 'MEDIA & COMMUNICATION', mark: '◎', color: 'blue', subjects: '디지털 미디어 · 콘텐츠 기획 · 커뮤니케이션', paths: '콘텐츠 기획자, PD, 홍보 전문가', tags: ['소통·협업'] },
      { id: 'psychology', name: '심리학과', en: 'PSYCHOLOGY', mark: '☼', color: 'sand', subjects: '인지심리 · 사회심리 · 상담심리', paths: '상담 전문가, UX 리서처, HR 전문가', tags: ['소통·협업', '자기계발'] },
      { id: 'english', name: '영어영문학과', en: 'ENGLISH LANGUAGE', mark: 'Aa', color: 'pink', subjects: '영미문학 · 언어학 · 실용영어', paths: '번역가, 국제교류 전문가, 에디터', tags: ['글로벌'] },
      { id: 'mechanical', name: '기계공학과', en: 'MECHANICAL ENGINEERING', mark: '⚙', color: 'blue', subjects: '역학 · 기계설계 · 스마트 제조', paths: '기계설계 엔지니어, 로봇 개발자', tags: ['창의·융합', 'AI·데이터'] },
      { id: 'social', name: '사회복지학과', en: 'SOCIAL WELFARE', mark: '♡', color: 'peach', subjects: '사회복지 실천 · 정책 · 지역사회 복지', paths: '사회복지사, 사회적 기업가', tags: ['봉사', '소통·협업'] }
    ],
    initialState: {
      version: 1,
      liked: finalPrograms.filter(x => !x.isClosed).slice(0, 2).map((item) => item.id),
      applied: [],
      stars: [],
      completed: [],
      notes: {},
      todos: [
        { id: 't1', date: today, text: '관심 프로그램 모집 일정 확인하기', done: false },
        { id: 't2', date: today, text: '포트폴리오에 프로젝트 정리하기', done: false }
      ]
    }
  };
})();