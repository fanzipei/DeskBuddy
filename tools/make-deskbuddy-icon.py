"""Export the live calendar mascot as the DeskBuddy launcher and tray icon."""
from pathlib import Path
import sys

from PIL import Image
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QApplication

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from calendar_pet.ui import mascot_paint


def main():
    app = QApplication([])
    bitmap = QImage(384, 384, QImage.Format.Format_ARGB32)
    bitmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(bitmap)
    mascot_paint(painter, QRectF(12, 11, 360, 371), 12)
    painter.end()
    png = ROOT / 'assets/deskbuddy.png'
    if not bitmap.save(str(png)):
        raise OSError('Unable to save DeskBuddy icon')
    with Image.open(png) as image:
        image.save(png.with_suffix('.ico'), sizes=[(n, n) for n in (16, 24, 32, 48, 64, 128, 256)])
    app.quit()


if __name__ == '__main__':
    main()
