"""Фильтры интерфейса: склонение слов, формат просмотров, инициалы."""

from django import template

register = template.Library()


def plural_ru(n: int, one: str, few: str, many: str) -> str:
    n = abs(int(n))
    if n % 10 == 1 and n % 100 != 11:
        return one
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return few
    return many


@register.filter
def plural(n, forms):
    """{{ n|plural:"видео,видео,видео" }} → нужная форма слова."""
    one, few, many = forms.split(',')
    return plural_ru(n or 0, one, few, many)


@register.filter
def views_ru(n):
    """1 → «1 просмотр», 48 213 → «48 тыс. просмотров», 1 250 000 → «1,2 млн просмотров»."""
    n = int(n or 0)
    word = plural_ru(n, 'просмотр', 'просмотра', 'просмотров')
    if n >= 1_000_000:
        value = f'{n / 1_000_000:.1f}'.replace('.0', '').replace('.', ',')
        return f'{value} млн просмотров'
    if n >= 1000:
        value = f'{n / 1000:.1f}'.replace('.0', '').replace('.', ',') if n < 10_000 else str(n // 1000)
        return f'{value} тыс. просмотров'
    return f'{n} {word}'


@register.filter
def ago(value):
    """Короткое «сколько времени назад»: «5 минут назад», «3 дня назад», «2 месяца назад»."""
    if not value:
        return ''
    from django.utils import timezone

    seconds = int((timezone.now() - value).total_seconds())
    if seconds < 60:
        return 'только что'
    units = [
        (365 * 86400, ('год', 'года', 'лет')),
        (30 * 86400, ('месяц', 'месяца', 'месяцев')),
        (7 * 86400, ('неделю', 'недели', 'недель')),
        (86400, ('день', 'дня', 'дней')),
        (3600, ('час', 'часа', 'часов')),
        (60, ('минуту', 'минуты', 'минут')),
    ]
    for size, forms in units:
        if seconds >= size:
            n = seconds // size
            return f'{n} {plural_ru(n, *forms)} назад'
    return ''


@register.filter
def timecode(seconds):
    """754 → «12:34», 3725 → «1:02:05»."""
    seconds = int(seconds or 0)
    h, rest = divmod(seconds, 3600)
    m, s = divmod(rest, 60)
    return f'{h}:{m:02}:{s:02}' if h else f'{m}:{s:02}'


@register.filter
def initials(user):
    letters = (user.first_name[:1] + user.last_name[:1]) or user.email[:1]
    return letters.upper()
