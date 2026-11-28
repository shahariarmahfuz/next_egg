import copy
import unicodedata
import zoneinfo
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Dict, Optional, Tuple, Union

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.datetime_utils import get_business_tz, normalize_date_range
from app.exceptions.custom import BadRequestException
from app.services.setting_service import setting_service

_BN_DIGITS = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")
_ZW_CHARS = ("\u200b", "\u200c", "\u200d", "\ufeff")

_TODAY_TOKENS = {"today", "আজ", "আজকে", "আজকের", "aj", "ajke"}
_YESTERDAY_TOKENS = {"yesterday", "গতকাল", "গতকালকে", "গতকালকের", "কাল", "gotokal"}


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


def format_clean_amount(value: float) -> str:
    """Format currency amounts cleanly without '.00' when whole (e.g. 5000 vs 5000.50)."""
    rounded = round(float(value), 2)
    if abs(rounded - int(round(rounded))) < 1e-6:
        return str(int(round(rounded)))
    return f"{rounded:.2f}"


def parse_flexible_date(
    value: Optional[Union[str, date, datetime]],
    tz: zoneinfo.ZoneInfo,
) -> Optional[date]:
    """
    Parse date inputs supporting 'today', 'yesterday', Bengali terms ('আজ', 'গতকাল'),
    Bengali digits ('২০২৬-১১-২৮'), 'YYYY-MM-DD', and ISO 8601 timestamps.
    """
    if value is None:
        return None
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return value.date()
        return value.astimezone(tz).date()
    if isinstance(value, date):
        return value

    raw = normalize_bengali_digits(normalize_bengali_text(str(value)))
    if not raw:
        return None

    low = raw.lower()
    now_d = datetime.now(tz).date()
    if low in _TODAY_TOKENS:
        return now_d
    if low in _YESTERDAY_TOKENS:
        return now_d - timedelta(days=1)

    if len(raw) == 10 and raw[4] == "-" and raw[7] == "-":
        try:
            return date.fromisoformat(raw)
        except ValueError as exc:
            raise BadRequestException(
                f"Invalid date '{value}'. Expected 'today', 'yesterday', or 'YYYY-MM-DD'."
            ) from exc

    # Try full ISO timestamp / date prefix
    try:
        iso_cand = raw.replace("Z", "+00:00")
        parsed_dt = datetime.fromisoformat(iso_cand)
        if parsed_dt.tzinfo is not None:
            return parsed_dt.astimezone(tz).date()
        return parsed_dt.date()
    except ValueError:
        pass

    date_part = raw.split("T")[0].split(" ")[0]
    try:
        return date.fromisoformat(date_part)
    except ValueError as exc:
        raise BadRequestException(
            f"Invalid date '{value}'. Expected 'today', 'yesterday', or 'YYYY-MM-DD'."
        ) from exc


async def get_business_timezone(db: AsyncSession) -> Tuple[str, zoneinfo.ZoneInfo]:
    settings = await setting_service.get_business_settings(db)
    tz_str = settings.timezone or "Asia/Dhaka"
    tz = get_business_tz(tz_str)
    return str(tz), tz


async def resolve_date_bounds_utc(
    db: AsyncSession,
    *,
    date_str: Optional[str] = None,
    start_date: Optional[datetime] = None,
    end_date: Optional[datetime] = None,
    default_to_today: bool = False,
) -> Tuple[Optional[str], Optional[datetime], Optional[datetime], zoneinfo.ZoneInfo]:
    """
    Resolve either a flexible single-day `date_str` ('today', 'yesterday', 'YYYY-MM-DD')
    or an optional `(start_date, end_date)` range into exact UTC bounds in the business timezone.
    Returns `(target_date_str, start_utc, end_utc, tz)`.
    """
    tz_str, tz = await get_business_timezone(db)

    if date_str is not None and normalize_bengali_text(date_str):
        d = parse_flexible_date(date_str, tz)
        assert d is not None
        start_local = datetime.combine(d, time.min).replace(tzinfo=tz)
        end_local = datetime.combine(d, time.max).replace(tzinfo=tz)
        return d.strftime("%Y-%m-%d"), start_local.astimezone(timezone.utc), end_local.astimezone(timezone.utc), tz

    if start_date is None and end_date is None:
        if default_to_today:
            today_d = datetime.now(tz).date()
            start_local = datetime.combine(today_d, time.min).replace(tzinfo=tz)
            end_local = datetime.combine(today_d, time.max).replace(tzinfo=tz)
            return today_d.strftime("%Y-%m-%d"), start_local.astimezone(timezone.utc), end_local.astimezone(timezone.utc), tz
        return None, None, None, tz

    s_utc, e_utc = normalize_date_range(start_date, end_date, tz_str=tz_str, default_to_today=False)
    label = None
    if s_utc and e_utc:
        s_d = s_utc.astimezone(tz).date()
        e_d = e_utc.astimezone(tz).date()
        label = s_d.strftime("%Y-%m-%d") if s_d == e_d else f"{s_d.strftime('%Y-%m-%d')} to {e_d.strftime('%Y-%m-%d')}"
    elif s_utc:
        label = s_utc.astimezone(tz).date().strftime("%Y-%m-%d")
    elif e_utc:
        label = e_utc.astimezone(tz).date().strftime("%Y-%m-%d")
    return label, s_utc, e_utc, tz


async def resolve_tx_datetime(
    db: AsyncSession,
    *,
    date_str: Optional[str] = None,
    explicit_dt: Optional[datetime] = None,
) -> Tuple[str, datetime]:
    """
    Resolve transaction date string (YYYY-MM-DD) and UTC timestamp in business timezone.
    If date_str refers to today in business TZ, preserves current wall-clock time;
    if it refers to another day, uses noon (12:00:00) in business TZ so day bounds stay unambiguous.
    """
    _, tz = await get_business_timezone(db)

    if explicit_dt is not None:
        if explicit_dt.tzinfo is None:
            dt_tz = explicit_dt.replace(tzinfo=tz)
        else:
            dt_tz = explicit_dt.astimezone(tz)
        return dt_tz.strftime("%Y-%m-%d"), dt_tz.astimezone(timezone.utc)

    now_tz = datetime.now(tz)
    if date_str is not None and normalize_bengali_text(date_str):
        d = parse_flexible_date(date_str, tz)
        assert d is not None
        if d == now_tz.date():
            return d.strftime("%Y-%m-%d"), now_tz.astimezone(timezone.utc)
        dt_tz = datetime(d.year, d.month, d.day, 12, 0, 0, tzinfo=tz)
        return d.strftime("%Y-%m-%d"), dt_tz.astimezone(timezone.utc)

    return now_tz.strftime("%Y-%m-%d"), now_tz.astimezone(timezone.utc)


def normalize_payment_method(raw: Optional[str], *, expense_style: bool = False) -> str:
    """Map Bengali/Banglish payment aliases to canonical backend payment_method strings."""
    cleaned = normalize_bengali_text(raw)
    if not cleaned:
        return "Cash" if expense_style else "cash"

    low = cleaned.lower()
    if low in {"cash", "নগদ", "ক্যাশ", "ক্যাশে", "নগদে"}:
        return "Cash" if expense_style else "cash"
    if low in {
        "mobile_wallet",
        "mobile wallet",
        "bkash",
        "বিকাশ",
        "nagad",
        "নগদ অ্যাপ",
        "rocket",
        "রকেট",
        "upay",
        "উপায়",
        "উপায়",
    }:
        return "Mobile Wallet" if expense_style else "mobile_wallet"
    if low in {"bank", "bank_transfer", "bank transfer", "ব্যাংক", "ব্যাংক ট্রান্সফার"}:
        return "Bank Transfer" if expense_style else "bank_transfer"
    if low in {"cheque", "check", "চেক"}:
        return "Cheque" if expense_style else "cheque"
    if low in {"card", "কার্ড"}:
        return "Card" if expense_style else "card"
    return cleaned


def _simplify_schema_node(node: Any, defs: Dict[str, Any], stack: Tuple[str, ...] = ()) -> Any:
    if isinstance(node, list):
        return [_simplify_schema_node(item, defs, stack) for item in node]
    if not isinstance(node, dict):
        return node

    out: Dict[str, Any] = {}

    # Inline $ref when available and non-cyclic so small LLMs don't need cross-referencing
    if "$ref" in node and isinstance(node["$ref"], str):
        ref_name = node["$ref"].rsplit("/", 1)[-1]
        if ref_name in defs and ref_name not in stack:
            resolved = _simplify_schema_node(defs[ref_name], defs, stack + (ref_name,))
            if isinstance(resolved, dict):
                merged = dict(resolved)
                for k, v in node.items():
                    if k not in {"$ref", "title"} and not (k == "default" and v is None):
                        merged[k] = _simplify_schema_node(v, defs, stack)
                return merged

    # Collapse Pydantic v2 Optional[T] => anyOf: [T, {"type": "null"}]
    if "anyOf" in node and isinstance(node["anyOf"], list):
        non_null = [
            branch
            for branch in node["anyOf"]
            if not (isinstance(branch, dict) and branch.get("type") == "null" and len(branch) <= 2)
        ]
        if len(non_null) == 1:
            collapsed = _simplify_schema_node(non_null[0], defs, stack)
            if isinstance(collapsed, dict):
                merged = dict(collapsed)
                for k, v in node.items():
                    if k in {"anyOf", "title"} or (k == "default" and v is None):
                        continue
                    merged[k] = _simplify_schema_node(v, defs, stack)
                return merged

    for k, v in node.items():
        if k in {"title", "$defs"}:
            continue
        if k == "default" and v is None:
            continue
        out[k] = _simplify_schema_node(v, defs, stack)

    return out


def compact_json_schema(schema: Dict[str, Any]) -> Dict[str, Any]:
    """
    Strip Pydantic schema verbosity ('title', 'default: null', Optional anyOf-null wrappers,
    and inlined $defs) so small language models receive clean, low-token tool schemas.
    """
    cloned = copy.deepcopy(schema)
    defs = cloned.get("$defs") if isinstance(cloned.get("$defs"), dict) else {}
    simplified = _simplify_schema_node(cloned, defs)
    if isinstance(simplified, dict):
        return simplified
    return cloned
