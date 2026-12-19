// Подсказки на графиках аналитики: наведение мышью, фокус с клавиатуры, касание.
(function () {
  'use strict';
  const tip = document.createElement('div');
  tip.className = 'chart-tip';
  tip.setAttribute('role', 'status');
  tip.hidden = true;
  document.body.append(tip);

  function show(hit, x, y) {
    document.querySelectorAll('.chart__hit.is-active').forEach((h) => h.classList.remove('is-active'));
    hit.classList.add('is-active');
    tip.textContent = hit.dataset.tip;
    tip.hidden = false;
    const r = tip.getBoundingClientRect();
    const left = Math.min(window.innerWidth - r.width - 8, Math.max(8, x - r.width / 2));
    const top = y - r.height - 14 < 8 ? y + 18 : y - r.height - 14;
    tip.style.left = left + 'px';
    tip.style.top = top + 'px';
  }
  function hide() {
    tip.hidden = true;
    document.querySelectorAll('.chart__hit.is-active').forEach((h) => h.classList.remove('is-active'));
  }

  document.querySelectorAll('[data-chart] svg').forEach((svg) => {
    const hits = [...svg.querySelectorAll('.chart__hit')];
    hits.forEach((h) => { h.setAttribute('tabindex', '-1'); });
    if (hits.length) hits[0].setAttribute('tabindex', '0');
    svg.addEventListener('pointermove', (e) => {
      const hit = e.target.closest('.chart__hit');
      if (hit) show(hit, e.clientX, e.clientY); else hide();
    });
    svg.addEventListener('pointerleave', hide);
    // клавиатура: стрелки перебирают точки графика
    svg.addEventListener('keydown', (e) => {
      const i = hits.indexOf(document.activeElement);
      if (i < 0) return;
      const j = e.key === 'ArrowRight' ? i + 1 : e.key === 'ArrowLeft' ? i - 1 : e.key === 'Home' ? 0 : e.key === 'End' ? hits.length - 1 : null;
      if (j === null || !hits[j]) return;
      e.preventDefault();
      hits[i].setAttribute('tabindex', '-1');
      hits[j].setAttribute('tabindex', '0');
      hits[j].focus();
    });
    svg.addEventListener('focusin', (e) => {
      const hit = e.target.closest('.chart__hit');
      if (!hit) return;
      const r = hit.getBoundingClientRect();
      show(hit, r.left + r.width / 2, r.top + 20);
    });
    svg.addEventListener('focusout', hide);
  });

  const printBtn = document.querySelector('[data-print]');
  if (printBtn) printBtn.addEventListener('click', () => {
    document.querySelectorAll('details.an-table').forEach((d) => { d.open = true; });
    window.print();
  });
})();
