"""Генерация демонстрационных медиафайлов: превью (Pillow) и видео-заглушки (FFmpeg).

Используется только командой seed_videos для наполнения сайта на время разработки.
"""

import subprocess
import textwrap
from pathlib import Path

from django.conf import settings
from PIL import Image, ImageDraw, ImageFont

FONT_DIRS = [Path('C:/Windows/Fonts'), Path('/usr/share/fonts/truetype/dejavu'), Path('/usr/share/fonts')]
FONT_REGULAR = ['segoeui.ttf', 'arial.ttf', 'DejaVuSans.ttf']
FONT_BOLD = ['segoeuib.ttf', 'arialbd.ttf', 'DejaVuSans-Bold.ttf']

PALETTES = [
    ('#5c0f1d', '#a3182f'),
    ('#7a1426', '#c8102e'),
    ('#3d0a14', '#8b1e2d'),
    ('#6b1a2a', '#b23a48'),
]


def _font(names, size):
    for directory in FONT_DIRS:
        for name in names:
            path = directory / name
            if path.exists():
                return ImageFont.truetype(str(path), size)
    return ImageFont.load_default(size)


def _hex(color):
    color = color.lstrip('#')
    return tuple(int(color[i:i + 2], 16) for i in (0, 2, 4))


def make_thumbnail(path: Path, title: str, subtitle: str, index: int, size=(1280, 720)):
    """Рисует превью в стиле макета: тёмный градиент, эмблема, название лекции, лектор."""
    w, h = size
    top, bottom = (_hex(c) for c in PALETTES[index % len(PALETTES)])
    img = Image.new('RGB', size)
    draw = ImageDraw.Draw(img)
    for x in range(w):  # диагональный градиент
        t = x / w
        draw.line([(x, 0), (x, h)], fill=tuple(int(top[i] + (bottom[i] - top[i]) * t) for i in range(3)))

    # правая панель с условным силуэтом лектора (голова и плечи)
    panel = tuple(min(255, c + 18) for c in bottom)
    figure = tuple(max(0, c - 30) for c in top)
    draw.rectangle([w * 0.62, 0, w, h], fill=panel)
    draw.rounded_rectangle([w * 0.68, h * 0.60, w * 0.97, h * 1.15], radius=110, fill=figure)
    draw.ellipse([w * 0.755, h * 0.22, w * 0.895, h * 0.56], fill=figure)
    draw.polygon([(w * 0.80, h * 0.60), (w * 0.825, h * 0.60), (w * 0.8125, h * 0.85)], fill='#ffffff')

    # эмблема-щит
    sx, sy = 70, 60
    draw.polygon([(sx, sy), (sx + 60, sy + 15), (sx + 60, sy + 60), (sx + 30, sy + 95), (sx, sy + 60)],
                 fill='#ffffff')
    draw.text((sx + 80, sy + 8), 'Московский университет', font=_font(FONT_BOLD, 30), fill='#ffffff')
    draw.text((sx + 80, sy + 45), 'им. С.Ю. Витте', font=_font(FONT_REGULAR, 28), fill='#f3d6db')

    title_font = _font(FONT_BOLD, 62)
    y = 230
    for line in textwrap.wrap(title, 22)[:4]:
        draw.text((70, y), line, font=title_font, fill='#ffffff')
        y += 76
    draw.text((70, h - 110), subtitle, font=_font(FONT_REGULAR, 34), fill='#f3d6db')

    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path, 'JPEG', quality=85)


def make_video(image: Path, out: Path, seconds: int):
    """Видео из неподвижного кадра с тишиной: 1 кадр/с, 640×360, H.264 + AAC."""
    out.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        settings.FFMPEG_BINARY, '-y', '-loglevel', 'error',
        '-loop', '1', '-framerate', '1', '-i', str(image),
        '-f', 'lavfi', '-i', 'anullsrc=channel_layout=mono:sample_rate=16000',
        '-t', str(seconds),
        '-vf', 'scale=640:360', '-r', '1',
        '-c:v', 'libx264', '-tune', 'stillimage', '-preset', 'veryfast', '-pix_fmt', 'yuv420p',
        '-c:a', 'aac', '-b:a', '32k',
        '-movflags', '+faststart', '-shortest',
        str(out),
    ]
    subprocess.run(cmd, check=True, timeout=300)
