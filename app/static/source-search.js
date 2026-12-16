// PC와 모바일에서 이름과 원본 위치를 같이 찾는다. 검색어는 이 화면에서만 사용한다.
window.payrollSourceQuery = function (value) {
  const compact = s => s.normalize('NFC').toLowerCase().replace(/\s/g, '');
  const terms = value.trim().replace(/(\d)\s+([쪽행열])/g, '$1$2').split(/\s+/).map(compact);
  const hasLocation = terms.some(t => /^\d+[쪽행열]$/.test(t));
  const tests = terms.map(term => {
    if (!/^\d+[쪽행열]$/.test(term)) return text => text.includes(term);
    // 5쪽과 15쪽, 1행과 11행을 구분한다.
    const position = new RegExp('(^|[^0-9])' + term);
    return text => position.test(text);
  });
  const whole = compact(value);
  return text => (!hasLocation && text.includes(whole)) || tests.every(test => test(text));
};

document.querySelectorAll('.moffice .source-search').forEach(box => {
  const input = box.querySelector('input');
  const result = box.querySelector('[role="status"]');
  const reset = box.querySelector('button');
  const entries = [...box.closest('details').querySelectorAll('a.source-item')];
  const texts = entries.map(a => a.textContent.normalize('NFC').toLowerCase().replace(/\s/g, ''));
  function update() {
    const matches = window.payrollSourceQuery(input.value);
    let count = 0;
    entries.forEach((a, i) => {
      a.hidden = !matches(texts[i]);
      if (!a.hidden) count += 1;
    });
    const active = !!input.value.trim();
    reset.disabled = !active;
    const found = count ? '전체 ' + entries.length + '건 중 ' + count + '건' : '일치하는 내역이 없어요.';
    result.textContent = active ? found + ' · 문의 초안에는 전체 내역이 들어가요.' : '';
  }
  reset.addEventListener('click', () => {
    input.value = '';
    update();
    input.focus();
  });
  input.addEventListener('input', update);
  window.addEventListener('pageshow', update);
  update();
  box.hidden = false;
});
