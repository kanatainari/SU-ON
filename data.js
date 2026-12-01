window.SuonData = (() => {
  function todayInSeoul() {
    const parts = new Intl.DateTimeFormat('en', {timeZone:'Asia/Seoul',year:'numeric',month:'2-digit',day:'2-digit'})
      .formatToParts(new Date());
    return ['year','month','day'].map(key => parts.find(part => part.type === key).value).join('-');
  }
  const today = todayInSeoul();
  const categories = {
    COMPETITION:'공모전 및 경진대회', HACKATHON:'해커톤', TRAINING:'국내외 연수',
    GLOBAL_EXCHANGE:'교환학생 및 해외 탐방', CAREER_EDUCATION:'직무교육 및 실무교육',
    CERTIFICATION:'자격증 취득 프로그램', INTERNSHIP:'인턴십 및 현장실습', MENTORING:'멘토링',
    STUDENT_ACTIVITY:'학생 동아리 및 서포터즈', VOLUNTEERING:'봉사활동', STARTUP:'창업 지원 프로그램',
    SEMINAR:'취업 특강 및 세미나', SCHOLARSHIP:'장학금 및 활동비 지원'
  };
  const safeURL = value => {
    try { const url = new URL(value); return ['http:','https:'].includes(url.protocol) && !url.username && !url.password ? url.href : ''; }
    catch { return ''; }
  };
  const openStatuses = ['OPEN','FIRST_COME','ALWAYS_OPEN'];
  function mapProgram(item, orderIndex) {
    const tags = [...new Set([item.category, ...(item.categories || [])])].map(code => categories[code]).filter(Boolean);
    return {
      id:item.id, title:item.title, site:item.site, org:[item.organizer || item.site,item.department].filter(Boolean).join(' · '),
      description:item.summary || '', target:item.target || '', searchText:item.search_text || '', tags,
      start:item.program_start || '', end:item.program_end || '', recruitStart:item.apply_start || '',
      deadline:item.apply_end || '', created:item.created_date || '', orderIndex,
      hasExactDeadline:Boolean(item.apply_end),
      hasExactProgramPeriod:Boolean(item.program_start && item.program_end && item.program_start <= item.program_end),
      isClosed:['CLOSED','CANCELLED'].includes(item.recruitment_status),
      isOpen:openStatuses.includes(item.recruitment_status),
      recruitmentStatus:item.recruitment_status, recruitmentDisplay:item.recruitment_display,
      recruitmentRefreshAt:item.recruitment_refresh_at,
      recruitmentPeriodConflict:item.recruitment_period_conflict===true,
      activityStatus:item.activity_status, noticeKind:item.notice_kind, verificationStatus:item.verification_status,
      explorable:item.explorable!==false,
      color:['mint','peach','lavender','blue','sand','pink'][orderIndex % 6], mark:'✧',
      location:item.location || '', capacity:item.capacity || '',
      link:safeURL(item.link), posterUrl:safeURL(item.poster_url), applicationUrl:safeURL(item.application_url)
    };
  }
  async function fetchPrograms(apiBase, fetcher = fetch) {
    const found = new Map();
    for (let page = 1; page <= 10000; page++) {
      const response = await fetcher(`${apiBase}/programs?page=${page}&page_size=100`, {cache:'no-store'});
      if (!response.ok) throw new Error('Program catalog unavailable');
      const data = await response.json();
      if (!Array.isArray(data.items) || !Number.isInteger(data.total) || data.total < 0) throw new Error('Invalid program catalog');
      for (const item of data.items) {
        if (!Number.isInteger(item.id) || item.id <= 0) throw new Error('Invalid program ID');
        found.set(item.id, mapProgram(item, found.size));
      }
      if (data.items.length < 100 || page * 100 >= data.total) return [...found.values()];
    }
    throw new Error('Program catalog pagination limit');
  }
  return {
    today,
    user: { name: '김수온', grade: 3, major: '컴퓨터공학과', career: '프론트엔드 개발자' },
    programs: [], fetchPrograms, mapProgram, todayInSeoul,
    keywords: Object.values(categories),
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
      liked: [],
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
