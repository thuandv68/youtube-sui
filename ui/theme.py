"""Theme giao diện tối theo phong cách TOOL TTS."""

APP_STYLE_SHEET = """
QMainWindow, QWidget {
    background: #0e1624;
    color: #d6deee;
    font-family: "Segoe UI", "Roboto", Arial;
    font-size: 13px;
}
QLabel {
    background: transparent;
}
QFrame#Header, QFrame#Footer {
    background: #101827;
}
QFrame#SidePanel {
    background: #111a2a;
}
QGroupBox {
    background: #162235;
    border: 1px solid #27364d;
    border-radius: 10px;
    margin-top: 18px;
    padding: 14px 10px 10px 10px;
    font-weight: 700;
    color: #8b5cf6;
}
QGroupBox::title {
    subcontrol-origin: margin;
    left: 12px;
    padding: 0 5px;
}
QLineEdit, QComboBox, QSpinBox, QPlainTextEdit {
    background: #0f1726;
    border: 1px solid #34445e;
    border-radius: 6px;
    color: #d6deee;
    padding: 7px;
}
QPushButton {
    background: #1d2a3d;
    border: 1px solid #34445e;
    border-radius: 7px;
    color: #f7f9ff;
    padding: 8px 12px;
    font-weight: 600;
}
QPushButton:hover {
    background: #26364e;
}
QPushButton#PrimaryButton {
    background: #6d42e8;
    border: 1px solid #7c3aed;
}
QPushButton#PrimaryButton:hover {
    background: #7c3aed;
}
QPushButton#DangerButton {
    background: #dc2626;
    border: 1px solid #ef4444;
}
QPushButton#DangerButton:hover {
    background: #ef4444;
}
QPushButton:disabled {
    background: #243044;
    color: #6f7c91;
}
QTableWidget {
    background: #0f1726;
    alternate-background-color: #121d2e;
    border: 1px solid #27364d;
    border-radius: 8px;
    gridline-color: #27364d;
}
QHeaderView::section {
    background: #162235;
    color: #aab5c5;
    border: 0;
    border-right: 1px solid #27364d;
    padding: 8px;
    font-weight: 700;
}
QTextEdit {
    background: #0f1726;
    border: 1px solid #27364d;
    border-radius: 8px;
    color: #d6deee;
}
QProgressBar {
    background: #253146;
    border: 0;
    border-radius: 5px;
    height: 10px;
    text-align: center;
}
QProgressBar::chunk {
    background: #6d42e8;
    border-radius: 5px;
}
QScrollArea {
    border: 0;
}
QSplitter::handle {
    background: #27364d;
}
"""

MUTED_LABEL_STYLE = "background: transparent; color:#9aa7bd; line-height: 145%;"
SECTION_TITLE_STYLE = "background: transparent; color:#8b5cf6; font-size:15px; font-weight:800;"
