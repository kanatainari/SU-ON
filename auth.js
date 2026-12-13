(() => {
  'use strict';
  const CAREER_KEY = 'suon.guest.career';

  function getGuestCareer() {
    try { return localStorage.getItem(CAREER_KEY) || '선택 안됨'; } catch { return '선택 안됨'; }
  }

  function getAuth() {
    const token = sessionStorage.getItem('suon_token') || '';
    return {
      token,
      studentId: sessionStorage.getItem('suon_student_id') || '',
      name: sessionStorage.getItem('suon_display_name') || '',
      grade: token ? (sessionStorage.getItem('suon_grade') || '') : '',
      major: token ? (sessionStorage.getItem('suon_major') || '') : '',
      career: token ? (sessionStorage.getItem('suon_career') || '') : getGuestCareer()
    };
  }

  window.SuonAuth = { getAuth, CAREER_KEY };
})();