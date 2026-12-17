// 거래처·월별 목록의 필터와 파일 업로드. 검색은 현재 페이지의 가상 자료만 사용한다.
const cellNote = document.getElementById('cell-note');
if (cellNote) {
  let previousLink;
  const back = cellNote.querySelector('button');
  const peek = document.getElementById('scan-peek');
  document.querySelectorAll('.cell-link').forEach(link => {
    link.addEventListener('click', event => {
      const cell = document.getElementById(link.hash.slice(1));
      if (!cell) return;
      event.preventDefault();
      document.querySelectorAll('.rv .current').forEach(el => el.classList.remove('current'));
      previousLink = link;
      cell.classList.add('current');
      link.closest('tr, .att-item')?.classList.add('current');
      cell.closest('.origwrap').after(cellNote);
      const origin = link.textContent + ' · ' + (cell.textContent || '빈칸');
      cellNote.querySelector('span').textContent = link.dataset.item
        ? link.dataset.item + '  |  원본 한 칸에 여러 항목이 있어요. ' + origin
        : cell.classList.contains('formula') ? link.textContent + ' · 수식의 계산 결과가 저장되지 않았어요.'
        : cell.title + ' · ' + origin;
      if (peek) {
        const shot = cell.dataset.scan;
        const img = peek.querySelector('img');
        peek.hidden = !shot;
        peek.querySelector('b').textContent = shot ? cell.textContent : '';
        if (shot) {
          img.src = shot;
          cellNote.querySelector('span').textContent = cell.title + ' · ' + link.textContent;
        } else {
          img.removeAttribute('src');
          cellNote.querySelector('span').textContent += ' · 조각이 없어 원본 파일에서 확인해야 해요.';
        }
      }
      cellNote.hidden = false;
      cell.scrollIntoView({block: 'center', inline: 'nearest'});
      const frame = cell.closest('.origwrap');
      // 이전에 오른쪽 끝 칸을 봤어도 이번 칸이 첫 화면에 들어가면 행 번호와 성명을 함께 보여 준다.
      if (frame.scrollLeft > 0 && cell.getBoundingClientRect().right + frame.scrollLeft
          <= frame.getBoundingClientRect().left + frame.clientWidth) {
        frame.scrollLeft = 0;
      }
      back.focus({preventScroll: true});
    });
  });
  back.addEventListener('click', () => {
    if (previousLink) {
      previousLink.scrollIntoView({block: 'center'});
      previousLink.focus({preventScroll: true});
    }
  });
}
const search = document.querySelector('#client-find, #history-find, #check-find');
if (search) {
  const historyList = search.id === 'history-find';
  const prefix = search.id.split('-')[0];
  const clients = [...document.querySelectorAll('.' + prefix + '-row')];
  const filters = [...document.querySelectorAll('[data-state]')];
  const simplify = s => s.normalize('NFC').toLowerCase().replace(/\s/g, '');
  const period = document.getElementById('client-period');
  const reset = document.getElementById('client-clear');
  const matches = clients.map(el => simplify([el.textContent, el.dataset.files, el.dataset.dates].join(' ')));
  const selectState = button => {
    filters.forEach(el => el.setAttribute('aria-pressed', String(el === button)));
  };
  if (period && history.state?.desk) {
    const saved = history.state.desk;
    if ([...period.options].some(o => o.value === saved.period)) period.value = saved.period;
    selectState(filters.find(el => el.dataset.state === saved.filter) || filters[0]);
  }
  const update = () => {
    const state = filters.find(b => b.getAttribute('aria-pressed') === 'true')?.dataset.state || 'all';
    const query = simplify(search.value);
    const terms = period ? search.value.trim().split(/\s+/).map(simplify) : [query];
    const match = prefix === 'check' && window.payrollSourceQuery
      ? window.payrollSourceQuery(search.value)
      : text => terms.every(t => text.includes(t));
    let visible = 0, ready = 0, sent = 0, held = 0, deferred = 0;
    clients.forEach((el, index) => {
      const status = el.dataset.status;
      const show = prefix === 'client' && ['ready','sent','deferred'].includes(state)
        ? Number(el.dataset[state]) > 0
        : state === 'all' || state === status || (state === 'todo' && ['office', 'check'].includes(status));
      el.hidden = !show || (period?.value && el.dataset.period !== period.value)
        || !match(matches[index]);
      if (!el.hidden) {
        visible += 1;
        ready += Number(el.dataset.ready || 0);
        sent += Number(el.dataset.sent || 0);
        held += Number(el.dataset.hold || 0);
        deferred += Number(el.dataset.deferred || 0);
      }
    });
    const count = document.getElementById(prefix + '-count');
    count.textContent = prefix === 'check' ? (query ? '검색 결과 ' + visible + '명' : '')
      : historyList ? '발송 시도 ' + visible + '건'
        : '회사·귀속월 ' + visible + '개 · 발송 가능 ' + ready + '건 · 보류 ' + held + '건 · 보냄 ' + sent + '건'
          + (deferred ? ' · 발송 전 확인 ' + deferred + '건' : '');
    if (reset) reset.disabled = !query && !period.value && state === 'all';
    document.getElementById(prefix + '-empty').hidden = visible > 0;
  };
  const remember = () => {
    if (!period) return;
    // 검색어에는 회사명이나 파일명이 들어갈 수 있다. 주소와 저장소에 남기지 않는다.
    const filter = filters.find(b => b.getAttribute('aria-pressed') === 'true')?.dataset.state || 'all';
    history.replaceState({...history.state, desk: {filter, period: period.value}}, '');
  };
  filters.forEach(b => b.addEventListener('click', () => {
    selectState(b);
    update();
    remember();
  }));
  period?.addEventListener('change', () => { update(); remember(); });
  reset?.addEventListener('click', () => {
    period.value = '';
    search.value = '';
    selectState(filters[0]);
    update();
    remember();
    search.focus();
  });
  search.addEventListener('input', update);
  window.addEventListener('pageshow', update);
  update();
}
document.querySelectorAll('form[data-save]').forEach(form => {
  const button = form.querySelector('button');
  const label = button.textContent;
  form.addEventListener('submit', event => {
    if (button.disabled) return event.preventDefault();
    form.setAttribute('aria-busy', 'true');
    button.disabled = true;
    button.textContent = '명세서와 엑셀을 묶는 중…';
  });
  window.addEventListener('pageshow', () => {
    form.removeAttribute('aria-busy');
    button.disabled = false;
    button.textContent = label;
  });
});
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

const rosterForm = document.getElementById('roster-send');
const rosterAll = document.getElementById('roster-all');
if (rosterAll) {
  const picks = [...rosterForm.querySelectorAll('[name=rid]:enabled')];
  const sum = document.getElementById('roster-sum');
  const action = rosterForm.querySelector('[type=submit]');
  const upload = document.querySelector('.roster-import [name=roster]');
  const update = () => {
    const newFile = !!upload.files.length;
    document.getElementById('roster-recheck').hidden = !newFile;
    rosterForm.hidden = newFile;
    const selected = picks.filter(row => row.checked);
    rosterAll.checked = selected.length === picks.length;
    rosterAll.indeterminate = selected.length > 0 && !rosterAll.checked;
    const net = selected.reduce((acc, row) => acc + Number(row.dataset.net), 0);
    sum.textContent = selected.length
      ? selected.length + '명 선택 · ' + net.toLocaleString('ko-KR') + '원'
      : '보낼 직원 선택';
    action.disabled = newFile || !selected.length;
  };
  upload.addEventListener('change', update);
  rosterAll.addEventListener('change', () => {
    for (const row of picks) row.checked = rosterAll.checked;
  });
  rosterForm.addEventListener('change', update);
  rosterForm.addEventListener('submit', event => {
    update();
    if (action.disabled || !confirm(sum.textContent + '\n명부와 대조한 번호로 ' +
        rosterForm.elements.channel.value + ' 모의 발송을 기록할까요? 실제 전송은 없어요.')) {
      event.preventDefault();
    } else {
      action.disabled = true;
    }
  });
  window.addEventListener('pageshow', update);
  update();
}
