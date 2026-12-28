// 올리기 화면.
(function () {
  var CSRF = (document.querySelector('meta[name=csrf]') || {}).content || '';
  var $ = function (id) { return document.getElementById(id); };
  var kindSel = $('kind'), files = $('files'), st = $('st'), go = $('go'), tclist = $('tclist'), dup = $('dup');
  var pending = null;

  function grp() { return (document.querySelector('input[name=grp]:checked') || {}).value || 'scene'; }
  function dupLine(text, ids) {
    var p = document.createElement('p');
    p.className = 'warnline';
    p.appendChild(document.createTextNode(text + ' '));
    (ids || []).forEach(function (id) {
      var a = document.createElement('a');
      a.href = INPUT + id; a.target = '_blank'; a.rel = 'noopener'; a.textContent = id + ' 보기';
      p.appendChild(a); p.appendChild(document.createTextNode(' '));
    });
    dup.appendChild(p);
  }
  function reset() { pending = null; go.textContent = '올리기'; dup.innerHTML = ''; st.textContent = ''; st.style.color = ''; }

  function eventRow() {
    var row = $('h_work_event_row'), nat = $('w_nature');
    if (!row || !nat) return;
    var on = nat.value === '재현 행사 · 시연';
    row.style.display = on ? '' : 'none';
    if (!on) $('h_work_event').value = '';
  }
  if ($('w_nature')) { $('w_nature').addEventListener('change', eventRow); eventRow(); }

  function show() {
    var k = KINDS[kindSel.value];
    var vis = { 'g-scene': k.scene, 'g-src': !k.scene, 'g-item': !k.scene && k.images, 'g-text': k.text,
                'g-urls': k.urls, 'g-img': k.images };
    Object.keys(vis).forEach(function (c) {
      document.querySelectorAll('.' + c).forEach(function (el) { el.style.display = vis[c] ? '' : 'none'; });
    });
    var roles = (kindSel.value === 'E1' && grp() === 'evidence') ? ['근거'] : k.roles;
    document.querySelectorAll('input[name=role]').forEach(function (el) { el.checked = roles.indexOf(el.value) >= 0; });
    var note = $('kindnote');
    if (note) note.style.display = (kindSel.value === 'E1' && grp() === 'scene') ? '' : 'none';
    tcs();
  }

  function tcFromName(n) {
    var m = n.match(/(\d{6}|\d{4})(?=\D*$)/);
    if (!m) return '';
    var d = m[1];
    return d.length === 6 ? d.slice(0, 2) + ':' + d.slice(2, 4) + ':' + d.slice(4) : d.slice(0, 2) + ':' + d.slice(2);
  }

  function tcs() {
    var k = KINDS[kindSel.value];
    tclist.innerHTML = '';
    Array.prototype.forEach.call(files.files || [], function (f, i) {
      var row = document.createElement('div');
      row.textContent = (i + 1) + '. ' + f.name + ' (' + Math.round(f.size / 1024) + ' KB) ';
      if (k.timecode) {
        var inp = document.createElement('input');
        inp.size = 8; inp.className = 'tc'; inp.placeholder = '타임코드'; inp.value = tcFromName(f.name);
        row.appendChild(inp);
      }
      tclist.appendChild(row);
    });
  }

  function val(id) { var el = $(id); return el ? el.value.trim() : ''; }
  function checked(name) {
    return Array.prototype.map.call(document.querySelectorAll('input[name=' + name + ']:checked'), function (e) { return e.value; });
  }

  async function post(path, params) {
    var body = Object.keys(params).map(function (k) { return encodeURIComponent(k) + '=' + encodeURIComponent(params[k]); }).join('&');
    var r = await fetch(API + path, { method: 'POST', headers: { 'Content-Type': 'application/x-www-form-urlencoded' }, body: body });
    var d = {};
    try { d = await r.json(); } catch (e) { d = { error: '서버의 답을 읽지 못했습니다(HTTP ' + r.status + ')' }; }
    if (!r.ok || d.error) { var er = new Error(d.error || ('HTTP ' + r.status)); er.info = d; throw er; }
    return d;
  }

  async function finish(t, data) {
    st.textContent = '마치는 중…';
    try {
      var fin = await post('/' + t + '/finish', { csrf: CSRF, data: JSON.stringify(data) });
      st.textContent = fin.id + '로 올렸습니다. 자료 화면으로 갑니다…';
      location.href = fin.url;
    } catch (e) {
      var info = e.info || {};
      var ids = (info.same || []).map(function (x) { return x.id; });
      if (info.warn) {
        dup.innerHTML = '';
        dupLine(e.message, ids);
        pending = { t: t, data: data };
        go.textContent = '그래도 올리기';
        st.textContent = '겹치는 자료가 있어 아직 올리지 않았습니다. 위의 자료를 확인하고, 다른 자료가 맞으면 ‘그래도 올리기’를 누르세요.';
        st.style.color = '#9a6b00';
        go.disabled = false;
        return;
      }
      if (ids.length) { dup.innerHTML = ''; dupLine('이미 있는 자료:', ids); }
      throw e;
    }
  }

  async function send() {
    var k = KINDS[kindSel.value];
    var list = Array.prototype.slice.call(files.files || []);
    if (k.images && !list.length) { st.textContent = '이미지를 고르세요'; return; }
    go.disabled = true;
    if (pending) {
      var p = pending;
      pending = null;
      p.data.force = true;
      try { await finish(p.t, p.data); } catch (e) { fail(e); }
      return;
    }
    dup.innerHTML = '';
    st.style.color = '';
    try {
      st.textContent = '시작…';
      var t = (await post('/start', { csrf: CSRF, kind: kindSel.value })).token;
      for (var i = 0; i < list.length; i++) {
        st.textContent = '이미지 ' + (i + 1) + '/' + list.length + ' 보내는 중…';
        var r = await fetch(API + '/' + t + '/file?csrf=' + encodeURIComponent(CSRF) + '&name=' + encodeURIComponent(list[i].name),
          { method: 'POST', headers: { 'Content-Type': 'application/octet-stream' }, body: list[i] });
        var d = {};
        try { d = await r.json(); } catch (e) { d = { error: 'HTTP ' + r.status }; }
        if (!r.ok || d.error) throw new Error(list[i].name + ': ' + (d.error || r.status));
        if (d.same && d.same.length) dupLine((i + 1) + '번째 이미지(' + list[i].name + ')는 이미 있는 자료의 이미지와 같습니다.', d.same);
      }
      var topic = checked('topic').concat(val('topic_more').split(/[,·]/).map(function (s) { return s.trim(); }).filter(Boolean));
      var nature = val('w_nature') + (val('w_nature_more') ? '(' + val('w_nature_more') + ')' : '');
      var data = {
        title: val('title'), topic: topic, roles: checked('role'), note: val('note'), license: val('license'),
        work: { title: val('w_title'), url: val('w_url'), nature: nature, channel: val('w_channel'), date: val('w_date'), episode: val('w_episode') },
        scene: { start: val('s_start'), end: val('s_end'), desc: val('s_desc') },
        sequence: { name: val('q_name'), order: val('q_order') },
        human: { people: val('h_people'), groups: val('h_groups'), events: val('h_events'), places: val('h_places'),
                 procedure: val('h_procedure'), procedure_basis: val('h_procedure_basis'), work_event: val('h_work_event') },
        source: { org: val('r_org'), db: val('r_db'), url: val('r_url') },
        item: { caption: val('i_caption'), holder: val('i_holder'), period: val('i_period'), biblio: val('i_biblio') },
        related_elements: val('related'), body: val('body'), urls: val('urls'),
        timecodes: Array.prototype.map.call(document.querySelectorAll('#tclist input.tc'), function (e) { return e.value.trim(); })
      };
      await finish(t, data);
    } catch (e) { fail(e); }
  }

  function fail(e) {
    st.textContent = '올리지 못함: ' + e.message;
    st.style.color = '#a33';
    go.textContent = '올리기';
    go.disabled = false;
  }

  function group() {
    var g = grp();
    var first = null;
    Array.prototype.forEach.call(kindSel.options, function (o) {
      var on = (o.getAttribute('data-grp') || '').split(' ').indexOf(g) >= 0;
      o.hidden = !on; o.disabled = !on;
      if (on && first === null) first = o.value;
    });
    if (kindSel.selectedOptions[0] && kindSel.selectedOptions[0].disabled) kindSel.value = first;
    show();
  }
  document.querySelectorAll('input[name=grp]').forEach(function (el) { el.addEventListener('change', function () { reset(); group(); }); });

  kindSel.addEventListener('change', function () { reset(); show(); });
  files.addEventListener('change', function () { reset(); tcs(); });
  go.addEventListener('click', send);
  if (typeof PRE === 'object' && PRE) {
    var pre = PRE.grp ? document.querySelector('input[name=grp][value="' + PRE.grp + '"]') : null;
    if (pre) pre.checked = true;
    if (PRE.related && document.getElementById('related')) document.getElementById('related').value = PRE.related;
  }
  group();
})();
