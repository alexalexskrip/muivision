"""SVG-графики без JS-библиотек: столбцы по дням и линия удержания.

Оформление: одна серия фирменного цвета, тонкие метки, скруглённые концы у базовой линии,
неяркая сетка, подписи — цветом текста. Каждая метка несёт data-tip для всплывающей подсказки
(static/js/analytics.js), а рядом с графиком выводится таблица с теми же данными.
"""

import math

from django.utils.formats import date_format
from django.utils.html import escape
from django.utils.safestring import mark_safe

W, H = 720, 220
LEFT, RIGHT, TOP, BOTTOM = 44, 12, 14, 30


def nice_max(value):
    """Верх шкалы — «круглое» число не меньше максимума (1, 2, 2.5, 5 × 10^n)."""
    if value <= 0:
        return 1
    exp = 10 ** math.floor(math.log10(value))
    for m in (1, 2, 2.5, 5, 10):
        if value <= m * exp:
            return m * exp
    return 10 * exp


def _num(v):
    return f'{v:g}'.replace('.', ',')


def _grid(top, unit=''):
    plot_h = H - TOP - BOTTOM
    out = []
    for i in range(5):
        v = top * i / 4
        y = TOP + plot_h - plot_h * i / 4
        out.append(f'<line class="chart__grid" x1="{LEFT}" x2="{W - RIGHT}" y1="{y:.1f}" y2="{y:.1f}"/>')
        out.append(f'<text class="chart__tick" x="{LEFT - 6}" y="{y + 4:.1f}" text-anchor="end">{_num(round(v, 2))}{unit}</text>')
    return out


def bars(rows, value_key, label, unit='', tip=None):
    """Столбцы по дням: rows — [{'date': date, value_key: число, ...}]."""
    if not rows:
        return ''
    values = [r[value_key] for r in rows]
    top = nice_max(max(values))
    plot_w, plot_h = W - LEFT - RIGHT, H - TOP - BOTTOM
    step = plot_w / len(rows)
    gap = 2 if step > 6 else 0.5
    bw = max(1.0, step - gap)
    r = min(3, bw / 2)
    parts = [f'<svg class="chart" viewBox="0 0 {W} {H}" role="img" aria-label="{escape(label)}">']
    parts += _grid(top, unit)
    every = max(1, math.ceil(len(rows) / 8))
    for i, row in enumerate(rows):
        v = row[value_key]
        x = LEFT + i * step + gap / 2
        h = plot_h * v / top
        y = TOP + plot_h - h
        text = tip(row) if tip else f'{date_format(row["date"], "j E")}: {_num(v)}{unit}'
        # зона наведения — на всю высоту колонки, больше самого столбца
        parts.append(f'<g class="chart__hit" data-tip="{escape(text)}"><rect class="chart__zone" x="{x:.1f}" y="{TOP}" '
                     f'width="{bw:.1f}" height="{plot_h}"/>')
        if v > 0:
            hr = min(r, h)
            # скругление только сверху, нижний край прямой — у базовой линии
            parts.append(f'<path class="chart__bar" d="M{x:.1f} {TOP + plot_h:.1f}V{y + hr:.1f}'
                         f'q0 -{hr:.1f} {hr:.1f} -{hr:.1f}h{bw - 2 * hr:.1f}q{hr:.1f} 0 {hr:.1f} {hr:.1f}'
                         f'V{TOP + plot_h:.1f}z"/>')
        parts.append('</g>')
        if i % every == 0:
            parts.append(f'<text class="chart__tick" x="{x + bw / 2:.1f}" y="{H - 10}" text-anchor="middle">'
                         f'{date_format(row["date"], "d.m")}</text>')
    parts.append(f'<line class="chart__axis" x1="{LEFT}" x2="{W - RIGHT}" y1="{TOP + plot_h}" y2="{TOP + plot_h}"/>')
    parts.append('</svg>')
    return mark_safe(''.join(parts))


def line(points, label, x_label, unit='%', top=100):
    """Линия с заливкой (кривая удержания): points — [(x 0..100, y, подсказка)]."""
    if not points:
        return ''
    plot_w, plot_h = W - LEFT - RIGHT, H - TOP - BOTTOM
    top = top or nice_max(max(p[1] for p in points))

    def xy(px, py):
        return LEFT + plot_w * px / 100, TOP + plot_h - plot_h * py / top

    coords = [xy(px, py) for px, py, _ in points]
    path = 'M' + ' L'.join(f'{x:.1f} {y:.1f}' for x, y in coords)
    area = f'{path} L{coords[-1][0]:.1f} {TOP + plot_h} L{coords[0][0]:.1f} {TOP + plot_h}Z'
    parts = [f'<svg class="chart chart--line" viewBox="0 0 {W} {H}" role="img" aria-label="{escape(label)}">']
    parts += _grid(top, unit)
    parts.append(f'<path class="chart__area" d="{area}"/><path class="chart__line" d="{path}"/>')
    half = plot_w / (len(points) - 1) / 2 if len(points) > 1 else plot_w / 2
    for (x, y), (px, py, tip) in zip(coords, points):
        parts.append(f'<g class="chart__hit chart__hit--point" data-tip="{escape(tip)}">'
                     f'<rect class="chart__zone" x="{x - half:.1f}" y="{TOP}" width="{2 * half:.1f}" height="{plot_h}"/>'
                     f'<line class="chart__cross" x1="{x:.1f}" x2="{x:.1f}" y1="{TOP}" y2="{TOP + plot_h}"/>'
                     f'<circle class="chart__dot" cx="{x:.1f}" cy="{y:.1f}" r="4.5"/></g>')
    for px in (0, 25, 50, 75, 100):
        x, _ = xy(px, 0)
        parts.append(f'<text class="chart__tick" x="{x:.1f}" y="{H - 10}" text-anchor="middle">{px}%</text>')
    parts.append(f'<line class="chart__axis" x1="{LEFT}" x2="{W - RIGHT}" y1="{TOP + plot_h}" y2="{TOP + plot_h}"/>')
    parts.append('</svg>')
    return mark_safe(''.join(parts))


def meter(share):
    """Полоса-доля для плиток (0–100)."""
    share = max(0, min(100, share or 0))
    return mark_safe(f'<span class="meter" aria-hidden="true"><span style="width:{share}%"></span></span>')
