"""Gaming-inspired Character Manager with a lightweight custom importer.

Layout: a hero stage in the middle (the selected character plays its moves),
stat bars and a moves list on either side, and a scrollable roster strip at the
bottom. The existing sprite-sheet analysis, manual mapping, staging and commit
flow is preserved. Built-in/custom pack discovery is metadata-only until a
character is selected, so opening the manager does not preload every frame.
"""

import dataclasses
import functools
import json
import math
import random
import re
import shutil
import tempfile
import time
from pathlib import Path

from PySide6.QtCore import (
    QEasingCurve, QObject, QPointF, QPropertyAnimation, QRect, QRectF, QSize, Qt,
    QThread, QTimer, QVariantAnimation, Signal, Slot, QStandardPaths,
)
from PySide6.QtGui import (
    QBrush, QColor, QFont, QFontMetrics, QGuiApplication, QIcon, QImage,
    QLinearGradient, QPainter, QPainterPath, QPen, QPixmap, QPolygonF,
    QRadialGradient,
)
from PySide6.QtWidgets import (
    QButtonGroup, QComboBox, QDialog, QFileDialog, QFrame, QGraphicsOpacityEffect,
    QGridLayout, QHBoxLayout, QInputDialog, QLabel, QListWidget, QMessageBox,
    QProgressBar, QPushButton, QScrollArea, QSizePolicy, QTabWidget, QVBoxLayout,
    QWidget,
)

from characters import sprite_import as si
from characters.animated_character import try_load_character, PET_SIZES
from characters.character_library import discover_characters, load_thumbnail
from characters.mapping_dialog import AnimationMappingDialog
from characters.pack import DEFAULT_FPS

PREVIEW_SIZE = 220

# Ocean Cyber palette.
FONT_DISPLAY = "'Palatino Linotype','Book Antiqua',Georgia,serif"
FONT_BODY = "'Segoe UI','Trebuchet MS',sans-serif"

THEME_STYLE = f"""
QDialog, QWidget#managerRoot {{ background: #070D14; color: #D5F5FA; font-family: {FONT_BODY}; }}
QWidget {{ font-family: {FONT_BODY}; }}
QLabel {{ color: #D5F5FA; background: transparent; }}
QLabel#muted {{ color: #7FA3B0; }}
QLabel#title {{ font-family: {FONT_DISPLAY}; font-size: 24px; font-weight: 700; color: #D5F5FA; }}
QLabel#sectionTitle {{ font-family: {FONT_DISPLAY}; font-size: 17px; font-weight: 700; color: #42BBD1; }}
QLabel#panelTitle {{ font-family: {FONT_DISPLAY}; font-size: 22px; font-weight: 700; color: #D5F5FA; }}
QLabel#heroName {{ font-family: {FONT_DISPLAY}; font-size: 40px; font-style: italic;
    font-weight: 700; color: #D5F5FA; }}
QLabel#heroSub {{ font-family: {FONT_DISPLAY}; font-size: 17px; font-style: italic; color: #42BBD1; }}
QLabel#stars {{ color: #42BBD1; font-size: 21px; }}
QLabel#statIcon {{ color: #42BBD1; font-size: 16px; }}
QLabel#statName {{ color: #D5F5FA; font-size: 15px; }}
QLabel#statValue {{ color: #D5F5FA; font-size: 16px; font-weight: 700; }}
QLabel#quote {{ color: #C2E6EE; font-family: {FONT_DISPLAY}; font-style: italic; font-size: 14px;
    border: 1px solid #183A50; border-radius: 8px; padding: 12px; background: rgba(7,13,20,140); }}
QLabel#sideHeading {{ font-family: {FONT_DISPLAY}; font-size: 16px; font-weight: 700; color: #42BBD1; }}
QLabel#moveName {{ color: #7FA3B0; font-size: 10px; }}
QLabel#emblem {{ border: 2px solid #42BBD1; border-radius: 22px; color: #42BBD1; font-size: 20px;
    background: rgba(66,187,209,24); }}
QLabel#pill {{ background: rgba(7,13,20,225); border: 1px solid #183A50; border-radius: 15px;
    padding: 6px 16px; color: #C2E6EE; font-size: 12px; }}
QFrame#hair {{ background: #183A50; border: 0; min-height: 1px; max-height: 1px; }}
QTabWidget::pane {{ border: 0; background: transparent; top: 6px; }}
QTabBar {{ background: transparent; }}
QTabBar::tab {{ background: rgba(16,28,42,235); color: #A9CBD6; border: 1px solid #183A50;
    border-radius: 17px; padding: 9px 22px; margin: 4px 8px 4px 0; font-size: 14px; font-weight: 600; }}
QTabBar::tab:hover {{ border-color: #42BBD1; color: #D5F5FA; }}
QTabBar::tab:selected {{ background: #183A50; border: 1px solid #42BBD1; color: #D5F5FA; }}
QPushButton {{ background: #101C2A; color: #D5F5FA; border: 1px solid #183A50; border-radius: 10px;
    padding: 9px 18px; font-weight: 600; }}
QPushButton:hover {{ background: #1A2E40; border-color: #42BBD1; }}
QPushButton:pressed {{ background: #0A121B; }}
QPushButton:disabled {{ color: #46606c; background: #0C1620; border-color: #1A2E3C; }}
QPushButton#primary {{ background: #42BBD1; color: #101C2A; border: 1px solid #D5F5FA; font-weight: 800; }}
QPushButton#primary:hover {{ background: #6ACFE2; }}
QPushButton#primary:disabled {{ background: #183A50; color: #5F7F8D; border-color: #2A4A5C; }}
QPushButton#closeBtn {{ border-radius: 17px; padding: 9px 20px; margin: 4px 0 4px 8px; }}
QPushButton#uploadBtn {{ background: rgba(66,187,209,28); border: 1px solid #42BBD1;
    border-radius: 16px; padding: 7px 14px; color: #D5F5FA; font-size: 12px; font-weight: 700; }}
QPushButton#uploadBtn:hover {{ background: rgba(66,187,209,70); }}
QPushButton#softBtn {{ background: rgba(16,12,18,200); border: 1px solid #5d3d51; border-radius: 9px;
    padding: 9px 12px; font-size: 14px; }}
QPushButton#softBtn:hover {{ border-color: #42BBD1; }}
QPushButton#ghost {{ background: transparent; border: 1px solid #183A50; color: #7FA3B0;
    padding: 6px 10px; font-size: 12px; }}
QPushButton#ghost:hover {{ color: #D5F5FA; border-color: #42BBD1; }}
QPushButton#ghost:disabled {{ color: #3E5865; border-color: #1A2E3C; }}
QPushButton#iconBtn {{ background: #101C2A; border: 1px solid #183A50; border-radius: 18px;
    padding: 0; font-size: 17px; color: #42BBD1; }}
QPushButton#iconBtn:hover {{ border-color: #42BBD1; }}
QPushButton#segBtn {{ background: rgba(7,13,20,225); border: 1px solid #183A50; border-radius: 15px;
    padding: 6px 16px; color: #A9CBD6; font-size: 12px; }}
QPushButton#segBtn:hover {{ border-color: #42BBD1; }}
QPushButton#segBtn:checked {{ background: rgba(66,187,209,46); border: 1px solid #42BBD1; color: #D5F5FA; }}
QPushButton#moveBtn {{ background: #070D14; border: 2px solid #183A50; border-radius: 26px;
    padding: 0; font-size: 18px; color: #C2E6EE; }}
QPushButton#moveBtn:hover {{ border-color: #3AA5BA; }}
QPushButton#moveBtn:checked {{ border: 2px solid #42BBD1; background: #1A2E40; }}
QComboBox {{ background: #070D14; color: #D5F5FA; border: 1px solid #183A50; border-radius: 9px;
    padding: 8px 12px; }}
QComboBox:hover {{ border-color: #42BBD1; }}
QComboBox QAbstractItemView {{ background: #101C2A; color: #D5F5FA; border: 1px solid #183A50;
    selection-background-color: #183A50; selection-color: #D5F5FA; }}
QProgressBar {{ background: #101C2A; border: 1px solid #183A50; border-radius: 6px;
    text-align: center; color: transparent; }}
QProgressBar::chunk {{ background: #42BBD1; border-radius: 5px; }}
QScrollArea {{ border: 0; background: transparent; }}
QScrollArea > QWidget > QWidget {{ background: transparent; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: #183A50; border-radius: 5px; min-height: 36px; }}
QScrollBar::handle:vertical:hover {{ background: #42BBD1; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
QLabel#heroStage {{ background: qlineargradient(x1:0,y1:0,x2:0,y2:1, stop:0 #101C2A, stop:1 #070D14);
    border: 1px solid #183A50; border-radius: 14px; color: #7FA3B0; }}
QToolTip {{ background: #101C2A; color: #D5F5FA; border: 1px solid #42BBD1; padding: 5px; }}
QMessageBox {{ background: #101C2A; }}
QInputDialog {{ background: #101C2A; }}
QListWidget, QLineEdit, QSpinBox {{ background: #070D14; color: #D5F5FA; border: 1px solid #183A50;
    border-radius: 9px; padding: 5px; }}
QListWidget::item:selected {{ background: #183A50; color: #D5F5FA; }}
QCheckBox, QRadioButton {{ color: #D5F5FA; }}
"""

DARK_STYLE = THEME_STYLE  # backwards-compatible alias


def _spaced(label, spacing):
    font = label.font()
    font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, spacing)
    label.setFont(font)
    return label


def default_user_characters_dir():
    base = QStandardPaths.writableLocation(
        QStandardPaths.StandardLocation.GenericDataLocation
    )
    return Path(base) / "desktop_pet" / "characters"


class _Worker(QObject):
    progress = Signal(int, str)
    done = Signal(object)
    failed = Signal(str)
    cancelled = Signal()

    def __init__(self, path):
        super().__init__()
        self._path = path
        self._cancel = False

    def cancel(self):
        self._cancel = True

    @Slot()
    def run(self):
        try:
            result = si.analyze_sheet(
                self._path,
                progress=lambda p, m: self.progress.emit(p, m),
                cancelled=lambda: self._cancel,
            )
        except si.SpriteImportCancelled:
            self.cancelled.emit()
        except si.SpriteImportError as exc:
            self.failed.emit(str(exc))
        except Exception:
            self.failed.emit(
                "Something went wrong while reading this image. Please try a different PNG."
            )
        else:
            self.done.emit(result)


_IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}

# Ocean Cyber palette
C_BG0 = QColor("#070D14")
C_BG1 = QColor("#101C2A")
C_BG2 = QColor("#183A50")
C_PINK = QColor("#42BBD1")
C_CREAM = QColor("#D5F5FA")
C_MUTED = QColor("#7FA3B0")

LEFT_W, RIGHT_W = 384, 396
TILE_W, TILE_H = 104, 160


def _natural_key(path):
    return [int(part) if part.isdigit() else part.lower()
            for part in re.split(r"(\d+)", Path(path).name)]


@functools.lru_cache(maxsize=6)
def _cached_image(path_str, mtime):
    return QImage(path_str)


def _read_image(path):
    try:
        mtime = Path(path).stat().st_mtime_ns
    except OSError:
        return QImage()
    return _cached_image(str(path), mtime)


def _load_native_frames(pack_dir, name, limit=None):
    """Read one animation straight from the pack's source art at full size.

    The live pet uses frames scaled for the desktop, so previewing those and
    enlarging them looks soft. Returns (frames, fps); ([], None) if unreadable.
    """
    pack_dir = Path(pack_dir)
    try:
        data = json.loads((pack_dir / "manifest.json").read_text(encoding="utf-8"))
        spec = data.get("animations", {}).get(name)
        if not isinstance(spec, dict):
            return [], None
        fps = spec.get("fps") or data.get("fps") or DEFAULT_FPS
        crops = []
        if spec.get("folder"):
            folder = pack_dir / str(spec["folder"])
            files = sorted((f for f in folder.iterdir()
                            if f.is_file() and f.suffix.lower() in _IMAGE_SUFFIXES),
                           key=_natural_key) if folder.is_dir() else []
            for path in files[:limit]:
                image = QImage(str(path))
                if not image.isNull():
                    crops.append(image)
        elif spec.get("sheet"):
            sheet = _read_image(pack_dir / str(spec["sheet"]))
            if sheet.isNull():
                return [], None
            rects = []
            if isinstance(spec.get("frames"), list) and spec["frames"]:
                rects = [QRect(*[int(v) for v in r]) for r in spec["frames"]]
            else:
                fw, fh = int(spec["frame_width"]), int(spec["frame_height"])
                cols, rows = int(spec.get("columns", 1)), int(spec.get("rows", 1))
                mx, my = int(spec.get("margin_x", 0)), int(spec.get("margin_y", 0))
                gx = int(spec.get("spacing_x", spec.get("spacing", 0)))
                gy = int(spec.get("spacing_y", spec.get("spacing", 0)))
                total = int(spec.get("count") or cols * rows)
                for index in range(min(total, cols * rows)):
                    row, col = divmod(index, cols)
                    rects.append(QRect(mx + col * (fw + gx), my + row * (fh + gy), fw, fh))
            bounds = sheet.rect()
            for rect in rects[:limit]:
                if bounds.contains(rect):
                    crops.append(sheet.copy(rect))
        if not crops:
            return [], None
        width = max(c.width() for c in crops)
        height = max(c.height() for c in crops)
        frames = []
        for crop in crops:  # common canvas, bottom-centred, so playback does not jitter
            if crop.width() == width and crop.height() == height:
                frames.append(QPixmap.fromImage(crop))
                continue
            canvas = QImage(width, height, QImage.Format.Format_ARGB32_Premultiplied)
            canvas.fill(0)
            painter = QPainter(canvas)
            painter.drawImage((width - crop.width()) // 2, height - crop.height(), crop)
            painter.end()
            frames.append(QPixmap.fromImage(canvas))
        return frames, max(1.0, float(fps))
    except (OSError, ValueError, TypeError, KeyError, IndexError):
        return [], None


def _ease_out(t):
    t = max(0.0, min(1.0, t))
    return 1.0 - (1.0 - t) ** 3


def _serif(pixels, italic=False, bold=False):
    font = QFont()
    font.setFamilies(["Palatino Linotype", "Book Antiqua", "Georgia", "serif"])
    font.setPixelSize(pixels)
    font.setItalic(italic)
    font.setBold(bold)
    return font


def _portrait(pixmap, size=44):
    """Round face-crop (top square of the frame) for the move buttons."""
    side = min(pixmap.width(), pixmap.height())
    crop = pixmap.copy(QRect((pixmap.width() - side) // 2, 0, side, side))
    mode = (Qt.TransformationMode.FastTransformation if side <= 160
            else Qt.TransformationMode.SmoothTransformation)
    scaled = crop.scaled(size * 2, size * 2, Qt.AspectRatioMode.IgnoreAspectRatio, mode)
    out = QPixmap(size * 2, size * 2)
    out.fill(Qt.GlobalColor.transparent)
    painter = QPainter(out)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    clip = QPainterPath()
    clip.addEllipse(QRectF(0, 0, size * 2, size * 2))
    painter.setClipPath(clip)
    painter.drawPixmap(0, 0, scaled)
    painter.end()
    out.setDevicePixelRatio(2.0)
    return out


class _OrnatePanel(QWidget):
    """Plum panel with a fine double border and little diamond corners."""

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(1.5, 1.5, -1.5, -1.5)
        painter.setPen(QPen(C_BG2, 1.5))
        painter.setBrush(QColor(16, 28, 42, 238))
        painter.drawRoundedRect(rect, 14, 14)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor(66, 187, 209, 46), 1))
        painter.drawRoundedRect(rect.adjusted(6, 6, -6, -6), 10, 10)
        pen = QPen(QColor(66, 187, 209, 205), 1.6)
        arm, d = 24, 3.2
        corners = ((rect.left() + 3, rect.top() + 3, 1, 1), (rect.right() - 3, rect.top() + 3, -1, 1),
                   (rect.left() + 3, rect.bottom() - 3, 1, -1), (rect.right() - 3, rect.bottom() - 3, -1, -1))
        for x, y, sx, sy in corners:
            painter.setPen(pen)
            painter.drawLine(QPointF(x, y), QPointF(x + sx * arm, y))
            painter.drawLine(QPointF(x, y), QPointF(x, y + sy * arm))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(C_PINK)
            painter.drawPolygon(QPolygonF([QPointF(x, y - d), QPointF(x + d, y),
                                           QPointF(x, y + d), QPointF(x - d, y)]))


class _PortraitTile(QWidget):
    """Roster slot. Soft fade-in, gentle glow when chosen, crown on the active pet."""

    clicked = Signal(object)

    def __init__(self, entry=None, thumbnail=None, active=False, meta="", parent=None):
        super().__init__(parent)
        self.entry = entry
        self._pixmap = thumbnail if (thumbnail is not None and not thumbnail.isNull()) else None
        self._active = active
        self._meta = meta
        self.appear = 0.0
        self.selected = False
        self.hover = False
        self.pulse = 0.0
        self.setFixedSize(TILE_W, TILE_H)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip((entry.name + ("  (current pet)" if active else "")) if entry is not None
                        else "Upload a picture to make a new pet")

    def enterEvent(self, event):
        self.hover = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.hover = False
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self.entry)
        super().mousePressEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.setOpacity(max(0.0, min(1.0, self.appear)))
        painter.translate(0, (1.0 - self.appear) * 14)
        lift = -2 if (self.hover and not self.selected) else 0
        card = QRect(5, 14 + lift, self.width() - 10, self.height() - 20)
        if self.entry is None:  # "New Slot"
            pen = QPen(QColor(66, 187, 209, 230 if self.hover else 130), 1.5)
            pen.setStyle(Qt.PenStyle.DashLine)
            painter.setPen(pen)
            painter.setBrush(QColor(7, 13, 20, 170))
            painter.drawRoundedRect(card, 9, 9)
            painter.setFont(_serif(36))
            painter.setPen(QColor(66, 187, 209, 235 if self.hover else 170))
            painter.drawText(card.adjusted(0, -12, 0, -12), Qt.AlignmentFlag.AlignCenter, "+")
            painter.setFont(_serif(13))
            painter.setPen(C_MUTED)
            painter.drawText(card.adjusted(0, 0, 0, -12),
                             Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignBottom, "New Slot")
            return
        if self.selected:
            glow = 0.5 + 0.5 * math.sin(self.pulse * 2.2)
            for k, base in ((5, 16), (3, 30)):
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.setPen(QPen(QColor(66, 187, 209, int(base + 34 * glow)), 2))
                painter.drawRoundedRect(card.adjusted(-k, -k, k, k), 9 + k, 9 + k)
        painter.setBrush(QColor(7, 13, 20, 246))
        edge = C_PINK if self.selected else (QColor(66, 187, 209, 150) if self.hover else C_BG2)
        painter.setPen(QPen(edge, 2 if self.selected else 1))
        painter.drawRoundedRect(card, 9, 9)
        art = QRect(card.x() + 5, card.y() + 5, card.width() - 10, card.height() - 47)
        clip = QPainterPath()
        clip.addRoundedRect(QRectF(art), 6, 6)
        painter.save()
        painter.setClipPath(clip)
        painter.fillRect(art, QColor("#0C1620"))
        if self._pixmap is not None:
            scaled = self._pixmap.scaled(
                art.size(), Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                Qt.TransformationMode.SmoothTransformation)
            sx = max(0, (scaled.width() - art.width()) // 2)
            painter.drawPixmap(art, scaled, QRect(sx, 0, art.width(), art.height()))
        else:
            painter.setFont(_serif(34, bold=True))
            painter.setPen(C_MUTED)
            painter.drawText(art, Qt.AlignmentFlag.AlignCenter, self.entry.name[:1].upper())
        painter.restore()
        if self._active:
            painter.setFont(_serif(15, bold=True))
            painter.setPen(C_PINK)
            painter.drawText(QRect(card.x(), 0, card.width(), 16), Qt.AlignmentFlag.AlignCenter, "♛")
        font = _serif(13, bold=True)
        painter.setFont(font)
        painter.setPen(C_PINK if self.selected else C_CREAM)
        painter.drawText(QRect(card.x() + 7, art.bottom() + 4, card.width() - 14, 18),
                         Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                         QFontMetrics(font).elidedText(self.entry.name, Qt.TextElideMode.ElideRight,
                                                       card.width() - 14))
        painter.setFont(_serif(10))
        painter.setPen(C_PINK if self._active else C_MUTED)
        painter.drawText(QRect(card.x() + 7, art.bottom() + 22, card.width() - 14, 14),
                         Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                         "★ Current" if self._active else "★ " + self._meta)


class _SelectButton(QPushButton):
    """Framed pink Select button with a slow soft shimmer."""

    def __init__(self, text, parent=None):
        super().__init__(text, parent)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedHeight(60)
        self.setMinimumWidth(300)
        self.phase = 0.0
        self._hover = False

    def enterEvent(self, event):
        self._hover = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hover = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        enabled = self.isEnabled()
        frame = QRectF(self.rect()).adjusted(4, 4, -4, -4)
        if self.isDown():
            painter.translate(0, 1)
        breathe = 0.5 + 0.5 * math.sin(self.phase * 1.8)
        painter.setBrush(C_BG0)
        painter.setPen(QPen(QColor(213, 245, 250, int(150 + 70 * breathe) if enabled else 60), 1.6))
        painter.drawRoundedRect(frame, 15, 15)
        inner = frame.adjusted(5, 5, -5, -5)
        fill = QLinearGradient(inner.topLeft(), inner.bottomLeft())
        if enabled:
            fill.setColorAt(0.0, QColor("#7AD6E7" if self._hover else "#5CC6DB"))
            fill.setColorAt(1.0, QColor("#2A8FA6" if self._hover else "#247F95"))
        else:
            fill.setColorAt(0.0, QColor("#183A50"))
            fill.setColorAt(1.0, QColor("#1A2E40"))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(fill)
        path = QPainterPath()
        path.addRoundedRect(inner, 11, 11)
        painter.drawPath(path)
        if enabled:
            painter.save()
            painter.setClipPath(path)
            x = inner.left() + ((self.phase * 0.3) % 2.4 - 0.5) * inner.width()
            band = QLinearGradient(x, 0, x + 80, 0)
            band.setColorAt(0.0, QColor(225, 250, 253, 0))
            band.setColorAt(0.5, QColor(225, 250, 253, 70))
            band.setColorAt(1.0, QColor(225, 250, 253, 0))
            painter.fillRect(inner, QBrush(band))
            painter.restore()
        painter.setBrush(QColor(213, 245, 250, 230 if enabled else 70))
        for x in (frame.left(), frame.right()):  # side diamonds
            cy, d = frame.center().y(), 4.5
            painter.drawPolygon(QPolygonF([QPointF(x, cy - d), QPointF(x + d, cy),
                                           QPointF(x, cy + d), QPointF(x - d, cy)]))
        painter.setFont(_serif(24, italic=True, bold=True))
        painter.setPen(QColor("#101C2A") if enabled else QColor("#5F7F8D"))
        painter.drawText(inner, Qt.AlignmentFlag.AlignCenter, "✓  " + self.text())
        painter.setFont(_serif(22))
        painter.setPen(QColor(16, 28, 42, 150) if enabled else QColor(95, 127, 141, 120))
        painter.drawText(inner.adjusted(14, 0, 0, 0),
                         Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, "‹")
        painter.drawText(inner.adjusted(0, 0, -14, 0),
                         Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, "›")


class _SelectPage(QWidget):
    """Night-garden stage in the middle, roster left, details right."""

    entry_selected = Signal(object)
    apply_requested = Signal(object)
    remove_requested = Signal()
    rename_requested = Signal()
    refresh_requested = Signal()
    size_selected = Signal(str)

    STATS = (("Moves", "moves", "❀"), ("Frames", "frames", "❖"),
             ("Longest clip", "longest", "◔"))
    MOVE_GLYPHS = (("idle", "✦"), ("walk", "➜"), ("run", "»"), ("jump", "⇧"),
                   ("sleep", "☾"), ("attack", "⚔"), ("sit", "▾"), ("eat", "♥"),
                   ("wave", "✋"), ("dance", "♪"), ("fall", "↓"), ("climb", "⇡"))
    FIT_UPSCALE = 2.0

    def __init__(self, discover, parent=None):
        super().__init__(parent)
        self.discover = discover
        self.entries = []
        self._all = []
        self.entry = None
        self.character = None
        self._active = None
        self._with_slot = False
        self._tiles = []
        self._sort_desc = False
        self._sprite = None
        self._prev = None
        self._trans = 1.0
        self._dir = 0
        self._message = ""
        self._phase = 0.0
        self._since_show = 0.0
        self._last = time.monotonic()
        self._count_anims = {}
        self._counts = {}
        self._info_anim = None
        self._move_group = None
        self._native_frames = []
        self._native_index = 0
        self._native_cache = {}
        self._current_move = None
        self._fit_mode = "fit"
        rng = random.Random(5)
        self._petals = [[rng.random(), rng.random(), rng.uniform(0.018, 0.045),
                         rng.uniform(0.01, 0.03), rng.uniform(0, 6.28),
                         rng.uniform(3.0, 5.5), rng.uniform(0, 360)] for _ in range(11)]
        self._stars = [(rng.random(), rng.uniform(0.02, 0.42), rng.uniform(0.8, 1.9),
                        rng.uniform(0, 6.28)) for _ in range(28)]
        self._timer = QTimer(self)  # character frame playback (live-pet frames)
        self._timer.setInterval(33)
        self._timer.timeout.connect(self._tick)
        self._native_timer = QTimer(self)  # full-resolution preview playback
        self._native_timer.timeout.connect(self._native_tick)
        self._ambient = QTimer(self)  # soft background motion
        self._ambient.setInterval(33)
        self._ambient.timeout.connect(self._ambient_tick)

        root = QHBoxLayout(self)
        root.setContentsMargins(18, 14, 18, 14)
        root.setSpacing(0)

        # ---- left: roster ----
        left = _OrnatePanel()
        left.setFixedWidth(LEFT_W)
        lv = QVBoxLayout(left)
        lv.setContentsMargins(24, 24, 14, 20)
        lv.setSpacing(12)
        head = QHBoxLayout()
        head.setSpacing(12)
        emblem = QLabel("❀")
        emblem.setObjectName("emblem")
        emblem.setFixedSize(44, 44)
        emblem.setAlignment(Qt.AlignmentFlag.AlignCenter)
        titles = QVBoxLayout()
        titles.setSpacing(0)
        t1 = QLabel("Roster" if discover else "Your Collection")
        t1.setObjectName("panelTitle")
        t2 = QLabel("Ready-to-play pets" if discover else "Pets you've imported")
        t2.setObjectName("muted")
        titles.addWidget(t1)
        titles.addWidget(t2)
        head.addWidget(emblem)
        head.addLayout(titles, 1)
        lv.addLayout(head)
        self._grid_scroll = QScrollArea()
        self._grid_scroll.setWidgetResizable(True)
        self._grid_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        grid_host = QWidget()
        self._grid = QGridLayout(grid_host)
        self._grid.setContentsMargins(0, 2, 8, 2)
        self._grid.setSpacing(8)
        self._grid.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self._grid_scroll.setWidget(grid_host)
        lv.addWidget(self._grid_scroll, 1)
        foot = QHBoxLayout()
        foot.setSpacing(8)
        self._filter = QComboBox()
        self._filter.addItems(["All", "Built-in", "Custom"])
        self._filter.currentIndexChanged.connect(self._on_view_changed)
        self._filter.setVisible(not discover)
        self._sort = QComboBox()
        self._sort.addItems(["Name", "Moves", "Frames"])
        self._sort.currentIndexChanged.connect(self._on_view_changed)
        self._order = QPushButton("⇅")
        self._order.setObjectName("iconBtn")
        self._order.setFixedSize(36, 36)
        self._order.setToolTip("Reverse order")
        self._order.clicked.connect(self._toggle_order)
        self._refresh_btn = QPushButton("⟳")
        self._refresh_btn.setObjectName("iconBtn")
        self._refresh_btn.setFixedSize(36, 36)
        self._refresh_btn.setToolTip("Rescan characters")
        self._refresh_btn.clicked.connect(self.refresh_requested.emit)
        foot.addWidget(self._filter)
        foot.addWidget(self._sort, 1)
        foot.addWidget(self._order)
        foot.addWidget(self._refresh_btn)
        lv.addLayout(foot)
        root.addWidget(left)

        # ---- centre: only the view controls (the stage is painted behind) ----
        centre = QVBoxLayout()
        centre.addStretch(1)
        bar = QHBoxLayout()
        bar.setSpacing(8)
        bar.addStretch(1)
        self._source_pill = QLabel("Source: –")
        self._source_pill.setObjectName("pill")
        self._sharp_btn = QPushButton("Sharp 1:1")
        self._fit_btn = QPushButton("Fit Stage")
        self._view_group = QButtonGroup(self)
        self._view_group.setExclusive(True)
        for button in (self._sharp_btn, self._fit_btn):
            button.setObjectName("segBtn")
            button.setCheckable(True)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            self._view_group.addButton(button)
        self._fit_btn.setChecked(True)
        self._sharp_btn.setToolTip("Show the character at its real size (crispest)")
        self._fit_btn.setToolTip("Scale the character to fill the stage")
        self._sharp_btn.clicked.connect(lambda: self._set_mode("sharp"))
        self._fit_btn.clicked.connect(lambda: self._set_mode("fit"))
        bar.addWidget(self._source_pill)
        bar.addWidget(self._sharp_btn)
        bar.addWidget(self._fit_btn)
        bar.addStretch(1)
        centre.addLayout(bar)
        centre.addSpacing(6)
        root.addLayout(centre, 1)

        # ---- right: details ----
        right = _OrnatePanel()
        right.setFixedWidth(RIGHT_W)
        rv = QVBoxLayout(right)
        rv.setContentsMargins(28, 26, 22, 22)
        rv.setSpacing(10)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.info = QWidget()
        self._info_fx = QGraphicsOpacityEffect(self.info)
        self._info_fx.setOpacity(1.0)
        self.info.setGraphicsEffect(self._info_fx)
        iv = QVBoxLayout(self.info)
        iv.setContentsMargins(0, 0, 8, 0)
        iv.setSpacing(8)
        self.name = QLabel("Pick a pet")
        self.name.setObjectName("heroName")
        self.name.setWordWrap(True)
        self.sub = QLabel("Choose from the roster")
        self.sub.setObjectName("heroSub")
        self.stars = QLabel("")
        self.stars.setObjectName("stars")
        iv.addWidget(self.name)
        iv.addWidget(self.sub)
        iv.addWidget(self.stars)
        iv.addWidget(self._hair())
        self._stat_widgets = {}
        for label, key, glyph in self.STATS:
            row = QHBoxLayout()
            row.setSpacing(10)
            icon = QLabel(glyph)
            icon.setObjectName("statIcon")
            icon.setFixedWidth(22)
            n = QLabel(label)
            n.setObjectName("statName")
            v = QLabel("–")
            v.setObjectName("statValue")
            row.addWidget(icon)
            row.addWidget(n)
            row.addStretch(1)
            row.addWidget(v)
            iv.addLayout(row)
            iv.addWidget(self._hair())
            self._stat_widgets[key] = v
        iv.addSpacing(4)
        self.quote = QLabel("")
        self.quote.setObjectName("quote")
        self.quote.setWordWrap(True)
        self.quote.setAlignment(Qt.AlignmentFlag.AlignCenter)
        iv.addWidget(self.quote)
        iv.addSpacing(4)
        moves_head = QLabel("★  Moves")
        moves_head.setObjectName("sideHeading")
        iv.addWidget(moves_head)
        moves_host = QWidget()
        self._moves_grid = QGridLayout(moves_host)
        self._moves_grid.setContentsMargins(0, 2, 0, 2)
        self._moves_grid.setHorizontalSpacing(8)
        self._moves_grid.setVerticalSpacing(8)
        self._moves_grid.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        iv.addWidget(moves_host)
        iv.addStretch(1)
        scroll.setWidget(self.info)
        rv.addWidget(scroll, 1)
        actions = QHBoxLayout()
        actions.setSpacing(10)
        self.preview_btn = QPushButton("▶  Preview")
        self.preview_btn.setObjectName("softBtn")
        self.preview_btn.clicked.connect(self._replay)
        self.edit_btn = QPushButton("✎  Edit name")
        self.edit_btn.setObjectName("softBtn")
        self.edit_btn.setEnabled(False)
        self.edit_btn.clicked.connect(self.rename_requested.emit)
        actions.addWidget(self.preview_btn)
        actions.addWidget(self.edit_btn)
        rv.addLayout(actions)
        size_label = QLabel("★  Pet size  (% of original)")
        size_label.setObjectName("sideHeading")
        rv.addWidget(size_label)
        size_row = QHBoxLayout()
        size_row.setSpacing(8)
        self._size_group = QButtonGroup(self)
        self._size_group.setExclusive(True)
        self._size_btns = {}
        for size_name in PET_SIZES:
            size_btn = QPushButton(size_name)
            size_btn.setObjectName("segBtn")
            size_btn.setMinimumHeight(54)
            size_btn.setStyleSheet("padding: 4px 2px; font-size: 11px; border-radius: 12px;")
            size_btn.setToolTip(f"Show the pet at {size_name} size on your desktop")
            size_btn.setCheckable(True)
            size_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            size_btn.clicked.connect(
                lambda _=False, n=size_name: self.size_selected.emit(n))
            self._size_group.addButton(size_btn)
            self._size_btns[size_name] = size_btn
            size_row.addWidget(size_btn)
        rv.addLayout(size_row)
        self.remove_btn = None
        if not discover:
            self.remove_btn = QPushButton("Remove custom character")
            self.remove_btn.setObjectName("ghost")
            self.remove_btn.setEnabled(False)
            self.remove_btn.clicked.connect(self.remove_requested.emit)
            rv.addWidget(self.remove_btn)
        self.select_btn = _SelectButton("Select")
        self.select_btn.setEnabled(False)
        self.select_btn.clicked.connect(self._on_select_clicked)
        rv.addWidget(self.select_btn)
        root.addWidget(right)

    def show_size_dims(self, width, height):
        """Put the real pixel size of each option under its name."""
        for name, btn in self._size_btns.items():
            if width and height:
                scale = PET_SIZES[name]
                btn.setText(f"{name}\n{round(width * scale)}×{round(height * scale)}")
            else:
                btn.setText(name)

    def set_size(self, name):
        btn = self._size_btns.get(name)
        if btn is not None:
            btn.setChecked(True)

    @staticmethod
    def _hair():
        line = QFrame()
        line.setObjectName("hair")
        line.setFixedHeight(1)
        return line

    # ----- roster grid -----

    def populate(self, entries, active_path):
        self._stop_playback()
        self._all = list(entries)
        self._active = active_path
        self.entry = None
        self._rebuild_grid()
        self._show_none()

    @staticmethod
    def _longest(entry):
        return max([count for _, count in entry.animation_counts] or [0])

    def _view_entries(self):
        items = list(self._all)
        if not self.discover:
            mode = self._filter.currentText()
            if mode == "Built-in":
                items = [e for e in items if e.built_in]
            elif mode == "Custom":
                items = [e for e in items if not e.built_in]
        key = {"Name": lambda e: e.name.casefold(),
               "Moves": lambda e: e.animation_count,
               "Frames": lambda e: e.frame_count}[self._sort.currentText()]
        items.sort(key=key, reverse=self._sort_desc)
        return items

    def _rebuild_grid(self):
        while self._grid.count():
            item = self._grid.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self._tiles = []
        self.entries = self._view_entries()
        for i, entry in enumerate(self.entries):
            tile = _PortraitTile(entry, load_thumbnail(entry), self._active == entry.path,
                                 f"{entry.animation_count} moves")
            tile.clicked.connect(self.select)
            self._grid.addWidget(tile, i // 3, i % 3)
            self._tiles.append(tile)
        self._grid.setRowStretch((len(self._tiles) + 2) // 3, 1)
        self._restart_entrance()

    def _restart_entrance(self):
        self._since_show = 0.0
        for tile in self._tiles:
            tile.appear = 0.0
            tile.update()

    def _on_view_changed(self, *_):
        keep = self.entry
        self._rebuild_grid()
        if keep is not None and any(e.path == keep.path for e in self.entries):
            for tile in self._tiles:
                tile.selected = tile.entry is not None and tile.entry.path == keep.path
        else:
            self.select(self.entries[0] if self.entries else None)

    def _toggle_order(self):
        self._sort_desc = not self._sort_desc
        self._on_view_changed()

    # ----- selection -----

    def _show_none(self):
        self._stop_playback()
        self.entry = None
        self._sprite = None
        self._prev = None
        self._native_cache = {}
        self._message = "Select a character"
        self.name.setText("Pick a pet")
        self.sub.setText("Choose from the roster")
        self.stars.setText("")
        self.quote.setText("")
        self._source_pill.setText("Source: –")
        self._clear_moves()
        for tile in self._tiles:
            tile.selected = False
        for value in self._stat_widgets.values():
            value.setText("–")
        self.select_btn.setText("Select")
        self.show_size_dims(0, 0)
        self.select_btn.setEnabled(False)
        self.edit_btn.setEnabled(False)
        self.update()

    def _count_to(self, key, label, target):
        old = self._count_anims.get(key)
        if old is not None:
            old.stop()
        anim = QVariantAnimation(self)
        anim.setStartValue(float(self._counts.get(key, 0)))
        anim.setEndValue(float(target))
        anim.setDuration(480)
        anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        anim.valueChanged.connect(lambda v, lab=label: lab.setText(str(int(round(float(v))))))
        anim.start()
        self._count_anims[key] = anim
        self._counts[key] = target

    def _fade_info(self):
        if self._info_anim is not None:
            self._info_anim.stop()
        anim = QPropertyAnimation(self._info_fx, b"opacity", self)
        anim.setDuration(320)
        anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        anim.setStartValue(0.0)
        anim.setEndValue(1.0)
        anim.start()
        self._info_anim = anim

    def select(self, entry):
        if entry is None:
            self._show_none()
            return
        index = next((i for i, e in enumerate(self.entries) if e.path == entry.path), None)
        if index is None:
            return
        old = None
        if self.entry is not None:
            old = next((i for i, e in enumerate(self.entries) if e.path == self.entry.path), None)
        self._stop_playback()
        self._native_frames = []
        self._native_cache = {}
        self._prev = self._sprite
        self._sprite = None
        self._message = ""
        self._dir = 0 if old is None else (1 if index > old else -1 if index < old else 0)
        self.entry = entry
        for tile in self._tiles:
            is_this = tile.entry is not None and tile.entry.path == entry.path
            tile.selected = is_this
            tile.update()
            if is_this:
                self._grid_scroll.ensureWidgetVisible(tile, 0, 30)
        is_active = self._active == entry.path
        self.name.setText(entry.name)
        self.sub.setText("Built-in Companion" if entry.built_in else "Custom Companion")
        maximum = max([e.animation_count for e in self._all] or [1]) or 1
        stars = max(1, round(5 * entry.animation_count / maximum)) if entry.animation_count else 0
        self.stars.setText("★" * stars + "☆" * (5 - stars))
        self.quote.setText("“" + (entry.description or "Ready when you are.") + "”")
        values = {"moves": entry.animation_count, "frames": entry.frame_count,
                  "longest": self._longest(entry)}
        for key, label in self._stat_widgets.items():
            self._count_to(key, label, values[key])
        self.select_btn.setText("Current Pet" if is_active else "Select")
        self.edit_btn.setEnabled(not entry.built_in)
        character, error = try_load_character(entry.path)
        self._clear_moves()
        if character is None:
            self._message = error or "Preview unavailable"
            self.show_size_dims(0, 0)
            self.select_btn.setEnabled(False)
        else:
            self.character = character
            self.show_size_dims(character.pack.width, character.pack.height)
            self.select_btn.setEnabled(not is_active)
        self._build_moves(list(entry.animations))
        self._trans = 0.0
        self._fade_info()
        self.update()
        self.entry_selected.emit(entry)

    def _on_select_clicked(self):
        if self.entry is not None:
            self.apply_requested.emit(self.entry.path)

    def _replay(self):
        if self._current_move:
            self._play(self._current_move)

    def _set_mode(self, mode):
        self._fit_mode = mode
        self._show_frame()

    # ----- moves -----

    def _clear_moves(self):
        if self._move_group is not None:
            self._move_group.deleteLater()
            self._move_group = None
        while self._moves_grid.count():
            item = self._moves_grid.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

    def _glyph_for(self, name):
        lowered = name.lower()
        for key, glyph in self.MOVE_GLYPHS:
            if key in lowered:
                return glyph
        return name[:1].upper() or "✦"

    def _build_moves(self, names):
        group = QButtonGroup(self)
        group.setExclusive(True)
        self._move_group = group
        buttons = {}
        for i, name in enumerate(names):
            numbered = re.match(r"^animation[_\s-]*(\d+)$", name, re.IGNORECASE)
            btn = QPushButton()
            btn.setObjectName("moveBtn")
            btn.setCheckable(True)
            btn.setFixedSize(54, 54)
            btn.setToolTip(name)
            frames, _fps = _load_native_frames(self.entry.path, name, limit=1)
            if frames:
                btn.setIcon(QIcon(_portrait(frames[0])))
                btn.setIconSize(QSize(44, 44))
            else:
                btn.setText(numbered.group(1) if numbered else self._glyph_for(name))
            group.addButton(btn)
            btn.toggled.connect(lambda checked, n=name: self._play(n) if checked else None)
            cell = QVBoxLayout()
            cell.setSpacing(2)
            label = QLabel(f"Move {numbered.group(1)}" if numbered
                           else (name if len(name) <= 9 else name[:8] + "…"))
            label.setObjectName("moveName")
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            cell.addWidget(btn, alignment=Qt.AlignmentFlag.AlignHCenter)
            cell.addWidget(label)
            holder = QWidget()
            holder.setLayout(cell)
            holder.setFixedWidth(66)
            self._moves_grid.addWidget(holder, i // 4, i % 4)
            buttons[name] = btn
        if buttons:
            first = "idle" if "idle" in buttons else names[0]
            buttons[first].setChecked(True)

    # ----- playback -----

    def _play(self, animation):
        self._current_move = animation
        self._timer.stop()
        self._native_timer.stop()
        cached = self._native_cache.get(animation)
        if cached is None and self.entry is not None:
            cached = _load_native_frames(self.entry.path, animation)
            self._native_cache[animation] = cached
        frames, fps = cached if cached else ([], None)
        if frames:
            self._native_frames = frames
            self._native_index = 0
            self._show_native()
            if len(frames) > 1:
                self._native_timer.start(max(30, int(1000 / fps)))
            return
        self._native_frames = []
        if self.character is None:
            return
        if animation and not self.character.play(animation, restart=True):
            self.character.set_state("idle")
        self._show_frame()
        clip = self.character.animator.clip
        if (clip is not None and len(clip.frames) > 1
                and not self.character.animator.still
                and not self.character.animator.finished):
            self._timer.start()

    def _native_tick(self):
        if not self._native_frames:
            self._native_timer.stop()
            return
        self._native_index = (self._native_index + 1) % len(self._native_frames)
        self._show_native()

    def _show_native(self):
        if self._native_frames:
            self._fit_pixmap(self._native_frames[self._native_index])

    def _stage(self):
        left_edge = 18 + LEFT_W
        right_edge = self.width() - 18 - RIGHT_W
        stage_w = max(240, right_edge - left_edge)
        return (left_edge + right_edge) / 2.0, stage_w, left_edge, right_edge, self.height() - 100

    def _fit_pixmap(self, frame):
        if frame is None or frame.isNull():
            return
        _cx, stage_w, _l, _r, floor_y = self._stage()
        bw = int(stage_w - 30)
        bh = max(140, int(floor_y - 36))
        fw, fh = frame.width(), frame.height()
        self._source_pill.setText(f"Source: {fw} × {fh} px")
        if self._fit_mode == "sharp":  # real size; only shrink when it cannot fit
            if fw <= bw and fh <= bh:
                self._sprite = frame
            else:
                fit = min(bw / fw, bh / fh)
                self._sprite = frame.scaled(max(1, int(fw * fit)), max(1, int(fh * fit)),
                                            Qt.AspectRatioMode.IgnoreAspectRatio,
                                            Qt.TransformationMode.SmoothTransformation)
        elif max(fw, fh) <= 160:  # pixel art: whole-number steps stay crisp
            factor = max(1, min(bw // fw, bh // fh, 8))
            self._sprite = frame.scaled(fw * factor, fh * factor,
                                        Qt.AspectRatioMode.IgnoreAspectRatio,
                                        Qt.TransformationMode.FastTransformation)
        else:
            fit = min(bw / fw, bh / fh, self.FIT_UPSCALE)
            if abs(fit - 1.0) < 0.01:
                self._sprite = frame
            else:
                self._sprite = frame.scaled(max(1, int(fw * fit)), max(1, int(fh * fit)),
                                            Qt.AspectRatioMode.IgnoreAspectRatio,
                                            Qt.TransformationMode.SmoothTransformation)
        self.update()

    def _show_frame(self):
        if self._native_frames:
            self._show_native()
            return
        if self.character is None:
            return
        self._fit_pixmap(self.character.animator.current_frame())

    def _tick(self):
        if self.character is None:
            self._timer.stop()
            return
        if self.character.update():
            self._show_frame()
        if self.character.animator.finished:
            self._timer.stop()

    def _stop_playback(self):
        self._timer.stop()
        self._native_timer.stop()
        self.character = None

    # ----- soft ambient motion -----

    def showEvent(self, event):
        super().showEvent(event)
        self._last = time.monotonic()
        self._restart_entrance()
        self._ambient.start()

    def hideEvent(self, event):
        super().hideEvent(event)
        self._ambient.stop()

    def _ambient_tick(self):
        now = time.monotonic()
        dt = min(0.1, now - self._last)
        self._last = now
        self._phase += dt
        self._since_show += dt
        if self._trans < 1.0:
            self._trans = min(1.0, self._trans + dt / 0.45)
        for petal in self._petals:
            petal[1] += petal[2] * dt
            if petal[1] > 1.05:
                petal[1] = -0.05
                petal[0] = random.random()
        for i, tile in enumerate(self._tiles):
            target = _ease_out((self._since_show - i * 0.04) / 0.38)
            if abs(target - tile.appear) > 0.002:
                tile.appear = target
                tile.update()
            elif tile.selected:
                tile.pulse = self._phase
                tile.update()
        self.select_btn.phase = self._phase
        self.select_btn.update()
        self.update()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._show_frame()

    # ----- painting -----

    def _draw_sprite(self, painter, pixmap, opacity, dx, cx, bottom):
        if pixmap is None or opacity <= 0.01:
            return
        painter.save()
        painter.setOpacity(opacity)
        # whole-pixel placement keeps the art from being resampled (soft)
        painter.drawPixmap(round(cx + dx - pixmap.width() / 2.0), round(bottom - pixmap.height()), pixmap)
        painter.restore()

    @staticmethod
    def _arch(cx, width, top, bottom):
        path = QPainterPath()
        path.moveTo(cx - width / 2.0, bottom)
        path.lineTo(cx - width / 2.0, top + width / 2.0)
        path.arcTo(QRectF(cx - width / 2.0, top, width, width), 180, -180)
        path.lineTo(cx + width / 2.0, bottom)
        path.closeSubpath()
        return path

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        w, h = self.width(), self.height()
        cx, stage_w, left_edge, right_edge, floor_y = self._stage()
        breathe = 0.5 + 0.5 * math.sin(self._phase * 1.2)
        sky = QLinearGradient(0, 0, 0, h)
        sky.setColorAt(0.0, QColor("#070D14"))
        sky.setColorAt(0.55, QColor("#101C2A"))
        sky.setColorAt(1.0, QColor("#0A121B"))
        painter.fillRect(self.rect(), QBrush(sky))
        painter.save()
        painter.setClipRect(QRect(int(left_edge) - 10, 0, int(stage_w) + 20, h))
        # stars
        painter.setPen(Qt.PenStyle.NoPen)
        for sx, sy, size, ph in self._stars:
            twinkle = 0.35 + 0.65 * (0.5 + 0.5 * math.sin(ph + self._phase * 0.8))
            painter.setBrush(QColor(213, 245, 250, int(150 * twinkle)))
            painter.drawEllipse(QRectF(left_edge + sx * stage_w, sy * h, size, size))
        # moon + halo
        moon = QPointF(right_edge - 78, 92)
        halo = QRadialGradient(moon, 150)
        halo.setColorAt(0.0, QColor(66, 187, 209, int(78 + 22 * breathe)))
        halo.setColorAt(1.0, QColor(66, 187, 209, 0))
        painter.setBrush(QBrush(halo))
        painter.drawEllipse(QRectF(moon.x() - 150, moon.y() - 150, 300, 300))
        disc = QRadialGradient(QPointF(moon.x() - 10, moon.y() - 10), 52)
        disc.setColorAt(0.0, QColor("#D5F5FA"))
        disc.setColorAt(1.0, QColor("#42BBD1"))
        painter.setBrush(QBrush(disc))
        painter.drawEllipse(QRectF(moon.x() - 44, moon.y() - 44, 88, 88))
        # far castle silhouette
        if stage_w > 520:
            base = 214
            painter.setBrush(QColor("#0C1620"))
            x0 = cx + stage_w * 0.06
            for dx, tw, th, spire in ((0, 34, 70, 1), (40, 24, 112, 1), (70, 40, 84, 0),
                                      (116, 26, 132, 1), (148, 36, 96, 0), (190, 22, 120, 1)):
                painter.drawRect(QRectF(x0 + dx, base - th, tw, th + 40))
                if spire:
                    painter.drawPolygon(QPolygonF([QPointF(x0 + dx - 2, base - th),
                                                   QPointF(x0 + dx + tw / 2.0, base - th - tw * 0.9),
                                                   QPointF(x0 + dx + tw + 2, base - th)]))
            for k, (dx, dy) in enumerate(((10, 100), (50, 140), (125, 160), (200, 130))):
                glow = 0.4 + 0.6 * (0.5 + 0.5 * math.sin(self._phase * 0.7 + k * 1.7))
                painter.setBrush(QColor(66, 187, 209, int(170 * glow)))
                painter.drawRect(QRectF(x0 + dx, base - dy, 4, 7))
        # stone arch
        arch_w = min(stage_w * 0.80, 540)
        top = 64
        bottom = floor_y + 6
        outer = self._arch(cx, arch_w, top, bottom)
        inner = self._arch(cx, arch_w - 84, top + 42, bottom)
        ring = outer.subtracted(inner)
        painter.setBrush(QColor(18, 34, 48, 240))
        painter.setPen(QPen(C_BG2, 1.5))
        painter.drawPath(ring)
        painter.setPen(QPen(QColor(66, 187, 209, 36), 1))
        for k in range(1, 6):  # faint stone courses across the pillars
            y = top + arch_w / 2.0 + k * (bottom - top - arch_w / 2.0) / 6.0
            painter.drawLine(QPointF(cx - arch_w / 2.0, y), QPointF(cx - arch_w / 2.0 + 42, y))
            painter.drawLine(QPointF(cx + arch_w / 2.0 - 42, y), QPointF(cx + arch_w / 2.0, y))
        # floor disc + slowly turning rune circle
        rx = min(stage_w * 0.34, 270)
        ry = rx * 0.2
        fy = floor_y + 4
        stone = QRadialGradient(QPointF(cx, fy), rx)
        stone.setColorAt(0.0, QColor("#16303F"))
        stone.setColorAt(1.0, QColor("#0C1620"))
        painter.setPen(QPen(C_BG2, 1.5))
        painter.setBrush(QBrush(stone))
        painter.drawEllipse(QRectF(cx - rx, fy - ry, rx * 2, ry * 2))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor(66, 187, 209, int(80 + 50 * breathe)), 1.5))
        painter.drawEllipse(QRectF(cx - rx * 0.84, fy - ry * 0.84, rx * 1.68, ry * 1.68))
        runes = QPen(QColor(66, 187, 209, 150), 1.5)
        runes.setDashPattern([2.0, 7.0])
        runes.setDashOffset(-self._phase * 4)
        painter.setPen(runes)
        painter.drawEllipse(QRectF(cx - rx * 0.66, fy - ry * 0.66, rx * 1.32, ry * 1.32))
        glow = QRadialGradient(QPointF(cx, fy), rx * 0.8)
        glow.setColorAt(0.0, QColor(66, 187, 209, int(70 + 30 * breathe)))
        glow.setColorAt(1.0, QColor(66, 187, 209, 0))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(glow))
        painter.drawEllipse(QRectF(cx - rx * 0.8, fy - ry * 0.8, rx * 1.6, ry * 1.6))
        # character: soft cross-fade with a small slide, gentle float
        bob = round(math.sin(self._phase * 1.5) * 2.0)
        t = _ease_out(self._trans)
        direction = self._dir if self._dir else 1
        sprite_bottom = floor_y + 2 + bob
        self._draw_sprite(painter, self._prev, 1.0 - min(1.0, self._trans * 2.2),
                          -direction * 22 * t, cx, sprite_bottom)
        self._draw_sprite(painter, self._sprite, t, direction * 22 * (1 - t), cx, sprite_bottom)
        if self._sprite is None and self._message:
            painter.setPen(C_MUTED)
            painter.setFont(_serif(17, italic=True))
            painter.drawText(QRect(int(left_edge), 0, int(stage_w), h),
                             Qt.AlignmentFlag.AlignCenter, self._message)
        # falling petals
        painter.setPen(Qt.PenStyle.NoPen)
        for px, py, _spd, sway, ph, size, rot in self._petals:
            x = left_edge + (px + math.sin(ph + self._phase * 0.6) * sway * 4) * stage_w
            y = py * h
            painter.save()
            painter.translate(x, y)
            painter.rotate(rot + self._phase * 22)
            painter.setBrush(QColor(66, 187, 209, 150))
            painter.drawEllipse(QRectF(-size, -size * 0.5, size * 2, size))
            painter.restore()
        # soft vignette
        vignette = QRadialGradient(QPointF(cx, h * 0.5), max(stage_w, h) * 0.75)
        vignette.setColorAt(0.55, QColor(7, 13, 20, 0))
        vignette.setColorAt(1.0, QColor(7, 13, 20, 150))
        painter.fillRect(QRectF(left_edge - 10, 0, stage_w + 20, h), QBrush(vignette))
        painter.restore()

    def stop(self):
        self._stop_playback()
        for anim in self._count_anims.values():
            anim.stop()
        if self._info_anim is not None:
            self._info_anim.stop()
        self._info_fx.setOpacity(1.0)


class CharacterStudioDialog(QDialog):
    character_applied = Signal(object)
    size_changed = Signal(str)

    def __init__(self, characters_dir=None, parent=None, active_character=None,
                 active_size="100%"):
        super().__init__(parent)
        self.setWindowTitle("Desktop Pet · Character Manager")
        self.setMinimumSize(1000, 640)
        screen = QGuiApplication.primaryScreen()
        avail = screen.availableGeometry() if screen is not None else None
        self.resize(min(1320, avail.width() - 40) if avail else 1320,
                    min(840, avail.height() - 70) if avail else 840)
        self.setStyleSheet(THEME_STYLE)
        self._dir = Path(characters_dir or default_user_characters_dir())
        self._active_character = Path(active_character).resolve() if active_character else None
        self._package_characters = Path(__file__).resolve().parent
        self._builtin_dir = self._package_characters / "built_in"
        self._thread = None
        self._worker = None
        self._staging = None
        self._result = None
        self._pack = None
        self._previews = {}
        self._mapping = {}
        self._facing = {}
        self._auto_map = False
        self._upload_tmp = None
        self._frames = []
        self._frame_index = 0
        self._pages = {}
        self._entries = []
        self._selected_entry = None

        self.setAcceptDrops(True)
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 12, 18, 16)
        root.setSpacing(6)
        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        self._my_page = self._make_page(False)
        self._discover_page = self._make_page(True)
        for _page in self._pages.values():
            _page.set_size(active_size)
        self._import_page = self._build_import_page()
        self.tabs.addTab(self._my_page, "❀  My Pets")
        self.tabs.addTab(self._discover_page, "☆  Roster")
        self.tabs.addTab(self._import_page, "⬆  Import Your Own")
        self._close_btn = QPushButton("✕  Close")
        self._close_btn.setObjectName("closeBtn")
        self._close_btn.clicked.connect(self.reject)
        self.tabs.setCornerWidget(self._close_btn, Qt.Corner.TopRightCorner)
        self.tabs.currentChanged.connect(self._on_tab_changed)
        root.addWidget(self.tabs, 1)

        self._timer = QTimer(self)
        self._timer.timeout.connect(self._next_frame)
        self._refresh_library()

    # ----- library UI -----

    def _make_page(self, discover):
        page = _SelectPage(discover)
        page.entry_selected.connect(lambda entry, d=discover: self._on_entry_selected(entry, d))
        page.apply_requested.connect(self._apply_library_character)
        page.remove_requested.connect(self._remove_selected)
        page.rename_requested.connect(self._rename_selected)
        page.refresh_requested.connect(
            lambda: self._refresh_library(self._selected_entry.path if self._selected_entry else None))
        page.size_selected.connect(self._on_size_selected)
        self._pages[discover] = page
        if not discover:
            self._remove_btn = page.remove_btn
        return page

    def _on_size_selected(self, name):
        for page in self._pages.values():
            page.set_size(name)          # keep both tabs in sync
        self.size_changed.emit(name)

    def _refresh_library(self, keep_path=None):
        self._entries = discover_characters(
            self._builtin_dir, self._dir, legacy_root=self._package_characters,
        )
        self._selected_entry = None
        self._pages[True].populate([e for e in self._entries if e.built_in],
                                   self._active_character)
        self._pages[False].populate([e for e in self._entries if not e.built_in], self._active_character)
        self._on_tab_changed(self.tabs.currentIndex())
        if keep_path is not None:
            current = self.tabs.currentWidget()
            for page in self._pages.values():
                if page is current:
                    match = next((e for e in page.entries if e.path == keep_path), None)
                    if match is not None:
                        page.select(match)

    def _on_entry_selected(self, entry, discover):
        self._selected_entry = entry
        if not discover:
            self._update_remove_button()

    def _update_remove_button(self):
        entry = self._selected_entry
        removable = (entry is not None and not entry.built_in
                     and self._is_inside(entry.path, self._dir))
        is_active = entry is not None and entry.path == self._active_character
        self._remove_btn.setEnabled(bool(removable and not is_active))
        self._remove_btn.setText("Active pet — can't remove" if is_active
                                 else "Remove custom character")

    def _on_tab_changed(self, index):
        current = self.tabs.widget(index)
        for discover, page in self._pages.items():
            if page is not current:
                page.stop()
                continue
            chosen = self._selected_entry
            target = None
            if chosen is not None and any(e.path == chosen.path for e in page.entries):
                target = chosen
            else:
                target = next((e for e in page.entries if e.path == self._active_character),
                              page.entries[0] if page.entries else None)
            page.select(target)
            if not discover:
                self._update_remove_button()

    def _rename_selected(self):
        entry = self._selected_entry
        if entry is None or entry.built_in or not self._is_inside(entry.path, self._dir):
            return
        name, ok = QInputDialog.getText(self, "Rename character", "Name:", text=entry.name)
        name = name.strip()
        if not ok or not name or name == entry.name:
            return
        manifest = Path(entry.path) / "manifest.json"
        try:
            data = json.loads(manifest.read_text(encoding="utf-8"))
            data["name"] = name
            manifest.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Could not rename", str(exc))
            return
        self._refresh_library(entry.path)

    # ----- drag & drop upload -----

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event):
        for url in event.mimeData().urls():
            path = url.toLocalFile()
            if path and Path(path).suffix.lower() in _IMAGE_SUFFIXES:
                event.acceptProposedAction()
                self._start_upload(path)
                return

    @staticmethod
    def _is_inside(path, parent):
        try:
            Path(path).resolve().relative_to(Path(parent).resolve())
            return True
        except ValueError:
            return False

    def _apply_library_character(self, path):
        self.character_applied.emit(Path(path))
        self.accept()

    def _remove_selected(self):
        entry = self._selected_entry
        if entry is None or entry.built_in or not self._is_inside(entry.path, self._dir):
            return
        if self._active_character == entry.path:
            QMessageBox.information(self, "Character is active",
                                    "Apply another character before removing this one.")
            return
        answer = QMessageBox.question(
            self, "Remove character", f"Remove {entry.name} from your collection?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        for page in self._pages.values():
            page.stop()
        try:
            shutil.rmtree(entry.path)
        except OSError as exc:
            QMessageBox.warning(self, "Could not remove character", str(exc))
            return
        self._refresh_library()

    # ----- existing custom-import workflow -----

    def _build_import_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(10)
        intro = QLabel("Import your own sprite sheet")
        intro.setObjectName("sectionTitle")
        self._status = QLabel("Choose a PNG sprite sheet to turn into a pet.")
        self._status.setWordWrap(True)
        self._note = QLabel("")
        self._note.setWordWrap(True)
        self._bar = QProgressBar()
        self._bar.setRange(0, 100)
        self._bar.hide()
        self._clip_choice = QComboBox()
        self._clip_choice.setToolTip("Preview any detected animation.")
        self._clip_choice.hide()
        self._preview = QLabel("Preview", alignment=Qt.AlignmentFlag.AlignCenter)
        self._preview.setMinimumSize(PREVIEW_SIZE, PREVIEW_SIZE)
        self._preview.setObjectName("heroStage")
        self._import_btn = QPushButton("Choose Sprite Sheet")
        self._map_btn = QPushButton("Map Animations…")
        self._map_btn.setEnabled(False)
        self._apply_btn = QPushButton("Save && Select")
        self._apply_btn.setObjectName("primary")
        self._apply_btn.setEnabled(False)
        self._cancel_btn = QPushButton("Cancel Import")
        buttons = QHBoxLayout()
        buttons.addWidget(self._import_btn)
        buttons.addWidget(self._map_btn)
        buttons.addStretch(1)
        buttons.addWidget(self._cancel_btn)
        buttons.addWidget(self._apply_btn)
        layout.addWidget(intro)
        layout.addWidget(self._status)
        layout.addWidget(self._bar)
        layout.addWidget(self._clip_choice)
        layout.addWidget(self._preview, 1, alignment=Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self._note)
        layout.addLayout(buttons)

        self._import_btn.clicked.connect(self._choose_file)
        self._map_btn.clicked.connect(self._choose_animations)
        self._apply_btn.clicked.connect(self._apply)
        self._cancel_btn.clicked.connect(self._cancel_import)
        self._clip_choice.currentIndexChanged.connect(self._show_selected_clip)
        return page

    def _cancel_import(self):
        self._stop_worker(wait=True)
        self._clear_staged()
        self._result = None
        self._status.setText("Import cancelled. Your existing characters are safe.")
        self._map_btn.setEnabled(False)
        self._apply_btn.setEnabled(False)
        self._bar.hide()
        self._import_btn.setEnabled(True)

    def _upload_image(self):
        """Pick any picture, then run it through the normal importer automatically."""
        path, _ = QFileDialog.getOpenFileName(
            self, "Upload a character image", "",
            "Images (*.png *.jpg *.jpeg *.webp *.bmp);;All files (*)",
        )
        if not path:
            return
        self._start_upload(path)

    def _start_upload(self, path):
        png = self._ensure_png(path)
        if png is None:
            QMessageBox.warning(self, "Could not open image",
                                "That file could not be read as a picture.")
            return
        self.tabs.setCurrentWidget(self._import_page)
        self._auto_map = True
        self.load_path(png)

    def _ensure_png(self, path):
        source = Path(path)
        if source.suffix.lower() == ".png":
            return str(source)
        image = QImage(str(source))
        if image.isNull():
            return None
        if self._upload_tmp is None:
            self._upload_tmp = tempfile.mkdtemp(prefix="desktop_pet_upload_")
        target = Path(self._upload_tmp) / (source.stem + ".png")
        return str(target) if image.save(str(target), "PNG") else None

    def _auto_assign_upload(self):
        result = self._result
        if result is None:
            return
        mapping = dict(result.suggested_mapping or {})
        if not mapping and len(result.animations) == 1 and "idle" in si.ROLES:
            name, rects = next(iter(result.animations.items()))
            mapping = {"idle": f"{name}:still" if len(rects) == 1 else name}
        if mapping and self._stage_mapping(mapping, dict(result.facing or {})):
            self._status.setText(
                "Your picture is ready. Check the preview, then press Save & Select.")
            return
        self._choose_animations()  # could not guess: let the user pick

    def _choose_file(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Import Sprite Sheet", "", "Images (*.png);;All files (*)",
        )
        if path:
            self.load_path(path)

    def load_path(self, path):
        self._stop_worker(wait=True)
        self._clear_staged()
        self._result = None
        self._previews = {}
        self._mapping = {}
        self._facing = {}
        self._clip_choice.hide()
        self._clip_choice.clear()
        self._apply_btn.setEnabled(False)
        self._map_btn.setEnabled(False)
        self._note.setText("")
        self._status.setText("Analyzing sprite sheet…")
        self._bar.setValue(0)
        self._bar.show()
        self._import_btn.setEnabled(False)
        self._thread = QThread(self)
        self._worker = _Worker(path)
        self._worker.moveToThread(self._thread)
        self._thread.started.connect(self._worker.run)
        self._worker.progress.connect(self._on_progress)
        self._worker.done.connect(self._on_done)
        self._worker.failed.connect(self._on_failed)
        self._worker.cancelled.connect(self._on_cancelled)
        self._thread.start()

    def _on_progress(self, percent, message):
        self._bar.setValue(percent)
        self._status.setText(message)

    def _finish_thread(self):
        self._bar.hide()
        self._import_btn.setEnabled(True)
        self._stop_worker(wait=True)

    def _on_failed(self, message):
        self._finish_thread()
        self._status.setText(message)

    def _on_cancelled(self):
        self._finish_thread()
        self._status.setText("Import cancelled.")

    def _on_done(self, result):
        self._finish_thread()
        self._result = result
        self._previews = si.preview_frames(result)
        self._fill_clip_choice()
        count = len(result.animations)
        self._status.setText(
            f"Found {result.sprite_count} frames across {count} animation clips. "
            "Preview them, then map what each animation represents."
        )
        self._note.setText(" ".join(result.warnings))
        self._map_btn.setEnabled(True)
        self._show_selected_clip()
        if self._auto_map:
            self._auto_map = False
            self._auto_assign_upload()

    def _choose_animations(self):
        if self._result is None:
            return
        dialog = AnimationMappingDialog(
            self._previews,
            mapping=self._mapping or self._result.suggested_mapping,
            facing=self._facing,
            parent=self,
        )
        dialog.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._stage_mapping(dialog.mapping(), dialog.facing())

    def _display_name(self):
        return Path(self._result.source_name).stem.replace("_", " ").title()

    def _stage_mapping(self, mapping, facing):
        if self._result is None:
            return False
        trial = dataclasses.replace(self._result)
        try:
            staging, pack = si.stage_character(trial, self._display_name(), mapping, facing)
        except si.SpriteImportError as exc:
            self._status.setText(str(exc))
            return False
        except OSError:
            self._status.setText("Could not prepare the character. Check disk space and permissions.")
            return False
        old_staging = self._staging
        self._result, self._staging, self._pack = trial, staging, pack
        self._mapping, self._facing = dict(trial.mapping), dict(trial.facing)
        if old_staging is not None:
            si.discard_staged(old_staging)
        self._fill_clip_choice(keep=self._clip_choice.currentData())
        self._status.setText("Ready to add to your collection. Apply when you're happy with the preview.")
        self._note.setText(self._mapping_summary(trial))
        self._apply_btn.setEnabled(True)
        self._show_selected_clip()
        return True

    def _mapping_summary(self, result):
        chosen = []
        for role in si.ROLES:
            ref = result.mapping.get(role)
            if ref is not None:
                chosen.append(f"{si.ROLE_LABELS[role]}: {ref.replace(':still', ' (still)')}")
        parts = ["Mapped — " + "; ".join(chosen) + "."]
        has_move = "walk" in result.mapping or "run" in result.mapping
        missing = [si.ROLE_LABELS[r] for r in si.ROLES
                   if r not in ("walk", "run") and r not in result.mapping]
        if not has_move:
            missing.insert(0, "Walk / Run")
        if missing:
            parts.append("Not assigned: " + ", ".join(missing) + ". These states fall back to idle.")
        unset = [r for r in ("walk", "run") if r in result.mapping
                 and si._split_ref(result.mapping[r])[0] not in result.facing]
        if unset:
            parts.append("Facing direction is unset for " + ", ".join(unset) + ".")
        return " ".join(parts)

    def _fill_clip_choice(self, keep=None):
        result = self._result
        if result is None:
            return
        role_of = {si._split_ref(ref)[0]: role for role, ref in result.mapping.items()}
        self._clip_choice.blockSignals(True)
        self._clip_choice.clear()
        for name, rects in result.animations.items():
            label = f"{name} — {len(rects)} frames"
            if name in role_of:
                label = f"{name} — {si.ROLE_LABELS[role_of[name]]} ({len(rects)} frames)"
            self._clip_choice.addItem(label, name)
        index = self._clip_choice.findData(keep) if keep else -1
        self._clip_choice.setCurrentIndex(max(0, index))
        self._clip_choice.blockSignals(False)
        self._clip_choice.show()

    def _raw_clip_frames(self, name):
        sheet = self._result.sheet
        crops = [sheet.copy(QRect(*rect)) for rect in self._result.animations[name]]
        w, h = max(c.width() for c in crops), max(c.height() for c in crops)
        frames = []
        for crop in crops:
            canvas = QImage(w, h, QImage.Format.Format_ARGB32_Premultiplied)
            canvas.fill(0)
            painter = QPainter(canvas)
            painter.drawImage((w - crop.width()) // 2, h - crop.height(), crop)
            painter.end()
            pixmap = QPixmap.fromImage(canvas)
            if w > PREVIEW_SIZE or h > PREVIEW_SIZE:
                pixmap = pixmap.scaled(PREVIEW_SIZE, PREVIEW_SIZE,
                                       Qt.AspectRatioMode.KeepAspectRatio,
                                       Qt.TransformationMode.SmoothTransformation)
            frames.append(pixmap)
        return frames

    def _show_selected_clip(self, *_):
        name = self._clip_choice.currentData()
        if self._result is None or name is None:
            return
        if self._pack is not None and self._pack.has_animation(name):
            clip = self._pack.get_clip(name)
            frames, fps = clip.frames, clip.fps
        else:
            frames, fps = self._raw_clip_frames(name), DEFAULT_FPS
        self._frames = frames
        self._frame_index = 0
        self._show_frame()
        self._timer.start(max(30, int(1000 / fps)))

    def _show_frame(self):
        if self._frames:
            frame = self._frames[self._frame_index]
            self._preview.setPixmap(frame.scaled(
                PREVIEW_SIZE, PREVIEW_SIZE, Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            ))

    def _next_frame(self):
        if self._frames:
            self._frame_index = (self._frame_index + 1) % len(self._frames)
            self._show_frame()

    def _apply(self):
        if self._staging is None or self._result is None or self._result.needs_mapping:
            return
        try:
            final = si.commit_staged(self._staging, self._dir, self._display_name())
        except (si.SpriteImportError, OSError) as exc:
            self._status.setText(str(exc) or "Could not save the character.")
            return
        self._staging = None
        self._pack = None
        self.character_applied.emit(final)
        self.accept()

    def _clear_staged(self):
        self._timer.stop()
        self._frames = []
        self._pack = None
        self._preview.clear()
        self._preview.setText("Preview")
        if self._staging is not None:
            si.discard_staged(self._staging)
            self._staging = None

    def _stop_worker(self, wait):
        if self._worker is not None:
            self._worker.cancel()
        if self._thread is not None:
            self._thread.quit()
            if wait:
                self._thread.wait()
            self._thread = None
            self._worker = None

    def done(self, code):
        self._stop_worker(wait=True)
        self._clear_staged()
        for page in self._pages.values():
            page.stop()
        if self._upload_tmp is not None:
            shutil.rmtree(self._upload_tmp, ignore_errors=True)
            self._upload_tmp = None
        super().done(code)
