/* interactive blocks v1 (2026-12) */
(function () {
  var reduce = matchMedia('(prefers-reduced-motion: reduce)').matches;
  var SPRING = 'linear(0,.06 3%,.23 7%,.53 13%,.82 20%,.98 27%,1.05 34%,1.06 40%,1.03 50%,1 62%,.995 75%,1)';
  function anim(el, kf, ms, delay, ease) {
    if (reduce || !el.animate) return;
    try { el.animate(kf, { duration: ms, delay: delay || 0, easing: ease || SPRING, fill: 'backwards' }); } catch (e) {}
  }
  function store(k, v) {
    try { if (v === undefined) return JSON.parse(localStorage.getItem(k) || 'null'); localStorage.setItem(k, JSON.stringify(v)); } catch (e) { return null; }
  }

  function steps(sec) {
    var key = 'ib:' + sec.dataset.key + ':steps';
    var lis = [].slice.call(sec.querySelectorAll('.ib-step'));
    var done = (store(key) || []).filter(function (i) { return i < lis.length; });
    var mp = sec.querySelector('.ib-mp'), mc = sec.querySelector('.ib-mc'), reset = sec.querySelector('.ib-reset');
    function update(animate) {
      var pct = Math.round(done.length / lis.length * 100);
      if (mp) {
        if (animate && !reduce) mp.style.transition = 'stroke-dasharray .7s ' + SPRING;
        mp.style.strokeDasharray = pct + ' 100';
        mp.style.opacity = pct ? 1 : 0;
      }
      if (mc) mc.textContent = done.length + '/' + lis.length;
      if (reset) reset.hidden = !done.length;
    }
    lis.forEach(function (li, i) {
      var s = li.querySelector('.ib-num');
      var b = document.createElement('button');
      b.type = 'button';
      b.className = 'ib-num';
      b.textContent = s.textContent;
      var label = (li.querySelector('.ib-st') || li.querySelector('.ib-tx')).textContent.trim().slice(0, 60);
      b.setAttribute('aria-label', 'Step ' + (i + 1) + ' done: ' + label);
      s.replaceWith(b);
      function paint() {
        var on = done.indexOf(i) > -1;
        li.classList.toggle('done', on);
        b.setAttribute('aria-pressed', on ? 'true' : 'false');
      }
      paint();
      b.addEventListener('click', function () {
        var at = done.indexOf(i);
        if (at > -1) done.splice(at, 1); else { done.push(i); anim(b, { transform: ['scale(.7)', 'scale(1)'] }, 550); }
        store(key, done);
        paint();
        update(true);
      });
    });
    if (reset) reset.addEventListener('click', function () {
      done = [];
      store(key, done);
      lis.forEach(function (li) { li.classList.remove('done'); var b = li.querySelector('.ib-num'); if (b) b.setAttribute('aria-pressed', 'false'); });
      update(true);
    });
    update(false);
  }

  var NUM = /^\s*(?:about|around|approx\.?|~)?\s*(\$)?\s*(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d+))?(?!\d)\s*([kK](?![a-zA-Z]))?(?:\s*(?:to|-|–|—)\s*(\$)?\s*(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d+))?\s*([kK](?![a-zA-Z]))?)?\s*(\+)?/;
  function num(i, d, k) { var v = parseFloat(i.replace(/,/g, '') + (d ? '.' + d : '')); return k ? v * 1000 : v; }
  function parse(text) {
    var m = NUM.exec(text.replace(/\*\*/g, ''));
    if (!m) return null;
    var lo = num(m[2], m[3], m[4]);
    var hi = m[6] ? num(m[6], m[7], m[8]) : lo;
    return { lo: Math.min(lo, hi), hi: Math.max(lo, hi), open: !!m[9] || /or more|and up/i.test(text) };
  }
  function ranges(sec) {
    var cells = [].slice.call(sec.querySelectorAll('td.ib-v'));
    var vals = cells.map(function (td) { return parse(td.firstChild ? td.textContent : ''); });
    if (vals.some(function (v) { return !v; })) { sec.querySelectorAll('.ib-bar').forEach(function (b) { b.remove(); }); return; }
    var lo = Math.min.apply(null, vals.map(function (v) { return v.lo; }));
    var hi = Math.max.apply(null, vals.map(function (v) { return v.open ? v.hi * 1.25 : v.hi; }));
    var single = vals.every(function (v) { return v.lo === v.hi; });
    var log = lo > 0 && hi / lo > 25;
    var a = log ? Math.log10(lo / 1.6) : 0, z = log ? Math.log10(hi * 1.05) : hi * 1.04;
    function pos(v) { return Math.max(0, Math.min(100, ((log ? Math.log10(v) : v) - a) / (z - a) * 100)); }
    var bars = [];
    cells.forEach(function (td, n) {
      var v = vals[n], i = td.querySelector('.ib-bar i');
      if (!i) return;
      var l = single ? 0 : pos(v.lo), r = pos(v.open ? v.hi * 1.25 : v.hi);
      i.style.left = l + '%';
      i.style.width = Math.max(2, r - l) + '%';
      if (v.open) i.classList.add('open');
      bars.push(i);
    });
    var sc = sec.querySelector('.ib-scale');
    if (sc) sc.textContent = log ? 'Bars share one log scale, so a wide spread of values stays readable.' : 'Bars share one scale.';
    if (reduce || !('IntersectionObserver' in window)) return;
    bars.forEach(function (i) { i.style.transform = 'scaleX(0)'; });
    var io = new IntersectionObserver(function (es) {
      if (!es[0].isIntersecting) return;
      io.disconnect();
      bars.forEach(function (i, k) {
        i.style.transform = '';
        anim(i, { transform: ['scaleX(0)', 'scaleX(1)'] }, 700, k * 45, 'cubic-bezier(.2,.8,.2,1)');
      });
    }, { threshold: 0.3 });
    io.observe(sec);
  }

  function decide(sec) {
    var nodes = {}, start = sec.dataset.start, path = [], cur = start;
    sec.querySelectorAll('.ib-node').forEach(function (n) { nodes[n.dataset.id] = n; });
    var trail = sec.querySelector('.ib-trail');
    function show(id, focus) {
      if (!nodes[id]) return;
      cur = id;
      Object.keys(nodes).forEach(function (k) { nodes[k].classList.toggle('on', k === id); });
      trail.innerHTML = '';
      path.forEach(function (p, k) {
        var b = document.createElement('button');
        b.type = 'button';
        b.textContent = p.label;
        b.title = 'Change this answer';
        b.addEventListener('click', function () { var to = path[k].id; path = path.slice(0, k); show(to, true); });
        trail.appendChild(b);
      });
      trail.hidden = !path.length;
      anim(nodes[id], { opacity: [0, 1], transform: ['translateY(14px)', 'none'] }, 600);
      if (focus) { var q = nodes[id].querySelector('.ib-q'); if (q) q.focus({ preventScroll: true }); var r = sec.getBoundingClientRect(); if (r.top < 0) sec.scrollIntoView({ behavior: reduce ? 'auto' : 'smooth', block: 'start' }); }
    }
    sec.addEventListener('click', function (e) {
      var a = e.target.closest('.ib-opt');
      if (a) { e.preventDefault(); path.push({ id: cur, label: a.textContent.trim().length > 40 ? a.textContent.trim().slice(0, 38) + '…' : a.textContent.trim() }); show(a.dataset.next, true); return; }
      var r = e.target.closest('.ib-restart');
      if (r) { e.preventDefault(); path = []; show(start, true); }
    });
  }

  function init() {
    document.querySelectorAll('.ib[data-ib]').forEach(function (sec) {
      try { ({ steps: steps, ranges: ranges, decide: decide })[sec.dataset.ib](sec); } catch (e) { document.documentElement.classList.remove('ib-js'); }
    });
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init); else init();
})();
