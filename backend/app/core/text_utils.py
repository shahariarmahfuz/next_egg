import unicodedata
from typing import Optional

_BN_DIGITS = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")
_ZW_CHARS = ("\u200b", "\u200c", "\u200d", "\ufeff")


def normalize_bengali_digits(value: str) -> str:
    """Convert Bengali digits (০-৯) to ASCII digits (0-9)."""
    if not value:
        return ""
    return value.translate(_BN_DIGITS)


def normalize_bengali_text(value: Optional[str]) -> str:
    """Apply Unicode NFC normalization, remove zero-width chars, and collapse whitespace."""
    if not value:
        return ""
    text = unicodedata.normalize("NFC", str(value))
    for ch in _ZW_CHARS:
        text = text.replace(ch, "")
    return " ".join(text.split()).strip()


def strip_bengali_diacritics_for_fuzzy(value: Optional[str]) -> str:
    """
    Normalize Bengali/English text for secondary fuzzy matching when exact/ILIKE fails:
    - NFC normalization (e.g. ড+় -> ড়)
    - Convert Bengali digits to ASCII
    - Remove chandrabindu (ঁ, \u0981) so 'হাস' matches 'হাঁস'
    - Lowercase and collapse spaces
    """
    text = normalize_bengali_text(value)
    if not text:
        return ""
    text = normalize_bengali_digits(text)
    text = text.replace("\u0981", "")
    return " ".join(text.lower().split()).strip()
