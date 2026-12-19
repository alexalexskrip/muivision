// Словарь жестов: предпросмотр жеста аватаром (повтор по кругу) и дактилирование введённого слова.
(function () {
  'use strict';
  const stage = document.querySelector('[data-stage]');
  if (!stage || !window.MuivAvatar) return;
  const { Avatar, Timeline } = window.MuivAvatar;
  const caption = document.querySelector('[data-caption]');
  const note = document.querySelector('[data-note]');
  const library = JSON.parse(document.getElementById('dict-animations').textContent || '{}');
  const avatar = new Avatar(stage, { label: 'Аватар показывает выбранный жест' });
  const reduceMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;

  let timeline = null, started = 0, loop = 0, raf = 0, current = null;

  function play(item, label) {
    // жест с паузой и возвратом рук — повторяется, пока не выбран другой
    const dur = item[1] - item[0];
    timeline = new Timeline([item], library);
    loop = item[1] + 1.1;
    started = performance.now();
    current = item;
    caption.textContent = label;
    cancelAnimationFrame(raf);
    raf = requestAnimationFrame(tick);
    return dur;
  }

  function tick(now) {
    if (!timeline) return;
    const t = ((now - started) / 1000) % loop;
    const { pose } = timeline.sample(t);
    avatar.render(pose, (now - started) / 1000);
    if (current && (current[3] === 'fingerspell' || current[3] === 'number')) {
      const anim = timeline.anim(0);
      const i = pose.letter;
      caption.replaceChildren();
      (anim.letters || []).forEach((ch, k) => {
        const span = document.createElement('span');
        span.textContent = ch;
        if (k === i && t >= current[0] && t < current[1]) span.className = 'is-current';
        caption.append(span);
      });
    }
    raf = reduceMotion && t > current[1] ? 0 : requestAnimationFrame(tick);
  }

  document.addEventListener('click', (e) => {
    const btn = e.target.closest('.dict-item');
    if (!btn) return;
    document.querySelectorAll('.dict-item[aria-pressed="true"]').forEach((b) => b.setAttribute('aria-pressed', 'false'));
    btn.setAttribute('aria-pressed', 'true');
    const gloss = btn.dataset.gloss;
    play([0.3, 0.3 + Number(btn.dataset.ms) / 1000 * 1.6, gloss, 'sign', 0], gloss);
    const custom = btn.dataset.custom === '1' || window.MuivAvatar.BUILTIN[gloss];
    note.textContent = (custom ? '' : 'Условная анимация: построена автоматически по глоссу. ')
      + (btn.dataset.verified === '1' ? 'Жест проверен сурдопереводчиком.' : 'Жест ещё не проверен сурдопереводчиком.');
    if (window.innerWidth < 900) stage.scrollIntoView({ behavior: 'smooth', block: 'center' });
  });

  document.querySelector('[data-spell]').addEventListener('submit', (e) => {
    e.preventDefault();
    const word = e.target.querySelector('input').value.trim().toUpperCase().replace(/[^A-ZА-ЯЁ0-9]/g, '');
    if (!word) return;
    const isNumber = /^\d+$/.test(word);
    play([0.3, 0.3 + 0.3 + word.length * 0.32, word, isNumber ? 'number' : 'fingerspell', 0], word);
    note.textContent = 'Дактиль: формы руки для букв — приближение к дактильной азбуке, требуют проверки сурдопереводчиком.';
  });

  avatar.render(window.MuivAvatar.restPose('rest'), 0);
})();
