"""
Phase 2.5 OCR Upload, Memory, Concurrency, PDF Streaming & Error Handling Tests.
"""

import base64
import io
import os
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import bcrypt
import numpy as np
from PIL import Image
from flask_jwt_extended import create_access_token

os.environ['FLASK_ENV'] = 'testing'

from app import create_app
from config import TestingConfig
from models.database import get_db
from models.user import User
from ocr.extractor import OcrEngineUnavailableError, ocr_execution_slot
from ocr.preprocessor import MAX_OCR_IMAGE_DIMENSION, preprocess_image


class OcrUploadStabilityTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app(TestingConfig)
        self.app_context = self.app.app_context()
        self.app_context.push()
        self.temp_upload_dir = tempfile.mkdtemp(prefix='klnce_test_uploads_')

        self.db = get_db()
        for coll in [
            'users',
            'bus_routes',
            'route_stops',
            'schedule_documents',
            'counters',
        ]:
            self.db[coll].delete_many({})

        hashed_pw = bcrypt.hashpw('admin123'.encode('utf-8'), bcrypt.gensalt()).decode('utf-8')
        self.admin = User(
            name='OCR Admin',
            email='ocr_admin@klnce.edu',
            password_hash=hashed_pw,
            role='admin',
            college='both',
            is_active=True,
        )
        self.admin.save()

        self.admin_token = create_access_token(identity=self.admin.email)
        self.admin_headers = {'Authorization': f'Bearer {self.admin_token}'}
        self.client = self.app.test_client()

    def tearDown(self):
        self.app_context.pop()
        for name in os.listdir(self.temp_upload_dir):
            try:
                os.remove(os.path.join(self.temp_upload_dir, name))
            except OSError:
                pass
        try:
            os.rmdir(self.temp_upload_dir)
        except OSError:
            pass

    @staticmethod
    def _make_image_bytes(width: int, height: int, fmt: str = 'PNG', exif_orientation: int | None = None) -> bytes:
        arr = np.full((height, width, 3), 245, dtype=np.uint8)
        arr[40::30, 30:-30] = 25
        img = Image.fromarray(arr)
        buf = io.BytesIO()
        if exif_orientation is not None:
            exif = img.getexif()
            exif[274] = exif_orientation  # 6 = Rotate 90 CW
            img.save(buf, format=fmt, exif=exif)
        else:
            img.save(buf, format=fmt)
        img.close()
        return buf.getvalue()

    def test_preprocessor_bounds_large_image_and_corrects_exif_preserving_original(self):
        orig_path = os.path.join(self.temp_upload_dir, 'large_rotated.jpg')
        raw = self._make_image_bytes(4000, 2000, fmt='JPEG', exif_orientation=6)
        with open(orig_path, 'wb') as f:
            f.write(raw)

        out_path = preprocess_image(orig_path)
        try:
            self.assertNotEqual(out_path, orig_path)
            self.assertTrue(os.path.exists(out_path))
            # Original stays intact at 4000x2000
            with Image.open(orig_path) as orig_img:
                self.assertEqual(orig_img.size, (4000, 2000))
            # Preprocessed image rotated (width < height) and bounded <= MAX_OCR_IMAGE_DIMENSION
            with Image.open(out_path) as proc_img:
                self.assertLessEqual(max(proc_img.size), MAX_OCR_IMAGE_DIMENSION)
                self.assertLess(proc_img.size[0], proc_img.size[1])
        finally:
            if os.path.exists(out_path):
                os.remove(out_path)

    def test_small_png_upload_success_cleans_temp_file_and_publishes_to_students(self):
        small_bytes = self._make_image_bytes(800, 600, fmt='PNG')
        b64 = base64.b64encode(small_bytes).decode('ascii')

        temp_files_seen = []

        def fake_extract(img_path):
            temp_files_seen.append(img_path)
            self.assertTrue(os.path.exists(img_path))
            return [
                {
                    'text': '1 K Thirunagar, Harvey Patti, Pasumalai 8.00am',
                    'box': [[10, 10], [300, 10], [300, 30], [10, 30]],
                    'confidence': 0.96,
                }
            ]

        with patch('services.storage_service.UPLOAD_FOLDER', self.temp_upload_dir), \
             patch('routes.schedules.extract_schedule_from_image', side_effect=fake_extract):
            resp = self.client.post(
                '/api/schedules/upload',
                json={
                    'title': 'Morning Schedule PNG',
                    'trip_direction': 'incoming',
                    'college': 'both',
                    'effective_date': '2026-12-03',
                    'filename': 'small_schedule.png',
                    'file_base64': b64,
                },
                headers=self.admin_headers,
            )

        self.assertEqual(resp.status_code, 201)
        data = resp.get_json()
        sched = data['schedule']
        self.assertEqual(sched['status'], 'draft')
        self.assertEqual(len(sched['bus_routes']), 1)
        self.assertEqual(sched['bus_routes'][0]['bus_code'], 'K')

        # Temp preprocessed image must be deleted; original saved upload preserved
        self.assertEqual(len(temp_files_seen), 1)
        self.assertFalse(os.path.exists(temp_files_seen[0]))
        self.assertEqual(len(os.listdir(self.temp_upload_dir)), 1)

        # Admin review update -> publish -> student query compatibility
        sched_id = sched['id']
        put_resp = self.client.put(
            f'/api/schedules/{sched_id}/routes',
            json={
                'routes': [
                    {
                        'bus_code': 'K',
                        'departure_time': '08:00',
                        'college': 'engineering',
                        'route_display_name': 'Thirunagar to KLNCE',
                        'stops': ['Thirunagar', 'Pasumalai'],
                    }
                ]
            },
            headers=self.admin_headers,
        )
        self.assertEqual(put_resp.status_code, 200)

        pub_resp = self.client.post(
            f'/api/schedules/{sched_id}/publish',
            json={},
            headers=self.admin_headers,
        )
        self.assertEqual(pub_resp.status_code, 200)
        self.assertEqual(pub_resp.get_json()['schedule']['status'], 'published')

        with patch('routes.schedules.ist_now') as mock_now, \
             patch('routes.buses.ist_now') as mock_bus_now:
            from datetime import datetime
            from services.schedule_visibility import IST
            morning = datetime(2026, 12, 3, 8, 30, tzinfo=IST)
            mock_now.return_value = morning
            mock_bus_now.return_value = morning

            stud_sched = self.client.get('/api/schedules/published')
            self.assertEqual(stud_sched.status_code, 200)
            self.assertIsNotNone(stud_sched.get_json()['schedule'])

            bus_search = self.client.get('/api/buses/search?stop=Thirunagar')
            self.assertEqual(bus_search.status_code, 200)
            self.assertEqual(bus_search.get_json()['count'], 1)

    def test_failed_ocr_does_not_fabricate_records_or_leave_orphaned_drafts(self):
        small_bytes = self._make_image_bytes(600, 400, fmt='PNG')
        b64 = base64.b64encode(small_bytes).decode('ascii')

        with patch('services.storage_service.UPLOAD_FOLDER', self.temp_upload_dir), \
             patch(
                 'routes.schedules.extract_schedule_from_image',
                 side_effect=OcrEngineUnavailableError('PaddleOCR unavailable'),
             ):
            resp = self.client.post(
                '/api/schedules/upload',
                json={
                    'title': 'Broken OCR Test',
                    'trip_direction': 'incoming',
                    'college': 'both',
                    'effective_date': '2026-12-03',
                    'filename': 'broken.png',
                    'file_base64': b64,
                },
                headers=self.admin_headers,
            )

        self.assertEqual(resp.status_code, 503)
        self.assertIn('error', resp.get_json())
        self.assertEqual(self.db['schedule_documents'].count_documents({}), 0)
        self.assertEqual(self.db['bus_routes'].count_documents({}), 0)
        self.assertEqual(len(os.listdir(self.temp_upload_dir)), 0)

        # Also test empty OCR output -> 422 without hardcoded template fallback
        with patch('services.storage_service.UPLOAD_FOLDER', self.temp_upload_dir), \
             patch('routes.schedules.extract_schedule_from_image', return_value=[]):
            empty_resp = self.client.post(
                '/api/schedules/upload',
                json={
                    'title': 'Blank Image Test',
                    'trip_direction': 'incoming',
                    'college': 'both',
                    'effective_date': '2026-12-03',
                    'filename': 'blank.png',
                    'file_base64': b64,
                },
                headers=self.admin_headers,
            )

        self.assertEqual(empty_resp.status_code, 422)
        self.assertEqual(self.db['schedule_documents'].count_documents({}), 0)
        self.assertEqual(len(os.listdir(self.temp_upload_dir)), 0)

    def test_concurrent_ocr_upload_is_blocked_safely(self):
        small_bytes = self._make_image_bytes(400, 300, fmt='PNG')
        b64 = base64.b64encode(small_bytes).decode('ascii')

        with ocr_execution_slot():
            resp = self.client.post(
                '/api/schedules/upload',
                json={
                    'title': 'Concurrent Test',
                    'trip_direction': 'incoming',
                    'college': 'both',
                    'effective_date': '2026-12-03',
                    'filename': 'concurrent.png',
                    'file_base64': b64,
                },
                headers=self.admin_headers,
            )

        self.assertEqual(resp.status_code, 503)
        self.assertIn('already in progress', resp.get_json()['error'].lower())
        self.assertEqual(self.db['schedule_documents'].count_documents({}), 0)

    def test_multipage_pdf_streams_one_page_at_a_time_and_enforces_page_limit(self):
        pdf_bytes = b'%PDF-1.4\n%Mock multi-page PDF content\n'
        b64 = base64.b64encode(pdf_bytes).decode('ascii')
        convert_calls = []
        extracted_pages = []

        def fake_convert(path, dpi=150, first_page=1, last_page=1):
            convert_calls.append((dpi, first_page, last_page))
            self.assertEqual(first_page, last_page)
            return [Image.new('RGB', (400, 300), color=(255, 255, 255))]

        def fake_extract(page_path):
            extracted_pages.append(page_path)
            # Only the current page temp file should exist right now
            self.assertTrue(os.path.exists(page_path))
            for prev in extracted_pages[:-1]:
                self.assertFalse(os.path.exists(prev))
            page_no = len(extracted_pages)
            return [
                {
                    'text': f'{page_no} K{page_no} StopA{page_no}, StopB{page_no} 8.0{page_no}am',
                    'box': [],
                    'confidence': 0.9,
                }
            ]

        fake_pdf2image = SimpleNamespace(
            pdfinfo_from_path=lambda _p: {'Pages': 3},
            convert_from_path=fake_convert,
        )

        with patch.dict(sys.modules, {'pdf2image': fake_pdf2image}), \
             patch('services.storage_service.UPLOAD_FOLDER', self.temp_upload_dir), \
             patch('routes.schedules.extract_schedule_from_image', side_effect=fake_extract):
            resp = self.client.post(
                '/api/schedules/upload',
                json={
                    'title': '3-Page PDF Schedule',
                    'trip_direction': 'incoming',
                    'college': 'both',
                    'effective_date': '2026-12-03',
                    'filename': 'schedule_3pages.pdf',
                    'file_base64': b64,
                },
                headers=self.admin_headers,
            )

        self.assertEqual(resp.status_code, 201)
        self.assertEqual(convert_calls, [(150, 1, 1), (150, 2, 2), (150, 3, 3)])
        for temp_page in extracted_pages:
            self.assertFalse(os.path.exists(temp_page))
        self.assertEqual(len(resp.get_json()['schedule']['bus_routes']), 3)

        # Verify page limit (> 5 pages) fails cleanly with 400 and no draft
        over_limit_pdf2image = SimpleNamespace(
            pdfinfo_from_path=lambda _p: {'Pages': 8},
            convert_from_path=fake_convert,
        )
        with patch.dict(sys.modules, {'pdf2image': over_limit_pdf2image}), \
             patch('services.storage_service.UPLOAD_FOLDER', self.temp_upload_dir):
            over_resp = self.client.post(
                '/api/schedules/upload',
                json={
                    'title': '8-Page PDF Schedule',
                    'trip_direction': 'incoming',
                    'college': 'both',
                    'effective_date': '2026-12-03',
                    'filename': 'too_many_pages.pdf',
                    'file_base64': b64,
                },
                headers=self.admin_headers,
            )
        self.assertEqual(over_resp.status_code, 400)
        self.assertIn('maximum supported', over_resp.get_json()['error'].lower())
        self.assertEqual(self.db['schedule_documents'].count_documents({}), 1)
        # Only the 3-page PDF original remains in upload folder
        self.assertEqual(len(os.listdir(self.temp_upload_dir)), 1)
