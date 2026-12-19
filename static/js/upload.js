// Загрузка видео по частям с докачкой.
// Файл режется на фрагменты по chunk-size; сервер хранит, сколько байт получено.
// При обрыве связи или повторном выборе того же файла загрузка продолжается с места остановки.
(function () {
  'use strict';
  const form = document.getElementById('upload-form');
  if (!form || !window.fetch || !window.Blob || !Blob.prototype.slice) return; // без JS работает обычная отправка формы

  const input = form.querySelector('input[type=file]');
  const uploadIdField = form.querySelector('input[name=upload_id]');
  const dropzone = form.querySelector('[data-dropzone]');
  const box = form.querySelector('[data-progress]');
  const bar = form.querySelector('[data-progress-bar]');
  const text = form.querySelector('[data-progress-text]');
  const nameEl = form.querySelector('[data-progress-name]');
  const pauseBtn = form.querySelector('[data-pause]');
  const resumeBtn = form.querySelector('[data-resume]');
  const submitBtn = form.querySelector('[data-submit]');
  const titleField = form.querySelector('[name=title]');
  const csrf = form.querySelector('[name=csrfmiddlewaretoken]').value;
  const maxSize = Number(form.dataset.maxSize);
  const allowed = form.dataset.allowed.split(',');
  const chunkUrl = (id) => form.dataset.chunkUrl.replace('00000000-0000-0000-0000-000000000000', id);

  let file = null, session = null, paused = false, running = false;

  function fmt(bytes) {
    const units = ['Б', 'КБ', 'МБ', 'ГБ'];
    let i = 0;
    while (bytes >= 1024 && i < units.length - 1) { bytes /= 1024; i++; }
    return bytes.toFixed(i ? 1 : 0).replace('.', ',') + ' ' + units[i];
  }

  function show(received, size, note) {
    const pct = size ? Math.floor(received / size * 100) : 0;
    bar.style.width = pct + '%';
    text.textContent = note || `${pct} % · ${fmt(received)} из ${fmt(size)}`;
  }

  function setBusy(busy) {
    running = busy;
    submitBtn.disabled = busy || !(session && session.received === session.size);
    pauseBtn.hidden = !busy;
    resumeBtn.hidden = busy || !session || session.received === session.size;
  }

  async function post(url, data) {
    const resp = await fetch(url, { method: 'POST', body: data, headers: { 'X-CSRFToken': csrf }, credentials: 'same-origin' });
    const json = await resp.json().catch(() => ({}));
    return { ok: resp.ok, status: resp.status, json };
  }

  async function start(f) {
    const ext = f.name.split('.').pop().toLowerCase();
    if (!allowed.includes(ext)) { alert(`Формат .${ext} не поддерживается. Допустимы: ${allowed.join(', ').toUpperCase()}.`); return; }
    if (f.size > maxSize) { alert(`Файл больше ${fmt(maxSize)}.`); return; }
    file = f;
    box.hidden = false;
    nameEl.textContent = f.name;
    if (titleField && !titleField.value) titleField.value = f.name.replace(/\.[^.]+$/, '').replace(/[_]+/g, ' ');
    uploadIdField.value = '';
    input.value = ''; // файл уходит частями, а не в теле формы
    input.required = false;

    const data = new FormData();
    data.append('filename', f.name);
    data.append('size', f.size);
    data.append('fingerprint', `${f.name}|${f.size}|${f.lastModified}`);
    const r = await post(form.dataset.initUrl, data);
    if (!r.ok) { text.textContent = r.json.error || 'Не удалось начать загрузку.'; return; }
    session = r.json;
    if (session.received > 0) show(session.received, session.size, `Продолжаем с ${fmt(session.received)}…`);
    paused = false;
    loop();
  }

  async function loop() {
    if (running) return;
    setBusy(true);
    let retries = 0;
    while (session.received < session.size && !paused) {
      const end = Math.min(session.received + session.chunk_size, session.size);
      const data = new FormData();
      data.append('offset', session.received);
      data.append('chunk', file.slice(session.received, end), 'chunk');
      let r;
      try {
        r = await post(chunkUrl(session.upload_id), data);
      } catch (e) {
        r = { ok: false, status: 0, json: {} };
      }
      if (r.ok || r.status === 409) {
        session.received = r.json.received; // 409: сервер подсказывает, откуда продолжать
        retries = 0;
        show(session.received, session.size);
        continue;
      }
      if (r.status >= 400 && r.status < 500 && r.status !== 408) {
        text.textContent = r.json.error || 'Ошибка загрузки.';
        break;
      }
      // сеть пропала или сервер недоступен — ждём и повторяем
      retries++;
      const wait = Math.min(30, 2 ** retries);
      show(session.received, session.size, `Нет связи, повтор через ${wait} с…`);
      await new Promise((res) => setTimeout(res, wait * 1000));
    }
    if (session.received === session.size) {
      uploadIdField.value = session.upload_id;
      show(session.size, session.size, 'Файл загружен ✓ Заполните описание и нажмите «Сохранить».');
    } else if (paused) {
      show(session.received, session.size, `Пауза · ${fmt(session.received)} из ${fmt(session.size)}`);
    }
    setBusy(false);
  }

  input.addEventListener('change', () => { if (input.files[0]) start(input.files[0]); });
  pauseBtn.addEventListener('click', () => { paused = true; });
  resumeBtn.addEventListener('click', () => { paused = false; loop(); });

  ['dragenter', 'dragover'].forEach((ev) => dropzone.addEventListener(ev, (e) => {
    e.preventDefault(); dropzone.classList.add('is-over');
  }));
  ['dragleave', 'drop'].forEach((ev) => dropzone.addEventListener(ev, (e) => {
    e.preventDefault(); dropzone.classList.remove('is-over');
  }));
  dropzone.addEventListener('drop', (e) => { if (e.dataTransfer.files[0]) start(e.dataTransfer.files[0]); });

  form.addEventListener('submit', (e) => {
    if (running) { e.preventDefault(); alert('Дождитесь окончания загрузки файла.'); return; }
    if (file && !uploadIdField.value) { e.preventDefault(); alert('Файл ещё не загружен полностью.'); }
  });
  window.addEventListener('beforeunload', (e) => { if (running) { e.preventDefault(); e.returnValue = ''; } });
})();
