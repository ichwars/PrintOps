"""Embedded text and wrapping for names printed on project labels."""

from collections.abc import Iterator
from functools import cache
from itertools import groupby
from pathlib import Path
from unicodedata import category, east_asian_width

from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas

PROJECT_LABEL_FONT = "PrintOpsProjectLabelSans"
_FONT_DIR = Path(__file__).resolve().parent.parent / "resources" / "fonts"
_FALLBACK_FONTS = (
    ("PrintOpsProjectLabelCJK", "DroidSansFallbackFull.ttf"),
    ("PrintOpsProjectLabelHangul", "NotoSansKR-Hangul.ttf"),
)
_base_font = TTFont(PROJECT_LABEL_FONT, str(_FONT_DIR / "LiberationSans-Bold.ttf"))
pdfmetrics.registerFont(_base_font)
_BASE_CHARACTERS = frozenset(_base_font.face.charWidths or ())


@cache
def _fallback_characters(name: str, filename: str) -> frozenset[int]:
    font = TTFont(name, str(_FONT_DIR / filename))
    pdfmetrics.registerFont(font)
    return frozenset(font.face.charWidths or ())


def _font_for(character: str) -> str | None:
    codepoint = ord(character)
    if character.isspace() or codepoint in _BASE_CHARACTERS:
        return PROJECT_LABEL_FONT
    for name, filename in _FALLBACK_FONTS:
        if codepoint in _fallback_characters(name, filename):
            return name
    return None


def supports_project_label_name(name: str) -> bool:
    return all(_font_for(character) is not None for character in name)


def _font_runs(text: str) -> Iterator[tuple[str, str]]:
    for font, characters in groupby(text, key=_font_for):
        if font is None:
            raise ValueError("The project label fonts do not support all characters in this project name")
        yield font, "".join(characters)


def _width(text: str, size: float) -> float:
    return sum(pdfmetrics.stringWidth(run, font, size) for font, run in _font_runs(text))


def _fit(text: str, size: float, width: float) -> str:
    if _width(text, size) <= width:
        return text
    while text and _width(text + "…", size) > width:
        text = text[:-1]
    return text.rstrip() + "…"


def _wide_letter(character: str) -> bool:
    return category(character).startswith("L") and east_asian_width(character) in {"W", "F"}


def _break_positions(text: str) -> Iterator[int]:
    for index in range(1, len(text)):
        previous, following = text[index - 1], text[index]
        if previous == " " or (
            (_wide_letter(previous) or _wide_letter(following))
            and following != " "
            and category(previous) not in {"Ps", "Pi"}
            and category(following) not in {"Pe", "Pf", "Po", "Mn", "Mc"}
        ):
            yield index
    yield len(text)


def wrap_project_label_name(name: str, size: float, width: float, line_count: int) -> list[str]:
    remaining = " ".join(name.split())
    lines = []
    for line_index in range(line_count):
        if not remaining:
            break
        if line_index == line_count - 1:
            lines.append(_fit(remaining, size, width))
            break

        end = 0
        for candidate in _break_positions(remaining):
            if _width(remaining[:candidate].rstrip(), size) > width:
                end = end or candidate
                break
            end = candidate
        lines.append(_fit(remaining[:end].rstrip(), size, width))
        remaining = remaining[end:].lstrip()
    return lines


def draw_project_label_name(canvas: Canvas, x: float, y: float, name: str, size: float) -> None:
    line = canvas.beginText(x, y)
    for font, text in _font_runs(name):
        line.setFont(font, size)
        line.textOut(text)
    canvas.drawText(line)
