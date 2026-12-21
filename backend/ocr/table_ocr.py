"""
Tesseract (tam+eng) timetable reader.

Finds the ruled table grid, reads each cell separately and returns plain rows:
    {'bus_code': str, 'route': str, 'time': str, 'flags': [str]}
Merged cells (a missing horizontal border) are read once and shared by the rows
they cover, with a flag. Nothing is guessed: unreadable values stay empty.
"""

import logging
import os
import re
import shutil
import tempfile
import time
import unicodedata
from typing import Optional

from ocr.extractor import OcrEngineUnavailableError

logger = logging.getLogger(__name__)
UNAVAILABLE = 'Server OCR is not available. Please use Manual Entry.'

BATCH_TIMEOUT_SECONDS = 60
MAX_IMAGE_DIMENSION = 2200
CODE_CHARS = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789'
TIME_CHARS = '0123456789.:ampmAMPM'
LOW_CONFIDENCE = 70
NOISE_LEVEL = 22.0  # background standard deviation above which cells are denoised


def resolve_tesseract_cmd() -> Optional[str]:
    """Return configured or discoverable tesseract executable path, if present."""
    env_cmd = os.environ.get('TESSERACT_CMD', '').strip()
    if env_cmd and (shutil.which(env_cmd) or os.path.isfile(env_cmd)):
        return env_cmd
    which_cmd = shutil.which('tesseract')
    if which_cmd:
        return which_cmd
    if os.name == 'nt':
        for candidate in (
            r'C:\Program Files\Tesseract-OCR\tesseract.exe',
            r'C:\Program Files (x86)\Tesseract-OCR\tesseract.exe',
        ):
            if os.path.isfile(candidate):
                return candidate
    return None


class TableNotFoundError(ValueError):
    """The page has no ruled table, or its columns cannot be identified."""


# Zero-width characters Tesseract adds. A joiner inside a Tamil word can change
# how letters are drawn, so ZWNJ/ZWJ are kept when a Tamil letter follows.
_INVISIBLE = re.compile(r'[​﻿]|[‌‍](?![அ-ஹ])')


def clean_text(text: str) -> str:
    text = unicodedata.normalize('NFC', _INVISIBLE.sub('', text or ''))
    return re.sub(r'\s+', ' ', text).strip(' |[]_')


def _line_positions(mask, start, end, axis):
    """Centres of ruled lines that cover most of the span start..end."""
    import numpy as np
    region = mask[:, start:end] if axis == 1 else mask[start:end, :]
    hits = np.where((region > 0).sum(axis=axis) >= (end - start) * 0.8)[0]
    groups = []
    for i in hits:
        if groups and i - groups[-1][-1] <= 3:
            groups[-1].append(int(i))
        else:
            groups.append([int(i)])
    return [(g[0] + g[-1]) // 2 for g in groups]


def _group_positions(indices, max_gap=3):
    groups = []
    for idx in indices:
        value = int(idx)
        if groups and value - groups[-1][-1] <= max_gap:
            groups[-1].append(value)
        else:
            groups.append([value])
    return [(g[0] + g[-1]) // 2 for g in groups]


def _extract_table_grid(horizontal, vertical, box):
    """Extract (rows, columns) inside a candidate bounding box, or return None."""
    import numpy as np

    height, _ = horizontal.shape
    x, y, bw, bh = box
    sub_h = horizontal[y:y + bh, x:x + bw]
    sub_v = vertical[y:y + bh, x:x + bw]

    col_hits = np.where(np.mean(sub_v > 0, axis=0) >= 0.35)[0]
    xs = [x + pos for pos in _group_positions(col_hits, max_gap=4)]
    if len(xs) < 4:
        return None

    col_pairs = [(left, right) for left, right in zip(xs, xs[1:]) if right - left > 18]
    if len(col_pairs) < 3:
        return None

    row_votes = np.zeros(bh, dtype=int)
    for left, right in col_pairs:
        c0, c1 = left - x, right - x
        row_votes += (np.mean(sub_h[:, c0:c1] > 0, axis=1) >= 0.40).astype(int)

    min_votes = max(2, (len(col_pairs) + 1) // 2)
    row_hits = np.where(row_votes >= min_votes)[0]
    row_lines = [y + pos for pos in _group_positions(row_hits, max_gap=4)]

    clean_lines = []
    for pos in row_lines:
        if not clean_lines or pos - clean_lines[-1] > 8:
            clean_lines.append(pos)
    if len(clean_lines) < 3:
        return None

    y0 = max(0, y - 3)
    y1 = min(height, y + bh + 4)
    horiz_band = horizontal[y0:y1, :]
    columns = []
    for left, right in col_pairs:
        pad = 2 if right - left < 30 else 3
        span = max(1, (right - pad) - (left + pad))
        col_slice = horiz_band[:, left + pad:right - pad]
        col_lines = []
        for idx, line_y in enumerate(clean_lines):
            # Always keep top and bottom table boundaries; check interior dividers at >=45% span.
            if idx == 0 or idx == len(clean_lines) - 1:
                col_lines.append(line_y)
                continue
            rel = line_y - y0
            lo = max(0, rel - 3)
            hi = min(horiz_band.shape[0], rel + 4)
            band_fill = (col_slice[lo:hi, :] > 0).any(axis=0).sum()
            if band_fill >= span * 0.30:
                col_lines.append(line_y)
        columns.append((left, right, col_lines))

    rows = [(top, bottom) for top, bottom in zip(clean_lines, clean_lines[1:]) if bottom - top > 8]
    if not rows:
        return None
    return rows, columns


def _find_tables_from_binary(binary, allow_projection=False):
    """
    Extract ruled timetable grids from a binary inverse mask.
    Supports missing outer borders and optional projection-based fallback.
    """
    import cv2
    import numpy as np

    height, width = binary.shape
    horizontal = cv2.morphologyEx(
        binary, cv2.MORPH_OPEN,
        cv2.getStructuringElement(cv2.MORPH_RECT, (max(14, width // 45), 1)),
    )
    vertical = cv2.morphologyEx(
        binary, cv2.MORPH_OPEN,
        cv2.getStructuringElement(cv2.MORPH_RECT, (1, max(16, min(height, width) // 35))),
    )
    grid = cv2.dilate(
        cv2.bitwise_or(horizontal, vertical),
        cv2.getStructuringElement(cv2.MORPH_RECT, (3, 3)),
    )
    contours, _ = cv2.findContours(grid, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
    candidates = []

    if contours:
        raw = [cv2.boundingRect(c) for c in contours]
        raw = [(x, y, bw, bh) for (x, y, bw, bh) in raw if bw >= width * 0.25 and bh >= 30]
        raw.sort(key=lambda b: (b[1], b[0]))

        merged = []
        for x, y, bw, bh in raw:
            placed = False
            for idx, (mx, my, mw, mh) in enumerate(merged):
                ov_y = min(y + bh, my + mh) - max(y, my)
                gap_x = max(x, mx) - min(x + bw, mx + mw)
                if (
                    ov_y >= 0.7 * min(bh, mh)
                    and abs(bh - mh) <= max(12, 0.2 * max(bh, mh))
                    and gap_x <= max(30, width * 0.08)
                ):
                    nx, ny = min(x, mx), min(y, my)
                    nx2, ny2 = max(x + bw, mx + mw), max(y + bh, my + mh)
                    merged[idx] = (nx, ny, nx2 - nx, ny2 - ny)
                    placed = True
                    break
            if not placed:
                merged.append((x, y, bw, bh))

        for box in merged:
            grid_info = _extract_table_grid(horizontal, vertical, box)
            if grid_info is not None:
                candidates.append((box, grid_info))

    # Projection fallback: handles tables with broken corners or missing outer borders
    if not candidates and allow_projection:
        grid_info = _extract_table_by_projection(horizontal, vertical)
        if grid_info is not None:
            candidates.append(((0, 0, width, height), grid_info))

    if not candidates:
        return []

    tables = []
    for i, (b1, grid_info) in enumerate(candidates):
        x1, y1, w1, h1 = b1
        encloses_inner = any(
            i != j
            and b2[0] >= x1 - 4
            and b2[1] >= y1 - 4
            and b2[0] + b2[2] <= x1 + w1 + 4
            and b2[1] + b2[3] <= y1 + h1 + 4
            and b2[2] * b2[3] < 0.94 * w1 * h1
            for j, (b2, _) in enumerate(candidates)
        )
        if not encloses_inner:
            tables.append((b1, grid_info))

    tables.sort(key=lambda item: item[0][1])
    return [grid_info for _, grid_info in tables]


def _extract_table_by_projection(horizontal, vertical):
    """
    Detect a ruled table using horizontal/vertical line projections without requiring
    closed contours or intact outer side borders.
    """
    import numpy as np

    height, width = horizontal.shape
    row_cov = np.mean(horizontal > 0, axis=1)
    row_hits = np.where(row_cov >= 0.30)[0]
    row_lines = _group_positions(row_hits, max_gap=4)
    clean_rows = []
    for pos in row_lines:
        if not clean_rows or pos - clean_rows[-1] > 8:
            clean_rows.append(pos)
    if len(clean_rows) < 3:
        return None

    y_top, y_bot = clean_rows[0], clean_rows[-1]
    span_h = max(1, y_bot - y_top)
    sub_v = vertical[y_top:y_bot, :]
    col_cov = np.mean(sub_v > 0, axis=0)
    col_hits = np.where(col_cov >= 0.25)[0]
    xs = _group_positions(col_hits, max_gap=5)

    # Infer missing outer left/right edges if internal dividers are present
    if len(xs) >= 2:
        if xs[0] > width * 0.08:
            xs = [max(0, int(width * 0.01))] + xs
        if xs[-1] < width * 0.92:
            xs = xs + [min(width - 1, int(width * 0.99))]

    col_pairs = [(left, right) for left, right in zip(xs, xs[1:]) if right - left > 18]
    if len(col_pairs) < 3:
        return None

    columns = []
    for left, right in col_pairs:
        pad = 2 if right - left < 30 else 3
        span = max(1, (right - pad) - (left + pad))
        col_slice = horizontal[y_top:y_bot + 1, left + pad:right - pad]
        col_lines = []
        for idx, line_y in enumerate(clean_rows):
            if idx == 0 or idx == len(clean_rows) - 1:
                col_lines.append(line_y)
                continue
            rel = line_y - y_top
            lo = max(0, rel - 3)
            hi = min(col_slice.shape[0], rel + 4)
            if (col_slice[lo:hi, :] > 0).any(axis=0).sum() >= span * 0.25:
                col_lines.append(line_y)
        columns.append((left, right, col_lines))

    rows = [(top, bottom) for top, bottom in zip(clean_rows, clean_rows[1:]) if bottom - top > 8]
    if not rows:
        return None
    return rows, columns


def find_tables(gray):
    """
    Detect all ruled timetable grids on a page in top-to-bottom order.
    Returns a list of (rows, columns), filtering out outer page frames/double borders.
    """
    import cv2

    binary = cv2.adaptiveThreshold(
        gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY_INV, 15, 4
    )
    tables = _find_tables_from_binary(binary, allow_projection=False)
    if not tables:
        raise TableNotFoundError('No table with at least three columns was found.')
    return tables


def find_cells(gray):
    """Return (rows, columns) for the primary ruled table on the page."""
    return find_tables(gray)[0]


def _cell_bounds(row, column_lines):
    """The cell of this column that contains the row; taller than the row if merged."""
    middle = (row[0] + row[1]) // 2
    above = [y for y in column_lines if y < middle]
    below = [y for y in column_lines if y > middle]
    return (above[-1], below[0]) if above and below else row


def _prepare(crop, noisy, scale):
    """Enlarge, denoise if needed, make black and white (plain=False) and add a margin."""
    import cv2
    crop = cv2.resize(crop, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    if noisy:
        crop = cv2.bilateralFilter(crop, 7, 50, 50)  # removes noise, keeps letter edges
    return crop


def _read_batch(crops, lang, psm, whitelist=None, deadline=None):
    """
    Read many cell images with ONE Tesseract process (the language model loads once).
    Returns [(text, lowest_word_confidence)] in the same order.
    """
    if not crops:
        return []
    try:
        import pytesseract
    except ImportError as exc:
        raise OcrEngineUnavailableError(UNAVAILABLE) from exc
    import cv2

    if getattr(pytesseract.pytesseract, 'tesseract_cmd', 'tesseract') in ('', 'tesseract'):
        cmd = resolve_tesseract_cmd()
        if cmd:
            pytesseract.pytesseract.tesseract_cmd = cmd
    timeout = BATCH_TIMEOUT_SECONDS
    if deadline is not None:
        timeout = min(timeout, deadline - time.monotonic())
        if timeout <= 0:
            raise TimeoutError('Tesseract OCR exceeded server processing time budget.')
    words = [[] for _ in crops]
    confidences = [[] for _ in crops]
    with tempfile.TemporaryDirectory(prefix='klnce_cells_') as folder:
        names = []
        for number, crop in enumerate(crops):
            name = os.path.join(folder, f'{number:04d}.png')
            cv2.imwrite(name, cv2.copyMakeBorder(crop, 15, 15, 15, 15, cv2.BORDER_CONSTANT, value=255))
            names.append(name)
        listing = os.path.join(folder, 'cells.txt')
        with open(listing, 'w', encoding='utf-8') as handle:
            handle.write('\n'.join(names) + '\n')
        config = f'--psm {psm} -c tessedit_do_invert=0'
        if whitelist:
            config += f' -c tessedit_char_whitelist={whitelist}'
        try:
            data = pytesseract.image_to_data(listing, lang=lang, config=config, timeout=timeout,
                                             output_type=pytesseract.Output.DICT)
        except RuntimeError as exc:
            if 'timeout' in str(exc).lower():
                raise TimeoutError('Tesseract OCR exceeded server processing time budget.') from exc
            # Missing language data and similar. Details go to the server log, not the response.
            logger.exception('Tesseract failed')
            raise OcrEngineUnavailableError(UNAVAILABLE) from exc
        except OSError as exc:  # the tesseract program is not installed
            logger.exception('Tesseract could not be started')
            raise OcrEngineUnavailableError(UNAVAILABLE) from exc
    for page, word, conf in zip(data['page_num'], data['text'], data['conf']):
        if str(word).strip():
            words[int(page) - 1].append(str(word))
            confidences[int(page) - 1].append(float(conf))
    return [(clean_text(' '.join(w)), min(c, default=0)) for w, c in zip(words, confidences)]


_HEADER_BANNER_RE = re.compile(r'bus\s*rou?te|students?\s*&\s*staff|smdents?', re.IGNORECASE)
_HEADER_ROUTE_RE = re.compile(r'rou?te|r[ao]nte|rowte|stop|staff|smdent|student|வழி', re.IGNORECASE)
_HEADER_CODE_RE = re.compile(r'\bbus\b|code|பேருந்து', re.IGNORECASE)
_HEADER_TIME_RE = re.compile(r'time|நேரம்', re.IGNORECASE)


def _column_roles(header_texts):
    """Map code/route/time to column indexes from the header row, or return None."""
    roles = {}
    for index, text in enumerate(header_texts):
        lower = text.lower()
        if _HEADER_TIME_RE.search(lower):
            roles.setdefault('time', index)
        elif _HEADER_ROUTE_RE.search(lower):
            roles.setdefault('route', index)
        elif _HEADER_CODE_RE.search(lower):
            roles.setdefault('code', index)
    return roles if len(roles) == 3 else None


def _looks_like_header_row(row_texts, roles):
    """Detect a table header row even if some narrow header cells failed OCR."""
    route_text = row_texts[roles['route']] if roles['route'] < len(row_texts) else ''
    time_text = row_texts[roles['time']] if roles['time'] < len(row_texts) else ''
    code_text = row_texts[roles['code']] if roles['code'] < len(row_texts) else ''
    if _HEADER_BANNER_RE.search(route_text):
        return True
    if re.search(r'\d', time_text):
        return False
    if _HEADER_ROUTE_RE.search(route_text):
        return True
    return bool(_HEADER_CODE_RE.search(code_text) and _HEADER_TIME_RE.search(time_text))


def load_image(path):
    """Grayscale, upright, size-limited and deskewed."""
    import numpy as np
    from PIL import Image, ImageOps
    from ocr.preprocessor import deskew
    with Image.open(path) as raw:
        image = ImageOps.exif_transpose(raw).convert('L')
        image.thumbnail((MAX_IMAGE_DIMENSION, MAX_IMAGE_DIMENSION), Image.Resampling.LANCZOS)
        return deskew(np.array(image, dtype=np.uint8))


def _is_noisy(gray):
    import cv2
    import numpy as np
    background = cv2.erode((gray > 170).astype(np.uint8), np.ones((5, 5), np.uint8)) > 0
    return bool(background.any()) and float(gray[background].std()) > NOISE_LEVEL


def _black_and_white(crop):
    import cv2
    return cv2.threshold(crop, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)[1]


def _table_scales(rows):
    """Choose compact cell upscaling factors bounded to avoid huge images on slow CPUs."""
    import numpy as np
    row_heights = [max(1, bottom - top) for top, bottom in rows]
    median_h = float(np.median(row_heights)) if row_heights else 20.0
    small_scale = max(1.8, min(4.0, 48.0 / median_h))
    route_scale = max(1.5, min(3.0, 42.0 / median_h))
    return small_scale, route_scale


def _table_bounds(row, column_lines):
    top, bottom = _cell_bounds(row, column_lines)
    return top, bottom, bottom - top > (row[1] - row[0]) * 1.5


def _crop_cell(gray, noisy, columns, row, index, scale):
    import cv2
    import numpy as np

    left, right, col_lines = columns[index]
    top, bottom, _ = _table_bounds(row, col_lines)
    pad_y = 1 if (bottom - top) < 22 else 2
    pad_x = 1 if (right - left) < 28 else 2
    piece = gray[top + pad_y:bottom - pad_y + 1, left + pad_x:right - pad_x + 1]
    if not piece.size:
        raise TableNotFoundError('The table grid could not be read reliably.')
    if np.median(piece) < 128:
        piece = cv2.bitwise_not(piece)
    return _prepare(piece, noisy, scale)


def _resolve_table_layouts(gray, noisy, tables, deadline=None):
    """
    Identify (roles, body, assumed, small_scale, route_scale) for each table using
    page-wide batched header OCR instead of spawning per-table Tesseract processes.
    """
    specs = []
    row0_crops = []
    row0_slices = []

    for rows, columns in tables:
        small_scale, route_scale = _table_scales(rows)
        start = len(row0_crops)
        for col_idx in range(len(columns)):
            row0_crops.append(_crop_cell(gray, noisy, columns, rows[0], col_idx, route_scale))
        row0_slices.append((start, len(row0_crops)))
        specs.append({
            'rows': rows,
            'columns': columns,
            'small_scale': small_scale,
            'route_scale': route_scale,
            'roles': None,
            'body': None,
            'assumed': False,
        })

    row0_results = _read_batch(row0_crops, 'eng+tam', 6, deadline=deadline)
    eng_fallback_indices = []
    eng_crops = []
    eng_slices = []
    row1_indices = []
    row1_crops = []
    row1_slices = []

    for idx, (spec, (s, e)) in enumerate(zip(specs, row0_slices)):
        rows, columns = spec['rows'], spec['columns']
        row0_texts = [text for text, _ in row0_results[s:e]]
        roles = _column_roles(row0_texts)
        if roles:
            spec['roles'] = roles
            spec['body'] = rows[1:]
            continue
        if len(columns) not in (3, 4):
            raise TableNotFoundError('The bus code, route and time columns could not be identified.')
        offset = len(columns) - 3
        assumed_roles = {'code': offset, 'route': offset + 1, 'time': offset + 2}
        spec['roles'] = assumed_roles

        if _looks_like_header_row(row0_texts, assumed_roles):
            spec['body'] = rows[1:]
            spec['assumed'] = False
        elif re.search(r'\d', row0_texts[assumed_roles['time']] if assumed_roles['time'] < len(row0_texts) else ''):
            # Headerless sub-table where row 0 already contains a departure time.
            spec['body'] = list(rows)
            spec['assumed'] = True
        else:
            # Ambiguous colored header or title row: queue eng row0 + optional row1 check.
            es = len(eng_crops)
            eng_crops.extend(row0_crops[s:e])
            eng_slices.append((es, len(eng_crops)))
            eng_fallback_indices.append(idx)
            if len(rows) >= 2:
                rs = len(row1_crops)
                for col_idx in range(len(columns)):
                    row1_crops.append(_crop_cell(gray, noisy, columns, rows[1], col_idx, spec['route_scale']))
                row1_slices.append((rs, len(row1_crops)))
                row1_indices.append(idx)

    if eng_crops:
        eng_results = _read_batch(eng_crops, 'eng', 6, deadline=deadline)
        for idx, (s, e) in zip(eng_fallback_indices, eng_slices):
            spec = specs[idx]
            eng_texts = [text for text, _ in eng_results[s:e]]
            roles = _column_roles(eng_texts)
            if roles:
                spec['roles'] = roles
                spec['body'] = spec['rows'][1:]
                spec['assumed'] = False
            elif _looks_like_header_row(eng_texts, spec['roles']):
                spec['body'] = spec['rows'][1:]
                spec['assumed'] = False

    pending_row1 = [(idx, sl) for idx, sl in zip(row1_indices, row1_slices) if specs[idx]['body'] is None]
    if pending_row1:
        subset_crops = []
        subset_slices = []
        for idx, (s, e) in pending_row1:
            ns = len(subset_crops)
            subset_crops.extend(row1_crops[s:e])
            subset_slices.append((idx, ns, len(subset_crops)))
        row1_results = _read_batch(subset_crops, 'eng+tam', 6, deadline=deadline)
        for idx, ns, ne in subset_slices:
            spec = specs[idx]
            row1_texts = [text for text, _ in row1_results[ns:ne]]
            roles = _column_roles(row1_texts)
            if roles:
                spec['roles'] = roles
                spec['body'] = spec['rows'][2:]
                spec['assumed'] = False
            else:
                spec['body'] = list(spec['rows'])
                spec['assumed'] = True

    for spec in specs:
        if spec['body'] is None:
            spec['body'] = list(spec['rows'])
            spec['assumed'] = True

    return specs


_SPATIAL_TIME_RE = re.compile(
    r'(?<!\d)(\d{1,2}\s*[.:]\s*\d{2}\s*(?:[ap]\.?\s*m\.?)?|\d{3,4}\s*[ap]\.?\s*m\.?)(?!\d)',
    re.IGNORECASE,
)
_BUS_CODE_TOKEN_RE = re.compile(r'^[A-Z]{1,3}\d{0,3}$|^\d{1,3}[A-Z]{1,2}$', re.IGNORECASE)
_PURE_SERIAL_RE = re.compile(r'^\d{1,2}\.?$')
_NOISE_LINE_RE = re.compile(r'https?://|www\.|\.com\b|@|\bpage\s+\d', re.IGNORECASE)


def _extract_via_spatial_ocr(gray, deadline=None):
    """
    Fallback for borderless, photographed, or irregular timetables where ruled-line
    table detection fails. Runs full-page Tesseract image_to_data (eng+tam), groups
    words into visual rows by vertical alignment, and reconstructs (bus_code, route,
    time) without inventing missing fields.
    """
    import numpy as np

    try:
        import pytesseract
    except ImportError as exc:
        raise OcrEngineUnavailableError(UNAVAILABLE) from exc

    if getattr(pytesseract.pytesseract, 'tesseract_cmd', 'tesseract') in ('', 'tesseract'):
        cmd = resolve_tesseract_cmd()
        if cmd:
            pytesseract.pytesseract.tesseract_cmd = cmd

    timeout = BATCH_TIMEOUT_SECONDS
    if deadline is not None:
        timeout = min(timeout, deadline - time.monotonic())
        if timeout <= 0:
            raise TimeoutError('Tesseract OCR exceeded server processing time budget.')

    data = None
    for psm in (6, 4):
        if deadline is not None:
            timeout = min(BATCH_TIMEOUT_SECONDS, deadline - time.monotonic())
            if timeout <= 0:
                raise TimeoutError('Tesseract OCR exceeded server processing time budget.')
        try:
            data = pytesseract.image_to_data(
                gray,
                lang='eng+tam',
                config=f'--psm {psm}',
                timeout=timeout,
                output_type=pytesseract.Output.DICT,
            )
        except RuntimeError as exc:
            if 'timeout' in str(exc).lower():
                raise TimeoutError('Tesseract OCR exceeded server processing time budget.') from exc
            logger.exception('Tesseract spatial OCR failed (psm=%s)', psm)
            raise OcrEngineUnavailableError(UNAVAILABLE) from exc
        except OSError as exc:
            logger.exception('Tesseract could not be started')
            raise OcrEngineUnavailableError(UNAVAILABLE) from exc

        tokens_found = sum(1 for t in data.get('text', []) if str(t).strip())
        if tokens_found >= 6:
            break

    words = []
    for i in range(len(data.get('text', []))):
        raw_text = clean_text(str(data['text'][i]))
        if not raw_text:
            continue
        conf = float(data['conf'][i])
        if conf < 0:
            continue
        left = int(data['left'][i])
        top = int(data['top'][i])
        w = int(data['width'][i])
        h = int(data['height'][i])
        if h <= 0 or w <= 0:
            continue
        words.append({
            'text': raw_text,
            'conf': conf,
            'left': left,
            'right': left + w,
            'top': top,
            'bottom': top + h,
            'yc': top + h / 2.0,
            'h': h,
        })

    if not words:
        return []

    median_h = max(8.0, float(np.median([w['h'] for w in words])))
    row_tol = median_h * 0.65

    # Cluster words into visual rows sorted top-to-bottom, then left-to-right
    words.sort(key=lambda w: (w['yc'], w['left']))
    visual_rows = []
    for word in words:
        placed = False
        for row in reversed(visual_rows):
            row_yc = float(np.mean([w['yc'] for w in row]))
            if abs(word['yc'] - row_yc) <= row_tol:
                row.append(word)
                placed = True
                break
        if not placed:
            visual_rows.append([word])

    visual_rows.sort(key=lambda r: float(np.mean([w['yc'] for w in r])))
    results = []

    for row in visual_rows:
        row.sort(key=lambda w: w['left'])
        line_text = clean_text(' '.join(w['text'] for w in row))
        if not line_text or len(line_text) < 4:
            continue
        if _NOISE_LINE_RE.search(line_text):
            continue
        if _HEADER_BANNER_RE.search(line_text):
            continue

        # Skip pure column-header lines (e.g. "No Bus Route Time")
        lower_line = line_text.lower()
        header_hits = sum(
            1 for rx in (_HEADER_CODE_RE, _HEADER_ROUTE_RE, _HEADER_TIME_RE)
            if rx.search(lower_line)
        )
        if header_hits >= 2 and not _SPATIAL_TIME_RE.search(line_text):
            continue

        # Find time token (prefer trailing match, never invent one)
        time_text = ''
        time_conf = 0.0
        time_word_indices = set()
        time_matches = list(_SPATIAL_TIME_RE.finditer(line_text))
        if time_matches:
            match = time_matches[-1]
            time_text = re.sub(r'\s+', '', match.group(1))
            # Estimate confidence from words overlapping the matched time text
            match_clean = time_text.lower()
            matched_confs = []
            for idx, w in enumerate(row):
                wt = w['text'].lower().replace(' ', '')
                if wt and (wt in match_clean or match_clean in wt):
                    matched_confs.append(w['conf'])
                    time_word_indices.add(idx)
            time_conf = min(matched_confs) if matched_confs else 50.0

        remaining = [w for idx, w in enumerate(row) if idx not in time_word_indices]
        # Strip leading serial number if present (e.g. "1 K1 Thirunagar...")
        if len(remaining) >= 3 and _PURE_SERIAL_RE.match(remaining[0]['text']):
            remaining = remaining[1:]

        bus_code = ''
        code_conf = 0.0
        if len(remaining) >= 2 and _BUS_CODE_TOKEN_RE.match(remaining[0]['text']):
            candidate = remaining[0]['text'].upper()
            # Avoid consuming plain short words like "TO", "IN", "ON", "AT", "NO"
            if candidate not in {'TO', 'IN', 'ON', 'AT', 'NO', 'OF', 'BY', 'AM', 'PM', 'SL', 'SR'}:
                bus_code = candidate
                code_conf = remaining[0]['conf']
                remaining = remaining[1:]

        route_text = clean_text(' '.join(w['text'] for w in remaining))
        # Remove stray matched time string if it remained inside route_text
        if time_text and time_matches:
            route_text = clean_text(route_text.replace(time_matches[-1].group(1), ''))
        route_conf = min((w['conf'] for w in remaining), default=0.0)

        # Keep only plausible timetable rows (must have at least a route with stops OR code+time)
        if not route_text and not (bus_code and time_text):
            continue
        if not time_text and not bus_code:
            continue
        if not time_text and (',' not in route_text and len(route_text.split()) < 2):
            continue

        flags = ['spatial_ocr_fallback']
        if not bus_code or code_conf < LOW_CONFIDENCE:
            flags.append('low_confidence_code')
        if not route_text or route_conf < LOW_CONFIDENCE:
            flags.append('low_confidence_route')
        if not time_text or time_conf < LOW_CONFIDENCE:
            flags.append('low_confidence_time')

        results.append({
            'bus_code': bus_code,
            'alternative_code': '',
            'route': route_text,
            'time': time_text,
            'flags': flags,
        })

    return results


def _read_tables(gray, noisy, tables, deadline=None):
    """Run page-wide batched OCR across all detected ruled tables."""
    specs = _resolve_table_layouts(gray, noisy, tables, deadline=deadline)

    # Deduplicate cells per table and batch across ALL tables on the page:
    # 1) code (normal + enlarged) in one eng batch
    # 2) route stops in one eng+tam batch
    # 3) departure times in one eng batch
    code_first_crops = []
    code_second_crops = []
    code_keys = []
    route_crops = []
    route_keys = []
    time_crops = []
    time_keys = []

    per_table_keys = []
    for table_idx, spec in enumerate(specs):
        body = spec['body']
        if not body:
            per_table_keys.append(None)
            continue
        columns = spec['columns']
        roles = spec['roles']
        small_scale = spec['small_scale']
        route_scale = spec['route_scale']
        second_scale = min(4.5, small_scale + 0.5)

        seen_code = set()
        seen_route = set()
        seen_time = set()
        row_refs = []

        for row in body:
            c_top, c_bot, c_merged = _table_bounds(row, columns[roles['code']][2])
            r_top, r_bot, r_merged = _table_bounds(row, columns[roles['route']][2])
            t_top, t_bot, t_merged = _table_bounds(row, columns[roles['time']][2])

            ck = (table_idx, c_top, c_bot)
            rk = (table_idx, r_top, r_bot)
            tk = (table_idx, t_top, t_bot)

            if ck not in seen_code:
                seen_code.add(ck)
                code_keys.append(ck)
                code_first_crops.append(_crop_cell(gray, noisy, columns, row, roles['code'], small_scale))
                code_second_crops.append(_crop_cell(gray, noisy, columns, row, roles['code'], second_scale))
            if rk not in seen_route:
                seen_route.add(rk)
                route_keys.append(rk)
                route_crops.append(_crop_cell(gray, noisy, columns, row, roles['route'], route_scale))
            if tk not in seen_time:
                seen_time.add(tk)
                time_keys.append(tk)
                time_crops.append(_crop_cell(gray, noisy, columns, row, roles['time'], small_scale))

            row_refs.append((ck, rk, tk, c_merged, r_merged, t_merged))

        per_table_keys.append((spec['assumed'], row_refs))

    if not any(item for item in per_table_keys if item):
        raise TableNotFoundError('The table has a header but no route rows.')

    n_codes = len(code_keys)
    code_batch = _read_batch(code_first_crops + code_second_crops, 'eng', 7, CODE_CHARS, deadline)
    first_values = dict(zip(code_keys, code_batch[:n_codes]))
    second_values = dict(zip(code_keys, code_batch[n_codes:]))
    route_values = dict(zip(route_keys, _read_batch(route_crops, 'eng+tam', 6, deadline=deadline)))
    time_values = dict(zip(time_keys, _read_batch(time_crops, 'eng', 6, TIME_CHARS, deadline)))

    results = []
    for item in per_table_keys:
        if not item:
            continue
        assumed, row_refs = item
        for ck, rk, tk, c_merged, r_merged, t_merged in row_refs:
            code = first_values[ck]
            second = second_values[ck]
            route = route_values[rk]
            when = time_values[tk]

            first_code = code[0].replace(' ', '')
            other_code = second[0].replace(' ', '')
            if not (first_code or other_code or route[0] or when[0]):
                continue
            flags = ['columns_assumed'] if assumed else []
            if first_code != other_code:
                flags.append('code_readings_differ')
            for name, (_, confidence), is_merged in (
                ('code', code, c_merged),
                ('route', route, r_merged),
                ('time', when, t_merged),
            ):
                if confidence < LOW_CONFIDENCE:
                    flags.append(f'low_confidence_{name}')
                if is_merged:
                    flags.append(f'merged_cell_{name}')
            results.append({
                'bus_code': first_code or other_code,
                'alternative_code': other_code,
                'route': route[0],
                'time': when[0],
                'flags': flags,
            })
    return results


def read_timetable(path, deadline=None):
    """
    Read all timetable entries on one page image using a multi-strategy pipeline:
      1. Standard ruled-table detection + page-wide batched cell OCR
      2. Enhanced preprocessing (upscale, shadow removal, CLAHE) + relaxed/projection grid OCR
      3. Borderless spatial-coordinate Tesseract OCR (with optional OSD orientation check)
    Raises TableNotFoundError only if all strategies find no usable timetable rows.
    """
    from ocr.preprocessor import (
        build_table_binary_variants,
        correct_orientation,
        enhance_for_ocr,
    )

    gray = load_image(path)
    noisy = _is_noisy(gray)

    # Strategy 1: Standard ruled-grid detection (fast path)
    try:
        tables = find_tables(gray)
        results = _read_tables(gray, noisy, tables, deadline=deadline)
        if results:
            logger.info('OCR strategy succeeded: ruled_grid (tables=%d, rows=%d)', len(tables), len(results))
            return results
    except TableNotFoundError as exc:
        logger.info('OCR strategy failed: ruled_grid (%s)', exc)

    # Strategy 2: Enhanced preprocessing + relaxed contour / projection grid detection
    enhanced = enhance_for_ocr(gray)
    enhanced_noisy = _is_noisy(enhanced)
    for variant_name, binary in build_table_binary_variants(enhanced):
        if deadline is not None and time.monotonic() >= deadline:
            raise TimeoutError('Tesseract OCR exceeded server processing time budget.')
        try:
            tables = _find_tables_from_binary(binary, allow_projection=True)
            if not tables:
                logger.info('OCR strategy failed: enhanced_grid/%s (no grid detected)', variant_name)
                continue
            results = _read_tables(enhanced, enhanced_noisy, tables, deadline=deadline)
            if results:
                logger.info(
                    'OCR strategy succeeded: enhanced_grid/%s (tables=%d, rows=%d)',
                    variant_name, len(tables), len(results),
                )
                return results
        except TableNotFoundError as exc:
            logger.info('OCR strategy failed: enhanced_grid/%s (%s)', variant_name, exc)

    # Strategy 3: Borderless / spatial-coordinate OCR extraction
    try:
        results = _extract_via_spatial_ocr(enhanced, deadline=deadline)
        if results:
            logger.info('OCR strategy succeeded: spatial_ocr (rows=%d)', len(results))
            return results
        logger.info('OCR strategy failed: spatial_ocr (0 plausible timetable rows)')
    except (TimeoutError, OcrEngineUnavailableError):
        raise

    # Strategy 3b: Orientation check (90/180/270 deg) for photos without EXIF metadata
    if deadline is None or deadline - time.monotonic() > 6:
        rotated, degrees = correct_orientation(enhanced, timeout=min(8.0, (deadline - time.monotonic()) if deadline else 8.0))
        if degrees != 0:
            logger.info('OCR orientation corrected by %d degrees; retrying extraction', degrees)
            try:
                tables = find_tables(rotated)
                results = _read_tables(rotated, _is_noisy(rotated), tables, deadline=deadline)
                if results:
                    logger.info('OCR strategy succeeded: rotated_grid_%d (rows=%d)', degrees, len(results))
                    return results
            except TableNotFoundError:
                pass
            results = _extract_via_spatial_ocr(rotated, deadline=deadline)
            if results:
                logger.info('OCR strategy succeeded: rotated_spatial_ocr_%d (rows=%d)', degrees, len(results))
                return results

    raise TableNotFoundError(
        'Could not extract timetable rows using ruled-grid or borderless text-layout OCR.'
    )


def read_pages(paths, deadline=None):
    """Read several page images in order into one list of rows."""
    return [row for path in paths for row in read_timetable(path, deadline)]
