(() => {
 'use strict';
 const CAREER_KEY = 'suon.guest.career';

 function getGuestCareer(){
   try { return localStorage.getItem(CAREER_KEY) || '프론트엔드 개발자'; } catch { return '프론트엔드 개발자'; }
 }

 function getAuth(){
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
