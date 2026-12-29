"""Shared desktop colors and metrics. Install STYLE once on the editor window."""

# Surfaces, text and interaction states
BACKGROUND = "#14191d"
PANEL = "#22292e"
INSET_BG = "#182025"
CONTROL = "#303a41"
INPUT_BG = "#161c20"
INPUT_TEXT = "#edf5f5"
INPUT_BORDER = "#50616a"
POPUP = "#263036"
BORDER = "#384249"
CONTROL_BORDER = "#4c5961"
GRID = "#677279"
TEXT = "#e3e8ea"
BRIGHT = "#edf1ee"
SECONDARY = "#aab6bc"
READ_ONLY = "#afbcc1"
PRIMARY = "#81dfc5"
ON_PRIMARY = "#112820"
ACCENT = "#8ac1ec"
SELECTION = "#89aff5"
HOVER = "#93b1ba"
PRESSED = "#42535c"
FOCUS = "#a8e5ff"
DISABLED = "#bac3c7"
DISABLED_BG = "#272e32"
ENABLED_BG = "#24513f"
ENABLED_TEXT = "#effff3"
BYPASSED_BG = "#443a36"
BYPASSED_TEXT = "#ffe9da"
WARNING = "#ffe0a3"
WARNING_BG = "#443626"
ERROR = "#f48680"

# Playback, trainer and custom painting
STOP = "#ffae84"
ON_STOP = "#321d16"
TRANSPORT_DISABLED = "#344249"
MODE = "#81d8c5"
TRAINER_BG = "#20292e"
TRAINER_BORDER = "#3c5156"
TRAINER_TITLE = "#9fe4d3"
VOLUME = "#80dfc5"
DIAL_DISABLED = "#697981"
DIAL_TRACK = "#445159"
DIAL_RIM = "#57636b"
PITCH_LABEL = "#bcc8cd"
PITCH_TRACE = "#b3e3c5"
PITCH_AUDIO = "#58dce9"
PITCH_NATIVE = "#ffa65b"
PITCH_ZERO = "#74888c"

# User-confirmed Editor order. These UI shades are not LED measurements.
PRESET_COLORS = (
    "#51c86c", "#ff9d35", "#ff5353", "#528cf5", "#49d9df", "#ab68e5", "#ef87bd",
)
PRESET_INK = "#0c1013"
PRESET_SIZE = 34

# Guitar strip order, captions and individual accents
STRIPS = (
    ("gate","GATE","#bbca65"), ("efx","EFX","#f1a563"), ("amp","AMP","#f48680"),
    ("ir","IR","#66cbd6"), ("mod","MOD","#89aff5"), ("delay","DLY","#61c7ab"),
    ("reverb","RVB","#c59aea"),
)

# Logical pixels
BODY_SIZE = 14
TITLE_SIZE = 24
SECTION_SIZE = 22
ACTION_SIZE = 16
READING_SIZE = 18
TEMPO_SIZE = 25
TRAINING_SIZE = 23
COUNT_SIZE = 30
NOTE_SIZE = 48
PADDING = 6
INSET = 8
SECTION_GAP = 14
RADIUS = 4
PANEL_RADIUS = 6

STYLE = f"""
QMainWindow, QWidget#root, QWidget#rack, QScrollArea {{background:{BACKGROUND};color:{BRIGHT}}}
QWidget {{color:{TEXT};font-size:{BODY_SIZE}px}}
QDialog, QMenuBar, QMenu {{background:{PANEL};color:{TEXT}}}
QFrame#strip {{background:{PANEL};border:1px solid {BORDER};border-radius:{PANEL_RADIUS}px}}
QLabel#title {{font-size:{TITLE_SIZE}px;font-weight:700}}
QLabel#device, QLabel#meta {{color:{SECONDARY}}}
QFileDialog QListView, QFileDialog QTreeView {{
    background:{INSET_BG};color:{TEXT};alternate-background-color:{PANEL};
    selection-background-color:{SELECTION};selection-color:{BACKGROUND}
}}
QDialog#saveSettings QGroupBox {{
    border:1px solid {CONTROL_BORDER};border-radius:{RADIUS}px;margin-top:10px;padding-top:10px
}}
QDialog#saveSettings QGroupBox::title {{
    subcontrol-origin:margin;left:10px;padding:0 4px;color:{PRIMARY}
}}
QLabel#saveWarning {{color:{WARNING}}}
QDialog#saveSettings QRadioButton::indicator {{
    width:12px;height:12px;border:2px solid {GRID};border-radius:8px;background:{INPUT_BG}
}}
QDialog#saveSettings QRadioButton::indicator:checked {{background:{PRIMARY};border-color:{PRIMARY}}}
QDialog#saveSettings QRadioButton:focus {{color:{FOCUS}}}
QLabel#unsaved {{color:{WARNING};font-weight:600}}
QPushButton#saveDetails {{
    color:{ACCENT};background:transparent;border:1px solid transparent;padding:2px 5px;
    text-decoration:underline
}}
QPushButton#saveDetails:hover, QPushButton#saveDetails:focus {{border-color:{FOCUS}}}
QLabel#block {{font-size:{SECTION_SIZE}px;font-weight:700}}
QLabel#caption {{color:{SECONDARY};font-weight:600}}
QLabel#reading {{font-size:{READING_SIZE}px;font-weight:600}}

QPushButton, QComboBox, QToolButton {{
    background:{CONTROL};color:{TEXT};border:1px solid {CONTROL_BORDER};
    border-radius:{RADIUS}px;padding:{PADDING}px
}}
QToolButton {{color:{BRIGHT};padding:3px}}
QToolButton::menu-indicator {{image:none}}
QPushButton:checked, QToolButton:checked {{background:#c3dace;color:#19261e;font-weight:bold}}
QPushButton[blockState="on"] {{background:{ENABLED_BG};color:{ENABLED_TEXT};font-weight:bold}}
QPushButton[blockState="off"] {{background:{BYPASSED_BG};color:{BYPASSED_TEXT}}}
QPushButton:pressed, QToolButton:pressed, QComboBox:on {{background:{PRESSED};color:{BRIGHT}}}
QComboBox QAbstractItemView {{
    background:{POPUP};color:{BRIGHT};selection-background-color:{SELECTION};selection-color:{BACKGROUND}
}}
QComboBox QAbstractItemView::item:disabled {{background:{DISABLED_BG};color:{DISABLED}}}

QLineEdit, QAbstractSpinBox, QPlainTextEdit {{
    background:{INSET_BG};color:{BRIGHT};border:1px solid {CONTROL_BORDER};
    selection-background-color:{SELECTION};selection-color:{BACKGROUND};padding:{PADDING}px
}}
QLineEdit {{background:{INPUT_BG};color:{INPUT_TEXT};border-color:{INPUT_BORDER};border-radius:5px;padding:4px}}
QAbstractSpinBox {{color:#f4f7f8;border-color:#819098;border-radius:{RADIUS}px;padding:5px}}
QAbstractSpinBox QLineEdit {{background:transparent;border:none;padding:0}}
QAbstractSpinBox QLineEdit:disabled {{color:{DISABLED}}}
QPushButton:hover, QToolButton:hover, QComboBox:hover, QLineEdit:hover, QAbstractSpinBox:hover {{
    border-color:{HOVER}
}}
QPushButton:focus, QComboBox:focus, QAbstractSpinBox:focus {{border:2px solid {FOCUS}}}
QToolButton:focus, QLineEdit:focus, QPlainTextEdit:focus {{border-color:{FOCUS}}}
QPushButton:disabled, QToolButton:disabled, QComboBox:disabled, QAbstractSpinBox:disabled,
QPlainTextEdit:disabled {{color:{DISABLED};background:{DISABLED_BG};border-color:{GRID}}}
QLineEdit:disabled {{color:{DISABLED}}}

QCheckBox {{color:#eff4f5;spacing:7px;border:1px solid transparent;padding:2px}}
QCheckBox:hover {{background:#34434a}}
QCheckBox:focus {{border-color:{FOCUS}}}
QCheckBox:disabled {{color:{DISABLED}}}
QCheckBox::indicator {{width:16px;height:16px;border:2px solid #b9c7ce;background:#192227;border-radius:3px}}
QCheckBox::indicator:checked {{background:#b3e8ca;border:4px double #274837}}
QCheckBox::indicator:indeterminate {{background:#caa368;border:4px double #493922}}
QCheckBox::indicator:disabled {{border-color:#869197}}
QCheckBox::indicator:checked:disabled {{background:#a2b8ab}}
QCheckBox::indicator:hover {{border-color:#ecfaff}}
QSlider::groove:horizontal {{height:5px;background:#475259;border-radius:2px}}
QSlider::handle:horizontal {{width:12px;background:#e8edec;margin:-5px 0;border-radius:{RADIUS}px}}
QSlider::handle:horizontal:hover, QSlider::handle:horizontal:focus {{background:{FOCUS}}}
QSlider::handle:horizontal:pressed {{background:{PRIMARY}}}
QSlider::handle:horizontal:disabled {{background:{SECONDARY}}}
QProgressBar {{
    border:none;background:#425259;color:{BRIGHT};border-radius:{RADIUS}px;
    selection-background-color:{PRIMARY};selection-color:{ON_PRIMARY}
}}
QProgressBar::chunk {{background:{PRIMARY};border-radius:{RADIUS}px}}
QProgressBar::chunk:disabled {{background:{DISABLED}}}

QTableWidget {{
    background:{INSET_BG};color:{TEXT};gridline-color:{GRID};
    selection-background-color:{SELECTION};selection-color:{BACKGROUND};
    border:2px solid {CONTROL_BORDER}
}}
QTableWidget:focus {{border-color:{FOCUS}}}
QTableWidget:disabled {{
    background:{PANEL};color:{DISABLED};
    selection-background-color:{HOVER};selection-color:{BACKGROUND}
}}
QHeaderView, QHeaderView::section, QTableCornerButton::section {{
    background:{CONTROL};color:{BRIGHT};border:none;
    border-right:1px solid {GRID};border-bottom:1px solid {GRID}
}}
QHeaderView::section {{padding:4px}}
QHeaderView::section:disabled {{color:{DISABLED}}}
QAbstractScrollArea::corner, QScrollBar::add-page, QScrollBar::sub-page {{background:{BACKGROUND}}}
QScrollBar {{background:{GRID};color:{BRIGHT}}}
QScrollBar:hover {{background:{HOVER};color:{BACKGROUND}}}
QScrollBar:disabled {{background:{CONTROL};color:{DISABLED}}}

QMenuBar::item:selected, QMenu::item:selected {{background:{PRESSED};color:{BRIGHT}}}
QMenuBar::item:pressed {{background:{CONTROL};color:{BRIGHT}}}
QMenu::item:disabled, QMenuBar::item:disabled {{color:{DISABLED};background:{PANEL}}}
QToolTip {{background:{CONTROL};color:{BRIGHT};border:1px solid {HOVER};padding:4px}}
QStatusBar {{background:#20272b;color:#bfc9cd}}
QWidget#rack QComboBox {{padding:5px 3px}}
QWidget#rack QComboBox:focus {{padding:4px 2px}}
QWidget#rack QComboBox::drop-down {{width:18px}}
QLabel#patchTitle {{color:{PRIMARY};font-size:{READING_SIZE}px;font-weight:700}}
QSlider[keyboardFocus="true"]:focus {{border:1px solid {FOCUS};border-radius:{RADIUS}px}}
QSlider[keyboardFocus="false"]::handle:horizontal:focus {{background:{BRIGHT}}}
QCheckBox[keyboardFocus="false"]:focus {{border-color:transparent}}
QPushButton[keyboardFocus="false"]:focus, QToolButton[keyboardFocus="false"]:focus,
QWidget#rack QComboBox[keyboardFocus="false"]:focus {{border:1px solid {CONTROL_BORDER}}}
QWidget#rack QComboBox[keyboardFocus="false"]:focus {{padding:5px 3px}}
"""
