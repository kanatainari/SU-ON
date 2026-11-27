(() => {
  'use strict';

  const unknown = '미확인';
  const escape = value => String(value ?? '').replace(/[&<>"']/g, char =>
    ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[char]);
  const text = value => escape(value || unknown);

  function link(url, label, className = '') {
    try {
      const parsed = new URL(url);
      if (parsed.protocol !== 'https:' && parsed.protocol !== 'http:') return '';
      return `<a class="${className}" href="${escape(parsed.href)}" target="_blank" rel="noopener noreferrer">${escape(label)}</a>`;
    } catch {
      return '';
    }
  }

  function tags(values) {
    return values?.length
      ? `<ul class="certificate-tags">${values.map(value => `<li>${text(value)}</li>`).join('')}</ul>`
      : `<p>${unknown}</p>`;
  }

  function create(root, certifications) {
    const records = new Map(certifications.map(record => [record.id, record]));
    const dialog = document.createElement('dialog');
    dialog.className = 'certificate-dialog';
    dialog.innerHTML = `
      <div class="certificate-dialog-header">
        <button type="button" class="icon-button" aria-label="닫기" autofocus>×</button>
        <h2></h2>
      </div>
      <div class="certificate-dialog-content"></div>`;
    const title = dialog.querySelector('h2');
    title.id = 'certificate-title';
    dialog.setAttribute('aria-labelledby', title.id);
    const content = dialog.querySelector('.certificate-dialog-content');
    dialog.querySelector('button').addEventListener('click', () => dialog.close());
    dialog.addEventListener('click', event => {
      if (event.target !== dialog) return;
      const bounds = dialog.getBoundingClientRect();
      if (event.clientX < bounds.left || event.clientX > bounds.right ||
          event.clientY < bounds.top || event.clientY > bounds.bottom) dialog.close();
    });
    document.body.append(dialog);

    root.addEventListener('click', event => {
      const button = event.target.closest('[data-certificate-id]');
      const record = button && records.get(button.dataset.certificateId);
      if (!record || dialog.open) return;
      const official = link(record.officialUrl, '공식 홈페이지 바로가기 ↗', 'primary-button');
      title.textContent = record.name || unknown;
      content.innerHTML = `
        <p class="certificate-english" lang="en">${text(record.englishName)}</p>
        <p class="certificate-meta">${text(record.type)} · ${text(record.organization)}</p>
        <hr>
        <section><h3>자격증 소개</h3><p>${text(record.description)}</p></section>
        <section><h3>주요 평가 분야</h3>${tags(record.examTopics)}</section>
        <section><h3>관련 진로</h3>${tags(record.relatedCareers)}</section>
        <section class="certificate-recommendation">
          <h3>추천 준비 시기 <small>SU-ON 자체 추천</small></h3>
          <p>${text(record.recommendedPeriod)}</p>
        </section>
        <section>
          ${official || '<p>공식 홈페이지 미확인</p>'}
        </section>`;
      dialog.showModal();
      content.scrollTop = 0;
    });

    return {
      list: () => certifications.length ? certifications.map(record => `
        <button type="button" class="gitem" data-certificate-id="${escape(record.id)}" aria-haspopup="dialog">
          <span><strong>${text(record.name)}</strong><small class="muted">${text(record.organization)}</small></span>
          <span aria-hidden="true">＋</span>
        </button>`).join('') : '<p>등록된 자격증 정보가 없습니다.</p>',
      isOpen: () => dialog.open
    };
  }

  window.SuonCertifications = { create };
})();
