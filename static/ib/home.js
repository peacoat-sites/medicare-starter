/* homepage how-to player v2 (2026-12-11): an explicit Play overrides the hover/focus pause */
(function () {
  var sec = document.querySelector('[data-hh]');
  if (!sec) return;
  var reduce = matchMedia('(prefers-reduced-motion: reduce)').matches;
  var lis = [].slice.call(sec.querySelectorAll('.hh-li'));
  var scenes = [].slice.call(sec.querySelectorAll('.hh-scene'));
  var pp = sec.querySelector('.hh-pp'), cta = sec.querySelector('.hh-cta');
  var cur = 0, inView = false, hover = false, focus = false, userPaused = reduce, userPlay = false, finished = false, started = false;
  scenes.forEach(function (s) { s.querySelectorAll('.hh-ic > *').forEach(function (e) { e.setAttribute('pathLength', '1'); }); });
  function dur(i) { return 4200 + 26 * scenes[i].querySelector('.hh-tx').textContent.length; }
  function sync() {
    var play = inView && !userPaused && !finished && !document.hidden && (userPlay || (!hover && !focus));
    sec.classList.toggle('playing', play);
    if (play) started = true;
    pp.setAttribute('aria-label', finished ? 'Replay' : play ? 'Pause' : 'Play');
  }
  function show(i) {
    cur = i;
    lis.forEach(function (li, k) {
      li.classList.toggle('on', k === i);
      li.classList.toggle('done', k < i);
      li.querySelector('.hh-sb').setAttribute('aria-current', k === i ? 'step' : 'false');
      var bar = li.querySelector('.hh-bar i');
      bar.style.animation = 'none'; void bar.offsetWidth; bar.style.animation = '';
    });
    scenes.forEach(function (s, k) { s.classList.toggle('on', k === i); });
    sec.style.setProperty('--hh-d', dur(i) + 'ms');
    if (!reduce) { sec.classList.remove('anim'); void sec.offsetWidth; sec.classList.add('anim'); }
  }
  lis.forEach(function (li, k) {
    li.querySelector('.hh-sb').addEventListener('click', function () { finished = false; userPlay = false; show(k); sync(); });
    li.querySelector('.hh-bar i').addEventListener('animationend', function () {
      if (k !== cur) return;
      if (cur < lis.length - 1) { show(cur + 1); }
      else { finished = true; lis[cur].classList.add('done'); if (cta && !reduce) cta.classList.add('nudge'); }
      sync();
    });
  });
  pp.hidden = reduce;
  pp.addEventListener('click', function () {
    if (finished) { finished = false; userPaused = false; userPlay = true; show(0); }
    else if (sec.classList.contains('playing')) { userPaused = true; userPlay = false; }
    else { userPaused = false; userPlay = true; }
    sync();
  });
  sec.addEventListener('pointerenter', function (e) { if (e.pointerType === 'mouse') { hover = true; sync(); } });
  sec.addEventListener('pointerleave', function () { hover = false; sync(); });
  sec.addEventListener('focusin', function () { focus = true; sync(); });
  sec.addEventListener('focusout', function (e) { if (!sec.contains(e.relatedTarget)) { focus = false; sync(); } });
  document.addEventListener('visibilitychange', sync);
  if ('IntersectionObserver' in window) {
    new IntersectionObserver(function (es) {
      inView = es[0].isIntersecting;
      if (inView && !started && !reduce) show(cur);
      sync();
    }, { threshold: 0.45 }).observe(sec);
  }
  show(0);
  sync();
})();
