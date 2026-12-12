"""Embedded font for project names on labels."""

from pathlib import Path

from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont

PROJECT_LABEL_FONT = "PrintOpsProjectLabelSans"
_FONT_PATH = Path(__file__).resolve().parent.parent / "resources" / "fonts" / "LiberationSans-Bold.ttf"
_font = TTFont(PROJECT_LABEL_FONT, str(_FONT_PATH))
pdfmetrics.registerFont(_font)
_SUPPORTED_CHARACTERS = frozenset(_font.face.charWidths or ())


def supports_project_label_name(name: str) -> bool:
    return all(char.isspace() or ord(char) in _SUPPORTED_CHARACTERS for char in name)
