// Плеер MUIVision: HLS с выбором качества, скорость, полноэкранный режим,
// субтитры WebVTT, управление с клавиатуры, продолжение с места остановки, закладки по таймкодам.
(function () {
  'use strict';

  const root = document.querySelector('[data-player]');
  if (!root) return;
  const video = root.querySelector('video');
  const $ = (sel) => root.querySelector(sel);
  const $$ = (sel) => [...root.querySelectorAll(sel)];
  const csrf = (document.cookie.match(/csrftoken=([^;]+)/) || [])[1] || '';
  const auth = root.dataset.auth === '1';
  const SPEEDS = [0.5, 0.75, 1, 1.25, 1.5, 1.75, 2];
  const store = {
    get: (k, d) => { try { const v = localStorage.getItem('muiv.' + k); return v === null ? d : JSON.parse(v); } catch (e) { return d; } },
    set: (k, v) => { try { localStorage.setItem('muiv.' + k, JSON.stringify(v)); } catch (e) { /* приватный режим */ } },
  };

  // ---------- Утилиты ----------
  function fmt(t) {
    t = Math.max(0, Math.floor(t || 0));
    const h = Math.floor(t / 3600), m = Math.floor(t % 3600 / 60), s = t % 60;
    return h ? `${h}:${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}` : `${m}:${String(s).padStart(2, '0')}`;
  }
  function spoken(t) {
    t = Math.floor(t || 0);
    const h = Math.floor(t / 3600), m = Math.floor(t % 3600 / 60), s = t % 60;
    return [h && `${h} ч`, m && `${m} мин`, `${s} с`].filter(Boolean).join(' ');
  }
  const duration = () => (isFinite(video.duration) && video.duration) || Number(root.dataset.duration) || 0;
  const announceEl = $('[data-announce]');
  function announce(text) { announceEl.textContent = ''; setTimeout(() => { announceEl.textContent = text; }, 30); }
  const toastEl = $('[data-toast]');
  let toastTimer;
  function toast(text) {
    toastEl.textContent = text;
    toastEl.classList.add('is-visible');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => toastEl.classList.remove('is-visible'), 900);
    announce(text);
  }

  // ---------- Источник: HLS (hls.js или встроенный в Safari) или исходный MP4 ----------
  let hls = null;
  const hlsUrl = root.dataset.hls;
  if (hlsUrl && window.Hls && Hls.isSupported()) {
    hls = new Hls({ capLevelToPlayerSize: true, startLevel: -1 });
    hls.loadSource(hlsUrl);
    hls.attachMedia(video);
    hls.on(Hls.Events.MANIFEST_PARSED, buildQualityMenu);
    hls.on(Hls.Events.LEVEL_SWITCHED, updateQualityLabels);
    hls.on(Hls.Events.ERROR, (_, data) => {
      if (!data.fatal) return;
      if (data.type === Hls.ErrorTypes.NETWORK_ERROR) hls.startLoad();
      else if (data.type === Hls.ErrorTypes.MEDIA_ERROR) hls.recoverMediaError();
      else { hls.destroy(); hls = null; video.src = root.dataset.mp4; }  // запасной вариант — исходный файл
    });
  } else if (hlsUrl && video.canPlayType('application/vnd.apple.mpegurl')) {
    video.src = hlsUrl;
  } else {
    video.src = root.dataset.mp4;
  }

  // ---------- Воспроизведение ----------
  function togglePlay() { video.paused || video.ended ? video.play().catch(() => {}) : video.pause(); }
  function seekTo(t, silent) {
    const d = duration();
    video.currentTime = Math.min(Math.max(0, t), d ? d - 0.1 : t);
    if (!silent) toast(fmt(video.currentTime));
  }
  function skip(delta) { seekTo(video.currentTime + delta, true); toast(`${delta > 0 ? '+' : '−'}${Math.abs(delta)} с`); }

  const playBtns = $$('[data-act="play"]');
  function syncPlay() {
    const playing = !video.paused && !video.ended;
    root.classList.toggle('is-playing', playing);
    // у <svg> нет свойства hidden (оно есть только у HTML-элементов) — меняем атрибут
    $('[data-icon-play]').toggleAttribute('hidden', playing);
    $('[data-icon-pause]').toggleAttribute('hidden', !playing);
    playBtns.forEach((b) => b.setAttribute('aria-label', playing ? 'Пауза (K)' : 'Воспроизвести (K)'));
  }
  video.addEventListener('play', syncPlay);
  video.addEventListener('pause', syncPlay);
  video.addEventListener('ended', syncPlay);
  video.addEventListener('click', togglePlay);
  video.addEventListener('dblclick', toggleFullscreen);

  // ---------- Полоса перемотки ----------
  const seek = $('[data-seek]');
  const played = $('[data-played]');
  const buffered = $('[data-buffered]');
  const thumb = $('[data-thumb]');
  const tip = $('[data-tip]');
  const currentEl = $('[data-current]');
  const totalEl = $('[data-total]');
  let dragging = false;

  function renderTime() {
    const d = duration(), t = video.currentTime;
    const pct = d ? (t / d) * 100 : 0;
    played.style.width = pct + '%';
    thumb.style.left = pct + '%';
    currentEl.textContent = fmt(t);
    if (d) totalEl.textContent = fmt(d);
    seek.setAttribute('aria-valuemax', Math.floor(d));
    seek.setAttribute('aria-valuenow', Math.floor(t));
    seek.setAttribute('aria-valuetext', `${spoken(t)} из ${spoken(d)}`);
    const bmTime = document.querySelector('[data-bm-time]');
    if (bmTime) bmTime.textContent = fmt(t);
  }
  function renderBuffered() {
    const d = duration();
    if (!d || !video.buffered.length) return;
    let end = 0;
    for (let i = 0; i < video.buffered.length; i++) {
      if (video.buffered.start(i) <= video.currentTime + 0.5) end = Math.max(end, video.buffered.end(i));
    }
    buffered.style.width = (end / d) * 100 + '%';
  }
  video.addEventListener('timeupdate', renderTime);
  video.addEventListener('durationchange', () => { renderTime(); renderMarks(); });
  video.addEventListener('progress', renderBuffered);

  function timeAt(clientX) {
    const r = seek.getBoundingClientRect();
    return Math.min(1, Math.max(0, (clientX - r.left) / r.width)) * duration();
  }
  seek.addEventListener('pointerdown', (e) => {
    dragging = true;
    seek.setPointerCapture(e.pointerId);
    seekTo(timeAt(e.clientX), true);
  });
  seek.addEventListener('pointermove', (e) => {
    const t = timeAt(e.clientX);
    const r = seek.getBoundingClientRect();
    tip.hidden = false;
    tip.textContent = fmt(t);
    tip.style.left = Math.min(Math.max(e.clientX - r.left, 24), r.width - 24) + 'px';
    if (dragging) seekTo(t, true);
  });
  seek.addEventListener('pointerup', () => { dragging = false; saveProgress(); });
  seek.addEventListener('pointerleave', () => { tip.hidden = true; });
  seek.addEventListener('keydown', (e) => {
    const step = { ArrowLeft: -5, ArrowRight: 5, PageDown: -60, PageUp: 60 }[e.key];
    if (step) { e.preventDefault(); e.stopPropagation(); skip(step); }
  });

  // ---------- Громкость ----------
  const volume = $('[data-volume]');
  video.volume = store.get('volume', 1);
  video.muted = store.get('muted', false);
  function syncVolume() {
    volume.value = video.muted ? 0 : video.volume;
    $('[data-icon-vol]').toggleAttribute('hidden', video.muted || video.volume === 0);
    $('[data-icon-muted]').toggleAttribute('hidden', !(video.muted || video.volume === 0));
    $('[data-act="mute"]').setAttribute('aria-label', video.muted ? 'Включить звук (M)' : 'Выключить звук (M)');
    volume.style.setProperty('--fill', (volume.value * 100) + '%');
    store.set('volume', video.volume);
    store.set('muted', video.muted);
  }
  volume.addEventListener('input', () => { video.volume = Number(volume.value); video.muted = video.volume === 0; });
  video.addEventListener('volumechange', syncVolume);
  syncVolume();
  function changeVolume(delta) {
    video.muted = false;
    video.volume = Math.min(1, Math.max(0, Math.round((video.volume + delta) * 100) / 100));
    toast(`Громкость ${Math.round(video.volume * 100)} %`);
  }

  // ---------- Меню: скорость и качество ----------
  const menu = $('[data-menu]');
  const menuBtn = $('[data-act="settings"]');
  const speeds = $('[data-speeds]');
  const qualities = $('[data-qualities]');

  function option(label, onSelect) {
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'player__opt';
    b.setAttribute('role', 'menuitemradio');
    b.textContent = label;
    b.addEventListener('click', (e) => { onSelect(); closeMenu(e.detail === 0); }); // с клавиатуры — фокус обратно на кнопку
    return b;
  }
  SPEEDS.forEach((s) => speeds.appendChild(option(s === 1 ? 'Обычная' : `${String(s).replace('.', ',')}×`, () => setSpeed(s))));
  function setSpeed(s) {
    video.playbackRate = s;
    store.set('speed', s);
    [...speeds.children].forEach((b, i) => b.setAttribute('aria-checked', String(SPEEDS[i] === s)));
    toast(`Скорость ${String(s).replace('.', ',')}×`);
  }
  video.playbackRate = store.get('speed', 1);
  [...speeds.children].forEach((b, i) => b.setAttribute('aria-checked', String(SPEEDS[i] === video.playbackRate)));
  video.addEventListener('ratechange', () => store.set('speed', video.playbackRate));

  function buildQualityMenu() {
    if (!hls || hls.levels.length < 2) return;
    $('[data-quality-title]').hidden = false;
    qualities.innerHTML = '';
    qualities.appendChild(option('Авто', () => setQuality(-1)));
    hls.levels.map((l, i) => ({ l, i })).sort((a, b) => b.l.height - a.l.height)
      .forEach(({ l, i }) => {
        const b = option(`${l.height}p`, () => setQuality(i));
        b.dataset.level = i;
        qualities.appendChild(b);
      });
    const saved = store.get('quality', -1);
    if (saved >= 0 && saved < hls.levels.length) hls.currentLevel = saved;
    updateQualityLabels();
  }
  function setQuality(level) {
    hls.currentLevel = level;
    store.set('quality', level);
    updateQualityLabels();
    toast(level < 0 ? 'Качество: авто' : `Качество: ${hls.levels[level].height}p`);
  }
  function updateQualityLabels() {
    if (!hls) return;
    const auto = hls.autoLevelEnabled;
    [...qualities.children].forEach((b) => {
      const lvl = b.dataset.level === undefined ? -1 : Number(b.dataset.level);
      b.setAttribute('aria-checked', String(auto ? lvl === -1 : lvl === hls.currentLevel));
      if (lvl === -1) b.textContent = auto && hls.levels[hls.currentLevel] ? `Авто (${hls.levels[hls.currentLevel].height}p)` : 'Авто';
    });
  }

  function openMenu() {
    menu.hidden = false;
    menuBtn.setAttribute('aria-expanded', 'true');
    (menu.querySelector('[aria-checked="true"]') || menu.querySelector('button')).focus();
  }
  function closeMenu(focusBack) {
    if (menu.hidden) return;
    menu.hidden = true;
    menuBtn.setAttribute('aria-expanded', 'false');
    if (focusBack) menuBtn.focus();
  }
  menuBtn.addEventListener('click', (e) => { e.stopPropagation(); menu.hidden ? openMenu() : closeMenu(); });
  document.addEventListener('click', (e) => { if (!menu.contains(e.target)) closeMenu(); });
  menu.addEventListener('keydown', (e) => {
    const items = [...menu.querySelectorAll('button')];
    const i = items.indexOf(document.activeElement);
    if (e.key === 'ArrowDown') { e.preventDefault(); items[(i + 1) % items.length].focus(); }
    if (e.key === 'ArrowUp') { e.preventDefault(); items[(i - 1 + items.length) % items.length].focus(); }
    if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); closeMenu(true); }
    e.stopPropagation();
  });

  // ---------- Субтитры ----------
  // Трек в режиме hidden: браузер разбирает WebVTT и сообщает активные реплики, а показываем мы сами —
  // так субтитры не перекрываются панелью управления и масштабируются вместе с плеером.
  const ccBtn = $('[data-act="captions"]');
  const captionsBox = $('[data-captions-box]');
  function captionsTrack() { return [...video.textTracks].find((t) => t.kind === 'subtitles'); }
  function renderCues() {
    const track = captionsTrack();
    captionsBox.innerHTML = '';
    if (!track || track.mode !== 'hidden' || !root.classList.contains('has-captions')) return;
    [...(track.activeCues || [])].forEach((cue) => {
      const line = document.createElement('span');
      line.className = 'player__cue';
      // <v Спикер>текст → «Спикер: текст»; прочую разметку отбрасываем
      line.textContent = cue.text.replace(/<v\s+([^>]+)>/g, '$1: ').replace(/<[^>]+>/g, '');
      captionsBox.appendChild(line);
    });
  }
  const firstTrack = captionsTrack();
  if (firstTrack) firstTrack.addEventListener('cuechange', renderCues);
  function setCaptions(on, quiet) {
    const track = captionsTrack();
    if (!track) return;
    [...video.textTracks].forEach((t) => { t.mode = 'disabled'; });
    track.mode = on ? 'hidden' : 'disabled';
    if (ccBtn) ccBtn.setAttribute('aria-pressed', String(on));
    root.classList.toggle('has-captions', on);
    renderCues();
    store.set('captions', on);
    if (!quiet) toast(on ? 'Субтитры включены' : 'Субтитры выключены');
  }
  if (ccBtn) {
    ccBtn.addEventListener('click', () => setCaptions(ccBtn.getAttribute('aria-pressed') !== 'true'));
    // по умолчанию — из настроек профиля, затем последнее решение пользователя на этом устройстве
    const initial = store.get('captions', root.dataset.captions === '1');
    // треки грузятся асинхронно: включаем после того, как браузер их зарегистрирует
    setTimeout(() => setCaptions(initial, true), 0);
  }

  // окно сурдоперевода — static/js/sign-window.js; плееру нужна только кнопка для горячей клавиши
  const signBtn = $('[data-act="sign"]');
  root.player = { toast, announce, wake };

  // ---------- Полный экран и «картинка в картинке» ----------
  function toggleFullscreen() {
    if (document.fullscreenElement) document.exitFullscreen();
    else if (root.requestFullscreen) root.requestFullscreen().catch(() => {});
    else if (video.webkitEnterFullscreen) video.webkitEnterFullscreen(); // iOS
  }
  document.addEventListener('fullscreenchange', () => {
    const fs = document.fullscreenElement === root;
    root.classList.toggle('is-fullscreen', fs);
    $('[data-act="fullscreen"]').setAttribute('aria-label', fs ? 'Выйти из полноэкранного режима (F)' : 'Во весь экран (F)');
  });
  const pipBtn = $('[data-act="pip"]');
  if (document.pictureInPictureEnabled) {
    pipBtn.hidden = false;
    pipBtn.addEventListener('click', () => {
      (document.pictureInPictureElement ? document.exitPictureInPicture() : video.requestPictureInPicture()).catch(() => {});
    });
  }

  // ---------- Автоскрытие панели ----------
  let idleTimer;
  function wake() {
    root.classList.remove('is-idle');
    clearTimeout(idleTimer);
    idleTimer = setTimeout(() => {
      if (!video.paused && menu.hidden && !root.contains(document.activeElement && document.activeElement.closest('[data-controls]'))) {
        root.classList.add('is-idle');
      }
    }, 3000);
  }
  ['pointermove', 'pointerdown', 'keydown', 'focusin'].forEach((ev) => root.addEventListener(ev, wake));
  video.addEventListener('pause', wake);

  // ---------- Кнопки ----------
  const actions = {
    play: togglePlay,
    back: () => skip(-10),
    fwd: () => skip(10),
    mute: () => { video.muted = !video.muted; toast(video.muted ? 'Звук выключен' : 'Звук включён'); },
    fullscreen: toggleFullscreen,
    bookmark: () => addBookmark(''),
    help: () => openHelp(),
    resume: () => { seekTo(resumeAt, true); hideResume(); video.play().catch(() => {}); },
    restart: () => { seekTo(0, true); hideResume(); video.play().catch(() => {}); },
  };
  root.addEventListener('click', (e) => {
    const btn = e.target.closest('[data-act]');
    if (btn && actions[btn.dataset.act]) actions[btn.dataset.act]();
  });

  // ---------- Горячие клавиши ----------
  const hotkeys = document.querySelector('[data-hotkeys]');
  function openHelp() { if (hotkeys && hotkeys.showModal) { video.pause(); hotkeys.showModal(); } }

  document.addEventListener('keydown', (e) => {
    if (e.ctrlKey || e.metaKey || e.altKey) return;
    const tag = (e.target.tagName || '').toLowerCase();
    if (['input', 'textarea', 'select'].includes(tag) || e.target.isContentEditable) return;
    if (hotkeys && hotkeys.open) return;
    // кнопки сами обрабатывают пробел/Enter, кроме кнопок плеера — там пробел = пауза
    if ((e.key === ' ' || e.key === 'Enter') && tag === 'button' && !root.contains(e.target)) return;
    const key = e.key.length === 1 ? e.key.toLowerCase() : e.key;
    const map = {
      ' ': togglePlay, k: togglePlay, 'л': togglePlay,
      j: () => skip(-10), 'о': () => skip(-10),
      l: () => skip(10), 'д': () => skip(10),
      ArrowLeft: () => skip(-5), ArrowRight: () => skip(5),
      ArrowUp: () => changeVolume(0.05), ArrowDown: () => changeVolume(-0.05),
      m: actions.mute, 'ь': actions.mute,
      f: toggleFullscreen, 'а': toggleFullscreen,
      c: () => ccBtn && ccBtn.click(), 'с': () => ccBtn && ccBtn.click(),
      s: () => signBtn && signBtn.click(), 'ы': () => signBtn && signBtn.click(),
      '[': () => root.dispatchEvent(new CustomEvent('sign:tempo', { detail: -1 })),
      ']': () => root.dispatchEvent(new CustomEvent('sign:tempo', { detail: 1 })),
      'х': () => root.dispatchEvent(new CustomEvent('sign:tempo', { detail: -1 })),
      'ъ': () => root.dispatchEvent(new CustomEvent('sign:tempo', { detail: 1 })),
      b: () => auth && addBookmark(''), 'и': () => auth && addBookmark(''),
      '<': () => stepSpeed(-1), '>': () => stepSpeed(1), ',': () => stepSpeed(-1), '.': () => stepSpeed(1),
      'б': () => stepSpeed(-1), 'ю': () => stepSpeed(1),
      Home: () => seekTo(0), End: () => seekTo(duration()),
      '?': openHelp,
    };
    let fn = map[key];
    if (!fn && /^[0-9]$/.test(key)) fn = () => seekTo(duration() * Number(key) / 10);
    // стрелки вне плеера прокручивают страницу — перехватываем, только если фокус на плеере
    if (['ArrowUp', 'ArrowDown', ' ', 'Home', 'End'].includes(key) && !root.contains(document.activeElement)
        && document.activeElement !== document.body) return;
    if (fn) { e.preventDefault(); fn(); wake(); }
  });
  function stepSpeed(dir) {
    const i = SPEEDS.indexOf(video.playbackRate);
    const next = SPEEDS[Math.min(SPEEDS.length - 1, Math.max(0, (i < 0 ? 2 : i) + dir))];
    setSpeed(next);
  }

  // ---------- Продолжение с места остановки ----------
  const resumeAt = Number(root.dataset.resume) || 0;
  const resumeBox = $('[data-resume-box]');
  function hideResume() { resumeBox.hidden = true; root.classList.remove('has-resume'); }
  if (resumeAt > 0) {
    $('[data-resume-time]').textContent = fmt(resumeAt);
    resumeBox.hidden = false;
    root.classList.add('has-resume');
    video.addEventListener('loadedmetadata', () => { if (video.currentTime < 1) video.currentTime = resumeAt; }, { once: true });
    video.addEventListener('play', hideResume, { once: true });
  }

  // ---------- Статистика просмотра (аналитика) ----------
  // Считаем реально проигранное время (без перемоток и пауз) и отправляем приростом раз в 15 с
  // и при уходе со страницы. Для гостей тоже — без персональных данных.
  if (root.dataset.statsUrl) {
    let watched = 0, lastT = null, far = 0;
    video.addEventListener('timeupdate', () => {
      const t = video.currentTime;
      if (!video.paused && lastT !== null) {
        const d = t - lastT;
        if (d > 0 && d < 1.5 * Math.max(1, video.playbackRate)) watched += d;   // скачок — это перемотка
      }
      lastT = t;
      far = Math.max(far, t);
    });
    video.addEventListener('seeking', () => { lastT = null; });
    const statsData = () => {
      const data = new FormData();
      data.append('token', root.dataset.viewToken);
      data.append('watched', Math.floor(watched));
      data.append('position', Math.floor(far));
      data.append('sign', root.classList.contains('has-sign') ? '1' : '0');
      data.append('captions', root.classList.contains('has-captions') ? '1' : '0');
      watched -= Math.floor(watched);
      return data;
    };
    const sendStats = () => {
      if (watched < 1 && far < 1) return;
      fetch(root.dataset.statsUrl, { method: 'POST', body: statsData(), keepalive: true }).catch(() => {});
    };
    setInterval(() => { if (!video.paused) sendStats(); }, 15000);
    video.addEventListener('pause', sendStats);
    video.addEventListener('ended', sendStats);
    window.addEventListener('pagehide', () => {
      if (watched >= 1 && navigator.sendBeacon) navigator.sendBeacon(root.dataset.statsUrl, statsData());
    });
  }

  // ---------- Сохранение прогресса ----------
  let lastSaved = -1;
  function progressData(ended) {
    const data = new FormData();
    data.append('position', Math.floor(video.currentTime));
    data.append('csrfmiddlewaretoken', csrf);
    if (ended) data.append('ended', '1');
    return data;
  }
  function saveProgress(ended) {
    if (!auth) return;
    const pos = Math.floor(video.currentTime);
    if (!ended && (pos === lastSaved || pos < 1)) return;
    lastSaved = pos;
    fetch(root.dataset.progressUrl, { method: 'POST', body: progressData(ended), credentials: 'same-origin', keepalive: true })
      .catch(() => { lastSaved = -1; });
  }
  setInterval(() => { if (!video.paused) saveProgress(); }, 10000);
  video.addEventListener('pause', () => saveProgress());
  video.addEventListener('ended', () => saveProgress(true));
  window.addEventListener('pagehide', () => {
    if (auth && navigator.sendBeacon && Math.floor(video.currentTime) !== lastSaved && video.currentTime > 1) {
      navigator.sendBeacon(root.dataset.progressUrl, progressData(false));
    }
  });

  // ---------- Закладки ----------
  const list = document.querySelector('[data-bookmark-list]');
  const empty = document.querySelector('[data-bookmark-empty]');
  const marks = $('[data-marks]');
  const bmForm = document.querySelector('[data-bookmark-form]');

  function renderMarks() {
    if (!list) return;
    const d = duration();
    marks.innerHTML = '';
    if (!d) return;
    list.querySelectorAll('li').forEach((li) => {
      const m = document.createElement('span');
      m.className = 'seek__mark';
      m.style.left = (Number(li.dataset.position) / d) * 100 + '%';
      m.title = `${fmt(li.dataset.position)} ${li.querySelector('.bookmarks__note').textContent}`;
      marks.appendChild(m);
    });
  }
  function bookmarkItem(bm) {
    const li = document.createElement('li');
    li.dataset.id = bm.id;
    li.dataset.position = bm.position;
    li.innerHTML = '<button type="button" class="bookmarks__time"></button><span class="bookmarks__note"></span>'
      + '<button type="button" class="linkbtn" data-bm-delete aria-label="Удалить закладку">Удалить</button>';
    li.firstChild.textContent = fmt(bm.position);
    li.firstChild.dataset.seekTo = bm.position;
    li.querySelector('.bookmarks__note').textContent = bm.note;
    return li;
  }
  async function addBookmark(note) {
    if (!auth || !list) return;
    const data = new FormData();
    data.append('position', Math.floor(video.currentTime));
    data.append('note', note);
    const resp = await fetch(root.dataset.bookmarkUrl, { method: 'POST', body: data, headers: { 'X-CSRFToken': csrf }, credentials: 'same-origin' });
    const bm = await resp.json();
    if (!resp.ok) { toast(bm.error || 'Не удалось добавить закладку'); return; }
    const li = bookmarkItem(bm);
    const after = [...list.children].find((x) => Number(x.dataset.position) > bm.position);
    list.insertBefore(li, after || null);
    empty.hidden = true;
    renderMarks();
    toast(`Закладка на ${fmt(bm.position)}`);
  }
  if (list) {
    bmForm.addEventListener('submit', (e) => {
      e.preventDefault();
      addBookmark(bmForm.note.value.trim());
      bmForm.note.value = '';
    });
    list.addEventListener('click', async (e) => {
      const seekBtn = e.target.closest('[data-seek-to]');
      if (seekBtn) { seekTo(Number(seekBtn.dataset.seekTo)); video.play().catch(() => {}); root.focus(); return; }
      const del = e.target.closest('[data-bm-delete]');
      if (!del) return;
      const li = del.closest('li');
      const url = root.dataset.bookmarkDeleteUrl.replace('/0/', `/${li.dataset.id}/`);
      const resp = await fetch(url, { method: 'POST', headers: { 'X-CSRFToken': csrf }, credentials: 'same-origin' });
      if (resp.ok) {
        li.remove();
        empty.hidden = list.children.length > 0;
        renderMarks();
        announce('Закладка удалена');
      }
    });
  }

  // ---------- Расшифровка: переход по фразам, подсветка текущей, поиск ----------
  const trList = document.querySelector('[data-transcript-list]');
  if (trList) {
    const items = [...trList.children].map((li) => ({ li, start: +li.dataset.start, end: +li.dataset.end }));
    let current = null;
    let userScrolling = false;
    trList.addEventListener('pointerenter', () => { userScrolling = true; });
    trList.addEventListener('pointerleave', () => { userScrolling = false; });
    video.addEventListener('timeupdate', () => {
      const t = video.currentTime;
      const hit = items.find((x) => t >= x.start && t < x.end) || null;
      if (hit === current) return;
      if (current) current.li.classList.remove('is-current');
      current = hit;
      if (!hit) return;
      hit.li.classList.add('is-current');
      // прокручиваем только сам список, не страницу, и не мешаем, если пользователь его листает
      if (!userScrolling && !trList.contains(document.activeElement) && trList.offsetParent) {
        trList.scrollTo({ top: hit.li.offsetTop - trList.clientHeight / 3, behavior: 'smooth' });
      }
    });
    trList.addEventListener('click', (e) => {
      const btn = e.target.closest('[data-seek-to]');
      if (!btn) return;
      seekTo(Number(btn.dataset.seekTo));
      video.play().catch(() => {});
    });

    const search = document.querySelector('[data-transcript-search]');
    const count = document.querySelector('[data-transcript-count]');
    if (search) search.addEventListener('input', () => {
      const q = search.value.trim().toLowerCase();
      let n = 0;
      items.forEach((x) => {
        const textEl = x.li.querySelector('.transcript__text');
        const text = textEl.textContent;
        const match = !q || text.toLowerCase().includes(q);
        x.li.hidden = !match;
        // подсветка найденного: собираем узлы без innerHTML, чтобы не внедрить разметку
        textEl.replaceChildren();
        if (q && match) {
          n++;
          const lower = text.toLowerCase();
          let pos = 0, idx;
          while ((idx = lower.indexOf(q, pos)) !== -1) {
            textEl.append(text.slice(pos, idx));
            const mark = document.createElement('mark');
            mark.textContent = text.slice(idx, idx + q.length);
            textEl.append(mark);
            pos = idx + q.length;
          }
          textEl.append(text.slice(pos));
        } else {
          textEl.textContent = text;
        }
      });
      count.textContent = q ? `Найдено: ${n}` : '';
    });
  }

  syncPlay();
  renderTime();
  renderMarks();
  wake();
})();
