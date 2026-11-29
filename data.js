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
    unpublishedMajors: [
      { name: '간호학과', collegeId: 'life-care', aliases: ['간호학'] },
      { name: '체육학', collegeId: 'life-care', aliases: ['체육학전공', '체육 전공'] },
      { name: '레저스포츠', collegeId: 'life-care', aliases: ['레저스포츠전공', '레져스포츠전공'] },
      { name: '운동건강관리', collegeId: 'life-care', aliases: ['운동건강관리전공'] },
    ],
    guides: [
      { id: 'cs', pageUrl: 'guides/computer-science.html', name: '컴퓨터공학과', collegeId: 'intelligent-sw', collegeName: '지능형SW융합대학', aliases: ["컴퓨터공학", "컴퓨터공학전공"], en: 'COMPUTER SCIENCE', mark: '{ }', color: 'mint', subjects: '프로그래밍 · 자료구조 · 소프트웨어 설계', paths: '프론트엔드 개발자, 백엔드 개발자, 데이터 엔지니어', tags: ['IT·개발', 'AI·데이터'] },
      { id: 'ai-data-science', pageUrl: 'guides/ai-data-science.html', name: 'AI데이터과학부', collegeId: 'intelligent-sw', collegeName: '지능형SW융합대학', aliases: ["AI데이터과학", "AI데이터과학전공"], en: 'AI DATA SCIENCE', mark: '✦', color: 'lavender' },
      { id: 'information-security', pageUrl: 'guides/information-security.html', name: '정보보안', collegeId: 'intelligent-sw', collegeName: '지능형SW융합대학', aliases: ["정보보안전공"], en: 'INFORMATION SECURITY', mark: '◇', color: 'blue' },
      { id: 'security-management', pageUrl: 'guides/security-management.html', name: '보안관리', collegeId: 'intelligent-sw', collegeName: '지능형SW융합대학', aliases: ["보안관리전공"], en: 'SECURITY MANAGEMENT', mark: '◎', color: 'sand' },
      { id: 'child-family-welfare', pageUrl: 'guides/child-family-welfare.html', name: '아동가족복지학과', collegeId: 'life-care', collegeName: '라이프케어사이언스대학', aliases: ["아동가족복지학"], en: 'CHILD AND FAMILY WELFARE', mark: '✦', color: 'lavender' },
      { id: 'clothing-textiles', pageUrl: 'guides/clothing-textiles.html', name: '의류학과', collegeId: 'life-care', collegeName: '라이프케어사이언스대학', aliases: ["의류학"], en: 'CLOTHING AND TEXTILES', mark: '◇', color: 'peach' },
      { id: 'food-nutrition', pageUrl: 'guides/food-nutrition.html', name: '식품영양학과', collegeId: 'life-care', collegeName: '라이프케어사이언스대학', aliases: ["식품영양학"], en: 'FOOD AND NUTRITION', mark: '◎', color: 'mint' },
      { id: 'korean-language-culture', pageUrl: 'guides/korean-language-culture.html', name: '한국언어문화', collegeId: 'humanities-social', collegeName: '인문사회융합대학', aliases: ["한국언어문화전공"], en: 'KOREAN LANGUAGE AND CULTURE', mark: '✦', color: 'lavender' },
      { id: 'english-language-culture', pageUrl: 'guides/english-language-culture.html', name: '영미언어문화', collegeId: 'humanities-social', collegeName: '인문사회융합대학', aliases: ["영미언어문화전공"], en: 'ENGLISH LANGUAGE AND CULTURE', mark: '✦', color: 'lavender' },
      { id: 'japanese-language-culture', pageUrl: 'guides/japanese-language-culture.html', name: '일본언어문화', collegeId: 'humanities-social', collegeName: '인문사회융합대학', aliases: ["일본언어문화전공"], en: 'JAPANESE LANGUAGE AND CULTURE', mark: '✦', color: 'lavender' },
      { id: 'chinese-language-culture', pageUrl: 'guides/chinese-language-culture.html', name: '중국언어문화', collegeId: 'humanities-social', collegeName: '인문사회융합대학', aliases: ["중국언어문화전공"], en: 'CHINESE LANGUAGE AND CULTURE', mark: '✦', color: 'lavender' },
      { id: 'russian-language-culture', pageUrl: 'guides/russian-language-culture.html', name: '러시아언어문화', collegeId: 'humanities-social', collegeName: '인문사회융합대학', aliases: ["러시아언어문화전공"], en: 'RUSSIAN LANGUAGE AND CULTURE', mark: '✦', color: 'lavender' },
      { id: 'law', pageUrl: 'guides/law.html', name: '법학', collegeId: 'humanities-social', collegeName: '인문사회융합대학', aliases: ["법학전공", "법학과"], en: 'LAW', mark: '✦', color: 'lavender' },
      { id: 'public-administration', pageUrl: 'guides/public-administration.html', name: '행정학', collegeId: 'humanities-social', collegeName: '인문사회융합대학', aliases: ["행정학전공", "행정학과"], en: 'PUBLIC ADMINISTRATION', mark: '✦', color: 'lavender' },
      { id: 'media-communication', pageUrl: 'guides/media-communication.html', name: '미디어커뮤니케이션', collegeId: 'humanities-social', collegeName: '인문사회융합대학', aliases: ["미디어커뮤니케이션전공", "미디어커뮤니케이션학과"], en: 'MEDIA COMMUNICATION', mark: '✦', color: 'lavender' },
      { id: 'digital-heritage', pageUrl: 'guides/digital-heritage.html', name: '디지털헤리티지', collegeId: 'humanities-social', collegeName: '인문사회융합대학', aliases: ["디지털헤리티지전공"], en: 'DIGITAL HERITAGE', mark: '✦', color: 'lavender' },
      { id: 'fire-administration', pageUrl: 'guides/fire-administration.html', name: '소방행정', collegeId: 'humanities-social', collegeName: '인문사회융합대학', aliases: ["소방행정전공"], en: 'FIRE ADMINISTRATION', mark: '✦', color: 'lavender' },
      { id: 'economics-finance', pageUrl: 'guides/economics-finance.html', name: '경제금융', collegeId: 'business-engineering', collegeName: '경영공학대학', aliases: ["경제금융전공"], en: 'ECONOMICS AND FINANCE', mark: '↗', color: 'blue' },
      { id: 'business-administration', pageUrl: 'guides/business-administration.html', name: '경영', collegeId: 'business-engineering', collegeName: '경영공학대학', aliases: ["경영전공", "경영학", "경영학과"], en: 'BUSINESS ADMINISTRATION', mark: '↗', color: 'blue' },
      { id: 'global-business', pageUrl: 'guides/global-business.html', name: '글로벌비즈니스', collegeId: 'business-engineering', collegeName: '경영공학대학', aliases: ["글로벌비즈니스전공"], en: 'GLOBAL BUSINESS', mark: '↗', color: 'blue' },
      { id: 'accounting', pageUrl: 'guides/accounting.html', name: '회계', collegeId: 'business-engineering', collegeName: '경영공학대학', aliases: ["회계전공", "회계학", "회계학과"], en: 'ACCOUNTING', mark: '↗', color: 'blue' },
      { id: 'hospitality-tourism-foodservice', pageUrl: 'guides/hospitality-tourism-foodservice.html', name: '호텔관광외식', collegeId: 'business-engineering', collegeName: '경영공학대학', aliases: ["호텔관광외식전공"], en: 'HOSPITALITY, TOURISM AND FOODSERVICE', mark: '↗', color: 'blue' },
      { id: 'bioengineering', pageUrl: 'guides/bioengineering.html', name: '바이오공학과', collegeId: 'innovation-engineering', collegeName: '혁신공과대학', aliases: ["바이오공학"], en: 'BIOENGINEERING', mark: '◇', color: 'mint' },
      { id: 'civil-environmental-engineering', pageUrl: 'guides/civil-environmental-engineering.html', name: '건설환경공학', collegeId: 'innovation-engineering', collegeName: '혁신공과대학', aliases: ["건설환경공학전공"], en: 'CIVIL AND ENVIRONMENTAL ENGINEERING', mark: '◇', color: 'mint' },
      { id: 'environmental-energy-engineering', pageUrl: 'guides/environmental-energy-engineering.html', name: '환경에너지공학', collegeId: 'innovation-engineering', collegeName: '혁신공과대학', aliases: ["환경에너지공학전공"], en: 'ENVIRONMENTAL AND ENERGY ENGINEERING', mark: '◇', color: 'mint' },
      { id: 'architecture', pageUrl: 'guides/architecture.html', name: '건축학', collegeId: 'innovation-engineering', collegeName: '혁신공과대학', aliases: ["건축학전공"], en: 'ARCHITECTURE', mark: '◇', color: 'mint' },
      { id: 'urban-real-estate', pageUrl: 'guides/urban-real-estate.html', name: '도시부동산학', collegeId: 'innovation-engineering', collegeName: '혁신공과대학', aliases: ["도시부동산학전공"], en: 'URBAN STUDIES AND REAL ESTATE', mark: '◇', color: 'mint' },
      { id: 'mechanical-engineering', pageUrl: 'guides/mechanical-engineering.html', name: '기계공학부', collegeId: 'innovation-engineering', collegeName: '혁신공과대학', aliases: ["기계공학", "기계공학과"], en: 'MECHANICAL ENGINEERING', mark: '◇', color: 'mint' },
      { id: 'semiconductor-engineering', pageUrl: 'guides/semiconductor-engineering.html', name: '반도체공학과', collegeId: 'innovation-engineering', collegeName: '혁신공과대학', aliases: ["반도체공학"], en: 'SEMICONDUCTOR ENGINEERING', mark: '◇', color: 'mint' },
      { id: 'electrical-engineering', pageUrl: 'guides/electrical-engineering.html', name: '전기공학', collegeId: 'innovation-engineering', collegeName: '혁신공과대학', aliases: ["전기공학전공"], en: 'ELECTRICAL ENGINEERING', mark: '◇', color: 'mint' },
      { id: 'electronics-engineering', pageUrl: 'guides/electronics-engineering.html', name: '전자공학', collegeId: 'innovation-engineering', collegeName: '혁신공과대학', aliases: ["전자공학전공"], en: 'ELECTRONICS ENGINEERING', mark: '◇', color: 'mint' },
      { id: 'information-communications-engineering', pageUrl: 'guides/information-communications-engineering.html', name: '정보통신공학', collegeId: 'innovation-engineering', collegeName: '혁신공과대학', aliases: ["정보통신공학전공"], en: 'INFORMATION AND COMMUNICATIONS ENGINEERING', mark: '◇', color: 'mint' },
      { id: 'materials-science-engineering', pageUrl: 'guides/materials-science-engineering.html', name: '신소재공학', collegeId: 'innovation-engineering', collegeName: '혁신공과대학', aliases: ["신소재공학전공"], en: 'MATERIALS SCIENCE AND ENGINEERING', mark: '◇', color: 'mint' },
      { id: 'chemical-engineering', pageUrl: 'guides/chemical-engineering.html', name: '화학공학', collegeId: 'innovation-engineering', collegeName: '혁신공과대학', aliases: ["화학공학전공"], en: 'CHEMICAL ENGINEERING', mark: '◇', color: 'mint' },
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