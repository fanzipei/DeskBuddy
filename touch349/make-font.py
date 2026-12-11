"""Generate the small LVGL 8 font from SIL-OFL Noto Sans CJK SC.

Usage: python touch349/make-font.py path/to/NotoSansCJKsc-Regular.otf
Font source: https://github.com/notofonts/noto-cjk/tree/main/Sans
License: LICENSES/OFL.NotoSansCJK.txt
"""
from pathlib import Path
import re
import sys
from PIL import Image, ImageDraw, ImageFont

root = Path(__file__).resolve().parent
source = (root / "device/main/main.cpp").read_text(encoding="utf-8")
strings = re.findall(r'"([^"\n]*)"', source)
codepoints = sorted({ord(c) for text in strings for c in text if ord(c) > 127})
font = ImageFont.truetype(sys.argv[1], 22)
bitmap = []
descriptors = ["    {0},"]
for codepoint in codepoints:
    char = chr(codepoint)
    x0, y0, x1, y1 = font.getbbox(char, anchor="ls")
    width, height = x1-x0, y1-y0
    image = Image.new("L", (width, height))
    ImageDraw.Draw(image).text((-x0, -y0), char, font=font, fill=255, anchor="ls")
    pixels = [round(p / 17) for p in image.tobytes()]
    offset = len(bitmap)
    if len(pixels) % 2:
        pixels.append(0)
    bitmap.extend((pixels[i] << 4) | pixels[i+1] for i in range(0, len(pixels), 2))
    descriptors.append(f"    {{.bitmap_index={offset}, .adv_w={round(font.getlength(char)*16)}, .box_w={width}, .box_h={height}, .ofs_x={x0}, .ofs_y={-y1}}}, // U+{codepoint:04X}")
lines = ["// Generated Noto Sans CJK SC subset. Font licensed under SIL OFL 1.1.",
         "// See LICENSES/OFL.NotoSansCJK.txt and touch349/make-font.py.", '#include "lvgl.h"',
         "static const uint8_t bitmap[] = {"]
for start in range(0, len(bitmap), 24):
    lines.append("    " + ",".join(f"0x{x:02x}" for x in bitmap[start:start+24]) + ",")
lines += ["};", "static const lv_font_fmt_txt_glyph_dsc_t glyphs[] = {", *descriptors, "};",
          "static const uint16_t unicode_list[] = {" + ",".join(str(cp-codepoints[0]) for cp in codepoints) + "};",
          "static const lv_font_fmt_txt_cmap_t cmaps[] = {{",
          f"    .range_start={codepoints[0]}, .range_length={codepoints[-1]-codepoints[0]+1}, .glyph_id_start=1,",
          f"    .unicode_list=unicode_list, .list_length={len(codepoints)}, .type=LV_FONT_FMT_TXT_CMAP_SPARSE_TINY",
          "}};", "static lv_font_fmt_txt_glyph_cache_t cache;",
          "static const lv_font_fmt_txt_dsc_t dsc = { .glyph_bitmap=bitmap, .glyph_dsc=glyphs, .cmaps=cmaps, .cmap_num=1, .bpp=4, .cache=&cache };",
          "const lv_font_t font_cn22 = { .get_glyph_dsc=lv_font_get_glyph_dsc_fmt_txt, .get_glyph_bitmap=lv_font_get_bitmap_fmt_txt,",
          "    .line_height=28, .base_line=5, .dsc=&dsc, .fallback=&lv_font_montserrat_16 };", ""]
(root / "device/main/font_cn22.c").write_text("\n".join(lines), encoding="utf-8")
print(f"Generated {len(codepoints)} glyphs, {len(bitmap)} bitmap bytes")
