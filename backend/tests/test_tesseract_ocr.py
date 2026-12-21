"""Tests for the Tesseract OCR engine. The real-engine test is skipped without Tesseract."""

import io
import os
import subprocess
import unittest
from unittest import mock

os.environ['FLASK_ENV'] = 'testing'

from ocr.row_parser import parse_rows, parse_time, split_stops
from ocr.table_ocr import TableNotFoundError, clean_text, find_cells, find_tables, resolve_tesseract_cmd


def _row(code='M1', route='Periyar, Mahal', when='8.00am', flags=()):
    return {'bus_code': code, 'route': route, 'time': when, 'flags': list(flags)}


class RowParserTests(unittest.TestCase):
    def test_times(self):
        self.assertEqual(parse_time('8.05am', 'incoming'), ('08:05', []))
        self.assertEqual(parse_time('1.30 PM', 'outgoing'), ('13:30', []))
        self.assertEqual(parse_time('4.50', 'outgoing'), ('16:50', ['am_pm_assumed']))
        self.assertEqual(parse_time('450pm', 'outgoing'), ('16:50', ['time_separator_assumed']))
        self.assertEqual(parse_time('750am', 'incoming'), ('07:50', ['time_separator_assumed']))
        self.assertEqual(parse_time('450', 'outgoing'), ('', ['missing_time']))
        self.assertEqual(parse_time('', 'incoming'), ('', ['missing_time']))
        self.assertEqual(parse_time('7.355am', 'incoming'), ('', ['missing_time']))
        self.assertEqual(parse_time('8.75am', 'incoming'), ('', ['invalid_time']))

    def test_nothing_is_invented(self):
        route = parse_rows([_row(code='', route='', when='')], 'incoming', 'engineering')[0]
        self.assertEqual((route['bus_code'], route['departure_time'], route['stops']), ('', '', []))
        for flag in ('missing_code', 'missing_time', 'missing_stops'):
            self.assertIn(flag, route['review_flags'])

    def test_validation_against_existing_data(self):
        routes = parse_rows([_row(), _row(code='Q'), _row()], 'incoming', 'engineering',
                            known_codes=['M1'], known_stops=['Periyar'])
        self.assertIn('unknown_stop', routes[0]['review_flags'])
        self.assertIn('unknown_code', routes[1]['review_flags'])
        self.assertIn('duplicate_code', routes[2]['review_flags'])
        self.assertEqual(routes[1]['bus_code'], 'Q')

    def test_brackets_and_outgoing_name(self):
        self.assertEqual(split_stops('Park (A, B), Mahal'), ['Park (A, B)', 'Mahal'])
        route = parse_rows([_row()], 'outgoing', 'engineering')[0]
        self.assertEqual(route['route_display_name'], 'KLNCE Campus to Mahal')

    def test_invisible_characters(self):
        self.assertEqual(clean_text('கூடல்‌ நகர்‌'), 'கூடல் நகர்')
        self.assertEqual(clean_text('க்‌ஷ'), 'க்‌ஷ')  # meaningful joiner is kept

    def test_page_without_table_is_reported(self):
        import numpy as np
        with self.assertRaises(TableNotFoundError):
            find_cells(np.full((600, 800), 255, dtype=np.uint8))

    def test_find_tables_ignores_outer_frame_and_finds_multiple_tables(self):
        import numpy as np
        from PIL import Image, ImageDraw
        image = Image.new('L', (900, 700), 255)
        draw = ImageDraw.Draw(image)
        # Outer decorative page border
        draw.rectangle([10, 10, 890, 690], outline=0, width=2)
        # Two stacked 4-column tables inside the outer page border
        for base_y in (40, 360):
            for y in (base_y, base_y + 60, base_y + 120, base_y + 180):
                draw.line([(50, y), (850, y)], fill=0, width=2)
            for x in (50, 130, 230, 700, 850):
                draw.line([(x, base_y), (x, base_y + 180)], fill=0, width=2)
        tables = find_tables(np.array(image, dtype=np.uint8))
        self.assertEqual(len(tables), 2)
        self.assertEqual(len(tables[0][0]), 3)
        self.assertEqual(len(tables[1][0]), 3)
        self.assertEqual(len(tables[0][1]), 4)

    def test_bilingual_tamil_english_row_parsing(self):
        routes = parse_rows(
            [_row(code='K', route='திருநகர் 8,7,6, கோச்சடை, Periyar', when='8.00am')],
            'incoming',
            'engineering',
        )
        self.assertEqual(routes[0]['bus_code'], 'K')
        self.assertEqual(routes[0]['departure_time'], '08:00')
        self.assertIn('கோச்சடை', routes[0]['stops'])
        self.assertIn('Periyar', routes[0]['stops'])


class ParserSafetyRegressionTests(unittest.TestCase):
    """OCR output must never turn into invented or one-word bus routes."""

    def test_paddle_is_gone(self):
        import pathlib
        root = pathlib.Path(__file__).resolve().parent.parent
        self.assertNotIn('paddle', (root / 'requirements.txt').read_text().lower())
        self.assertNotIn('paddle', (root / 'routes' / 'schedules.py').read_text().lower())

    def test_second_code_reading_is_used_only_if_known(self):
        row = dict(_row(code='Q'), alternative_code='Q1')
        self.assertEqual(parse_rows([row], 'incoming', 'engineering', ['Q1'])[0]['bus_code'], 'Q1')
        self.assertEqual(parse_rows([row], 'incoming', 'engineering', ['Z'])[0]['bus_code'], 'Q')
        self.assertEqual(parse_rows([row], 'incoming', 'engineering')[0]['bus_code'], 'Q')

    def test_broken_engine_gives_a_safe_message(self):
        import sys
        import numpy as np
        from ocr.extractor import OcrEngineUnavailableError
        from ocr.table_ocr import _read_batch
        with mock.patch.dict(sys.modules, {'pytesseract': None}):
            with self.assertRaises(OcrEngineUnavailableError):
                _read_batch([np.zeros((20, 20), dtype=np.uint8)], 'eng', 6)

    def test_every_ocr_route_needs_review(self):
        self.assertIn('needs_review', parse_rows([_row()], 'incoming', 'engineering')[0]['review_flags'])


def _has_tesseract():
    cmd = resolve_tesseract_cmd()
    if not cmd:
        return False
    try:
        import pytesseract  # noqa: F401
    except ImportError:
        return False
    result = subprocess.run([cmd, '--list-langs'], capture_output=True, text=True)
    return {'tam', 'eng'} <= set(result.stdout.split())


def _tamil_font_path():
    for path in (
        r'C:\Windows\Fonts\Nirmala.ttc',
        '/usr/share/fonts/truetype/noto/NotoSansTamil-Regular.ttf',
        '/usr/share/fonts/truetype/lohit-tamil/Lohit-Tamil.ttf',
    ):
        if os.path.isfile(path):
            return path
    return None


def _bilingual_table_png(font_path):
    """Render a synthetic table with both Tamil and English stops."""
    from PIL import Image, ImageDraw, ImageFont
    image = Image.new('L', (1200, 320), 255)
    draw = ImageDraw.Draw(image)
    font = ImageFont.truetype(font_path, 24)
    xs = [20, 110, 230, 960, 1180]
    for y in (20, 90, 170, 250):
        draw.line([(20, y), (1180, y)], fill=0, width=2)
    for x in xs:
        draw.line([(x, 20), (x, 250)], fill=0, width=2)
    cells = {
        (0, 0): 'No', (0, 1): 'Bus', (0, 2): 'Bus Route', (0, 3): 'Time',
        (1, 0): '1', (1, 1): 'K1', (1, 2): 'திருநகர், Periyar, கோச்சடை', (1, 3): '8.00am',
        (2, 0): '2', (2, 1): 'T9', (2, 2): 'Sikkandar Chavadi, வண்டியூர்', (2, 3): '1.30pm',
    }
    row_ys = [35, 110, 190]
    for (row, col), text in cells.items():
        draw.text((xs[col] + 15, row_ys[row]), text, font=font, fill=0)
    buffer = io.BytesIO()
    image.save(buffer, 'PNG')
    return buffer.getvalue()


def _table_png():
    """A small English table with a time cell merged across two rows."""
    from PIL import Image, ImageDraw, ImageFont
    image = Image.new('L', (900, 300), 255)
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default(size=26)
    xs = [20, 120, 260, 700, 880]
    for y in (20, 80, 140, 200, 260):
        draw.line([(20, y), (880 if y != 200 else 700, y)], fill=0, width=2)
    for x in xs:
        draw.line([(x, 20), (x, 260)], fill=0, width=2)
    cells = {(0, 0): 'No', (0, 1): 'Bus', (0, 2): 'Route', (0, 3): 'Time',
             (1, 0): '1', (1, 1): 'M1', (1, 2): 'Periyar, Mahal', (1, 3): '8.00am',
             (2, 0): '2', (2, 1): 'N1', (2, 2): 'Park Town', (2, 3): '8.15am',
             (3, 0): '3', (3, 1): 'F1', (3, 2): 'Anna Nagar'}
    for (row, col), text in cells.items():
        draw.text((xs[col] + 15, 35 + row * 60), text, font=font, fill=0)
    buffer = io.BytesIO()
    image.save(buffer, 'PNG')
    return buffer.getvalue()


@unittest.skipUnless(_has_tesseract(), 'Tesseract with tam+eng is not installed')
class TesseractUploadTests(unittest.TestCase):
    def test_upload_creates_flagged_draft(self):
        from flask_jwt_extended import create_access_token
        from app import create_app
        from config import TestingConfig
        from models.database import get_db
        from models.user import User

        app = create_app(TestingConfig)
        with app.app_context():
            for name in ['users', 'schedule_documents', 'bus_routes', 'route_stops', 'master_stops', 'counters']:
                get_db()[name].delete_many({})
            User(name='a', email='a@klnce.edu', password_hash='x', role='admin', college='both',
                 phone='9000000000', is_active=True).save()
            headers = {'Authorization': 'Bearer ' + create_access_token(identity='a@klnce.edu')}
            response = app.test_client().post(
                '/api/schedules/upload', headers=headers,
                data={'file': (io.BytesIO(_table_png()), 't.png'), 'trip_direction': 'incoming',
                      'college': 'engineering'})
            self.assertEqual(response.status_code, 201, response.get_json())
            schedule = response.get_json()['schedule']
            self.assertEqual(schedule['status'], 'draft')
            routes = schedule['bus_routes']
            self.assertEqual(len(routes), 3)
            self.assertEqual(routes[0]['departure_time'], '08:00')
            self.assertEqual([r['departure_time'] for r in routes[1:]], ['08:15', '08:15'])
            self.assertIn('merged_cell_time', routes[2]['review_flags'])

            client, url = app.test_client(), f"/api/schedules/{schedule['id']}"
            self.assertEqual(client.post(url + '/publish', json={}, headers=headers).status_code, 400)
            edited = [{'bus_code': 'M1', 'departure_time': '08:00', 'stops': []}]
            self.assertEqual(client.put(url + '/routes', json={'routes': edited}, headers=headers).status_code, 400)
            edited = [{'departure_time': '08:00', 'stops': ['Periyar']}]
            self.assertEqual(client.put(url + '/routes', json={'routes': edited}, headers=headers).status_code, 400)

            get_db()['bus_routes'].update_one({'_id': routes[0]['id']}, {'$set': {'departure_time': None, 'review_flags': ['missing_time']}})
            detail = app.test_client().get(f"/api/schedules/{schedule['id']}", headers=headers).get_json()
            self.assertEqual(detail['schedule']['bus_routes'][0]['departure_time'], '')

    def test_synthetic_bilingual_tamil_english_table_ocr(self):
        font_path = _tamil_font_path()
        if not font_path:
            self.skipTest('No Tamil TrueType font installed on test host')
        import tempfile
        from ocr.table_ocr import read_timetable

        with tempfile.NamedTemporaryFile(suffix='.png', delete=False) as tmp:
            tmp.write(_bilingual_table_png(font_path))
            tmp_path = tmp.name
        try:
            raw_rows = read_timetable(tmp_path)
            parsed = parse_rows(raw_rows, 'incoming', 'engineering')
        finally:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)

        self.assertEqual(len(parsed), 2)
        self.assertEqual(parsed[0]['bus_code'], 'K1')
        self.assertEqual(parsed[0]['departure_time'], '08:00')
        joined_all = ' '.join(s for r in parsed for s in r['stops'])
        self.assertIn('Periyar', joined_all)
        self.assertTrue(any('\u0b80' <= ch <= '\u0bff' for ch in joined_all))

    def test_real_klnc_bilingual_upload_images(self):
        import pathlib
        from ocr.table_ocr import read_timetable

        uploads = pathlib.Path(__file__).resolve().parent.parent / 'uploads'
        sample = uploads / 'schedule_2fa94a4ff8f6.jpg'
        if not sample.exists():
            self.skipTest('Local KLNCE sample timetable image is not present')
        rows = read_timetable(str(sample))
        parsed = parse_rows(rows, 'incoming', 'engineering')
        self.assertGreaterEqual(len(parsed), 20)
        tamil_rows = [r for r in parsed if any('\u0b80' <= ch <= '\u0bff' for s in r['stops'] for ch in s)]
        english_stops = [r for r in parsed if any(any('A' <= ch <= 'Z' or 'a' <= ch <= 'z' for ch in s) for s in r['stops'])]
        self.assertGreaterEqual(len(tamil_rows), 15)
        self.assertGreaterEqual(len(english_stops), 5)
        self.assertGreaterEqual(sum(1 for r in parsed if r['departure_time']), 10)
        self.assertGreaterEqual(sum(1 for r in parsed if r['bus_code']), 15)

    def test_borderless_timetable_falls_back_to_spatial_ocr(self):
        """A timetable with NO visible table borders must still extract routes via spatial OCR."""
        import tempfile
        from PIL import Image, ImageDraw, ImageFont
        from ocr.table_ocr import read_timetable

        image = Image.new('L', (1050, 260), 255)
        draw = ImageDraw.Draw(image)
        font = ImageFont.load_default(size=24)
        rows_text = [
            'No   Bus   Route                         Time',
            '1    M1    Periyar, Mahal, Simmakkal     8.00am',
            '2    K2    Thirunagar, Pasumalai         8.10am',
            '3    F1    Anna Nagar, Mattuthavani      8.15am',
        ]
        for idx, line in enumerate(rows_text):
            draw.text((30, 30 + idx * 55), line, font=font, fill=0)

        with tempfile.NamedTemporaryFile(suffix='.png', delete=False) as tmp:
            image.save(tmp, 'PNG')
            tmp_path = tmp.name
        try:
            raw_rows = read_timetable(tmp_path)
            parsed = parse_rows(raw_rows, 'incoming', 'engineering')
        finally:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)

        self.assertGreaterEqual(len(parsed), 2)
        self.assertTrue(any('spatial_ocr_fallback' in r['review_flags'] for r in parsed))
        codes = {r['bus_code'] for r in parsed}
        times = {r['departure_time'] for r in parsed}
        self.assertTrue(codes & {'M1', 'K2', 'F1'}, f'Unexpected codes: {codes}')
        self.assertTrue(times & {'08:00', '08:10', '08:15'}, f'Unexpected times: {times}')

    def test_missing_outer_borders_uses_enhanced_projection_grid(self):
        """A table with faint lines and missing outer left/right borders should extract cleanly."""
        import tempfile
        from PIL import Image, ImageDraw, ImageFont
        from ocr.table_ocr import read_timetable

        image = Image.new('L', (950, 300), 240)
        draw = ImageDraw.Draw(image)
        font = ImageFont.load_default(size=24)
        # Only horizontal dividers and internal vertical dividers (no outer left/right border)
        for y in (30, 90, 150, 210, 270):
            draw.line([(20, y), (930, y)], fill=110, width=2)
        for x in (120, 240, 740):
            draw.line([(x, 30), (x, 270)], fill=110, width=2)
        cells = {
            (0, 0): 'No', (0, 1): 'Bus', (0, 2): 'Route', (0, 3): 'Time',
            (1, 0): '1', (1, 1): 'M1', (1, 2): 'Periyar, Mahal', (1, 3): '8.00am',
            (2, 0): '2', (2, 1): 'N1', (2, 2): 'Park Town', (2, 3): '8.15am',
            (3, 0): '3', (3, 1): 'F1', (3, 2): 'Anna Nagar', (3, 3): '8.20am',
        }
        xs = [25, 130, 250, 750]
        for (r_idx, c_idx), text in cells.items():
            draw.text((xs[c_idx], 48 + r_idx * 60), text, font=font, fill=20)

        with tempfile.NamedTemporaryFile(suffix='.png', delete=False) as tmp:
            image.save(tmp, 'PNG')
            tmp_path = tmp.name
        try:
            raw_rows = read_timetable(tmp_path)
            parsed = parse_rows(raw_rows, 'incoming', 'engineering')
        finally:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)

        self.assertGreaterEqual(len(parsed), 2)
        times = {r['departure_time'] for r in parsed}
        self.assertTrue(times & {'08:00', '08:15', '08:20'}, f'Unexpected times: {times}')

    def test_low_contrast_shadowed_timetable_extracts_rows(self):
        """A shadowed / uneven-lighting mobile-like photo should still extract timetable rows."""
        import tempfile
        import numpy as np
        from PIL import Image, ImageDraw, ImageFont
        from ocr.table_ocr import read_timetable

        image = Image.new('L', (950, 280), 255)
        draw = ImageDraw.Draw(image)
        font = ImageFont.load_default(size=24)
        for y in (20, 80, 140, 200, 260):
            draw.line([(20, y), (930, y)], fill=40, width=2)
        for x in (20, 110, 230, 730, 930):
            draw.line([(x, 20), (x, 260)], fill=40, width=2)
        cells = {
            (0, 0): 'No', (0, 1): 'Bus', (0, 2): 'Route', (0, 3): 'Time',
            (1, 0): '1', (1, 1): 'M1', (1, 2): 'Periyar, Mahal', (1, 3): '8.00am',
            (2, 0): '2', (2, 1): 'K1', (2, 2): 'Thirunagar, Pasumalai', (2, 3): '8.05am',
            (3, 0): '3', (3, 1): 'F1', (3, 2): 'Anna Nagar', (3, 3): '8.15am',
        }
        xs = [35, 125, 245, 745]
        for (r_idx, c_idx), text in cells.items():
            draw.text((xs[c_idx], 38 + r_idx * 60), text, font=font, fill=35)

        arr = np.array(image, dtype=np.float32)
        # Apply a diagonal shadow gradient across the image
        grad = np.linspace(0.45, 1.0, arr.shape[1], dtype=np.float32)
        shadowed = np.clip(arr * grad[None, :], 0, 255).astype(np.uint8)

        with tempfile.NamedTemporaryFile(suffix='.png', delete=False) as tmp:
            Image.fromarray(shadowed).save(tmp, 'PNG')
            tmp_path = tmp.name
        try:
            raw_rows = read_timetable(tmp_path)
            parsed = parse_rows(raw_rows, 'incoming', 'engineering')
        finally:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)

        self.assertGreaterEqual(len(parsed), 2)
        times = {r['departure_time'] for r in parsed}
        self.assertTrue(times & {'08:00', '08:05', '08:15'}, f'Unexpected times: {times}')


class PdfConverterTests(unittest.TestCase):
    def test_iter_pdf_page_images_enforces_page_limit_and_forwards_poppler_path(self):
        import tempfile
        from PIL import Image
        from ocr.pdf_converter import PdfPageLimitError, iter_pdf_page_images

        with tempfile.NamedTemporaryFile(suffix='.pdf', delete=False) as tmp:
            pdf_path = tmp.name

        try:
            with mock.patch.dict(os.environ, {'POPPLER_PATH': r'C:\poppler\bin'}):
                with mock.patch('pdf2image.pdfinfo_from_path', return_value={'Pages': 2}) as mock_info, \
                     mock.patch(
                         'pdf2image.convert_from_path',
                         side_effect=lambda *args, **kwargs: [Image.new('RGB', (40, 40), (255, 255, 255))],
                     ) as mock_conv:
                    yielded = list(iter_pdf_page_images(pdf_path, dpi=180, max_pages=5))
                    self.assertEqual(len(yielded), 2)
                    self.assertTrue(all(isinstance(p, str) and p.endswith('.png') for p in yielded))
                    self.assertFalse(any(os.path.exists(p) for p in yielded))
                    self.assertEqual(mock_info.call_args[1].get('poppler_path'), r'C:\poppler\bin')
                    self.assertEqual(mock_conv.call_args[1].get('poppler_path'), r'C:\poppler\bin')

            with mock.patch('pdf2image.pdfinfo_from_path', return_value={'Pages': 6}):
                with self.assertRaises(PdfPageLimitError):
                    list(iter_pdf_page_images(pdf_path, max_pages=5))
        finally:
            if os.path.exists(pdf_path):
                os.remove(pdf_path)


if __name__ == '__main__':
    unittest.main()
