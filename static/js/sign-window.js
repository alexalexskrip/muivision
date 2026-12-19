// Окно сурдоперевода в плеере.
//  • аватар показывает глоссы дорожки синхронно с видео: поза вычисляется по времени видео,
//    а между редкими обновлениями currentTime время экстраполируется по часам браузера —
//    расхождение с видео держится в пределах кадра (не более ±200 мс);
//  • окно перетаскивается мышью, пальцем или клавишами-стрелками; размер меняется уголком;
//  • скорость жестов ×0,75…×1,5 (не зависит от скорости видео — жест не выходит за паузу);
//  • положение, размер, скорость и видимость запоминаются на устройстве.
(function () {
  'use strict';
  const root = document.querySelector('[data-player]');
  const win = root && root.querySelector('[data-sign-window]');
  if (!win) return;
  const signerSrc = win.dataset.signer;
  if (!signerSrc && !window.MuivAvatar) return;
  const video = root.querySelector('video');
  const btn = root.querySelector('[data-act="sign"]');
  const stage = win.querySelector('[data-sign-stage]');
  const glossEl = win.querySelector('[data-sign-gloss]');
  const tempoEl = win.querySelector('[data-sign-tempo]');
  const resizer = win.querySelector('[data-sign-resize]');
  const ui = root.player || { toast() {}, announce() {} };
  const { Avatar, Timeline } = window.MuivAvatar || {};

  const TEMPOS = [0.75, 1, 1.25, 1.5];
  const KEY = 'muiv.sign';
  const saved = (() => { try { return JSON.parse(localStorage.getItem(KEY)) || {}; } catch (e) { return {}; } })();
  const state = {
    x: saved.x ?? 1, y: saved.y ?? 0,        // доли свободного места: 1,0 — правый верхний угол
    w: saved.w ?? 24,                        // ширина в % от ширины плеера
    tempo: TEMPOS.includes(saved.tempo) ? saved.tempo : 1,
    on: saved.on ?? (win.dataset.default === '1'),
  };
  const persist = () => { try { localStorage.setItem(KEY, JSON.stringify(state)); } catch (e) { /* приватный режим */ } };

  let avatar = null, timeline = null, loading = null, raf = 0;

  // ---------- Загрузка дорожки ----------
  function load() {
    if (!loading && signerSrc) {
      loading = Promise.resolve(setupSigner());
    }
    if (!loading) {
      loading = fetch(win.dataset.url, { credentials: 'same-origin' })
        .then((r) => { if (!r.ok) throw new Error(r.status); return r.json(); })
        .then((data) => {
          timeline = new Timeline(data.glosses, data.animations);
          timeline.tempo = state.tempo;
          avatar = new Avatar(stage, { label: 'Аватар сурдопереводчика' });
          win.classList.remove('is-loading');
        })
        .catch(() => {
          loading = null;
          glossEl.textContent = 'Не удалось загрузить сурдоперевод';
          win.classList.add('is-error');
        });
    }
    return loading;
  }

  // ---------- Ручной режим: видео сурдопереводчика ----------
  // Второе видео без звука повторяет воспроизведение, паузу, перемотку и скорость основного;
  // если разойдётся больше чем на 0,2 с (буферизация), подтягивается к основному.
  let signer = null;
  function setupSigner() {
    win.classList.add('sign-window--video');
    signer = document.createElement('video');
    signer.className = 'sign-window__video';
    signer.src = signerSrc;
    signer.muted = true;
    signer.playsInline = true;
    signer.preload = 'auto';
    signer.setAttribute('aria-label', 'Видео сурдопереводчика');
    stage.replaceChildren(signer);
    glossEl.hidden = true;
    signer.addEventListener('loadeddata', () => { win.classList.remove('is-loading'); syncSigner(true); }, { once: true });
    signer.addEventListener('error', () => {
      win.classList.remove('is-loading');
      win.classList.add('is-error');
      glossEl.hidden = false;
      glossEl.textContent = 'Не удалось загрузить видео переводчика';
    });
    ['play', 'pause', 'seeked', 'ratechange', 'waiting', 'playing'].forEach((ev) => video.addEventListener(ev, () => syncSigner(ev === 'seeked')));
    setInterval(() => syncSigner(false), 1000);
  }
  function syncSigner(force) {
    if (!signer || !state.on || signer.readyState < 1) return;
    signer.playbackRate = video.playbackRate;
    const drift = Math.abs(signer.currentTime - video.currentTime);
    if (force || drift > 0.2) signer.currentTime = video.currentTime;
    stats.maxDrift = Math.max(stats.maxDrift, video.paused ? 0 : drift);
    const shouldPlay = !video.paused && !video.ended && video.readyState >= 3;
    if (shouldPlay && signer.paused) signer.play().catch(() => {});
    if (!shouldPlay && !signer.paused) signer.pause();
  }

  // ---------- Время видео с точностью до кадра ----------
  // currentTime в части браузеров обновляется раз в 250 мс: запоминаем момент последнего
  // обновления и досчитываем время по часам, пока видео играет.
  let anchorT = 0, anchorAt = 0;
  function anchor() { anchorT = video.currentTime; anchorAt = performance.now(); }
  ['timeupdate', 'seeked', 'play', 'pause', 'ratechange', 'playing'].forEach((ev) => video.addEventListener(ev, anchor));
  function videoTime(now) {
    if (video.paused || video.seeking || video.readyState < 3) return video.currentTime;
    if (video.currentTime !== anchorT) anchor();
    const ahead = (now - anchorAt) / 1000 * video.playbackRate;
    return anchorT + Math.min(ahead, 0.3);
  }
  // для проверки синхронизации: последнее показанное время аватара против времени видео
  const stats = { frames: 0, maxDrift: 0, lastShown: 0 };
  root.signStats = stats;

  let lastActive = -2;
  function frame(now) {
    raf = 0;
    if (!state.on || !timeline || signer) return;
    const t = videoTime(now);
    const { pose, active } = timeline.sample(t);
    avatar.render(pose, t);
    stats.frames++;
    stats.lastShown = t;
    if (!video.paused) stats.maxDrift = Math.max(stats.maxDrift, Math.abs(t - video.currentTime));
    if (active !== lastActive) {
      lastActive = active;
      const item = active === null || active < 0 ? null : timeline.items[active];
      glossEl.textContent = item ? (item[3] === 'fingerspell' ? '#' + item[2] : item[2]) : '';
      glossEl.classList.toggle('is-fingerspell', !!item && item[3] === 'fingerspell');
    }
    // на паузе рисуем только по событиям (перемотка); во время воспроизведения — каждый кадр
    if (!video.paused) schedule();
  }
  function schedule() { if (!raf) raf = requestAnimationFrame(frame); }
  ['play', 'seeked', 'seeking', 'timeupdate', 'loadeddata'].forEach((ev) => video.addEventListener(ev, schedule));

  // ---------- Показ и скрытие ----------
  function setVisible(on, quiet) {
    state.on = on;
    win.hidden = !on;
    if (btn) btn.setAttribute('aria-pressed', String(on));
    root.classList.toggle('has-sign', on);
    persist();
    if (on) {
      win.classList.add('is-loading');
      load().then(() => { layout(); lastActive = -2; schedule(); syncSigner(true); });
    } else if (signer) {
      signer.pause();
    }
    if (!quiet) ui.toast(on ? 'Сурдоперевод включён' : 'Сурдоперевод выключен');
  }
  if (btn) btn.addEventListener('click', () => setVisible(!state.on));

  // ---------- Положение и размер ----------
  // Позиция хранится долями свободного места, поэтому окно остаётся в том же углу при смене
  // размера плеера и в полноэкранном режиме.
  const MARGIN = 8;
  function bounds() {
    const pw = root.clientWidth, ph = root.clientHeight;
    const controls = 60;   // окно не заходит на панель управления, даже когда она скрыта
    return { pw, ph, free: [Math.max(0, pw - win.offsetWidth - MARGIN * 2), Math.max(0, ph - win.offsetHeight - MARGIN * 2 - controls)] };
  }
  function layout() {
    win.style.width = state.w + '%';
    win.classList.toggle('is-left', state.x <= 0.5);   // уголок размера — со стороны центра плеера
    const { free } = bounds();
    win.style.left = (MARGIN + free[0] * state.x) + 'px';
    win.style.top = (MARGIN + free[1] * state.y) + 'px';
    resizer.setAttribute('aria-valuenow', Math.round(state.w));
    resizer.setAttribute('aria-valuetext', `${Math.round(state.w)} % ширины плеера`);
  }
  new ResizeObserver(() => { if (state.on) layout(); }).observe(root);

  function dragFrom(e, onMove) {
    e.preventDefault();
    const target = e.currentTarget;
    target.setPointerCapture(e.pointerId);
    win.classList.add('is-dragging');
    const move = (ev) => onMove(ev);
    const up = () => {
      target.removeEventListener('pointermove', move);
      target.removeEventListener('pointerup', up);
      target.removeEventListener('pointercancel', up);
      win.classList.remove('is-dragging');
      persist();
    };
    target.addEventListener('pointermove', move);
    target.addEventListener('pointerup', up);
    target.addEventListener('pointercancel', up);
  }

  const bar = win.querySelector('[data-sign-drag]');
  bar.addEventListener('pointerdown', (e) => {
    if (e.target.closest('button') || e.button !== 0) return;
    const start = { x: e.clientX, y: e.clientY, left: win.offsetLeft, top: win.offsetTop };
    dragFrom(e, (ev) => {
      const { free } = bounds();
      const left = start.left + ev.clientX - start.x - MARGIN, top = start.top + ev.clientY - start.y - MARGIN;
      state.x = free[0] ? Math.min(1, Math.max(0, left / free[0])) : 0;
      state.y = free[1] ? Math.min(1, Math.max(0, top / free[1])) : 0;
      layout();
    });
  });
  // клавиатура: заголовок окна фокусируется, стрелки двигают окно
  bar.tabIndex = 0;
  bar.setAttribute('role', 'group');
  bar.setAttribute('aria-label', 'Окно сурдоперевода: стрелки перемещают окно');
  bar.addEventListener('keydown', (e) => {
    const d = { ArrowLeft: [-0.1, 0], ArrowRight: [0.1, 0], ArrowUp: [0, -0.1], ArrowDown: [0, 0.1] }[e.key];
    if (!d || e.target !== bar) return;
    e.preventDefault(); e.stopPropagation();
    state.x = Math.min(1, Math.max(0, state.x + d[0]));
    state.y = Math.min(1, Math.max(0, state.y + d[1]));
    layout(); persist();
  });

  resizer.addEventListener('pointerdown', (e) => {
    const start = { x: e.clientX, w: state.w };
    const pw = root.clientWidth;
    // уголок слева внизу, если окно у правого края, иначе справа: тянем «наружу» — окно растёт
    const sign = state.x > 0.5 ? -1 : 1;
    dragFrom(e, (ev) => {
      state.w = Math.min(50, Math.max(15, start.w + sign * (ev.clientX - start.x) / pw * 100));
      layout();
    });
  });
  resizer.addEventListener('keydown', (e) => {
    const d = { ArrowLeft: -2, ArrowDown: -2, ArrowRight: 2, ArrowUp: 2 }[e.key];
    if (!d) return;
    e.preventDefault(); e.stopPropagation();
    state.w = Math.min(50, Math.max(15, state.w + d));
    layout(); persist();
  });

  // ---------- Скорость жестов ----------
  function setTempo(dir) {
    const i = TEMPOS.indexOf(state.tempo);
    state.tempo = TEMPOS[Math.min(TEMPOS.length - 1, Math.max(0, i + dir))];
    if (timeline) { timeline.tempo = state.tempo; schedule(); }
    tempoEl.textContent = '×' + String(state.tempo).replace('.', ',');
    persist();
    if (dir) ui.toast('Скорость жестов ×' + String(state.tempo).replace('.', ','));
  }
  root.addEventListener('sign:tempo', (e) => { if (state.on) setTempo(e.detail); });

  const corners = [[1, 0], [0, 0], [0, 1], [1, 1]];
  win.addEventListener('click', (e) => {
    const act = e.target.closest('[data-sign-act]');
    if (!act) return;
    e.stopPropagation();
    ({
      slower: () => setTempo(-1),
      faster: () => setTempo(1),
      close: () => { setVisible(false); if (btn) btn.focus(); },
      corner: () => {
        const i = corners.findIndex(([x, y]) => Math.abs(x - state.x) < 0.5 && Math.abs(y - state.y) < 0.5);
        [state.x, state.y] = corners[(i + 1) % corners.length];
        layout(); persist();
      },
    })[act.dataset.signAct]();
  });
  // клики по окну не ставят видео на паузу и не открывают меню плеера
  win.addEventListener('pointerdown', (e) => e.stopPropagation());

  setTempo(0);
  setVisible(state.on, true);
  root.classList.toggle('reduce-motion', window.matchMedia('(prefers-reduced-motion: reduce)').matches);
})();
