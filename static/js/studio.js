// Автообновление статусов обработки в «Моих видео» каждые 3 с, пока есть видео в обработке
// (транскодирование или фоновые шаги ИИ — распознавание речи и т. д.).
(function () {
  'use strict';
  const table = document.querySelector('[data-studio-table]');
  if (!table) return;

  async function tick() {
    const rows = [...table.querySelectorAll('tr[data-busy="1"]')];
    if (!rows.length) return;
    const params = new URLSearchParams();
    rows.forEach((r) => params.append('uid', r.dataset.uid));
    try {
      const resp = await fetch(`${table.dataset.statusUrl}?${params}`, { credentials: 'same-origin' });
      const data = await resp.json();
      let changed = false;
      data.videos.forEach((v) => {
        const row = table.querySelector(`tr[data-uid="${v.uid}"]`);
        if (!row) return;
        // смена статуса или конец фоновой задачи — перерисуем страницу целиком (превью, кнопки)
        if (v.status !== row.dataset.status && !['uploaded', 'processing'].includes(v.status)) changed = true;
        if (!v.busy) changed = true;
        row.dataset.status = v.status;
        const label = row.querySelector('[data-state-label]');
        const bar = row.querySelector('[data-state-bar]');
        const text = row.querySelector('[data-state-text]');
        const ai = row.querySelector('[data-ai-text]');
        if (label) { label.textContent = v.status_display; label.className = `status status--${v.status}`; }
        if (bar) bar.style.width = `${v.percent}%`;
        if (text) text.textContent = `${v.percent} %${v.stage ? ' · ' + v.stage : ''}`;
        if (ai) ai.textContent = v.ai_text;
        else if (v.ai_text) changed = true; // фоновая задача появилась после транскодирования
      });
      if (changed) { location.reload(); return; }
    } catch (e) { /* сеть недоступна — попробуем позже */ }
    setTimeout(tick, 3000);
  }
  setTimeout(tick, 3000);
})();
