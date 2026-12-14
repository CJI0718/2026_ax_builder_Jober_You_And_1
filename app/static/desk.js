// 거래처·월별 목록의 필터와 파일 업로드. 검색은 현재 페이지의 가상 자료만 사용한다.
const search = document.querySelector('#client-find');
if (search) {
  const clients = [...document.querySelectorAll('.client-row')];
  const filters = [...document.querySelectorAll('[data-state]')];
  const simplify = s => s.normalize('NFC').toLowerCase().replace(/\s/g, '');
  const matches = clients.map(el => simplify(el.textContent + el.dataset.files));
  const update = () => {
    const state = filters.find(b => b.getAttribute('aria-pressed') === 'true').dataset.state;
    const query = simplify(search.value);
    let visible = 0;
    clients.forEach((el, index) => {
      const status = el.dataset.status;
      const show = state === 'all' || state === status ||
        (state === 'todo' && ['office', 'check'].includes(status));
      el.hidden = !show || !matches[index].includes(query);
      if (!el.hidden) visible += 1;
    });
    document.getElementById('client-count').textContent = '사업장·귀속월 기준 ' + visible + '건';
    document.getElementById('client-empty').hidden = visible > 0;
  };
  filters.forEach(b => b.addEventListener('click', () => {
    filters.forEach(el => el.setAttribute('aria-pressed', String(el === b)));
    update();
  }));
  search.addEventListener('input', update);
  update();
}
const upload = document.querySelector('[data-upload]');
if (upload) {
  const input = upload.elements.file;
  const button = upload.querySelector('button');
  const label = button.textContent;
  const restore = () => {
    upload.removeAttribute('aria-busy');
    button.textContent = label;
    button.disabled = false;
    input.value = '';
    upload.classList.remove('hovering');
  };
  window.addEventListener('pageshow', restore);
  input.addEventListener('change', () => {
    if (!input.files.length || button.disabled) return;
    upload.setAttribute('aria-busy', 'true');
    button.textContent = input.files.length + '개 파일 읽는 중…';
    button.disabled = true;
    upload.requestSubmit();
  });
  document.addEventListener('dragover', e => {
    if (!e.dataTransfer.types.includes('Files')) return;
    e.preventDefault();
    upload.classList.add('hovering');
  });
  document.addEventListener('dragleave', e => {
    if (!e.relatedTarget) upload.classList.remove('hovering');
  });
  document.addEventListener('drop', e => {
    upload.classList.remove('hovering');
    if (!e.dataTransfer.files.length) return;
    e.preventDefault();
    input.files = e.dataTransfer.files;
    input.dispatchEvent(new Event('change'));
  });
}
