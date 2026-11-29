// 위 메뉴의 남은 세션 시간(결정 40 -> D-0012). 서버가 넣은 남은 초(data-left)에서 1초마다 줄인다.
// 끝 10분 전부터 「연장」 단추가 보이고 누르면 지금부터 3시간으로 는다(POST /session/extend). 0이 되면 다시 로그인하는 링크를 보인다.
(function () {
  var el = document.getElementById('session-left');
  if (!el) return;
  var end = Date.now() + (parseInt(el.getAttribute('data-left'), 10) || 0) * 1000;
  var ext = document.getElementById('session-extend');
  function pad(n) { return (n < 10 ? '0' : '') + n; }
  if (ext) ext.addEventListener('submit', function (ev) {
    if (!window.fetch) return;
    ev.preventDefault();
    var body = new URLSearchParams(new FormData(ext)); body.append('ajax', '1');
    fetch(ext.action + '?ajax=1', { method: 'POST', body: body, credentials: 'same-origin' }).then(function (r) { return r.json(); }).then(function (d) {
      if (typeof d.left === 'number') { end = Date.now() + d.left * 1000; ext.hidden = true; el.style.color = ''; }
      else { el.textContent = d.error || '연장하지 못했습니다'; }
    }).catch(function () { el.textContent = '연결 문제로 연장하지 못했습니다. 화면을 새로 고치세요.'; });
  });
  function tick() {
    var s = Math.max(0, Math.round((end - Date.now()) / 1000));
    if (s <= 0) {
      if (ext) ext.hidden = true;
      el.textContent = '세션이 끝났습니다 · ';
      var a = document.createElement('a');
      a.href = el.getAttribute('data-login');
      a.textContent = '다시 로그인';
      a.style.color = '#ffd27a';
      el.appendChild(a);
      // 건의 · 판정 메모의 글은 남겨 두고 보내기만 막는다(복사해 두고 다시 로그인). 끝난 세션으로 보내면 글을 잃는다
      var btns = document.querySelectorAll('form[method=post] button');
      for (var i = 0; i < btns.length; i++) {
        if (btns[i].closest('header')) continue;  // 로그아웃 단추는 둔다
        btns[i].disabled = true; btns[i].title = '세션이 끝났습니다. 글을 복사해 두고 다시 로그인하세요.';
      }
      var memo = document.querySelector('form.judge-form textarea');
      if (memo && memo.value.trim()) {
        if (memo.form && memo.form.tricFold) memo.form.tricFold(false);
        var w = document.createElement('p'); w.className = 'err small';
        w.textContent = '세션이 끝나 판정을 저장할 수 없습니다. 메모를 복사해 두고 다시 로그인한 뒤 이 항목을 다시 여세요.';
        memo.parentNode.insertBefore(w, memo);
      }
      return;
    }
    el.textContent = '남은 시간 ' + Math.floor(s / 3600) + ':' + pad(Math.floor(s % 3600 / 60)) + ':' + pad(s % 60);
    var warn = s < 600;
    el.style.color = warn ? '#ffd27a' : '';
    if (ext) ext.hidden = !warn;
    setTimeout(tick, 1000);
  }
  tick();
})();

// 도움말 · 건의 상자(D-0012): 머리줄의 단추로 화면 위에 연다. 닫기 · Esc · 바깥을 누르면 닫힌다.
// 스크립트가 없어도 주소의 #help-box · #fb-box(CSS :target)로 열린다. 건의는 fetch로 보내 화면을 떠나지 않는다.
(function () {
  function open(id) {
    var m = document.getElementById(id);
    if (!m) return;
    m.classList.add('open');
    var t = m.querySelector('textarea');
    if (t) t.focus();
  }
  function closeAll() {
    Array.prototype.forEach.call(document.querySelectorAll('.modal.open'), function (m) { m.classList.remove('open'); });
    if (location.hash === '#help-box' || location.hash === '#fb-box') history.replaceState(null, '', location.pathname + location.search);
  }
  document.addEventListener('click', function (ev) {
    var a = ev.target.closest ? ev.target.closest('[data-box]') : null;
    if (a) { ev.preventDefault(); closeAll(); open(a.getAttribute('data-box')); return; }
    var c = ev.target.closest ? ev.target.closest('[data-close]') : null;
    if (c) { ev.preventDefault(); closeAll(); return; }
    if (ev.target.classList && ev.target.classList.contains('modal')) closeAll();
  });
  document.addEventListener('keydown', function (ev) { if (ev.key === 'Escape') closeAll(); });
  var f = document.querySelector('#fb-box form');
  if (!f || !window.fetch) return;
  var msg = f.querySelector('.fb-msg');
  f.addEventListener('submit', function (ev) {
    ev.preventDefault();
    var body = new URLSearchParams(new FormData(f)); body.append('ajax', '1');
    var btn = f.querySelector('button[type=submit]'); btn.disabled = true;
    fetch(f.action + '?ajax=1', { method: 'POST', body: body, credentials: 'same-origin' }).then(function (r) {
      return r.json().then(function (d) { return { ok: r.ok, d: d }; }, function () { return { ok: false, d: { error: '서버의 답을 읽지 못했습니다(HTTP ' + r.status + ')' } }; });
    }).then(function (x) {
      btn.disabled = false;
      if (x.ok && x.d.id) {
        f.text.value = '';
        msg.textContent = '받았습니다(#' + x.d.id + '). 닫아도 됩니다.';
        msg.style.color = '#2f6b3a';
      } else {
        msg.textContent = (x.d && x.d.error) || '보내지 못했습니다';
        msg.style.color = '#a33';
      }
    }).catch(function () { btn.disabled = false; msg.textContent = '연결 문제로 보내지 못했습니다. 글을 복사해 두고 다시 보내세요.'; msg.style.color = '#a33'; });
  });
})();

// 아래에 붙은 판단 칸 접기(v0.12.4, B-0031): 낮은 화면에서 검수 판정 · 사료 기준 승인 칸이 화면을 가리면 한 줄로 접는다.
// 접은 것은 이 브라우저(localStorage)가 칸마다(data-fold) 기억해 다음 항목에서도 접혀 있다. 저장소를 못 쓰면 이 화면에서만 접힌다.
// 메모 · 사유를 꼭 적어야 할 때, 세션이 끝났을 때, 주소가 칸 안을 가리킬 때는 스스로 펼친다(기억은 바꾸지 않음): form.tricFold(false)
(function () {
  function get(k) { try { return window.localStorage.getItem(k); } catch (e) { return null; } }
  function put(k, v) { try { if (v) window.localStorage.setItem(k, '1'); else window.localStorage.removeItem(k); } catch (e) {} }
  Array.prototype.forEach.call(document.querySelectorAll('form.judge[data-fold]'), function (f) {
    var b = f.querySelector('button.jfold');
    if (!b) return;
    var key = 'tric:fold:' + f.getAttribute('data-fold');
    function set(on) {
      f.classList.toggle('folded', on);
      b.textContent = on ? '펼치기' : '접기';
      b.setAttribute('aria-expanded', on ? 'false' : 'true');
    }
    f.tricFold = set;
    b.hidden = false;
    b.addEventListener('click', function () {
      var on = !f.classList.contains('folded');
      set(on); put(key, on);
    });
    if (get(key)) set(true);
  });
})();

// 검수 판정(결정 80 · 40의 9): 단추 하나를 누르면 저장된다. "차이"(정체 확인이면 "다른 대상") · "요소가 틀림"은 메모가 있어야
// 보낸다(서버도 같은 것을 본다). 메모가 비었으면 보내지 않고 메모 칸을 열어 무엇을 적을지 알린다.
(function () {
  var f = document.querySelector('form.judge-form');
  if (!f) return;
  var last = null, sent = false;
  var memoBox = document.getElementById('memo'), go = document.getElementById('memo-go');
  f.addEventListener('click', function (ev) {
    var b = ev.target && ev.target.closest ? ev.target.closest('button') : null;
    if (b) last = b;
  });
  f.addEventListener('submit', function (ev) {
    var b = ev.submitter || last;
    var need = b && b.getAttribute('data-need-memo');
    if (need && !f.memo.value.trim()) {
      ev.preventDefault();
      if (f.tricFold) f.tricFold(false);  // 접어 둔 채 키보드로 눌렀으면 메모 칸이 보이게 펼친다
      if (memoBox) memoBox.open = true;
      Array.prototype.forEach.call(f.querySelectorAll('.jbtns button'), function (x) { x.classList.remove('armed'); });
      b.classList.add('armed');
      // 판정 이름은 data-name에서(아래에 만든 저장 단추를 메모 없이 다시 눌러도 글이 늘지 않게)
      var name = b.getAttribute('data-name') || (b.querySelector('b') ? b.querySelector('b').textContent : b.textContent);
      if (go) {
        go.innerHTML = '';
        var p = document.createElement('p');
        p.className = 'warnline small';
        p.textContent = '‘' + name + '’ 판정에는 ' + need + ' 메모를 꼭 적어 주세요. 위에 적은 뒤 아래 단추를 누르세요. ';
        var sb = document.createElement('button');
        sb.type = 'submit'; sb.name = 'value'; sb.value = b.value; sb.className = 'btn';
        sb.setAttribute('data-need-memo', need);
        sb.setAttribute('data-name', name);
        sb.textContent = name + ' 판정으로 저장';
        go.appendChild(p); go.appendChild(sb);
      }
      f.memo.focus();
      return;
    }
    if (sent) { ev.preventDefault(); return; }  // 두 번 누름(같은 판정이 두 줄로 남지 않게)
    sent = true;
  });
  window.addEventListener('pageshow', function () { sent = false; });  // 뒤로 가기로 돌아온 화면
  // 키보드 1~5로 판정(D-0012). 글 칸에 적는 중이거나 상자가 열려 있으면 받지 않는다
  document.addEventListener('keydown', function (ev) {
    if (ev.ctrlKey || ev.metaKey || ev.altKey || !/^[1-9]$/.test(ev.key)) return;
    var a = document.activeElement;
    if (a && (/^(INPUT|TEXTAREA|SELECT)$/.test(a.tagName) || a.isContentEditable)) return;
    if (document.querySelector('.modal.open') || /^#(help-box|fb-box)$/.test(location.hash)) return;
    var b = f.querySelector('.jbtns button[data-key="' + ev.key + '"]');
    if (!b || b.disabled) return;
    ev.preventDefault();
    b.focus();
    if (f.requestSubmit) f.requestSubmit(b); else b.click();
  });
  // 진행 막대의 지금 칸이 보이게(항목이 많아 줄이 넘칠 때)
  var cur = document.querySelector('#pbar a.now');
  if (cur && cur.scrollIntoView && cur.parentNode.scrollWidth > cur.parentNode.clientWidth) cur.scrollIntoView({ block: 'nearest', inline: 'center' });
})();

// 접어 둔 설정(details) 안의 자리(#roles · #human)로 왔으면 펼친다
(function () {
  function openTarget() {
    if (!location.hash) return;
    var t = null;
    try { t = document.querySelector(location.hash); } catch (e) { return; }
    var j = t && t.closest('form.judge');
    if (j && j.tricFold && j.classList.contains('folded')) j.tricFold(false);
    var d = t && t.closest('details');
    if (d) { d.open = true; t.scrollIntoView(); }
  }
  window.addEventListener('hashchange', openTarget);
  openTarget();
})();

// 사료 기준 승인 창: 거부는 사유가 있어야 한다(서버도 같은 것을 본다). 사유가 비었으면 보내지 않고 사유 칸에 알린다
(function () {
  var f = document.querySelector('form.judge textarea[name=reason]');
  f = f && f.form;
  if (!f) return;
  var last = null;
  f.addEventListener('click', function (ev) {
    var b = ev.target && ev.target.closest ? ev.target.closest('button') : null;
    if (b) last = b;
  });
  f.addEventListener('submit', function (ev) {
    var b = ev.submitter || last;
    if (b && b.value === 'reject' && !f.reason.value.trim()) {
      ev.preventDefault();
      if (f.tricFold) f.tricFold(false);
      var w = f.querySelector('.reject-warn');
      if (!w) {
        w = document.createElement('p'); w.className = 'warnline small reject-warn';
        w.textContent = '거부할 때는 사유를 적어 주세요. 사유를 적은 뒤 다시 ‘거부’를 누르세요.';
        f.reason.parentNode.insertBefore(w, f.reason.nextSibling);
      }
      f.reason.focus();
    }
  });
})();

// 노드 만들기: '안에 있음'은 고른 종류의 한 단계 위(지역 > 시설 > 전각 > 구획)의 곳만 보인다. 공간이 아니면 고르지 않는다
(function () {
  var w = document.querySelector('select[name=within][data-levels]');
  var sub = w && w.form && w.form.querySelector('select[name=sub]');
  if (!w || !sub) return;
  var levels = w.getAttribute('data-levels').split(' ');
  function apply() {
    var i = levels.indexOf(sub.value), up = i > 0 ? levels[i - 1] : null;
    Array.prototype.forEach.call(w.options, function (o) {
      var lv = o.getAttribute('data-level');
      var show = !lv || (up && lv === up);
      o.hidden = !show; o.disabled = !show;
      if (!show && o.selected) w.value = '';
    });
    w.disabled = !up;
  }
  sub.addEventListener('change', apply);
  apply();
})();

// 골라 지우기(v0.7.0): 머리 칸의 체크가 같은 폼의 체크 칸을 모두 고르거나 푼다
document.querySelectorAll('input[data-check-all]').forEach(function (all) {
  all.addEventListener('change', function () {
    var f = all.closest('form');
    if (!f) return;
    f.querySelectorAll("input[type=checkbox][name=id]").forEach(function (c) { c.checked = all.checked; });
  });
});

// 영상에서 씬 찾기의 볼 구간 막대(건의 #7): 두 점을 끌거나 챕터를 누르면 글 칸(start · end)이 채워진다. 글 칸을 고치면 막대가 따라온다.
(function () {
  var tl = document.getElementById('tl');
  if (!tl) return;
  var form = tl.closest('form'), bar = tl.querySelector('.tl-bar'), sel = tl.querySelector('.tl-sel');
  var dur = +tl.getAttribute('data-dur'), max = +tl.getAttribute('data-max');
  var inS = form.querySelector('input[name=start]'), inE = form.querySelector('input[name=end]');
  var hs = tl.querySelector('.tl-h[data-h=start]'), he = tl.querySelector('.tl-h[data-h=end]');
  function pad(n) { return (n < 10 ? '0' : '') + n; }
  function tc(x) { x = Math.max(0, Math.round(x)); var h = Math.floor(x / 3600), m = Math.floor(x % 3600 / 60), s = x % 60; return h ? pad(h) + ':' + pad(m) + ':' + pad(s) : pad(m) + ':' + pad(s); }
  function sec(v) {
    v = (v || '').trim(); if (!v) return null;
    var p = v.split(':').map(Number); if (p.some(isNaN)) return null;
    return p.reduce(function (a, b) { return a * 60 + b; }, 0);
  }
  var a = 0, b = Math.min(dur, max);
  function read() {
    var s = sec(inS.value), e = sec(inE.value);
    a = s === null ? 0 : Math.min(Math.max(0, s), dur);
    b = e === null ? (s === null ? Math.min(dur, max) : Math.min(dur, a + max)) : Math.min(Math.max(0, e), dur);
    if (b < a) { var x = a; a = b; b = x; }
  }
  function draw() {
    var l = 100 * a / dur, r = 100 * b / dur;
    hs.style.left = l + '%'; he.style.left = r + '%';
    sel.style.left = l + '%'; sel.style.width = (r - l) + '%';
    sel.style.background = (b - a) > max ? 'rgba(170,51,51,.25)' : '';
  }
  function write() { inS.value = tc(a); inE.value = tc(b); }
  function at(ev) { var r = bar.getBoundingClientRect(); return Math.min(dur, Math.max(0, (ev.clientX - r.left) / r.width * dur)); }
  var drag = null;
  bar.addEventListener('pointerdown', function (ev) {
    var ch = ev.target.closest('.tl-ch');
    if (ch) {
      a = +ch.getAttribute('data-s'); b = Math.min(+ch.getAttribute('data-e'), a + max);
      write(); draw(); return;
    }
    var x = at(ev);
    drag = ev.target === hs ? 'start' : ev.target === he ? 'end' : (Math.abs(x - a) < Math.abs(x - b) ? 'start' : 'end');
    bar.setPointerCapture(ev.pointerId);
    move(ev);
  });
  function move(ev) {
    if (!drag) return;
    var x = at(ev);
    if (drag === 'start') { a = Math.min(x, b); if (b - a > max) b = a + max; }
    else { b = Math.max(x, a); if (b - a > max) a = b - max; }
    write(); draw();
  }
  bar.addEventListener('pointermove', move);
  bar.addEventListener('pointerup', function () { drag = null; });
  bar.addEventListener('pointercancel', function () { drag = null; });
  bar.addEventListener('lostpointercapture', function () { drag = null; });
  [hs, he].forEach(function (h) {
    h.addEventListener('keydown', function (ev) {
      var d = ev.key === 'ArrowLeft' ? -1 : ev.key === 'ArrowRight' ? 1 : 0;
      if (!d) return;
      ev.preventDefault();
      if (h === hs) a = Math.min(b, Math.max(0, a + d)); else b = Math.max(a, Math.min(dur, b + d));
      write(); draw();
    });
  });
  inS.addEventListener('input', function () { read(); draw(); });
  inE.addEventListener('input', function () { read(); draw(); });
  read(); draw();
})();

// 작업이 기다리거나 도는 동안의 스스로 새로 고치기(v0.8.2, meta refresh 대신): 작업 상태(/api/job/<번호>)를 묻다가 바뀌면
// 화면을 새로 고친다. 상자가 열려 있거나 글 칸에 적던 것이 있으면 새로 고치지 않고 띠만 띄운다(적던 글을 잃지 않게).
(function () {
  var el = document.getElementById('auto-refresh');
  if (!el || !window.fetch) return;
  var url = el.getAttribute('data-poll'), sig = el.getAttribute('data-sig');
  var every = (parseInt(el.getAttribute('data-every'), 10) || 5) * 1000;
  function busy() {
    if (document.querySelector('.modal.open') || /^#(help-box|fb-box)$/.test(location.hash)) return true;
    var a = document.activeElement;
    if (a && (/^(TEXTAREA|SELECT)$/.test(a.tagName) || (a.tagName === 'INPUT' && !/^(button|submit|checkbox|radio|hidden)$/.test(a.type)))) return true;
    var f = document.querySelectorAll('textarea, input[type=text], input[type=search], input:not([type])');
    for (var i = 0; i < f.length; i++) if (f[i].value !== f[i].defaultValue) return true;
    return false;
  }
  function band() {
    if (document.getElementById('auto-refresh-band')) return;
    var p = document.createElement('p');
    p.id = 'auto-refresh-band'; p.className = 'warnline';
    p.style.position = 'sticky'; p.style.top = '0'; p.style.zIndex = '20';
    p.textContent = '작업 상태가 바뀌었습니다. 적던 글을 마친 뒤 ';
    var a = document.createElement('a');
    a.href = location.href; a.textContent = '새로 고치기';
    a.addEventListener('click', function (ev) { ev.preventDefault(); location.reload(); });
    p.appendChild(a);
    var main = document.querySelector('main') || document.body;
    main.insertBefore(p, main.firstChild);
  }
  var changed = false;
  function poll() {
    if (changed) { if (!busy()) location.reload(); else setTimeout(poll, 2000); return; }
    fetch(url, { credentials: 'same-origin', cache: 'no-store' }).then(function (r) { return r.ok ? r.json() : null; }).then(function (d) {
      if (!d) return;  // 세션이 끝났거나 서버가 멈췄다: 더 묻지 않는다
      if (d.sig !== sig) {
        changed = true;
        if (!busy()) { location.reload(); return; }
        band();
      }
      setTimeout(poll, changed ? 2000 : every);
    }).catch(function () { setTimeout(poll, every * 3); });
  }
  setTimeout(poll, every);
})();

// 맞는 노드로 바꾸기(v0.8.2): 검수 항목 화면에서 적던 메모를 바꾸기 화면의 메모 칸으로 옮긴다(이 탭의 sessionStorage, 주소에 싣지 않음).
// 바꾸기 화면에서 다시 찾아도 적던 메모가 남는다. 바꾸기를 보내면 지운다.
(function () {
  var store;
  try { store = window.sessionStorage; } catch (e) { return; }
  if (!store) return;
  function src() { return document.querySelector('textarea[data-memo-key]') || document.querySelector('form.judge-form textarea[name=memo]'); }
  document.querySelectorAll('form[data-memo-key]').forEach(function (f) {
    f.addEventListener('submit', function () {
      var t = src();
      try { if (t && t.value.trim()) store.setItem('memo:' + f.getAttribute('data-memo-key'), t.value); } catch (e) {}
    });
  });
  var t = document.querySelector('textarea[data-memo-key]');
  if (!t) return;
  var k = 'memo:' + t.getAttribute('data-memo-key');
  try { var v = store.getItem(k); if (v && !t.value) t.value = v; } catch (e) {}
  if (t.form) t.form.addEventListener('submit', function () { try { store.removeItem(k); } catch (e) {} });
})();

// 저장한 뒤 화면 안의 자리(#reenacts · #K01 등)로 내려오면 위의 알림이 보이지 않는다(v0.8.2): 그 자리 곁에도 알림을 보인다
(function () {
  var f = document.querySelector('main > .flash');
  if (!f || !location.hash || location.hash.length < 2 || /^#(help-box|fb-box)$/.test(location.hash)) return;
  var t = null;
  try { t = document.querySelector(location.hash); } catch (e) { return; }
  if (!t || t.contains(f) || f.contains(t)) return;
  var c = f.cloneNode(true);
  if (/^H[1-6]$/.test(t.tagName)) t.parentNode.insertBefore(c, t.nextSibling); else t.insertBefore(c, t.firstChild);
  if (t.scrollIntoView) t.scrollIntoView();
})();
