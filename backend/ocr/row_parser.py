"""
Turns table rows from ocr.table_ocr into draft routes. Never invents a value:
anything missing or unrecognised is left empty or unchanged and flagged.
"""

import re
from typing import Dict, Iterable, List, Optional

_TIME = re.compile(r'(?<!\d)(\d{1,2})\s*[.:]\s*(\d{2})(?!\d)\s*([ap])?\.?\s*(?:m\.?)?', re.IGNORECASE)
_COMPACT_TIME = re.compile(r'(?<![\d.:])(\d{1,2})(\d{2})(?![\d.])\s*([ap])\.?\s*(?:m\.?)?(?!\w)', re.IGNORECASE)


def parse_time(text: str, trip_direction: str):
    """Return ('HH:MM' or '', flags)."""
    cleaned = text or ''
    matches = _TIME.findall(cleaned)
    extra_flags = []
    if not matches:
        matches = _COMPACT_TIME.findall(cleaned)
        if len(matches) == 1:
            extra_flags.append('time_separator_assumed')
    if len(matches) != 1:
        return '', ['missing_time' if not matches else 'ambiguous_time']
    hours, minutes, meridiem = int(matches[0][0]), int(matches[0][1]), matches[0][2].lower()
    if minutes > 59 or hours > 23 or (meridiem and not 1 <= hours <= 12):
        return '', ['invalid_time']
    flags = list(extra_flags)
    if not meridiem and 1 <= hours <= 12:
        # Morning trips come in, afternoon trips go out. Flagged for confirmation.
        meridiem = 'p' if trip_direction == 'outgoing' else 'a'
        flags.append('am_pm_assumed')
    if meridiem:
        hours = hours % 12 + (12 if meridiem == 'p' else 0)
    return f'{hours:02d}:{minutes:02d}', flags


def split_stops(text: str) -> List[str]:
    """Split on commas that are not inside brackets."""
    parts, depth, current = [], 0, ''
    for char in text or '':
        depth += {'(': 1, ')': -1}.get(char, 0)
        if char in ',،' and depth <= 0:
            parts.append(current)
            current = ''
        else:
            current += char
    parts.append(current)
    return [p.strip(' .;') for p in parts if len(p.strip(' .;')) > 1]


def _key(value: str) -> str:
    return re.sub(r'[\s.\-]+', '', value or '').casefold()


def parse_rows(rows: Iterable[Dict], trip_direction: str, college_default: str,
               known_codes: Optional[Iterable[str]] = None,
               known_stops: Optional[Iterable[str]] = None) -> List[Dict]:
    codes = {c.strip().upper() for c in (known_codes or []) if c}
    stop_keys = {_key(s) for s in (known_stops or []) if s}
    routes, seen = [], set()
    for row in rows:
        flags = list(row.get('flags', []))
        code = re.sub(r'\s+', '', row.get('bus_code', '')).upper()
        other = re.sub(r'\s+', '', row.get('alternative_code', '')).upper()
        # Choose between two readings of the same cell only when exactly one is a known code.
        if codes and code not in codes and other in codes:
            code = other
        if len(code) > 10:
            code = ''
        if not code:
            flags.append('missing_code')
        else:
            if codes and code not in codes:
                flags.append('unknown_code')
            if code in seen:
                flags.append('duplicate_code')
            seen.add(code)
        departure, time_flags = parse_time(row.get('time', ''), trip_direction)
        flags += time_flags
        stops = split_stops(row.get('route', ''))
        if not stops:
            flags.append('missing_stops')
        elif stop_keys and any(_key(s) not in stop_keys for s in stops):
            flags.append('unknown_stop')
        name = ''
        if stops:
            name = f'KLNCE Campus to {stops[-1]}' if trip_direction == 'outgoing' else f'{stops[0]} to KLNCE Campus'
        college = 'arts_science' if code.startswith('IT') else college_default
        routes.append({
            'bus_code': code,
            'route_display_name': name,
            'departure_time': departure,
            # A route belongs to one campus; 'both' needs the administrator to confirm.
            'college': college if college != 'both' else 'engineering',
            'stops': stops,
            # Every OCR route needs an administrator's review, even without other flags.
            'review_flags': flags + (['college_assumed'] if college == 'both' else []) + ['needs_review'],
        })
    return routes
