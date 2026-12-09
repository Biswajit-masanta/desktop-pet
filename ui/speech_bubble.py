"""A small, click-through manga-style reaction bubble."""

from PySide6.QtCore import QPoint, QRect, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget
from PySide6.QtGui import QGuiApplication


class SpeechBubble(QWidget):
    WIDTH = 280
    TAIL_HEIGHT = 12
    SIDE_GAP = 12
    TOP_GAP = 10

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowFlags(
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)

        self._full_text = ""
        self._visible_text = ""
        self._tail_at_bottom = True
        self._typing_index = 0
        self._last_position = None
        self._font = QFont("Noto Sans", 10, QFont.Weight.DemiBold)

        self._typing_timer = QTimer(self)
        self._typing_timer.setInterval(28)
        self._typing_timer.timeout.connect(self._type_next_character)
        self._dismiss_timer = QTimer(self)
        self._dismiss_timer.setSingleShot(True)
        self._dismiss_timer.timeout.connect(self.hide)
        self.hide()

    def show_reaction(self, text):
        self._full_text = str(text).strip()
        if not self._full_text:
            return
        self._visible_text = ""
        self._typing_index = 0
        self._dismiss_timer.stop()
        self._typing_timer.stop()
        self._resize_for_text()
        self.update()
        self.show()
        self.raise_()
        self._typing_timer.start()

    def _resize_for_text(self):
        metrics = QFontMetrics(self._font)
        text_rect = metrics.boundingRect(
            QRect(0, 0, self.WIDTH - 38, 300),
            Qt.TextFlag.TextWordWrap,
            self._full_text,
        )
        content_height = max(metrics.height() + 4, text_rect.height())
        self.setFixedSize(self.WIDTH, max(68, content_height + 38 + self.TAIL_HEIGHT))

    def _type_next_character(self):
        if self._typing_index >= len(self._full_text):
            self._typing_timer.stop()
            self._dismiss_timer.start(3600)
            return
        self._typing_index += 1
        self._visible_text = self._full_text[:self._typing_index]
        self.update()
        if self._typing_index >= len(self._full_text):
            self._typing_timer.stop()
            self._dismiss_timer.start(3600)

    def follow_pet(self, pet):
        """Keep the bubble centered above the pet, or below it near the top edge."""
        if not self.isVisible():
            return

        pet_top_left = pet.mapToGlobal(QPoint(0, 0))
        pet_rect = QRect(pet_top_left, pet.size())
        center = pet_rect.center()
        screen = QGuiApplication.screenAt(center) or QGuiApplication.primaryScreen()
        if screen is None:
            return
        area = screen.availableGeometry()

        x = pet_rect.center().x() - self.width() // 2
        x = max(area.left() + 6, min(x, area.right() - self.width() - 5))

        above_y = pet_rect.top() - self.height() - self.TOP_GAP
        self._tail_at_bottom = above_y >= area.top() + 5
        if self._tail_at_bottom:
            y = above_y
        else:
            y = pet_rect.bottom() + self.TOP_GAP
        y = max(area.top() + 5, min(y, area.bottom() - self.height() - 5))

        position = QPoint(x, y)
        if position != self._last_position:
            self.move(position)
            self._last_position = position
            self.update()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        tail = self.TAIL_HEIGHT
        if self._tail_at_bottom:
            body = QRect(2, 2, self.width() - 4, self.height() - tail - 4)
            tail_y = body.bottom()
            points = [QPoint(self.width() // 2 - 11, tail_y - 1),
                      QPoint(self.width() // 2 + 11, tail_y - 1),
                      QPoint(self.width() // 2 + 2, self.height() - 2)]
        else:
            body = QRect(2, tail + 2, self.width() - 4, self.height() - tail - 4)
            points = [QPoint(self.width() // 2 - 11, body.top() + 1),
                      QPoint(self.width() // 2 + 11, body.top() + 1),
                      QPoint(self.width() // 2 + 2, 2)]

        path = QPainterPath()
        path.addRoundedRect(body, 15, 15)
        path.moveTo(points[0])
        path.lineTo(points[2])
        path.lineTo(points[1])
        path.closeSubpath()

        painter.setPen(QPen(QColor("#000000"), 2))
        painter.setBrush(QColor("#FFFFFF"))
        painter.drawPath(path)

        text_area = body.adjusted(17, 10, -17, -8)
        painter.setFont(self._font)
        painter.setPen(QColor("#000000"))
        painter.drawText(text_area, Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap,
                         self._visible_text)
        painter.end()
