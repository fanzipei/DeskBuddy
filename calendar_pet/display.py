from __future__ import annotations

import calendar
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps
from deskbuddy.backend import native

from .core import Event, now, recent_events

WIDTH, HEIGHT, STRIDE = 300, 400, 38
FRAME_BYTES = STRIDE * HEIGHT
FONT = Path('C:/Windows/Fonts/msyh.ttc')
DIVIDER = 222


def font(size: int):
    return ImageFont.truetype(str(FONT), size) if FONT.exists() else ImageFont.load_default(size=size)


def wrap_text(text, fnt, width):
    lines, line = [], ''
    for char in text.replace('\r', ''):
        if char == '\n':
            lines.append(line); line = ''
        elif line and fnt.getlength(line + char) > width:
            lines.append(line); line = char
        else:
            line += char
    if line or not lines:
        lines.append(line)
    return lines


@dataclass
class DisplayLine:
    text: str
    y: int
    body: bool


def event_when(event):
    suffix = event.dt.strftime(' %H:%M') if event.has_time else ' 全天'
    return event.dt.strftime('%m/%d') + suffix


def agenda_pages(events, width=153, top=78, bottom=265):
    pages, y = [[]], top
    fnt = font(16)
    def new_page():
        nonlocal y
        pages.append([]); y = top
    def add(text, body):
        nonlocal y
        pages[-1].append(DisplayLine(text, y, body)); y += 18
    for event in events:
        body = wrap_text(event.title, fnt, width)
        if event.location:
            body += wrap_text(event.location, fnt, width)
        span = len(body) * 18
        if pages[-1] and (y > bottom - 36 or span <= bottom - top and y + span > bottom):
            new_page()
        when = event_when(event)
        add(when, False)
        for line in body:
            if y > bottom:
                new_page(); add(when + ' 续', False)
            add(line, True)
        y += 8
    return pages if events else []


def calendar_geometry(year, month, landscape=True):
    weeks = calendar.Calendar().monthdayscalendar(year, month)
    first, last = 116, 260 if landscape else 116 + (len(weeks) - 1) * 27
    baselines = [first + row * (last - first) // (len(weeks) - 1) for row in range(len(weeks))]
    return weeks, baselines


def render_display(events: list[Event], instant=None, rotation=0, theme='light', page=0) -> Image.Image:
    instant = instant or now()
    image = render_calendar(events, instant, rotation, page).convert('L')
    d = ImageDraw.Draw(image)
    d.rectangle((0, 0, image.width, 24), fill=255)
    d.text((14, 1), instant.strftime('%H:%M'), font=font(16), fill=0)
    d.text((image.width // 2 - 45, 5), instant.strftime('%Y / %m'), font=font(10), fill=0)
    # Firmware overlays this strip with live radio/ADC readings.
    d.line((image.width - 88, 6, image.width - 76, 18), fill=0)
    d.line((image.width - 88, 18, image.width - 76, 6), fill=0)
    d.rectangle((image.width - 49, 7, image.width - 26, 18), outline=0)
    d.text((image.width - 21, 3), '?', font=font(12), fill=0)
    d.line((12, 24, image.width - 12, 24), fill=0)
    image = image.point(lambda p: 255 if p >= 150 else 0)
    if theme == 'dark':
        image = ImageOps.invert(image)
    return image.convert('1')


def render_calendar(events, instant, rotation=0, page=0):
    landscape = bool(rotation % 2)
    width, height = (400, 300) if landscape else (300, 400)
    today = instant.date()
    image = Image.new('L', (width, height), 255)
    d = ImageDraw.Draw(image)
    title = instant.strftime('%Y / %m')
    d.text(((DIVIDER if landscape else width) / 2, 58), title, font=font(24), fill=0, anchor='ms')
    step = 28 if landscape else 39
    for col, label in enumerate('一二三四五六日'):
        d.text(((20 if landscape else 23) + col * step, 86), label, font=font(12), fill=0, anchor='ls')
    weeks, baselines = calendar_geometry(today.year, today.month, landscape)
    occupied = {e.dt.date() for e in events}
    for row, week in enumerate(weeks):
        for col, day in enumerate(week):
            if not day:
                continue
            x, y = (11 if landscape else 17) + col * step, baselines[row]
            selected = day == today.day
            if selected:
                d.rounded_rectangle((x - 1, y - 17, x + 25, y + 5), radius=4, fill=0)
            d.text((x + 12, y), str(day), font=font(13), fill=255 if selected else 0, anchor='ms')
            if today.replace(day=day) in occupied:
                d.ellipse((x + 22, y - 13, x + 24, y - 11), fill=255 if selected else 0)
    x = DIVIDER + 13 if landscape else 15
    top = 78 if landscape else baselines[-1] + 49
    heading_y = 50 if landscape else top - 23
    if landscape:
        d.line((DIVIDER, 37, DIVIDER, height - 32), fill=0)
    d.text((x, heading_y), '近期日程', font=font(16), fill=0, anchor='ls')
    upcoming = recent_events(events, instant)
    pages = agenda_pages(upcoming, width - x - 12, top, height - 35)
    if not pages:
        d.text((x, top + 20), '暂无安排', font=font(16), fill=0, anchor='ls')
    else:
        chosen = page % len(pages)
        if len(pages) > 1:
            d.text((width - 12, heading_y), f'{chosen + 1}/{len(pages)}', font=font(10), fill=0, anchor='rs')
        for line in pages[chosen]:
            d.text((x, line.y), line.text, font=font(16), fill=0, anchor='ls')
    d.line((12, height - 25, width - 12, height - 25), fill=0)
    d.text((width / 2, height - 8), 'KEY前月 BOOT后月 长KEY月/日 长BOOT提醒', font=font(10), fill=0, anchor='ms')
    return image


def pack_frame(image: Image.Image) -> bytes:
    if image.size not in ((300, 400), (400, 300)):
        raise ValueError('Frame must be 300 × 400 or 400 × 300')
    # MSB first; 1 means black. Each row has four unused trailing bits.
    raw = image.convert('1').tobytes()
    if native:
        return native.pack_pixels(raw, image.width)
    frame = bytearray(b ^ 0xff for b in raw)
    stride = (image.width + 7) // 8
    if image.width % 8:
        for y in range(image.height):
            frame[y * stride + stride - 1] &= 0xf0
    assert len(frame) == stride * image.height
    return bytes(frame)
