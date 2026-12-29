"""Content minima in Qt logical pixels, with scrolling on constrained axes."""
from PySide6.QtCore import QObject, QSize, QTimer
from PySide6.QtWidgets import QStyle


class WindowFit(QObject):
    """Follow the screen of a top-level window, including changes to panel space."""

    def __init__(self, window, measure, *, fixed=False):
        super().__init__(window)
        self.window = window
        self.measure = measure
        self.fixed = fixed
        self.screen = None
        self.refresh = QTimer(self, singleShot=True)
        self.refresh.timeout.connect(self.fit)

    def shown(self):
        handle = self.window.windowHandle()
        if self.screen is None:
            handle.screenChanged.connect(self.follow)
        self.follow(handle.screen())

    def follow(self, screen):
        if screen is None:
            return
        if screen != self.screen:
            if self.screen:
                self.screen.availableGeometryChanged.disconnect(self.schedule)
                self.screen.logicalDotsPerInchChanged.disconnect(self.schedule)
            self.screen = screen
            screen.availableGeometryChanged.connect(self.schedule)
            screen.logicalDotsPerInchChanged.connect(self.schedule)
        self.schedule()

    def schedule(self):
        # Let the platform update frame margins and Qt finish layout first.
        self.refresh.start(0)

    def fit(self):
        w = self.window
        if not w.isVisible():
            return
        frame = w.frameGeometry()
        available = w.screen().availableGeometry()
        self.apply(available, frame.size() - w.size())

    def apply(self, available, decorations):
        w = self.window
        limit = available.size() - decorations
        wanted = self.measure()
        extent = w.style().pixelMetric(QStyle.PM_ScrollBarExtent)
        # Reserve the other axis's scrollbar only when it will be needed.
        if wanted.width() > limit.width():
            wanted += QSize(0, extent)
        if wanted.height() > limit.height():
            wanted += QSize(extent, 0)
        if self.fixed:
            w.setFixedSize(wanted.boundedTo(limit))
        else:
            floor = w.minimumSizeHint()
            w.setMinimumSize(wanted.width() if wanted.width() <= limit.width() else floor.width(),
                             wanted.height() if wanted.height() <= limit.height() else floor.height())
            if w.isMaximized() or w.isFullScreen():
                return
            w.resize(w.size().boundedTo(limit))
        frame = w.frameGeometry()
        x = max(available.left(), min(frame.left(), available.right() + 1 - frame.width()))
        y = max(available.top(), min(frame.top(), available.bottom() + 1 - frame.height()))
        if (x, y) != (frame.left(), frame.top()):
            w.move(x, y)
