"""Read product-style Spoolman names without changing stored names."""

import re

from backend.app.utils.filament_finish import KNOWN_FINISHES, finishes

_NAME_SEPARATORS = "-–—,/|()[]:;"
_FINISH = re.compile(
    r"(?<![\w-])(?:"
    + "|".join(
        r"[\s-]+".join(re.escape(word) for word in phrase.split())
        for phrase in sorted(KNOWN_FINISHES, key=len, reverse=True)
    )
    + r")(?:\+)?(?![\w-])",
    flags=re.IGNORECASE,
)


def split_spoolman_filament_name(material: str | None, name: str | None) -> tuple[str | None, str | None]:
    """Return a known finish and colour, or retain an unrecognised legacy subtype."""
    mat = (material or "").strip()
    text = (name or "").strip()
    match = re.search(rf"(?<![\w-]){re.escape(mat)}(?![\w-])", text, re.IGNORECASE) if mat else None
    rest = text if match is None else f"{text[: match.start()]} {text[match.end() :]}".strip()
    found_finishes = _FINISH.findall(rest)
    if found_finishes or (match and finishes(mat)):
        color = " ".join(
            value
            for token in _FINISH.sub(" ", rest).split()
            if (value := token.strip(_NAME_SEPARATORS)) and any(char.isalnum() for char in value)
        )
        return " ".join(found_finishes) or None, color or None
    return (rest if match and match.start() == 0 else text) or None, None
