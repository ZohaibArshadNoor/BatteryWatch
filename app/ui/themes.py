"""Dark and light Qt stylesheets and color tokens for BatteryWatch."""

from __future__ import annotations

DARK_PALETTE = {
    "bg": "#0f131a",
    "surface": "#181e29",
    "border": "#2a3344",
    "text": "#e5e9f0",
    "muted": "#9aa4b2",
    "anomaly": "#ef4444",
    "normal": "#22c55e",
    "increase": "#38bdf8",
    "accent": "#3b82f6",
}

LIGHT_PALETTE = {
    "bg": "#f3f5f8",
    "surface": "#ffffff",
    "border": "#d0d7e2",
    "text": "#111827",
    "muted": "#4b5563",
    "anomaly": "#dc2626",
    "normal": "#16a34a",
    "increase": "#0284c7",
    "accent": "#2563eb",
}


def build_stylesheet(dark: bool) -> str:
    p = DARK_PALETTE if dark else LIGHT_PALETTE
    return f"""
    QMainWindow, QWidget {{
        background-color: {p['bg']};
        color: {p['text']};
        font-family: "Segoe UI", Arial, sans-serif;
        font-size: 12px;
    }}
    QFrame#Card {{
        background-color: {p['surface']};
        border: 1px solid {p['border']};
        border-radius: 8px;
        padding: 8px;
    }}
    QLabel#MutedLabel {{
        color: {p['muted']};
        font-size: 11px;
    }}
    QLabel#BigValueLabel {{
        font-size: 24px;
        font-weight: 700;
    }}
    QLabel#CardValueLabel {{
        font-size: 16px;
        font-weight: 600;
    }}
    QPushButton {{
        background-color: {p['surface']};
        border: 1px solid {p['border']};
        border-radius: 5px;
        padding: 5px 12px;
    }}
    QPushButton:hover {{
        border-color: {p['accent']};
    }}
    QLineEdit, QComboBox, QDateEdit, QSpinBox {{
        background-color: {p['surface']};
        border: 1px solid {p['border']};
        border-radius: 4px;
        padding: 4px 8px;
    }}
    QTableWidget {{
        background-color: {p['surface']};
        alternate-background-color: {p['bg']};
        border: 1px solid {p['border']};
        gridline-color: {p['border']};
    }}
    QHeaderView::section {{
        background-color: {p['surface']};
        color: {p['text']};
        border: 1px solid {p['border']};
        padding: 5px;
        font-weight: 600;
    }}
    QTabWidget::pane {{
        border: 1px solid {p['border']};
        border-radius: 4px;
    }}
    QTabBar::tab {{
        background-color: {p['surface']};
        border: 1px solid {p['border']};
        padding: 6px 14px;
        margin-right: 2px;
    }}
    QTabBar::tab:selected {{
        border-bottom: 2px solid {p['accent']};
        font-weight: 600;
    }}
    """
