// 앞선 웹의 화면 동작.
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
      var btns = document.querySelectorAll('form[method=post] button');
      for (var i = 0; i < btns.length; i++) {
        if (btns[i].closest('header')) continue;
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
      if (f.tricFold) f.tricFold(false);
      if (memoBox) memoBox.open = true;
      Array.prototype.forEach.call(f.querySelectorAll('.jbtns button'), function (x) { x.classList.remove('armed'); });
      b.classList.add('armed');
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
    if (sent) { ev.preventDefault(); return; }
    sent = true;
  });
  window.addEventListener('pageshow', function () { sent = false; });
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
  var cur = document.querySelector('#pbar a.now');
  if (cur && cur.scrollIntoView && cur.parentNode.scrollWidth > cur.parentNode.clientWidth) cur.scrollIntoView({ block: 'nearest', inline: 'center' });
})();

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

document.querySelectorAll('input[data-check-all]').forEach(function (all) {
  all.addEventListener('change', function () {
    var f = all.closest('form');
    if (!f) return;
    f.querySelectorAll("input[type=checkbox][name=id]").forEach(function (c) { c.checked = all.checked; });
  });
});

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
      if (!d) return;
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
