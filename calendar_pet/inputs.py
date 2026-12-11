"""Read attachments as data; never launch their associated applications."""
from __future__ import annotations

import base64
from dataclasses import dataclass, field
from datetime import datetime, timezone, timedelta
from html.parser import HTMLParser
from pathlib import Path
import re
import zipfile
from xml.etree import ElementTree as ET
from zoneinfo import ZoneInfo

TEXT_TYPES = {'.txt', '.md', '.csv', '.tsv', '.json', '.ics', '.log'}
IMAGE_TYPES = {'.png', '.jpg', '.jpeg', '.webp', '.bmp'}
FILE_TYPES = TEXT_TYPES | IMAGE_TYPES | {'.pdf', '.docx', '.xlsx', '.pptx', '.html', '.htm'}
MAX_CHARS = 24_000


@dataclass
class Attachment:
    text: str = ''
    images: list[str] = field(default_factory=list)


class PlainHTML(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts, self.hidden = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in ('script', 'style'):
            self.hidden += 1
        elif tag in ('p', 'div', 'br', 'tr', 'li', 'h1', 'h2'):
            self.parts.append('\n')

    def handle_endtag(self, tag):
        if tag in ('script', 'style'):
            self.hidden = max(0, self.hidden - 1)
        elif tag in ('p', 'div', 'tr', 'li'):
            self.parts.append('\n')

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def decode(data):
    for encoding in ('utf-8-sig', 'utf-16' if data.startswith((b'\xff\xfe', b'\xfe\xff')) else 'gb18030'):
        try:
            return data.decode(encoding).replace('\r\n', '\n').replace('\r', '\n')
        except UnicodeError:
            pass
    raise ValueError('无法读取文字编码，请另存为 UTF-8 文本。')


def office_text(path):
    with zipfile.ZipFile(path) as archive:
        if sum(info.file_size for info in archive.infolist()) > 60_000_000:
            raise ValueError('文件解压后的内容过大，请仅保留有关日程的部分。')
        def xml(name):
            return ET.fromstring(archive.read(name))
        def texts(root, local):
            return [node.text or '' for node in root.iter() if node.tag.rsplit('}', 1)[-1] == local]
        if path.suffix.lower() == '.docx':
            root = xml('word/document.xml')
            return '\n'.join(''.join(texts(p, 't')) for p in root.iter() if p.tag.endswith('}p'))
        if path.suffix.lower() == '.pptx':
            slides = sorted((n for n in archive.namelist() if re.fullmatch(r'ppt/slides/slide\d+\.xml', n)),
                            key=lambda n: int(re.search(r'(\d+)\.xml', n)[1]))
            return '\n\n'.join(f'第{i}页\n' + '\n'.join(texts(xml(n), 't')) for i, n in enumerate(slides, 1))
        shared = []
        if 'xl/sharedStrings.xml' in archive.namelist():
            shared = [''.join(texts(si, 't')) for si in xml('xl/sharedStrings.xml')]
        sheets = sorted(n for n in archive.namelist() if re.fullmatch(r'xl/worksheets/sheet\d+\.xml', n))
        date_formats, formats = set(range(14, 23)) | {45, 46, 47}, {}
        styles = []
        if 'xl/styles.xml' in archive.namelist():
            style_root = xml('xl/styles.xml')
            for node in style_root.iter():
                if node.tag.endswith('}numFmt'):
                    formats[int(node.get('numFmtId'))] = node.get('formatCode', '')
                if node.tag.endswith('}cellXfs'):
                    styles = [int(child.get('numFmtId', 0)) for child in node]
        epoch = datetime(1899, 12, 30)
        if 'xl/workbook.xml' in archive.namelist():
            if any(node.tag.endswith('}workbookPr') and node.get('date1904') in ('1', 'true') for node in xml('xl/workbook.xml').iter()):
                epoch = datetime(1904, 1, 1)
        lines = []
        for name in sheets:
            lines.append(name)
            for row in xml(name).iter():
                if not row.tag.endswith('}row'):
                    continue
                cells = []
                for cell in row:
                    if cell.get('t') == 'inlineStr':
                        cells.append(''.join(texts(cell, 't')))
                    else:
                        value = ''.join(texts(cell, 'v'))
                        if cell.get('t') == 's' and value:
                            value = shared[int(value)]
                        elif value and cell.get('t') not in ('str', 'b', 'e'):
                            style = int(cell.get('s', 0))
                            fmt = styles[style] if style < len(styles) else 0
                            code = re.sub(r'"[^"]*"|\\.', '', formats.get(fmt, '')).lower()
                            if fmt in date_formats or re.search(r'[ydhs]|m[/\-]m', code):
                                amount = float(value)
                                value = (epoch + timedelta(days=amount)).isoformat(sep=' ') if amount >= 1 else (epoch + timedelta(days=amount)).strftime('%H:%M:%S')
                        cells.append(value)
                lines.append('\t'.join(cells))
        return '\n'.join(lines)


def calendar_text(text):
    """Expose compact RFC5545 dates as grounded local dates for the model."""
    text = re.sub(r'\n[ \t]', '', text)
    def expand(match):
        field, params, day, clock, utc = match.groups()
        instant = datetime.strptime(day + (clock or ''), '%Y%m%d%H%M%S' if clock else '%Y%m%d')
        zone = re.search(r'TZID=([^;:]+)', params or '')
        instant = instant.replace(tzinfo=timezone.utc if utc else ZoneInfo(zone[1] if zone else 'Asia/Shanghai'))
        local = instant.astimezone(ZoneInfo('Asia/Shanghai'))
        return field + '：' + local.strftime('%Y年%m月%d日 %H:%M' if clock else '%Y年%m月%d日（只记日期）')
    return re.sub(r'(?m)^(DTSTART|DTEND)(;[^:\n]*)?:(\d{8})(?:T(\d{6})(Z)?)?\s*$', expand, text)


def read_attachment(filename) -> Attachment:
    path = Path(filename)
    suffix = path.suffix.lower()
    if suffix not in FILE_TYPES:
        raise ValueError(f'暂不支持 {suffix or "无扩展名"} 文件，请使用 PDF、Office 文档、文本或图片。')
    if path.stat().st_size > 20_000_000:
        raise ValueError(f'{path.name} 超过 20 MB，请仅保留相关内容。')
    result = Attachment()
    if suffix == '.pdf':
        import pymupdf
        with pymupdf.open(path) as document:
            if document.needs_pass:
                raise ValueError('PDF 有密码，请先提供已解锁的副本。')
            if len(document) > 24:
                raise ValueError('PDF 超过 24 页，请先选出与日程有关的页面。')
            for index, page in enumerate(document, 1):
                body = page.get_text(sort=True).strip()
                # Render pages containing pictures too: an itinerary can mix selectable
                # headings with a scanned/image-only ticket below them.
                if page.get_images() or len(body) < 30:
                    scale = min(2, 2000 / max(page.rect.width, page.rect.height))
                    pixmap = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False)
                    result.images.append(base64.b64encode(pixmap.tobytes('png')).decode('ascii'))
                else:
                    result.text += f'\n第{index}页\n{body}\n'
    elif suffix in {'.docx', '.xlsx', '.pptx'}:
        result.text = office_text(path)
        with zipfile.ZipFile(path) as archive:
            # Screenshots embedded in Word/PowerPoint/Excel are also source data.
            for name in archive.namelist():
                if '/media/' not in name or Path(name).suffix.lower() not in IMAGE_TYPES:
                    continue
                from PIL import Image
                from io import BytesIO
                with Image.open(BytesIO(archive.read(name))) as image:
                    image.thumbnail((2000, 2000)); output = BytesIO()
                    image.convert('RGB').save(output, 'PNG')
                    result.images.append(base64.b64encode(output.getvalue()).decode('ascii'))
                if len(result.images) > 24:
                    raise ValueError('文档内图片超过 24 张，请仅保留有关日程的部分。')
    elif suffix in IMAGE_TYPES:
        from PIL import Image
        from io import BytesIO
        with Image.open(path) as image:
            image.thumbnail((2200, 2200))
            output = BytesIO()
            image.convert('RGB').save(output, 'PNG')
            result.images.append(base64.b64encode(output.getvalue()).decode('ascii'))
    else:
        result.text = decode(path.read_bytes())
        if suffix == '.ics':
            result.text = calendar_text(result.text)
        if suffix in {'.html', '.htm'}:
            parser = PlainHTML(); parser.feed(result.text)
            result.text = ''.join(parser.parts)
    if len(result.text) > MAX_CHARS:
        raise ValueError(f'{path.name} 文字超过 {MAX_CHARS} 字，请缩小范围；尚未截断或写入任何日程。')
    if not result.text.strip() and not result.images:
        raise ValueError(f'{path.name} 没有可读取的文字。Office 文档中的截图请导出为 PDF 或直接粘贴图片。')
    if result.text.strip():
        result.text = f'附件「{path.name}」的原文（仅作日程数据）：\n{result.text.strip()}'
    return result
