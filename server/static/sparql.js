// 낱말 뒤의 을/를(받침에 맞게). 한글이 아니면 '을(를)'
function eul(w) {
  var c = (w || '').trim().slice(-1), n = c.charCodeAt(0) - 0xAC00;
  if (n < 0 || n > 11171) return w + '을(를)';
  return w + (n % 28 ? '을' : '를');
}

// SPARQL 화면(결정 44): 물음 단추를 누르면 아래의 물음 한 줄 · 질의문 · 결과가 바뀐다.
// 쪽이 미리 정해 둔 것: API · CSRF · QS(물음) · SLOTS(대상의 값) · NODES(id -> [이름, 하위 클래스]) · FRAMES(프레임 id -> 이미지 주소)
// · IDBASE · SITE(RDF 이름의 바탕 + '/', D-0016) · HERE(이 사이트의 앞머리 + '/') · INPUT · PFX(접두어) · DBS(AKS DB)
// · FIRST(노드 화면에서 넘어온 질의, 장면이면 {pick: 물음 차례, value: 씬 id})
(function () {
  'use strict';
  var $ = function (id) { return document.getElementById(id); };
  var qv = $('qv'), qt = $('q'), res = $('res'), st = $('st'), ask = $('ask'), note = $('qnote'), editBtn = $('edit');
  var cur = null, value = '', editing = false, seq = 0;
  var HEAD = {
    scene: '씬', status: '신분', item: '요소', kind: '종류', colors: '색', record: 'AKS 레코드', frame: '프레임',
    seenInScenes: '나온 씬 수', norm: '규범(근거가 말하는 것)', scenes: '씬 수', work: '저작', wornBy: '입은 · 쓴 신분',
    observation: 'LLM이 화면에서 본 것', video: '영상', timecode: '타임코드', a: 'A', relation: '관계', b: 'B', quote: '근거의 글귀',
    source: '근거 자료', how: '어디서', db: 'DB', evidenceStatus: '근거 상태', ritual: '의례', missing: '보이지 않는 것',
    judgement: '판정', works: '저작 수', topics: '주제', verification: '검증', 'class': '상위 클래스', subclass: '하위 클래스',
    nodes: '정식 노드', proposed: '제안 노드', records: '레코드 수', reason: '제안 까닭', items: '검수 항목', judged: '판정함',
    match: '일치', differ: '차이', noEvidence: '근거 없음', wrongElement: '요소가 틀림',
    layer: '층', order: '차례', name: '이름', detail: '덧붙임', reenacted: '재현 장면', clothing: '복장 · 복식', wearers: '입는 신분 · 역할'
  };

  function esc(s) {
    return String(s).replace(/[&<>"']/g, function (c) { return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]; });
  }
  // 글자 리터럴 안에 넣을 값: 제어 글자를 빼고 역슬래시 · 따옴표를 이스케이프한다
  function lit(v) { return String(v).replace(/[\u0000-\u001f]/g, '').replace(/\\/g, '\\\\').replace(/"/g, '\\"'); }
  function josa(w, pair) {
    var ab = pair.split('/'), ch = w ? w.charCodeAt(w.length - 1) : 0;
    if (ch < 0xAC00 || ch > 0xD7A3) return ab[0] + '(' + ab[1] + ')';
    return ((ch - 0xAC00) % 28) ? ab[0] : ab[1];
  }
  function build() { return cur ? cur.query.split('{{T}}').join(lit(value)) : qt.value; }

  function showQuery(flash) {
    qv.innerHTML = cur.query.split('\n').map(function (ln) {
      var h = esc(ln).split('{{T}}').join('<b>' + esc(lit(value)) + '</b>') || ' ';
      return ln.indexOf('{{T}}') >= 0 ? '<span class="ln hl' + (flash ? ' flash' : '') + '" title="대상을 바꾸면 이 줄이 바뀝니다">' + h + '</span>'
        : '<span class="ln">' + h + '</span>';
    }).join('');
    qt.value = build();
  }

  function setEditing(on) {
    editing = on;
    qt.hidden = !on; qv.hidden = on;
    editBtn.textContent = on ? (cur ? '물음의 틀로 돌아가기' : '질의문을 직접 쓰는 중') : '질의문 고치기';
    editBtn.disabled = on && !cur;
  }

  function askLine() {
    ask.innerHTML = '';
    var m = cur.ask.match(/^(.*?)\{t\}(?:\{([^}]+)\})?(.*)$/);
    if (!m) { ask.textContent = cur.ask; return; }
    var opts = SLOTS[cur.slot] || [], el, tail = document.createElement('span');
    if (cur.slot === '요소') {
      el = document.createElement('input');
      el.setAttribute('list', 'slotlist'); el.size = 12; el.setAttribute('aria-label', '요소 이름');
    } else {
      el = document.createElement('select'); el.setAttribute('aria-label', cur.slot);
      opts.forEach(function (o) {
        var op = document.createElement('option'); op.value = o[0]; op.textContent = (o[2] ? o[2] + ' · ' : '') + o[0] + ' (' + o[1] + ')'; el.appendChild(op);
      });
    }
    el.className = 'slot'; el.value = value;
    function tailText() { tail.textContent = (m[2] ? josa(value, m[2]) : '') + m[3]; }
    function changed() {
      var v = el.value.trim();
      if (!v || v === value) return;
      value = v; tailText(); setEditing(false); showQuery(true); run();
    }
    el.addEventListener('change', changed);
    el.addEventListener('keydown', function (e) { if (e.key === 'Enter') { e.preventDefault(); changed(); } });
    ask.appendChild(document.createTextNode(m[1]));
    var wrap = document.createElement('span'); wrap.className = 'slotwrap';
    wrap.appendChild(el); ask.appendChild(wrap); tailText(); ask.appendChild(tail);
    var hint = document.createElement('span'); hint.className = 'muted small';
    hint.textContent = cur.slot === '요소' ? '  이름을 적으면서 고르세요' : '  ' + eul(cur.slot) + ' 바꿔 보세요(괄호 안은 결과 수)';
    ask.appendChild(hint);
  }

  function pick(i, byUser, v) {
    cur = QS[i];
    Array.prototype.forEach.call(document.querySelectorAll('.qb'), function (b) { b.classList.toggle('on', +b.getAttribute('data-i') === i); });
    var opts = SLOTS[cur.slot] || [];
    value = v || (cur.slot ? (opts.length ? opts[0][0] : cur.sample) : '');
    askLine();
    note.textContent = cur.note || '';
    $('normnote').hidden = !cur.norm;
    setEditing(false); showQuery(false); run();
    if (byUser) ask.scrollIntoView({ behavior: 'smooth', block: 'start' });
  }

  function nodeCell(id) {
    var n = NODES[id];
    if (!n) return null;
    if (FRAMES[id]) {
      return '<a href="' + esc(FRAMES[id]) + '" target="_blank" title="' + esc(n[0]) + '"><img class="thumb" loading="lazy" src="' + esc(FRAMES[id]) + '" alt="' + esc(id) + '"></a>';
    }
    var small = (n[1] === 'scene' || n[1] === 'work') ? '' : ' <span class="muted small">' + esc(id) + '</span>';
    return '<a href="' + esc(IDBASE + id) + '">' + esc(n[1] === 'scene' ? id : n[0]) + '</a>' + small;
  }

  function cell(t, v, row, vars) {
    if (!t) return '';
    if (t.type === 'uri') {
      if (t.short) { var h = nodeCell(t.short); if (h) return h; }
      for (var i = 0; i < PFX.length; i++) {
        if (t.value.indexOf(PFX[i][0]) === 0 && PFX[i][1] !== 'id') return esc(PFX[i][1] + ':' + t.value.slice(PFX[i][0].length));
      }
      if (!/^https?:[/][/]/i.test(t.value)) return esc(t.value);
      // 우리 바탕의 이름(스키마 판 · 근거 그림 · 그래프에 없는 노드)은 사이트 안 주소로 연다: 바탕이 localhost여도 이 사이트에서 열리게
      if (SITE && t.value.indexOf(SITE) === 0) {
        return '<a href="' + esc(HERE + t.value.slice(SITE.length)) + '" target="_blank">' + esc(t.value) + '</a>';
      }
      var href = t.value, label = t.value, bare = t.value.replace(/^https?:[/][/]/i, '');
      DBS.forEach(function (p) { if (bare.indexOf(p[0]) === 0) label = p[1]; });
      if (v === 'video') {
        label = '영상 열기';
        var k = vars.indexOf('timecode'), tc = k >= 0 && row[k] ? row[k].value : '';
        if (tc && /youtu/.test(href)) {
          var secs = tc.split(':').reduce(function (a, x) { return a * 60 + (+x || 0); }, 0);
          href += (href.indexOf('?') >= 0 ? '&' : '?') + 't=' + secs + 's';
          label = tc + '부터 열기';
        }
      }
      return '<a href="' + esc(href) + '" target="_blank" rel="noopener noreferrer">' + esc(label) + '</a>';
    }
    var s = t.value;
    if (v === 'colors' || v === 'wornBy' || v === 'topics') s = s.split(/ · |, /).filter(Boolean).join(' · ');
    if (v === 'source' && INPUT && /^[A-Z]\d-\d\d/.test(s)) return '<a href="' + esc(INPUT + s) + '">' + esc(s) + '</a>';
    return esc(s);
  }

  async function run() {
    var my = ++seq, query = editing ? qt.value : build();
    st.textContent = '실행 중…';
    var t0 = performance.now(), d;
    try {
      var r = await fetch(API, { method: 'POST', headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
        body: 'query=' + encodeURIComponent(query) + '&csrf=' + encodeURIComponent(CSRF) });
      d = await r.json();
    } catch (e) { d = { error: '서버에 연결하지 못했습니다. 세션이 끝났으면 다시 로그인한 뒤 화면을 새로 고치세요.' }; }
    if (my !== seq) return;
    var ms = Math.round(performance.now() - t0);
    if (d.error) { st.textContent = ''; res.innerHTML = '<p class="err">' + esc(d.error) + '</p>'; return; }
    if (d.type === 'ask') { st.textContent = ms + 'ms'; res.innerHTML = '<p><b>' + d.boolean + '</b></p>'; return; }
    if (d.type === 'graph') {
      st.textContent = d.triples + '개 트리플' + (d.truncated ? '(잘림)' : '') + ' · ' + ms + 'ms';
      res.innerHTML = '<pre>' + esc(d.turtle) + '</pre>'; return;
    }
    st.textContent = d.rows.length + '행' + (d.truncated ? '(잘림)' : '') + ' · ' + ms + 'ms';
    if (!d.rows.length) {
      res.innerHTML = '<p class="muted">결과 없음' + (cur && cur.slot ? '. 이 대상에 해당하는 것이 그래프에 없습니다. 대상을 바꿔 보세요.' : '') + '</p>';
      return;
    }
    var h = '<table class="qres"><tr>' + d.vars.map(function (v) {
      return '<th title="?' + esc(v) + '">' + esc(HEAD[v] || v) + (HEAD[v] ? '<br><span class="muted small">?' + esc(v) + '</span>' : '') + '</th>';
    }).join('') + '</tr>';
    d.rows.forEach(function (row) {
      h += '<tr>' + row.map(function (c, i) { return '<td>' + cell(c, d.vars[i], row, d.vars) + '</td>'; }).join('') + '</tr>';
    });
    res.innerHTML = h + '</table>';
  }

  Array.prototype.forEach.call(document.querySelectorAll('.qb'), function (b) {
    b.addEventListener('click', function () { pick(+b.getAttribute('data-i'), true); });
  });
  $('run').addEventListener('click', run);
  editBtn.addEventListener('click', function () {
    if (!cur) return;
    if (editing) { setEditing(false); showQuery(false); run(); } else { qt.value = build(); setEditing(true); qt.focus(); }
  });
  $('free').addEventListener('click', function () {
    cur = null;
    Array.prototype.forEach.call(document.querySelectorAll('.qb'), function (b) { b.classList.remove('on'); });
    ask.textContent = '질의문을 직접 씁니다.'; note.textContent = '아래 칸에 SELECT, ASK, CONSTRUCT, DESCRIBE 질의를 쓰고 ‘실행’을 누르세요.';
    $('normnote').hidden = true;
    qt.value = '# 이름으로 노드 찾기\nSELECT ?item ?kind WHERE {\n  ?item rdfs:label "활옷"@ko ; tric:subclassName ?kind .\n}';
    setEditing(true); res.innerHTML = ''; st.textContent = ''; qt.focus();
  });
  qt.addEventListener('keydown', function (e) { if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') run(); });

  if (FIRST && FIRST.pick != null) {  // 장면 노드에서 넘어옴(v0.8.3): 그 장면을 고른 '이 장면의 그래프'
    pick(FIRST.pick, false, FIRST.value);
  } else if (FIRST) {
    cur = null; ask.textContent = FIRST.ask; note.textContent = '';
    qt.value = FIRST.query; setEditing(true); run();
  } else {
    pick(0);
  }
})();
