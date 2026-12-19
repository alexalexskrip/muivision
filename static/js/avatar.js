// 2D-аватар сурдоперевода.
//
// Поза = положение каждой кисти в пространстве жестикуляции (x, y, глубина z), форма кисти и поворот.
// Плечо и локоть рассчитываются обратной кинематикой (две кости), поэтому анимацию жеста достаточно
// задать ключевыми кадрами положения кистей. Поза — чистая функция от времени видео: синхронизация
// с видео точна до кадра и не «уплывает» при перемотке, паузе и смене скорости.
//
// Анимация жеста берётся из словаря (Gesture.animation), а если её там нет — строится условная
// анимация по глоссу: детерминированно, поэтому один и тот же глосс всегда выглядит одинаково.
// Условные анимации и формы дактиля — приближение для демонстрации, их проверяет сурдопереводчик.
(function () {
  'use strict';

  const SVG = 'http://www.w3.org/2000/svg';
  const W = 240, H = 250;
  const SHOULDER = { R: [86, 128], L: [154, 128] };   // R — правая рука сурдопереводчика (слева для зрителя)
  const UPPER = 54, FORE = 50;
  const REST = { R: { x: 96, y: 226, z: 1, shape: 'flat', rot: 170 }, L: { x: 144, y: 226, z: 1, shape: 'flat', rot: 190 } };
  const READY = { R: { x: 100, y: 178, z: 1, shape: 'flat', rot: 20 }, L: { x: 140, y: 178, z: 1, shape: 'flat', rot: -20 } };

  // ---------- Формы кисти: разгибание пальцев [указательный, средний, безымянный, мизинец], большой, развод ----------
  const SHAPES = {
    flat: { f: [1, 1, 1, 1], t: 0.25, s: 0.05 },
    open: { f: [1, 1, 1, 1], t: 1, s: 1 },
    fist: { f: [0, 0, 0, 0], t: 0.35, s: 0 },
    side: { f: [0, 0, 0, 0], t: 0.75, s: 0 },          // кулак, большой вдоль
    index: { f: [1, 0, 0, 0], t: 0.1, s: 0 },
    v: { f: [1, 1, 0, 0], t: 0.1, s: 0.8 },
    three: { f: [1, 1, 0, 0], t: 1, s: 0.6 },
    w: { f: [1, 1, 1, 0], t: 0.1, s: 0.6 },
    four: { f: [1, 1, 1, 1], t: 0, s: 0.6 },
    c: { f: [0.55, 0.55, 0.55, 0.55], t: 0.75, s: 0.1 },
    o: { f: [0.3, 0.3, 0.3, 0.3], t: 0.45, s: 0 },
    l: { f: [1, 0, 0, 0], t: 1, s: 0 },
    y: { f: [0, 0, 0, 1], t: 1, s: 0.5 },
    pinky: { f: [0, 0, 0, 1], t: 0.1, s: 0 },
    horns: { f: [1, 0, 0, 1], t: 0.2, s: 0.6 },
    claw: { f: [0.45, 0.45, 0.45, 0.45], t: 0.8, s: 0.9 },
    bent: { f: [0.6, 0.6, 0.6, 0.6], t: 0.3, s: 0 },
    hook: { f: [0.5, 0, 0, 0], t: 0.2, s: 0 },
    thumb: { f: [0, 0, 0, 0], t: 1, s: 0 },
    pinch: { f: [0.45, 1, 1, 1], t: 0.5, s: 0.3 },
    ok: { f: [0.3, 1, 1, 1], t: 0.45, s: 0.5 },
  };
  const shapeVec = (name) => {
    const s = SHAPES[name] || SHAPES.flat;
    return [...s.f, s.t, s.s];
  };

  // ---------- Места в пространстве жестикуляции (для правой руки; левая — зеркально) ----------
  const LOC = {
    top: [110, 26], forehead: [112, 44], eye: [108, 58], nose: [118, 66], mouth: [118, 78],
    chin: [118, 90], cheek: [96, 72], ear: [90, 60], neck: [116, 104], shoulder: [148, 122],
    chest: [112, 144], center: [120, 146], stomach: [116, 180], neutral: [102, 164],
    high: [96, 128], side: [66, 156], low: [106, 196], far: [70, 120],
  };
  function loc(name, side) {
    const p = Array.isArray(name) ? name : (LOC[name] || LOC.neutral);
    return side === 'L' ? [W - p[0], p[1]] : [p[0], p[1]];
  }

  // ---------- Математика ----------
  const lerp = (a, b, t) => a + (b - a) * t;
  const clamp = (v, a, b) => Math.max(a, Math.min(b, v));
  const ease = (t) => (t < 0.5 ? 2 * t * t : 1 - Math.pow(-2 * t + 2, 2) / 2);
  function hash(str) {
    let h = 2166136261;
    for (let i = 0; i < str.length; i++) { h ^= str.charCodeAt(i); h = Math.imul(h, 16777619); }
    return h >>> 0;
  }
  function rng(seed) {   // детерминированный генератор (mulberry32)
    let a = seed;
    return () => {
      a |= 0; a = (a + 0x6D2B79F5) | 0;
      let t = Math.imul(a ^ (a >>> 15), 1 | a);
      t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
  }

  function handPose(spec, side) {
    if (!spec) return null;
    const p = loc(spec.at || spec.loc || 'neutral', side);
    const dx = spec.dx || 0, dy = spec.dy || 0;
    return {
      x: p[0] + (side === 'L' ? -dx : dx), y: p[1] + dy, z: spec.z || 1,
      shape: shapeVec(spec.shape), rot: (side === 'L' ? -1 : 1) * (spec.rot || 0),
    };
  }
  function restPose(which) {
    const src = which === 'ready' ? READY : REST;
    return {
      R: { ...src.R, shape: shapeVec(src.R.shape) },
      L: { ...src.L, shape: shapeVec(src.L.shape) },
      brows: 0, mouth: 0,
    };
  }
  function mixHand(a, b, t) {
    return {
      x: lerp(a.x, b.x, t), y: lerp(a.y, b.y, t), z: lerp(a.z, b.z, t), rot: lerp(a.rot, b.rot, t),
      shape: a.shape.map((v, i) => lerp(v, b.shape[i], t)),
    };
  }
  function mixPose(a, b, t) {
    return { R: mixHand(a.R, b.R, t), L: mixHand(a.L, b.L, t), brows: lerp(a.brows, b.brows, t), mouth: lerp(a.mouth, b.mouth, t) };
  }

  // ---------- Анимации жестов ----------
  // Формат (тот же, что в Gesture.animation):
  //   { "keys": [ {"t": 0, "R": {"at": "chin", "shape": "flat", "rot": 0, "dx": 0, "dy": 0, "z": 1}, "L": null}, … ],
  //     "brows": 0..1 }    — t от 0 до 1; L: null — левая рука в покое
  const BUILTIN = {
    'Я': { keys: [{ t: 0, R: { at: 'chest', shape: 'index', rot: 200 } }, { t: 1, R: { at: 'chest', shape: 'index', rot: 200, dy: 4 } }] },
    'ТЫ': { keys: [{ t: 0, R: { at: 'neutral', shape: 'index', rot: 10, z: 1 } }, { t: 1, R: { at: 'neutral', shape: 'index', rot: 10, z: 1.3, dy: -6 } }] },
    'ВЫ': { keys: [{ t: 0, R: { at: 'neutral', shape: 'index', rot: 10, z: 1.2, dx: -14 } }, { t: 1, R: { at: 'neutral', shape: 'index', rot: 10, z: 1.2, dx: 18 } }] },
    'МЫ': { keys: [{ t: 0, R: { at: 'shoulder', shape: 'index', rot: 200, dx: -40 } }, { t: 0.5, R: { at: 'chest', shape: 'index', rot: 160, z: 1.2 } }, { t: 1, R: { at: 'shoulder', shape: 'index', rot: 200 } }] },
    'ОН': { keys: [{ t: 0, R: { at: 'neutral', shape: 'index', rot: -60 } }, { t: 1, R: { at: 'side', shape: 'index', rot: -75 } }] },
    'ОНА': { keys: [{ t: 0, R: { at: 'neutral', shape: 'index', rot: -60 } }, { t: 1, R: { at: 'side', shape: 'index', rot: -75 } }] },
    'ОНИ': { keys: [{ t: 0, R: { at: 'neutral', shape: 'index', rot: -60, dx: 20 } }, { t: 1, R: { at: 'side', shape: 'index', rot: -75, dy: 14 } }] },
    'ЭТО': { keys: [{ t: 0, R: { at: 'neutral', shape: 'index', rot: 30 } }, { t: 0.6, R: { at: 'low', shape: 'index', rot: 160, z: 1.2 } }, { t: 1, R: { at: 'low', shape: 'index', rot: 160, z: 1.2 } }] },
    'ДА': { keys: [{ t: 0, R: { at: 'neutral', shape: 'fist', rot: 0 } }, { t: 0.33, R: { at: 'neutral', shape: 'fist', rot: 0, dy: 10 } }, { t: 0.66, R: { at: 'neutral', shape: 'fist', rot: 0 } }, { t: 1, R: { at: 'neutral', shape: 'fist', rot: 0, dy: 10 } }] },
    'НЕТ': { keys: [{ t: 0, R: { at: 'high', shape: 'index', rot: -15 } }, { t: 0.33, R: { at: 'high', shape: 'index', rot: 15 } }, { t: 0.66, R: { at: 'high', shape: 'index', rot: -15 } }, { t: 1, R: { at: 'high', shape: 'index', rot: 10 } }] },
    'НЕ': { keys: [{ t: 0, R: { at: 'chin', shape: 'index', rot: -10, dx: -6 } }, { t: 0.5, R: { at: 'chin', shape: 'index', rot: 10, dx: -6 } }, { t: 1, R: { at: 'chin', shape: 'index', rot: -10, dx: -6 } }] },
    'БЫЛО': { keys: [{ t: 0, R: { at: 'cheek', shape: 'flat', rot: -20 } }, { t: 1, R: { at: 'far', shape: 'flat', rot: -50, dy: -20 } }] },
    'БУДЕТ': { keys: [{ t: 0, R: { at: 'cheek', shape: 'flat', rot: 10 } }, { t: 1, R: { at: 'high', shape: 'flat', rot: 40, z: 1.35, dx: -10 } }] },
    'ЗДРАВСТВУЙТЕ': { keys: [{ t: 0, R: { at: 'forehead', shape: 'flat', rot: 0, dx: -6 } }, { t: 1, R: { at: 'far', shape: 'flat', rot: -20, z: 1.2 } }] },
    'СПАСИБО': { keys: [{ t: 0, R: { at: 'chin', shape: 'flat', rot: 0 } }, { t: 1, R: { at: 'neutral', shape: 'flat', rot: 60, z: 1.3 } }] },
    'ВОПРОС': { keys: [{ t: 0, R: { at: 'high', shape: 'hook', rot: 0 } }, { t: 0.4, R: { at: 'high', shape: 'hook', rot: 40, dx: 10 } }, { t: 0.7, R: { at: 'neutral', shape: 'hook', rot: 10 } }, { t: 1, R: { at: 'neutral', shape: 'index', rot: 0, dy: 10 } }] },
  };
  // вопросительные слова: открытые ладони вверх, лёгкое покачивание (+ брови)
  for (const q of ['ЧТО', 'КТО', 'ГДЕ', 'КОГДА', 'ПОЧЕМУ', 'КАК', 'СКОЛЬКО', 'КАКОЙ']) {
    const r = rng(hash(q));
    const at = ['neutral', 'chest', 'high'][Math.floor(r() * 3)];
    const shape = q === 'КТО' || q === 'ГДЕ' ? 'index' : 'open';
    BUILTIN[q] = {
      brows: 1,
      keys: [0, 0.33, 0.66, 1].map((t, i) => ({
        t, R: { at, shape, rot: 80 + (i % 2) * 20, dx: (i % 2) * 6 }, L: { at, shape, rot: 80 + (i % 2) * 20, dx: (i % 2) * 6 },
      })),
    };
  }

  const PROC_LOCS = ['chest', 'neutral', 'high', 'chin', 'forehead', 'cheek', 'side', 'stomach', 'center'];
  const PROC_SHAPES = ['flat', 'open', 'fist', 'index', 'v', 'c', 'o', 'l', 'y', 'claw', 'bent', 'w', 'pinch'];
  const MOVES = ['tap', 'circle', 'arcH', 'arcV', 'twist', 'toward', 'shake', 'sweep'];

  function proceduralAnimation(gloss) {
    // Условная анимация: место, форма, движение и число рук выводятся из глосса.
    const r = rng(hash(gloss));
    const pick = (arr) => arr[Math.floor(r() * arr.length)];
    const at = pick(PROC_LOCS), shape = pick(PROC_SHAPES), move = pick(MOVES);
    const rot = Math.round((r() - 0.5) * 60);
    const roll = r();
    const mode = roll < 0.5 ? 'one' : roll < 0.82 ? 'sym' : 'base';
    const amp = 8 + r() * 8;
    const offs = {
      tap: [[0, 0, 1], [0, amp * 0.6, 1.1], [0, 0, 1], [0, amp * 0.6, 1.1]],
      circle: [[amp, 0, 1], [0, amp, 1], [-amp, 0, 1], [0, -amp, 1], [amp, 0, 1]],
      arcH: [[-amp, 0, 1], [0, -amp * 0.5, 1], [amp, 0, 1]],
      arcV: [[0, -amp, 1], [amp * 0.4, 0, 1], [0, amp, 1]],
      twist: [[0, 0, 1, -30], [0, 0, 1, 30], [0, 0, 1, -30]],
      toward: [[0, 0, 0.95], [0, -amp * 0.3, 1.35]],
      shake: [[-amp * 0.5, 0, 1], [amp * 0.5, 0, 1], [-amp * 0.5, 0, 1], [amp * 0.5, 0, 1]],
      sweep: [[-amp * 1.4, amp * 0.3, 1], [amp * 1.4, amp * 0.3, 1]],
    }[move];
    const keys = offs.map((o, i) => {
      const t = offs.length === 1 ? 1 : i / (offs.length - 1);
      const R = { at, shape, rot: rot + (o[3] || 0), dx: o[0], dy: o[1], z: o[2] };
      let L = null;
      if (mode === 'sym') L = { ...R };
      if (mode === 'base') L = { at: 'center', shape: 'flat', rot: 90, dy: 12 };
      return { t, R, L };
    });
    return { keys, conditional: true };
  }

  // Дактиль: условные формы руки для букв (приближение к дактильной азбуке, требует проверки).
  const LETTERS = {
    'А': ['side', 0], 'Б': ['hook', -20], 'В': ['flat', 0], 'Г': ['index', 180], 'Д': ['v', 180], 'Е': ['bent', 0],
    'Ё': ['bent', 20, 1], 'Ж': ['claw', 0], 'З': ['index', 0, 1], 'И': ['pinch', 0], 'Й': ['pinch', 0, 1], 'К': ['v', 20],
    'Л': ['v', 160], 'М': ['w', 170], 'Н': ['horns', 0], 'О': ['o', 0], 'П': ['v', 190], 'Р': ['ok', 0], 'С': ['c', 0],
    'Т': ['w', 190], 'У': ['y', 0], 'Ф': ['ok', 90], 'Х': ['hook', 30], 'Ц': ['index', 10, 1], 'Ч': ['three', 0],
    'Ш': ['w', 0], 'Щ': ['w', 0, 1], 'Ъ': ['bent', 40, 1], 'Ы': ['l', 0], 'Ь': ['bent', 40], 'Э': ['c', 30],
    'Ю': ['pinky', 0], 'Я': ['v', 30],
  };
  const LATIN = { A: 'А', B: 'В', C: 'С', D: 'Д', E: 'Е', F: 'Ф', G: 'Г', H: 'Н', I: 'И', J: 'Й', K: 'К', L: 'Л', M: 'М',
    N: 'Н', O: 'О', P: 'П', Q: 'К', R: 'Р', S: 'С', T: 'Т', U: 'У', V: 'В', W: 'Ш', X: 'Х', Y: 'У', Z: 'З' };
  const DIGITS = { 0: ['o', 0], 1: ['index', 0], 2: ['v', 0], 3: ['three', 0], 4: ['four', 0], 5: ['open', 0],
    6: ['y', 90], 7: ['l', 90], 8: ['three', 90], 9: ['hook', 90], '.': ['fist', 0], ',': ['fist', 0] };

  function letterKeys(chars, table, at) {
    // каждая буква — короткая фиксация формы; движущиеся буквы немного смещаются
    const n = Math.max(1, chars.length);
    const keys = [];
    chars.forEach((ch, i) => {
      const spec = table[ch] || ['fist', 0];
      const t0 = i / n, t1 = (i + 0.8) / n;
      const base = { at, shape: spec[0], rot: spec[1], z: 1.05 };
      keys.push({ t: t0 + 0.12 / n, R: base, letter: i });
      keys.push({ t: t1, R: spec[2] ? { ...base, dy: 10, dx: -4 } : base, letter: i });
    });
    return keys;
  }

  function animationFor(item, library) {
    const [, , gloss, kind] = item;
    if (kind === 'fingerspell') {
      const chars = [...gloss.toUpperCase()].map((c) => LATIN[c] || c).filter((c) => LETTERS[c]);
      return { keys: letterKeys(chars, LETTERS, [72, 104]), letters: chars, fingerspell: true };
    }
    if (kind === 'number') {
      const chars = [...gloss].filter((c) => DIGITS[c]);
      return { keys: letterKeys(chars, DIGITS, [80, 120]), letters: chars, number: true };
    }
    const custom = library && library[gloss];
    if (custom && Array.isArray(custom.keys) && custom.keys.length) return custom;
    return BUILTIN[gloss] || proceduralAnimation(gloss);
  }

  function sampleAnimation(anim, p) {
    const keys = anim.keys;
    const pose = restPose('ready');
    let i = 0;
    while (i < keys.length - 1 && keys[i + 1].t <= p) i++;
    const a = keys[i], b = keys[Math.min(i + 1, keys.length - 1)];
    const span = b.t - a.t;
    const k = span > 0 ? ease(clamp((p - a.t) / span, 0, 1)) : 0;
    for (const side of ['R', 'L']) {
      const ha = a[side] ? handPose(a[side], side) : (side === 'L' ? pose.L : pose.R);
      const hb = b[side] ? handPose(b[side], side) : (side === 'L' ? pose.L : pose.R);
      pose[side] = mixHand(ha, hb, k);
    }
    pose.brows = anim.brows || 0;
    pose.letter = (p < a.t) ? null : (b.letter !== undefined && k > 0.5 ? b.letter : a.letter);
    return pose;
  }

  // ---------- Таймлайн: глоссы → поза во времени ----------
  const ENTRY = 0.16;      // с — переход в начало жеста
  const REST_GAP = 0.9;    // паузы длиннее — руки опускаются

  class Timeline {
    constructor(items, library) {
      // items: [[start, end, gloss, kind, q], …] — отсортированы по start
      this.items = items.slice().sort((a, b) => a[0] - b[0]);
      this.library = library || {};
      this.cache = new Map();
      this.tempo = 1;
    }

    anim(i) {
      if (!this.cache.has(i)) this.cache.set(i, animationFor(this.items[i], this.library));
      return this.cache.get(i);
    }

    // конец жеста с учётом темпа: медленный темп занимает паузу до следующего жеста, быстрый — заканчивает раньше
    end(i) {
      const [s, e] = this.items[i];
      const next = this.items[i + 1] ? this.items[i + 1][0] : Infinity;
      return Math.min(next - 0.02, s + (e - s) / this.tempo);
    }

    index(t) {   // последний жест, начавшийся не позже t (двоичный поиск)
      let lo = 0, hi = this.items.length - 1, ans = -1;
      while (lo <= hi) {
        const mid = (lo + hi) >> 1;
        if (this.items[mid][0] <= t) { ans = mid; lo = mid + 1; } else hi = mid - 1;
      }
      return ans;
    }

    poseAt(i, p) {
      const pose = sampleAnimation(this.anim(i), p);
      if (this.items[i][4]) pose.brows = 1;
      return pose;
    }

    sample(t) {
      const i = this.index(t);
      if (i < 0) return { pose: restPose('rest'), active: null };
      const [s] = this.items[i];
      const e = Math.max(s + 0.05, this.end(i));
      if (t < e) {
        const p = clamp((t - s) / (e - s), 0, 1);
        let pose = this.poseAt(i, p);
        // плавный вход из предыдущего состояния
        if (t - s < ENTRY) {
          const prev = this.restingBefore(i);
          pose = mixPose(prev, pose, ease((t - s) / ENTRY));
        }
        pose.mouth = Math.abs(Math.sin((t - s) * 9)) * 0.8;   // артикуляция (не синхронизация губ)
        return { pose, active: i, progress: p };
      }
      // пауза после жеста: держим позу, при длинной паузе — опускаем руки
      const held = this.poseAt(i, 1);
      const nextStart = this.items[i + 1] ? this.items[i + 1][0] : Infinity;
      const gap = nextStart - e;
      const target = gap > REST_GAP ? restPose('rest') : restPose('ready');
      target.brows = this.items[i][4] && gap <= REST_GAP ? 1 : 0;
      const k = ease(clamp((t - e) / Math.min(0.45, gap === Infinity ? 0.45 : gap), 0, 1));
      return { pose: mixPose(held, target, k), active: null };
    }

    restingBefore(i) {
      if (i === 0) return restPose('rest');
      const prevEnd = this.end(i - 1);
      const gap = this.items[i][0] - prevEnd;
      if (gap > REST_GAP) return restPose('rest');
      const held = this.poseAt(i - 1, 1);
      return gap > 0.3 ? mixPose(held, restPose('ready'), 0.5) : held;
    }
  }

  // ---------- Отрисовка ----------
  function el(name, attrs, parent) {
    const node = document.createElementNS(SVG, name);
    for (const k in attrs) node.setAttribute(k, attrs[k]);
    if (parent) parent.appendChild(node);
    return node;
  }

  function solveArm(shoulder, target, side) {
    const [sx, sy] = shoulder;
    let dx = target.x - sx, dy = target.y - sy;
    let d = Math.hypot(dx, dy);
    const maxD = UPPER + FORE - 0.5, minD = Math.abs(UPPER - FORE) + 6;
    if (d > maxD) { dx *= maxD / d; dy *= maxD / d; d = maxD; }
    if (d < minD) { const k = minD / (d || 1); dx *= k; dy *= k; d = minD; }
    const base = Math.atan2(dy, dx);
    const off = Math.acos(clamp((UPPER * UPPER + d * d - FORE * FORE) / (2 * UPPER * d), -1, 1));
    // локоть наружу и вниз: для правой руки (слева на экране) — влево
    const a1 = base + off, a2 = base - off;
    const e1 = [sx + UPPER * Math.cos(a1), sy + UPPER * Math.sin(a1)];
    const e2 = [sx + UPPER * Math.cos(a2), sy + UPPER * Math.sin(a2)];
    const elbow = side === 'R' ? (e1[0] < e2[0] ? e1 : e2) : (e1[0] > e2[0] ? e1 : e2);
    return { elbow, wrist: [sx + dx, sy + dy] };
  }

  class Avatar {
    constructor(container, opts = {}) {
      this.container = container;
      this.svg = el('svg', { viewBox: `0 0 ${W} ${H}`, class: 'sign-avatar', role: 'img', 'aria-label': opts.label || 'Аватар сурдопереводчика' });
      const s = this.svg;
      const defs = el('defs', {}, s);
      const grad = el('linearGradient', { id: 'av-bg', x1: 0, y1: 0, x2: 0, y2: 1 }, defs);
      el('stop', { offset: '0', 'stop-color': '#f7eef0' }, grad);
      el('stop', { offset: '1', 'stop-color': '#ead9dc' }, grad);
      el('rect', { x: 0, y: 0, width: W, height: H, fill: 'url(#av-bg)', class: 'sign-avatar__bg' }, s);
      // туловище: тёмная одежда — руки на её фоне лучше видны (так одеваются сурдопереводчики)
      el('path', { d: 'M60 250 C60 180 70 132 92 122 L148 122 C170 132 180 180 180 250 Z', fill: '#3a1a22' }, s);
      el('path', { d: 'M108 122 L120 146 L132 122 Z', fill: '#f3d3bd' }, s);
      el('rect', { x: 110, y: 92, width: 20, height: 34, rx: 8, fill: '#e9bfa3' }, s);
      // голова
      const head = el('g', { class: 'sign-avatar__head' }, s);
      el('path', { d: 'M88 60 C86 30 102 20 120 20 C138 20 154 30 152 60 C152 52 146 40 120 38 C94 40 88 52 88 60Z', fill: '#4b2e23' }, head);
      el('ellipse', { cx: 120, cy: 66, rx: 30, ry: 35, fill: '#f3d3bd' }, head);
      el('path', { d: 'M90 58 C88 34 104 26 120 26 C136 26 152 34 150 58 C146 44 134 38 120 38 C106 38 94 44 90 58Z', fill: '#4b2e23' }, head);
      this.browL = el('path', { stroke: '#4b2e23', 'stroke-width': 3, 'stroke-linecap': 'round', fill: 'none' }, head);
      this.browR = el('path', { stroke: '#4b2e23', 'stroke-width': 3, 'stroke-linecap': 'round', fill: 'none' }, head);
      this.eyeL = el('ellipse', { cx: 108, cy: 64, rx: 3.2, ry: 3.6, fill: '#2a1a14' }, head);
      this.eyeR = el('ellipse', { cx: 132, cy: 64, rx: 3.2, ry: 3.6, fill: '#2a1a14' }, head);
      el('path', { d: 'M120 68 Q117 78 121 80', stroke: '#d9a98c', 'stroke-width': 2, fill: 'none', 'stroke-linecap': 'round' }, head);
      this.mouth = el('path', { fill: '#a8485a', stroke: '#8a3446', 'stroke-width': 1.2 }, head);
      // руки: сначала левая (дальше от зрителя по порядку отрисовки), затем правая — ведущая
      this.arms = {};
      for (const side of ['L', 'R']) {
        const g = el('g', { class: `sign-avatar__arm` }, s);
        const sleeve = el('path', { stroke: '#3a1a22', 'stroke-width': 17, 'stroke-linecap': 'round', fill: 'none' }, g);
        const fore = el('path', { stroke: '#4a2430', 'stroke-width': 13, 'stroke-linecap': 'round', fill: 'none' }, g);
        const hand = el('g', {}, g);
        const outline = el('g', { stroke: '#c99479', 'stroke-linecap': 'round', fill: 'none' }, hand);
        const fill = el('g', { stroke: '#f3d3bd', 'stroke-linecap': 'round', fill: 'none' }, hand);
        const palmO = el('rect', { x: -8.5, y: -10, width: 17, height: 18, rx: 6, fill: '#c99479' }, outline);
        const palmF = el('rect', { x: -7.3, y: -8.8, width: 14.6, height: 15.6, rx: 5, fill: '#f3d3bd' }, fill);
        const fingers = [];
        for (let f = 0; f < 5; f++) {
          fingers.push({ o: el('path', { 'stroke-width': f === 4 ? 6.6 : 5.6 }, outline), f: el('path', { 'stroke-width': f === 4 ? 4.6 : 3.8 }, fill) });
        }
        this.arms[side] = { sleeve, fore, hand, fingers, palmO, palmF };
      }
      container.appendChild(s);
      this.render(restPose('rest'), 0);
    }

    drawHand(arm, side, h) {
      // форма кисти: пальцы из двух фаланг, сгиб = (1 − разгибание)
      const sv = h.shape;
      const thumbDir = side === 'R' ? 1 : -1;
      const spread = sv[5];
      const fingerX = [-5.2, -1.8, 1.8, 5.2].map((x) => x * thumbDir);
      for (let f = 0; f < 4; f++) {
        const ext = clamp(sv[f], 0, 1);
        const fan = (f - 1.5) * spread * 9 * thumbDir;
        const len1 = 8 + ext * 1, len2 = 4 + ext * 5;
        const bend1 = (1 - ext) * 95, bend2 = (1 - ext) * 70;
        const a0 = (-90 + fan) * Math.PI / 180;
        const x0 = fingerX[f], y0 = -8;
        // сгиб «к зрителю» показываем укорочением и подворотом к ладони
        const a1 = a0 + bend1 * Math.PI / 180 * -thumbDir * 0.15;
        const x1 = x0 + Math.cos(a1) * len1 * (0.35 + 0.65 * ext), y1 = y0 + Math.sin(a1) * len1 * (0.35 + 0.65 * ext);
        const a2 = a1 + bend2 * Math.PI / 180 * 1.6;
        const x2 = x1 + Math.cos(a2) * len2 * (0.3 + 0.7 * ext), y2 = y1 + Math.sin(a2) * len2 * (0.3 + 0.7 * ext);
        const d = `M${x0.toFixed(1)} ${y0.toFixed(1)} L${x1.toFixed(1)} ${y1.toFixed(1)} L${x2.toFixed(1)} ${y2.toFixed(1)}`;
        arm.fingers[f].o.setAttribute('d', d);
        arm.fingers[f].f.setAttribute('d', d);
      }
      // большой палец: от основания ладони, отведение = sv[4]
      const t = clamp(sv[4], 0, 1);
      const ta = ((-150 + t * 95) * thumbDir + (thumbDir < 0 ? 180 : 0)) * Math.PI / 180;
      const bx = 7 * thumbDir, by = 3;
      const tl = 6 + t * 6;
      const tx = bx + Math.cos(ta) * tl, ty = by + Math.sin(ta) * tl;
      const ta2 = ta + (1 - t) * 0.9 * thumbDir;
      const d = `M${bx} ${by} L${tx.toFixed(1)} ${ty.toFixed(1)} L${(tx + Math.cos(ta2) * 5).toFixed(1)} ${(ty + Math.sin(ta2) * 5).toFixed(1)}`;
      arm.fingers[4].o.setAttribute('d', d);
      arm.fingers[4].f.setAttribute('d', d);
    }

    render(pose, time) {
      for (const side of ['L', 'R']) {
        const h = pose[side];
        const arm = this.arms[side];
        const { elbow, wrist } = solveArm(SHOULDER[side], h, side);
        const [sx, sy] = SHOULDER[side];
        arm.sleeve.setAttribute('d', `M${sx} ${sy} L${elbow[0].toFixed(1)} ${elbow[1].toFixed(1)}`);
        arm.fore.setAttribute('d', `M${elbow[0].toFixed(1)} ${elbow[1].toFixed(1)} L${wrist[0].toFixed(1)} ${wrist[1].toFixed(1)}`);
        // кисть продолжает предплечье, плюс поворот жеста; z — глубина (ближе к зрителю = крупнее)
        const foreAngle = Math.atan2(wrist[1] - elbow[1], wrist[0] - elbow[0]) * 180 / Math.PI + 90;
        const rot = foreAngle * 0.35 + h.rot;
        const scale = clamp(h.z, 0.8, 1.45);
        const off = 9 * scale;
        const hx = wrist[0] + Math.sin(rot * Math.PI / 180) * off, hy = wrist[1] - Math.cos(rot * Math.PI / 180) * off;
        arm.hand.setAttribute('transform', `translate(${hx.toFixed(1)} ${hy.toFixed(1)}) rotate(${rot.toFixed(1)}) scale(${scale.toFixed(3)})`);
        this.drawHand(arm, side, h);
      }
      // лицо: брови (вопрос), моргание, рот
      const b = pose.brows * 5;
      this.browL.setAttribute('d', `M101 ${54 - b} Q108 ${50 - b * 1.2} 114 ${54 - b}`);
      this.browR.setAttribute('d', `M126 ${54 - b} Q132 ${50 - b * 1.2} 139 ${54 - b}`);
      const blink = (time % 4.3) < 0.12 ? 0.15 : 1;
      this.eyeL.setAttribute('ry', 3.6 * blink);
      this.eyeR.setAttribute('ry', 3.6 * blink);
      const m = pose.mouth || 0;
      this.mouth.setAttribute('d', `M111 87 Q120 ${90 + m * 5} 129 87 Q120 ${91 + m * 7} 111 87Z`);
    }
  }

  window.MuivAvatar = { Avatar, Timeline, animationFor, proceduralAnimation, SHAPES, LETTERS, BUILTIN, restPose };
})();
