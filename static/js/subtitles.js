// Редактор субтитров в студии: таблица реплик поверх текстового поля WebVTT.
// Без JavaScript работает само поле; со скриптом — таблица, которая перед отправкой собирается обратно в WebVTT.
(function () {
  'use strict';
  const form = document.querySelector('[data-subs-form]');
  if (!form) return;
  const raw = form.querySelector('[data-raw]');
  const textarea = form.querySelector('textarea[name="vtt"]');
  const list = form.querySelector('[data-cues]');
  const empty = form.querySelector('[data-cues-empty]');
  const addBtn = form.querySelector('[data-add-cue]');
  const rawToggle = document.querySelector('[data-raw-toggle]');
  const video = document.querySelector('[data-player] video');
  const LOW = Number(form.dataset.low) || 0;
  const dataEl = document.getElementById('cues-data');

  // При ошибке сохранения показываем то, что ввёл пользователь, — в текстовом виде.
  if (form.dataset.hadError === '1') return;

  let cues = [];
  try { cues = dataEl ? JSON.parse(dataEl.textContent) : []; } catch (e) { cues = []; }
  if (!Array.isArray(cues)) cues = [];
  cues = cues.map((c) => ({ start: +c.start, end: +c.end, text: String(c.text || ''), speaker: c.speaker, confidence: c.confidence }));

  // ---------- время ----------
  function fmt(t) {
    t = Math.max(0, t);
    const h = Math.floor(t / 3600), m = Math.floor(t % 3600 / 60), s = (t % 60).toFixed(2).padStart(5, '0');
    return h ? `${h}:${String(m).padStart(2, '0')}:${s}` : `${m}:${s}`;
  }
  function parseTime(v) {
    const parts = String(v).trim().replace(',', '.').split(':').map(Number);
    if (!parts.length || parts.some((p) => !isFinite(p) || p < 0)) return NaN;
    return parts.reduce((acc, p) => acc * 60 + p, 0);
  }
  function vttTime(t) {
    const ms = Math.round(t * 1000);
    const h = Math.floor(ms / 3600000), m = Math.floor(ms % 3600000 / 60000), s = Math.floor(ms % 60000 / 1000);
    return `${String(h).padStart(2, '0')}:${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}.${String(ms % 1000).padStart(3, '0')}`;
  }

  // ---------- таблица ----------
  function rowHtml(i) {
    return `
      <div class="cue__times">
        <label><span class="visually-hidden">Начало реплики ${i + 1}</span><input class="field__input cue__time" data-f="start" inputmode="decimal"></label>
        <label><span class="visually-hidden">Конец реплики ${i + 1}</span><input class="field__input cue__time" data-f="end" inputmode="decimal"></label>
      </div>
      <label class="cue__textwrap"><span class="visually-hidden">Текст реплики ${i + 1}</span><textarea class="field__input cue__text" data-f="text" rows="2"></textarea></label>
      <div class="cue__tools">
        <button type="button" class="pbtn pbtn--dark" data-do="play" title="Воспроизвести реплику" aria-label="Воспроизвести реплику ${i + 1}">▶</button>
        <button type="button" class="pbtn pbtn--dark" data-do="mark" title="Начало = текущий момент видео" aria-label="Начало реплики ${i + 1} — текущий момент видео">⏱</button>
        <button type="button" class="pbtn pbtn--dark" data-do="del" title="Удалить реплику" aria-label="Удалить реплику ${i + 1}">✕</button>
      </div>`;
  }
  function render(focusIndex) {
    list.innerHTML = '';
    cues.forEach((c, i) => {
      const row = document.createElement('div');
      row.className = 'cue';
      row.dataset.i = i;
      if (c.confidence !== undefined && c.confidence < LOW) {
        row.classList.add('cue--low');
        row.title = `Низкая уверенность распознавания: ${Math.round(c.confidence * 100)} %`;
      }
      row.innerHTML = rowHtml(i);
      row.querySelector('[data-f="start"]').value = fmt(c.start);
      row.querySelector('[data-f="end"]').value = fmt(c.end);
      row.querySelector('[data-f="text"]').value = c.text;
      list.appendChild(row);
    });
    empty.hidden = cues.length > 0;
    if (focusIndex !== undefined && list.children[focusIndex]) list.children[focusIndex].querySelector('textarea').focus();
  }

  list.addEventListener('change', (e) => {
    const row = e.target.closest('.cue');
    const c = cues[row.dataset.i];
    const f = e.target.dataset.f;
    if (f === 'text') {
      c.text = e.target.value;
      delete c.confidence; // человек проверил — подсветка больше не нужна
      row.classList.remove('cue--low');
      return;
    }
    const t = parseTime(e.target.value);
    e.target.classList.toggle('is-invalid', isNaN(t));
    if (!isNaN(t)) { c[f] = t; e.target.value = fmt(t); }
    validateRow(row, c);
  });
  function validateRow(row, c) {
    const bad = !(c.end > c.start);
    row.classList.toggle('cue--invalid', bad);
    return !bad;
  }

  list.addEventListener('click', (e) => {
    const btn = e.target.closest('[data-do]');
    if (!btn) return;
    const i = +btn.closest('.cue').dataset.i;
    const c = cues[i];
    if (btn.dataset.do === 'play' && video) {
      video.currentTime = c.start;
      video.play().catch(() => {});
      const stop = () => { if (video.currentTime >= c.end) { video.pause(); video.removeEventListener('timeupdate', stop); } };
      video.addEventListener('timeupdate', stop);
    } else if (btn.dataset.do === 'mark' && video) {
      const len = c.end - c.start;
      c.start = Math.round(video.currentTime * 100) / 100;
      if (c.end <= c.start) c.end = c.start + Math.max(1, len);
      sortAndRender(i);
    } else if (btn.dataset.do === 'del') {
      cues.splice(i, 1);
      render(Math.min(i, cues.length - 1));
    }
  });

  function sortAndRender(focusCue) {
    const target = cues[focusCue];
    cues.sort((a, b) => a.start - b.start);
    render(cues.indexOf(target));
  }

  addBtn.addEventListener('click', () => {
    const t = video ? Math.round(video.currentTime * 100) / 100 : 0;
    cues.push({ start: t, end: t + 3, text: '' });
    sortAndRender(cues.length - 1);
  });

  // подсветка реплики, которая звучит сейчас
  if (video) {
    video.addEventListener('timeupdate', () => {
      const t = video.currentTime;
      [...list.children].forEach((row) => {
        const c = cues[row.dataset.i];
        row.classList.toggle('is-current', !!c && t >= c.start && t < c.end);
      });
    });
  }

  // ---------- сборка WebVTT ----------
  function toVtt() {
    const parts = ['WEBVTT', ''];
    cues.filter((c) => c.text.trim()).forEach((c, n) => {
      // пустая строка внутри текста завершила бы реплику WebVTT
      const text = c.text.trim().replace(/\n\s*\n+/g, '\n').replace(/-->/g, '→');
      parts.push(String(n + 1), `${vttTime(c.start)} --> ${vttTime(c.end)}`, (c.speaker ? `<v ${c.speaker}>` : '') + text, '');
    });
    return parts.join('\n');
  }

  let tableMode = true;
  form.addEventListener('submit', (e) => {
    if (!tableMode) return;
    const rows = [...list.children];
    const firstBad = rows.find((row) => !validateRow(row, cues[row.dataset.i]) || row.querySelector('.is-invalid'));
    if (firstBad) {
      e.preventDefault();
      firstBad.scrollIntoView({ block: 'center' });
      firstBad.querySelector('input').focus();
      alert('У отмеченной реплики конец раньше начала или неверный таймкод.');
      return;
    }
    textarea.value = toVtt();
  });

  rawToggle.addEventListener('click', () => {
    textarea.value = toVtt();
    tableMode = false;
    list.hidden = true;
    empty.hidden = true;
    addBtn.hidden = true;
    raw.hidden = false;
    rawToggle.hidden = true;
    textarea.focus();
  });

  // включаем таблицу
  raw.hidden = true;
  list.hidden = false;
  addBtn.hidden = false;
  rawToggle.hidden = false;
  render();
})();
