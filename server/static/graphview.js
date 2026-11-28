// 지식그래프 > 시각화(v0.7.3, server/graph_ui.py): 힘 배치 그림. 바깥 라이브러리 없이 SVG로 그린다.
// 쪽이 미리 정해 둔 것: G = {nodes: [{id, name, cls, sub, media, ex, st, ok, hanja, period, tc, aks, img, input, sc}], edges: [{s, t, rel, code, layer, conf, judge, ver, sc}],
//   scenes: [{iid, id, name, work, nn}]}. sc = 그 노드 · 관계가 드는 장면 덩어리의 차례(scenes의 번호, v0.8.3)
// CFG = {colors, classKo, classes, layers, idBase, sparql, first, hops, scenes(처음 고른 장면의 자료 id), zipBase}
(function () {
  'use strict';
  var SVGNS = 'http://www.w3.org/2000/svg';
  var $ = function (id) { return document.getElementById(id); };
  var svg = $('gv'), side = $('gv-side'), countEl = $('gv-count'), focusBar = $('gv-focus'), qIn = $('gv-q'), labelsBox = $('gv-labels');
  var scBar = $('gv-sc'), SCENES = G.scenes || [];
  var CLASSES = CFG.classes || ['Actor', 'Place', 'Object', 'Event', 'Concept'];   // 상위 클래스의 차례(매체 빼고, v0.10.0 EKC 2025)
  var MEDIA = ['저작', '씬', '프레임'];
  var MEDIA_COLOR = { '저작': '#2b2622', '씬': '#5d5750', '프레임': '#a29a8e' };
  var LAYER_STYLE = {
    '씬 관찰': { c: '#b9b2a5', w: 1.1, d: '' }, '사실': { c: '#9a5b3a', w: 1.5, d: '' },
    '규범': { c: '#6a4c93', w: 1.5, d: '6 3' }, '매체 구조': { c: '#d8d2c6', w: 1, d: '2 3' }, '': { c: '#9a948a', w: 1.1, d: '' }
  };
  var LAYER_KEYS = CFG.layers.concat(['']);
  function layerName(k) { return k || '(층 없음)'; }

  // ---------- 자료 ----------
  var nodes = G.nodes.map(function (n, i) {
    return Object.assign({}, n, { i: i, x: 0, y: 0, vx: 0, vy: 0, fx: null, fy: null, deg: 0, out: [], inn: [] });
  });
  var byId = {};
  nodes.forEach(function (n) { byId[n.id] = n; });
  var edges = [];
  G.edges.forEach(function (e) {
    var s = byId[e.s], t = byId[e.t];
    if (!s || !t || s === t) return;
    var x = Object.assign({}, e, { src: s, tgt: t });
    edges.push(x);
    s.out.push(x); t.inn.push(x); s.deg++; t.deg++;
  });
  nodes.forEach(function (n) {
    n.r = n.media === '저작' ? 9 : n.media === '씬' ? 7.5 : n.media === '프레임' ? 4.5 : Math.min(18, 5 + 2.1 * Math.sqrt(n.deg));
  });
  // 같은 두 노드 사이의 관계가 여럿이면 굽혀서 겹치지 않게
  var pairs = {};
  edges.forEach(function (e) {
    var k = e.src.i < e.tgt.i ? e.src.i + '-' + e.tgt.i : e.tgt.i + '-' + e.src.i;
    (pairs[k] = pairs[k] || []).push(e);
  });
  Object.keys(pairs).forEach(function (k) {
    var g = pairs[k];
    g.forEach(function (e, j) { e.bend = g.length > 1 ? (j - (g.length - 1) / 2) * 16 * (e.src.i < e.tgt.i ? 1 : -1) : 0; });
  });

  function nodeColor(n) { return n.media ? MEDIA_COLOR[n.media] : (CFG.colors[n.cls] || '#888'); }

  // ---------- 거름 ----------
  var show = { cls: {}, media: { '저작': true, '씬': true, '프레임': false }, prop: true, old: false, layer: {} };
  CLASSES.forEach(function (c) { show.cls[c] = true; });
  show.cls[''] = true;
  LAYER_KEYS.forEach(function (l) { show.layer[l] = true; });
  var focus = null, hops = CFG.hops || 1, selected = null;
  // 장면 거름(v0.8.3): 고른 장면의 덩어리에 드는 노드 · 관계만. 비면 거르지 않는다
  var scSel = [], scOn = {};
  function nIn(arr) { var k = 0; for (var j = 0; j < (arr || []).length; j++) if (scOn[arr[j]]) k++; return k; }

  function passNode(n) {
    if (n.media) { if (!show.media[n.media]) return false; }
    else if (show.cls[n.cls] === false) return false;
    if (n.st === '제안' && !show.prop) return false;
    if (n.st === '그만 씀' && !show.old) return false;
    if (scSel.length && !nIn(n.sc)) return false;
    return true;
  }
  function passEdge(e) {
    if (scSel.length && !nIn(e.sc)) return false;
    return show.layer[e.layer in show.layer ? e.layer : ''] !== false;
  }

  var vis = [], visEdges = [], visSet = {};
  function computeVisible() {
    var ok = {};
    nodes.forEach(function (n) { ok[n.i] = passNode(n); });
    if (focus) {
      ok[focus.i] = true;
      var keep = {}, frontier = [focus];
      keep[focus.i] = true;
      for (var h = 0; h < hops; h++) {
        var next = [];
        frontier.forEach(function (n) {
          n.out.concat(n.inn).forEach(function (e) {
            if (!passEdge(e)) return;
            var m = e.src === n ? e.tgt : e.src;
            if (ok[m.i] && !keep[m.i]) { keep[m.i] = true; next.push(m); }
          });
        });
        frontier = next;
      }
      ok = keep;
    }
    var before = visSet;
    vis = nodes.filter(function (n) { return ok[n.i]; });
    visSet = {};
    vis.forEach(function (n) { visSet[n.i] = true; });
    visEdges = edges.filter(function (e) { return visSet[e.src.i] && visSet[e.tgt.i] && passEdge(e); });
    // 새로 보이는 노드는 이미 보이던 이웃 곁에서 나오게
    vis.forEach(function (n) {
      if (before[n.i] || !n.placed) return;
      var nb = n.out.concat(n.inn).map(function (e) { return e.src === n ? e.tgt : e.src; }).filter(function (m) { return before[m.i]; })[0];
      if (nb) { n.x = nb.x + (Math.random() - 0.5) * 40; n.y = nb.y + (Math.random() - 0.5) * 40; n.vx = n.vy = 0; }
    });
    nodes.forEach(function (n) {
      n.g.style.display = visSet[n.i] ? '' : 'none';
      n.g.classList.toggle('both', scSel.length > 1 && !n.media && nIn(n.sc) > 1);  // 고른 장면 둘 이상에 드는 지식 노드
    });
    edges.forEach(function (e) { e.el.style.display = (visSet[e.src.i] && visSet[e.tgt.i] && passEdge(e)) ? '' : 'none'; });
    countEl.textContent = '보이는 노드 ' + vis.length + ' / ' + nodes.length + ' · 관계 ' + visEdges.length + ' / ' + edges.length;
    applyLabels();
  }

  // ---------- 그림 요소 ----------
  function el(tag, attrs, parent) {
    var x = document.createElementNS(SVGNS, tag);
    for (var k in attrs) x.setAttribute(k, attrs[k]);
    if (parent) parent.appendChild(x);
    return x;
  }
  var defs = el('defs', {}, svg);
  var markerId = {};
  LAYER_KEYS.forEach(function (l, j) {
    var m = el('marker', { id: 'gv-ar' + j, viewBox: '0 0 10 10', refX: '9', refY: '5', markerWidth: '7', markerHeight: '7', orient: 'auto-start-reverse' }, defs);
    el('path', { d: 'M0,1L10,5L0,9z', fill: LAYER_STYLE[l].c === '#d8d2c6' ? '#c4bdb0' : LAYER_STYLE[l].c }, m);
    markerId[l] = 'url(#gv-ar' + j + ')';
  });
  var vp = el('g', {}, svg), gE = el('g', {}, vp), gL = el('g', {}, vp), gN = el('g', {}, vp);
  edges.forEach(function (e) {
    var st = LAYER_STYLE[e.layer] || LAYER_STYLE[''];
    e.el = el('path', { 'class': 'e', stroke: st.c, 'stroke-width': st.w, 'marker-end': markerId[e.layer in markerId ? e.layer : ''] }, gE);
    if (st.d) e.el.setAttribute('stroke-dasharray', st.d);
    if (e.pend) { e.el.setAttribute('stroke-dasharray', '2 3'); e.el.setAttribute('stroke-opacity', '.75'); }  // 그래프 파일에 아직 안 든 판정(v0.8.0)
    var t = el('title', {}, e.el);
    t.textContent = e.src.name + ' → ' + e.rel + ' → ' + e.tgt.name + ' (' + layerName(e.layer) + (e.conf ? ' · ' + e.conf : '') +
      (e.judge ? ' · 판정 ' + e.judge : '') + ')';
  });
  nodes.forEach(function (n) {
    var g = n.g = el('g', { 'class': 'n' + (n.deg >= 6 || n.media === '저작' ? ' hub' : '') }, gN);
    g.dataset.i = n.i;
    var col = nodeColor(n), prop = n.st === '제안', old = n.st === '그만 씀', shape;
    var fill = prop ? '#fff' : old ? '#d9d5cc' : col, stroke = prop ? col : '#fff';
    if (n.media) {
      var s = n.r * 1.7;
      shape = el('rect', { x: -s / 2, y: -s / 2, width: s, height: s, rx: 2 }, g);
    } else if (n.ex) {
      var d = n.r * 1.35;
      shape = el('path', { d: 'M0,' + (-d) + 'L' + d + ',0L0,' + d + 'L' + (-d) + ',0Z' }, g);
    } else {
      shape = el('circle', { r: n.r }, g);
    }
    shape.setAttribute('class', 'shape');
    shape.setAttribute('fill', fill);
    shape.setAttribute('stroke', stroke);
    shape.setAttribute('stroke-width', prop ? 2 : 1.5);
    if (prop) shape.setAttribute('stroke-dasharray', '3 2');
    var label = n.name.length > 14 ? n.name.slice(0, 13) + '…' : n.name;
    var tx = el('text', { y: n.r + 12, 'text-anchor': 'middle', fill: n.media ? '#4a453f' : col }, g);
    tx.textContent = label;
    var tt = el('title', {}, g);
    tt.textContent = n.name + ' (' + (n.media || n.sub) + ', ' + n.id + (prop ? ', 제안' : old ? ', 그만 씀' : '') + ')';
  });

  // ---------- 처음 자리: 해바라기 꼴(늘 같은 그림에서 시작) ----------
  (function () {
    var order = nodes.slice().sort(function (a, b) { return b.deg - a.deg; });
    order.forEach(function (n, k) {
      var r = 12 * Math.sqrt(k + 0.5), a = k * Math.PI * (3 - Math.sqrt(5));
      n.x = r * Math.cos(a); n.y = r * Math.sin(a); n.placed = true;
    });
  })();

  // ---------- 힘 배치(d3-force와 같은 셈: 밀어냄 · 줄 · 가운데로 당김 · 부딪힘) ----------
  var alpha = 1, alphaTarget = 0, alphaMin = 0.002, alphaDecay = 1 - Math.pow(0.002, 1 / 300), velDecay = 0.4;
  function linkDist(e) {
    if (e.layer === '매체 구조') return e.tgt.media === '프레임' ? 26 : 50;
    if (e.code === 'ekc:depicts') return 80;
    return 95;
  }
  function tick() {
    alpha += (alphaTarget - alpha) * alphaDecay;
    var n = vis.length, i, j, a, b, dx, dy, l, w;
    // 줄
    for (i = 0; i < visEdges.length; i++) {
      var e = visEdges[i], s = e.src, t = e.tgt;
      dx = t.x + t.vx - s.x - s.vx || 1e-6; dy = t.y + t.vy - s.y - s.vy || 1e-6;
      l = Math.sqrt(dx * dx + dy * dy);
      var ds = s.vdeg || 1, dt = t.vdeg || 1, str = 1 / Math.min(ds, dt), bias = ds / (ds + dt);
      l = (l - linkDist(e)) / l * alpha * str * 0.7;
      dx *= l; dy *= l;
      t.vx -= dx * bias; t.vy -= dy * bias;
      s.vx += dx * (1 - bias); s.vy += dy * (1 - bias);
    }
    // 밀어냄 · 부딪힘
    for (i = 0; i < n; i++) {
      a = vis[i];
      for (j = i + 1; j < n; j++) {
        b = vis[j];
        dx = b.x - a.x; dy = b.y - a.y;
        l = dx * dx + dy * dy;
        if (l < 1) { dx = (Math.random() - 0.5); dy = (Math.random() - 0.5); l = 1; }
        if (l > 250000) continue;
        w = 260 * alpha / l;
        a.vx -= dx * w; a.vy -= dy * w; b.vx += dx * w; b.vy += dy * w;
        var rr = a.r + b.r + 6;
        if (l < rr * rr) {
          var d = Math.sqrt(l), push = (rr - d) / d * 0.35;
          a.vx -= dx * push; a.vy -= dy * push; b.vx += dx * push; b.vy += dy * push;
        }
      }
      // 가운데로(따로 떨어진 덩이가 멀리 가지 않게)
      a.vx -= a.x * 0.012 * alpha; a.vy -= a.y * 0.012 * alpha;
    }
    for (i = 0; i < n; i++) {
      a = vis[i];
      if (a.fx !== null) { a.x = a.fx; a.y = a.fy; a.vx = a.vy = 0; continue; }
      a.vx *= 1 - velDecay; a.vy *= 1 - velDecay;
      a.x += a.vx; a.y += a.vy;
    }
  }
  function countVisDeg() {
    vis.forEach(function (n) { n.vdeg = 0; });
    visEdges.forEach(function (e) { e.src.vdeg++; e.tgt.vdeg++; });
  }

  // ---------- 그리기 ----------
  var view = { k: 1, x: 0, y: 0 };
  function applyView() { vp.setAttribute('transform', 'translate(' + view.x + ',' + view.y + ') scale(' + view.k + ')'); applyLabels(); }
  function edgePath(e) {
    var s = e.src, t = e.tgt, dx = t.x - s.x, dy = t.y - s.y, l = Math.sqrt(dx * dx + dy * dy) || 1;
    var ux = dx / l, uy = dy / l, rt = (t.media ? t.r * 0.95 : t.ex ? t.r * 1.2 : t.r) + 2.5;
    var x1 = s.x + ux * s.r * 0.8, y1 = s.y + uy * s.r * 0.8;
    if (!e.bend) return 'M' + x1.toFixed(1) + ',' + y1.toFixed(1) + 'L' + (t.x - ux * rt).toFixed(1) + ',' + (t.y - uy * rt).toFixed(1);
    var mx = (s.x + t.x) / 2 - uy * e.bend * 2, my = (s.y + t.y) / 2 + ux * e.bend * 2;
    var qx = t.x - mx, qy = t.y - my, ql = Math.sqrt(qx * qx + qy * qy) || 1;
    return 'M' + x1.toFixed(1) + ',' + y1.toFixed(1) + 'Q' + mx.toFixed(1) + ',' + my.toFixed(1) + ' ' +
      (t.x - qx / ql * rt).toFixed(1) + ',' + (t.y - qy / ql * rt).toFixed(1);
  }
  var edgeLabels = [];
  function draw() {
    for (var i = 0; i < vis.length; i++) vis[i].g.setAttribute('transform', 'translate(' + vis[i].x.toFixed(1) + ',' + vis[i].y.toFixed(1) + ')');
    for (i = 0; i < visEdges.length; i++) visEdges[i].el.setAttribute('d', edgePath(visEdges[i]));
    edgeLabels.forEach(function (x) {
      var e = x.e, mx = (e.src.x + e.tgt.x) / 2, my = (e.src.y + e.tgt.y) / 2;
      if (e.bend) {
        var dx = e.tgt.x - e.src.x, dy = e.tgt.y - e.src.y, l = Math.sqrt(dx * dx + dy * dy) || 1;
        mx -= dy / l * e.bend; my += dx / l * e.bend;
      }
      x.t.setAttribute('x', mx.toFixed(1)); x.t.setAttribute('y', (my - 3).toFixed(1));
    });
  }
  var running = false;
  function loop() {
    tick(); draw();
    if (alpha > alphaMin || alphaTarget > 0) requestAnimationFrame(loop);
    else running = false;
  }
  function reheat(a) {
    alpha = Math.max(alpha, a);
    if (!running) { running = true; requestAnimationFrame(loop); }
  }
  function fit(list) {
    list = list || vis;
    if (!list.length) return;
    var x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
    list.forEach(function (n) { x0 = Math.min(x0, n.x - n.r); y0 = Math.min(y0, n.y - n.r); x1 = Math.max(x1, n.x + n.r); y1 = Math.max(y1, n.y + n.r + 14); });
    var W = svg.clientWidth || 800, H = svg.clientHeight || 600, pad = 40;
    var k = Math.min((W - pad * 2) / Math.max(x1 - x0, 1), (H - pad * 2) / Math.max(y1 - y0, 1), 2.2);
    view.k = Math.max(0.08, k);
    view.x = W / 2 - (x0 + x1) / 2 * view.k; view.y = H / 2 - (y0 + y1) / 2 * view.k;
    applyView();
  }
  function settle(ms) {  // 처음 그리기 전에 미리 돌려 둔다(크기에 맞춰 시간으로 끊음)
    var t0 = performance.now(), k = 0;
    while (alpha > 0.05 && k < 400 && performance.now() - t0 < ms) { tick(); k++; }
  }

  // ---------- 이름 · 고르기 ----------
  // 이름: '이름 모두'를 켜면 늘, 끄면 글자가 읽힐 만큼 확대했거나 보이는 노드가 적을 때만(많이 이어진 노드 · 고른 이웃은 늘)
  function applyLabels() { svg.classList.toggle('nolabel', !(labelsBox.checked || view.k >= 0.9 || vis.length <= 60)); }
  labelsBox.addEventListener('change', applyLabels);

  function neighbors(n) {
    var out = [];
    n.out.concat(n.inn).forEach(function (e) { if (e.el.style.display !== 'none') out.push(e); });
    return out;
  }
  function highlight() {
    nodes.forEach(function (n) { n.g.classList.remove('hi', 'sel'); });
    edges.forEach(function (e) { e.el.classList.remove('hi'); });
    edgeLabels.forEach(function (x) { x.t.remove(); });
    edgeLabels = [];
    svg.classList.toggle('dim', !!selected);
    if (!selected) return;
    selected.g.classList.add('hi', 'sel');
    neighbors(selected).forEach(function (e) {
      e.el.classList.add('hi');
      e.src.g.classList.add('hi'); e.tgt.g.classList.add('hi');
      var t = el('text', { 'class': 'el' }, gL);
      t.textContent = e.rel;
      edgeLabels.push({ e: e, t: t });
    });
    gN.appendChild(selected.g);  // 맨 위에
    draw();
  }
  function setUrl() {
    var q = [];
    if (selected) { q.push('node=' + encodeURIComponent(selected.id)); if (focus) q.push('hops=' + hops); }
    if (scSel.length) q.push('scene=' + scSel.map(function (k) { return encodeURIComponent(SCENES[k].iid); }).join(','));
    try { history.replaceState(null, '', location.pathname + (q.length ? '?' + q.join('&') : '')); } catch (e) { /* 미리보기 등 */ }
  }
  function setScenes(list) {  // 장면 거름을 바꾼다(차례 목록)
    scSel = list.filter(function (k, j) { return SCENES[k] && list.indexOf(k) === j; });
    scOn = {};
    scSel.forEach(function (k) { scOn[k] = true; });
    if (focus && scSel.length && !nIn(focus.sc)) focus = null;
    refresh(0.6);
    settle(120);
    fit();
    draw();
    setUrl();
  }
  function toggleScene(k, on) {
    var l = scSel.filter(function (x) { return x !== k; });
    if (on) l.push(k);
    setScenes(l);
  }
  function select(n, center) {
    selected = n;
    highlight();
    renderSide();
    setUrl();
    if (n && center) {
      var W = svg.clientWidth, H = svg.clientHeight;
      view.k = Math.max(view.k, 1);
      view.x = W / 2 - n.x * view.k; view.y = H / 2 - n.y * view.k;
      applyView();
    }
  }
  function ensureShown(n) {  // 찾은 노드가 거름에 걸려 있으면 그 거름을 연다
    var changed = false;
    if (n.media && !show.media[n.media]) { show.media[n.media] = true; changed = true; }
    if (!n.media && show.cls[n.cls] === false) { show.cls[n.cls] = true; changed = true; }
    if (n.st === '제안' && !show.prop) { show.prop = true; changed = true; }
    if (n.st === '그만 씀' && !show.old) { show.old = true; changed = true; }
    if (scSel.length && !nIn(n.sc)) { scSel = []; scOn = {}; changed = true; }
    if (focus && !visSet[n.i]) { focus = null; changed = true; }
    if (changed) refresh(0.4);
  }
  function setFocus(n) {
    focus = n;
    if (n) selected = n;
    refresh(0.6);
    settle(120);
    fit();
    draw();
    select(selected);
  }

  // ---------- 오른쪽 칸 ----------
  function h(tag, text, attrs) {
    var x = document.createElement(tag);
    if (text != null) x.textContent = text;
    for (var k in attrs || {}) x.setAttribute(k, attrs[k]);
    return x;
  }
  function filterBox(label, checked, onchange, sw, n) {
    var lab = h('label'), cb = h('input', null, { type: 'checkbox' });
    cb.checked = checked;
    cb.addEventListener('change', function () { onchange(cb.checked); });
    lab.appendChild(cb);
    if (sw) lab.appendChild(sw);
    lab.appendChild(h('span', label));
    if (n != null) lab.appendChild(h('span', String(n), { 'class': 'n' }));
    return lab;
  }
  function swatch(color, square) { var s = h('span', null, { 'class': 'sw' + (square ? ' sq' : '') }); s.style.background = color; return s; }
  function lineSw(st) { var s = h('span', null, { 'class': 'ln' }); s.style.borderTopColor = st.c; s.style.borderTopStyle = st.d ? 'dashed' : 'solid'; return s; }
  function count(f) { return nodes.filter(f).length; }

  function renderFilters() {
    side.innerHTML = '';
    if (SCENES.length) {
      side.appendChild(h('h3', '장면'));
      side.appendChild(h('p', '고르면 그 장면의 그래프만 남습니다. 둘 이상 고르면 함께 포함된 노드에 주황 테두리가 생깁니다. 수는 지식 노드 수.', { 'class': 'small muted' }));
      var box = h('div', null, { 'class': 'scl' }), lastWork = null;
      SCENES.forEach(function (x, k) {
        if (x.work !== lastWork) { box.appendChild(h('p', x.work || '(저작 이름 없음)', { 'class': 'work' })); lastWork = x.work; }
        var lab = filterBox(x.name, !!scOn[k], function (v) { toggleScene(k, v); }, swatch('#5d5750', true), x.nn);
        lab.title = x.id + ' · 자료 ' + x.iid;
        box.appendChild(lab);
      });
      side.appendChild(box);
    }
    side.appendChild(h('h3', '지식 노드(상위 클래스)'));
    CLASSES.forEach(function (c) {
      var n = count(function (x) { return !x.media && x.cls === c; });
      if (!n) return;
      side.appendChild(filterBox(CFG.classKo[c] || c, show.cls[c], function (v) { show.cls[c] = v; refresh(0.4); }, swatch(CFG.colors[c]), n));
    });
    side.appendChild(h('h3', '매체'));
    MEDIA.forEach(function (m) {
      var n = count(function (x) { return x.media === m; });
      if (!n) return;
      side.appendChild(filterBox(m, show.media[m], function (v) { show.media[m] = v; refresh(0.4); }, swatch(MEDIA_COLOR[m], true), n));
    });
    side.appendChild(h('h3', '노드 상태'));
    var np = count(function (x) { return x.st === '제안'; }), no = count(function (x) { return x.st === '그만 씀'; });
    if (np) {
      var sp = swatch('#fff'); sp.style.border = '2px dashed #888';
      side.appendChild(filterBox('제안 노드', show.prop, function (v) { show.prop = v; refresh(0.4); }, sp, np));
    }
    if (no) side.appendChild(filterBox('그만 쓴 노드', show.old, function (v) { show.old = v; refresh(0.4); }, swatch('#d9d5cc'), no));
    if (!np && !no) side.appendChild(h('p', '제안 · 그만 쓴 노드 없음', { 'class': 'small muted' }));
    side.appendChild(h('h3', '관계의 층'));
    LAYER_KEYS.forEach(function (l) {
      var n = edges.filter(function (e) { return (e.layer in LAYER_STYLE ? e.layer : '') === l; }).length;
      if (!n) return;
      side.appendChild(filterBox(layerName(l), show.layer[l], function (v) { show.layer[l] = v; refresh(0.3); }, lineSw(LAYER_STYLE[l]), n));
    });
    side.appendChild(h('p', '‘씬 관찰’은 이 씬에서 보인 것, ‘사실’은 실존 인물, 단체, 사건, 행사에 관한 것, ‘규범’은 근거가 말하는 일반 규칙, ‘매체 구조’는 저작 > 씬 > 프레임입니다.',
      { 'class': 'small muted' }));
  }

  function relList(title, list, dirOut) {
    if (!list.length) return;
    side.appendChild(h('h3', title + ' (' + list.length + ')'));
    var ul = h('ul');
    list.slice(0, 80).forEach(function (e) {
      var other = dirOut ? e.tgt : e.src, li = h('li');
      li.appendChild(h('span', e.rel + ' ', { 'class': 'rl' }));
      var a = h('a', other.name, { href: '#', title: other.id });
      a.addEventListener('click', function (ev) { ev.preventDefault(); ensureShown(other); select(other, true); });
      li.appendChild(a);
      var extra = [layerName(e.layer)];
      if (e.conf) extra.push(e.conf);
      if (e.judge) extra.push('판정 ' + e.judge);
      li.appendChild(h('span', ' · ' + extra.join(' · '), { 'class': 'rl' }));
      ul.appendChild(li);
    });
    side.appendChild(ul);
    if (list.length > 80) side.appendChild(h('p', '… ' + (list.length - 80) + '개 더(노드 화면에서 모두 볼 수 있음)', { 'class': 'small muted' }));
  }

  // 사료 기준(마름모)의 사료(v0.11.0, 건의 #17): 사료는 사료 기준 안의 글이라 그래프에 노드로 없다. 그 목록과,
  // 이 일(또는 이 일을 부분으로 둔 사건)을 기록한 기록물 노드를 오른쪽 맨 위 가까이에 띄운다
  function renderSources(n) {
    var xs = n.xs || {}, src = xs.src || [];
    var box = h('div', null, { 'class': 'srcbox' });
    box.appendChild(h('h3', '사료 (' + src.length + ')'));
    if (xs.when) box.appendChild(h('p', xs.when, { 'class': 'small muted' }));
    if (src.length) {
      var ol = h('ol');
      src.forEach(function (s) {
        var li = h('li');
        if (s.no !== '' && s.no !== undefined) li.appendChild(h('span', s.no + '. ', { 'class': 'rl' }));
        li.appendChild(s.url ? h('a', s.title, { href: s.url, target: '_blank', rel: 'noopener noreferrer' }) : h('span', s.title));
        if (s.quote) {
          var q = s.quote.length > 160 ? s.quote.slice(0, 159) + '…' : s.quote;
          li.appendChild(h('div', q, { 'class': 'q', title: s.quote }));
        }
        ol.appendChild(li);
      });
      box.appendChild(ol);
    } else {
      box.appendChild(h('p', '적힌 사료가 없습니다.', { 'class': 'small muted' }));
    }
    var evs = n.inn.filter(function (e) { return /hasPart$/.test(e.code) && e.src.cls === 'Event'; }).map(function (e) { return e.src; });
    var recs = [], seen = {};
    [n].concat(evs).forEach(function (m) {
      m.inn.forEach(function (e) {
        if (/documents$/.test(e.code) && !seen[e.src.id]) { seen[e.src.id] = 1; recs.push({ r: e.src, of: m }); }
      });
    });
    if (recs.length) {
      box.appendChild(h('p', '이 일을 기록한 기록물', { 'class': 'small sub' }));
      var ul = h('ul');
      recs.forEach(function (x) {
        var li = h('li'), a = h('a', x.r.name, { href: '#', title: x.r.id });
        a.addEventListener('click', function (ev) { ev.preventDefault(); ensureShown(x.r); select(x.r, true); });
        li.appendChild(a);
        if (x.of !== n) li.appendChild(h('span', ' · ' + x.of.name + '의 기록', { 'class': 'rl' }));
        ul.appendChild(li);
      });
      box.appendChild(ul);
    }
    if (xs.url) box.appendChild(h('a', '사료 기준 화면에서 모두 보기', { href: xs.url, 'class': 'small' }));
    side.appendChild(box);
  }

  function renderSide() {
    if (!selected) { renderFilters(); return; }
    var n = selected;
    side.innerHTML = '';
    var back = h('a', '← 보일 것 고르기 · 범례', { href: '#', 'class': 'small' });
    back.addEventListener('click', function (ev) { ev.preventDefault(); select(null); });
    side.appendChild(back);
    var nm = h('p', n.name, { 'class': 'nm' });
    nm.style.color = n.media ? '#2b2622' : nodeColor(n);
    side.appendChild(nm);
    var kind = n.media ? '매체 › ' + n.media : (CFG.classKo[n.cls] || n.cls) + ' › ' + n.sub;
    var kv = [kind, n.id];
    if (n.hanja) kv.push(n.hanja);
    if (n.period) kv.push('시기 ' + n.period);
    if (n.tc) kv.push(n.tc);
    if (n.st !== '정식') kv.push(n.st);
    if (n.ok) kv.push('사료 기준 ' + n.ok);
    side.appendChild(h('div', kv.join(' · '), { 'class': 'kv2' }));
    var acts = h('div', null, { 'class': 'acts' });
    // 장면 화면은 장면 작업 쪽에 있다(v0.8.0: 결과 쪽에서 건너가지 않음)
    if (n.media !== '씬') acts.appendChild(h('a', '노드 화면', { href: CFG.idBase + encodeURIComponent(n.id) }));
    if (n.aks) acts.appendChild(h('a', 'AKS 근거', { href: n.aks, target: '_blank', rel: 'noopener noreferrer' }));
    acts.appendChild(h('a', 'SPARQL', { href: CFG.sparql + encodeURIComponent(n.id) }));
    var fb = h('button', focus === n ? '전체로 돌아가기' : '이웃만 보기', { type: 'button' });
    fb.addEventListener('click', function () { setFocus(focus === n ? null : n); });
    acts.appendChild(fb);
    var mine = n.media === '씬' ? SCENES.map(function (x, k) { return x.id === n.id ? k : -1; }).filter(function (k) { return k >= 0; })[0] : undefined;
    if (mine !== undefined) {  // 장면 노드: 그 장면만 보기 · 받기(v0.8.3)
      var only = scSel.length === 1 && scSel[0] === mine;
      var sb = h('button', only ? '모든 장면 보기' : '이 장면만 보기', { type: 'button' });
      sb.addEventListener('click', function () { setScenes(only ? [] : [mine]); });
      acts.appendChild(sb);
      acts.appendChild(h('a', '이 장면 받기', { href: CFG.zipBase + encodeURIComponent(SCENES[mine].iid) + '.zip', download: '' }));
    }
    side.appendChild(acts);
    if (n.ex) renderSources(n);
    if (!n.media && n.sc && n.sc.length) {  // 이 노드가 드는 장면(v0.8.3)
      side.appendChild(h('h3', '포함된 장면 (' + n.sc.length + ')'));
      var ul = h('ul');
      n.sc.slice(0, 40).forEach(function (k) {
        var x = SCENES[k], li = h('li'), a = h('a', x.name, { href: '#', title: x.id + ' · 자료 ' + x.iid });
        a.addEventListener('click', function (ev) { ev.preventDefault(); setScenes([k]); select(n, true); });
        li.appendChild(a);
        if (x.work) li.appendChild(h('span', ' · ' + x.work, { 'class': 'rl' }));
        ul.appendChild(li);
      });
      side.appendChild(ul);
      if (n.sc.length > 1) {
        var all = h('a', '이 장면들을 함께 보기', { href: '#', 'class': 'small' });
        all.addEventListener('click', function (ev) { ev.preventDefault(); setScenes(n.sc.slice(0, 20)); select(n, true); });
        side.appendChild(all);
      }
    }
    if (n.media === '씬' || n.media === '프레임') {
      var imgs = n.media === '프레임' ? [n] : n.out.filter(function (e) { return e.tgt.media === '프레임'; }).map(function (e) { return e.tgt; });
      imgs = imgs.filter(function (x) { return x.img; }).slice(0, 6);
      if (imgs.length) {
        var th = h('div', null, { 'class': 'thumbs' });
        imgs.forEach(function (x) { var a = h('a', null, { href: x.img, target: '_blank' }); a.appendChild(h('img', null, { src: x.img, alt: x.name, loading: 'lazy' })); th.appendChild(a); });
        side.appendChild(th);
      }
    }
    var hidden = n.out.concat(n.inn).filter(function (e) { return e.el.style.display === 'none'; }).length;
    relList('나가는 관계', n.out.filter(function (e) { return e.el.style.display !== 'none'; }), true);
    relList('들어오는 관계', n.inn.filter(function (e) { return e.el.style.display !== 'none'; }), false);
    if (!n.out.length && !n.inn.length) side.appendChild(h('p', '이어진 관계 없음(사람이 만들고 아직 쓰이지 않은 노드 등)', { 'class': 'small muted' }));
    if (hidden) side.appendChild(h('p', '지금 안 보이게 한 관계 ' + hidden + '개', { 'class': 'small muted' }));
  }

  function renderFocus() {
    focusBar.hidden = !focus;
    if (!focus) return;
    focusBar.innerHTML = '';
    focusBar.appendChild(h('span', '‘' + focus.name + '’의 이웃 '));
    var sel = h('select', null, { 'aria-label': '몇 단계까지' });
    [1, 2, 3].forEach(function (k) { var o = h('option', k + '단계', { value: k }); if (k === hops) o.selected = true; sel.appendChild(o); });
    sel.addEventListener('change', function () { hops = +sel.value; setFocus(focus); setUrl(); });
    focusBar.appendChild(sel);
    focusBar.appendChild(h('span', '만 보는 중'));
    var b = h('button', '전체로 돌아가기', { type: 'button' });
    b.addEventListener('click', function () { setFocus(null); });
    focusBar.appendChild(b);
  }

  function renderScenes() {
    scBar.hidden = !scSel.length;
    if (!scSel.length) return;
    scBar.innerHTML = '';
    scBar.appendChild(h('span', '장면 ' + scSel.length + '개의 그래프만 보는 중:'));
    scSel.forEach(function (k) {
      var c = h('span', null, { 'class': 'chip', title: SCENES[k].id + ' · 자료 ' + SCENES[k].iid });
      c.appendChild(h('span', SCENES[k].name));
      var x = h('button', '×', { type: 'button', 'aria-label': SCENES[k].name + ' 빼기' });
      x.addEventListener('click', function () { toggleScene(k, false); });
      c.appendChild(x);
      scBar.appendChild(c);
    });
    if (scSel.length > 1) {
      var both = nodes.filter(function (n) { return !n.media && nIn(n.sc) > 1; }).length;
      scBar.appendChild(h('span', '함께 포함된 지식 노드 ' + both + '개(주황 테두리)', { 'class': 'both' }));
    }
    var b = h('button', '모든 장면 보기', { type: 'button' });
    b.addEventListener('click', function () { setScenes([]); });
    scBar.appendChild(b);
  }

  function refresh(a) {
    computeVisible();
    countVisDeg();
    renderFocus();
    renderScenes();
    if (selected && !visSet[selected.i]) selected = null;
    highlight();
    renderSide();
    reheat(a);
  }

  // ---------- 손으로 다루기: 끌기 · 옮기기 · 확대 · 두 손가락 ----------
  var ptrs = new Map(), drag = null, pan = null, pinch = null, moved = 0, lastTap = null;
  function toGraph(cx, cy) {
    var r = svg.getBoundingClientRect();
    return { x: (cx - r.left - view.x) / view.k, y: (cy - r.top - view.y) / view.k };
  }
  function zoomAt(cx, cy, factor) {
    var r = svg.getBoundingClientRect(), px = cx - r.left, py = cy - r.top;
    var k = Math.min(5, Math.max(0.05, view.k * factor));
    view.x = px - (px - view.x) * (k / view.k); view.y = py - (py - view.y) * (k / view.k); view.k = k;
    applyView();
  }
  svg.addEventListener('pointerdown', function (ev) {
    ptrs.set(ev.pointerId, { x: ev.clientX, y: ev.clientY });
    try { svg.setPointerCapture(ev.pointerId); } catch (e) { /* 없음 */ }
    moved = 0;
    if (ptrs.size === 2) {
      drag = null; pan = null;
      var p = Array.from(ptrs.values());
      pinch = { d: Math.hypot(p[0].x - p[1].x, p[0].y - p[1].y) || 1 };
      return;
    }
    var g = ev.target.closest && ev.target.closest('.n');
    if (g) {
      var n = nodes[+g.dataset.i], q = toGraph(ev.clientX, ev.clientY);
      drag = { n: n, dx: n.x - q.x, dy: n.y - q.y, wasFixed: n.fx !== null };
    } else {
      pan = { x: ev.clientX - view.x, y: ev.clientY - view.y };
      svg.classList.add('panning');
    }
  });
  svg.addEventListener('pointermove', function (ev) {
    var prev = ptrs.get(ev.pointerId);
    if (!prev) return;
    moved += Math.abs(ev.clientX - prev.x) + Math.abs(ev.clientY - prev.y);
    ptrs.set(ev.pointerId, { x: ev.clientX, y: ev.clientY });
    if (pinch && ptrs.size === 2) {
      var p = Array.from(ptrs.values()), d = Math.hypot(p[0].x - p[1].x, p[0].y - p[1].y) || 1;
      zoomAt((p[0].x + p[1].x) / 2, (p[0].y + p[1].y) / 2, d / pinch.d);
      pinch.d = d;
      return;
    }
    if (drag && moved > 3) {
      var q = toGraph(ev.clientX, ev.clientY);
      drag.n.fx = q.x + drag.dx; drag.n.fy = q.y + drag.dy;
      drag.n.x = drag.n.fx; drag.n.y = drag.n.fy;
      alphaTarget = 0.25; reheat(0.25);
    } else if (pan) {
      view.x = ev.clientX - pan.x; view.y = ev.clientY - pan.y;
      applyView();
    }
  });
  function endPtr(ev) {
    if (!ptrs.has(ev.pointerId)) return;
    ptrs.delete(ev.pointerId);
    if (pinch) { if (ptrs.size < 2) pinch = null; drag = pan = null; return; }
    if (drag) {
      if (moved <= 3) {  // 누름 = 고르기, 곧이어 한 번 더 누름 = 이웃만 보기(포인터를 잡으면 dblclick이 노드에 오지 않아 손으로 잰다)
        if (!drag.wasFixed) { drag.n.fx = drag.n.fy = null; }
        var now = performance.now();
        if (lastTap && lastTap.n === drag.n && now - lastTap.t < 400) {
          lastTap = null;
          setFocus(focus === drag.n ? null : drag.n);
        } else {
          lastTap = { n: drag.n, t: now };
          select(drag.n === selected ? null : drag.n);
        }
      }
      alphaTarget = 0;
    } else if (pan && moved <= 3) {
      select(null);
    }
    drag = pan = null;
    svg.classList.remove('panning');
  }
  svg.addEventListener('pointerup', endPtr);
  svg.addEventListener('pointercancel', endPtr);
  svg.addEventListener('dblclick', function (ev) { ev.preventDefault(); });
  svg.addEventListener('wheel', function (ev) {
    ev.preventDefault();
    zoomAt(ev.clientX, ev.clientY, Math.exp(-ev.deltaY * (ev.deltaMode === 1 ? 0.05 : 0.0016)));
  }, { passive: false });

  // ---------- 위 띠 ----------
  var dl = $('gv-names'), seenName = {};
  nodes.slice().sort(function (a, b) { return b.deg - a.deg; }).forEach(function (n) {
    var o = document.createElement('option');
    o.value = n.name + (seenName[n.name] ? ' · ' + n.id : '');
    o.label = (n.media || n.sub) + ' · ' + n.id;
    seenName[n.name] = (seenName[n.name] || 0) + 1;
    dl.appendChild(o);
  });
  function findNode(q) {
    q = (q || '').trim();
    if (!q) return null;
    var m = q.match(/ · ([A-Za-z0-9-]+)$/);
    if (m && byId[m[1]]) return byId[m[1]];
    if (byId[q]) return byId[q];
    var exact = nodes.filter(function (n) { return n.name === q; });
    if (exact.length) return exact.sort(function (a, b) { return b.deg - a.deg; })[0];
    var part = nodes.filter(function (n) { return n.name.indexOf(q) >= 0 || n.id.toLowerCase() === q.toLowerCase(); });
    return part.sort(function (a, b) { return b.deg - a.deg; })[0] || null;
  }
  function doSearch() {
    var n = findNode(qIn.value);
    if (!n) { qIn.setCustomValidity('그런 노드가 없습니다'); qIn.reportValidity(); return; }
    qIn.setCustomValidity('');
    ensureShown(n);
    select(n, true);
  }
  qIn.addEventListener('keydown', function (ev) { if (ev.key === 'Enter') { ev.preventDefault(); doSearch(); } });
  qIn.addEventListener('change', function () { if (findNode(qIn.value)) doSearch(); });
  qIn.addEventListener('input', function () { qIn.setCustomValidity(''); });
  $('gv-fit').addEventListener('click', function () { fit(); });
  $('gv-relayout').addEventListener('click', function () {
    nodes.forEach(function (n) { n.fx = n.fy = null; });
    alpha = 1; settle(250); fit(); draw(); reheat(0.3);
  });
  var box = $('gvbox'), fullBtn = $('gv-full');
  if (!box.requestFullscreen) fullBtn.hidden = true;
  fullBtn.addEventListener('click', function () {
    if (document.fullscreenElement) document.exitFullscreen(); else box.requestFullscreen();
  });
  document.addEventListener('fullscreenchange', function () {
    fullBtn.textContent = document.fullscreenElement ? '전체 화면 끝' : '전체 화면';
    setTimeout(function () { fit(); }, 60);
  });

  // ---------- 시작 ----------
  (CFG.scenes || []).forEach(function (iid) {
    SCENES.forEach(function (x, k) { if (x.iid === iid && !scOn[k]) { scOn[k] = true; scSel.push(k); } });
  });
  computeVisible();
  countVisDeg();
  settle(vis.length > 600 ? 350 : 220);
  if (CFG.first && byId[CFG.first]) {
    var f = byId[CFG.first];
    ensureShown(f);
    if (CFG.hops && /[?&]hops=/.test(location.search)) { hops = CFG.hops; focus = f; selected = f; refresh(0.5); settle(150); fit(); }
    else { fit(); select(f, true); }
  } else {
    fit();
  }
  renderFocus();
  renderScenes();
  if (!selected) renderSide();
  draw();
  reheat(alpha);
})();
