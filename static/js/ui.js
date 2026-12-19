// Общие элементы интерфейса: боковое меню на мобильных, лента-карусель, закрытие меню пользователя.
(function () {
  'use strict';

  // Боковое меню (на узких экранах)
  const toggle = document.querySelector('[data-sidebar-toggle]');
  const sidebar = document.getElementById('sidebar');
  if (toggle && sidebar) {
    toggle.addEventListener('click', () => {
      const open = sidebar.classList.toggle('is-open');
      toggle.setAttribute('aria-expanded', String(open));
    });
    document.addEventListener('click', (e) => {
      if (sidebar.classList.contains('is-open') && !sidebar.contains(e.target) && !toggle.contains(e.target)) {
        sidebar.classList.remove('is-open');
        toggle.setAttribute('aria-expanded', 'false');
      }
    });
    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape' && sidebar.classList.contains('is-open')) {
        sidebar.classList.remove('is-open');
        toggle.setAttribute('aria-expanded', 'false');
        toggle.focus();
      }
    });
  }

  // Лента-карусель: кнопка прокрутки вправо, в конце — возврат в начало
  document.querySelectorAll('[data-carousel]').forEach((track) => {
    const next = track.parentElement.querySelector('[data-carousel-next]');
    if (!next) return;
    next.addEventListener('click', () => {
      const atEnd = track.scrollLeft + track.clientWidth >= track.scrollWidth - 4;
      track.scrollTo({ left: atEnd ? 0 : track.scrollLeft + track.clientWidth * 0.8, behavior: 'smooth' });
    });
  });

  // Меню пользователя закрывается кликом снаружи и по Escape
  document.addEventListener('click', (e) => {
    document.querySelectorAll('details.usermenu[open]').forEach((d) => {
      if (!d.contains(e.target)) d.removeAttribute('open');
    });
  });
  document.addEventListener('keydown', (e) => {
    if (e.key !== 'Escape') return;
    document.querySelectorAll('details.usermenu[open]').forEach((d) => {
      d.removeAttribute('open');
      d.querySelector('summary').focus();
    });
  });
})();
