"""Background (async) timetable upload: start, poll, errors, safety."""
import base64
import os
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import bcrypt
from flask_jwt_extended import create_access_token

os.environ['FLASK_ENV'] = 'testing'

from app import create_app
from config import TestingConfig
from models.database import get_db
from models.user import User
from ocr.table_ocr import TableNotFoundError
from routes import schedules as sch

ROWS = [{'bus_code': 'A1', 'route_display_name': 'Stop One - Stop Two',
         'departure_time': '07:10', 'college': 'engineering',
         'stops': ['Stop One', 'Stop Two'], 'review_flags': ['needs_review']}]


class BackgroundUploadTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app(TestingConfig)
        self.ctx = self.app.app_context()
        self.ctx.push()
        self.db = get_db()
        for c in ['users', 'bus_routes', 'route_stops', 'schedule_documents', 'counters']:
            self.db[c].delete_many({})
        pw = bcrypt.hashpw(b'x', bcrypt.gensalt()).decode()
        self.admin = User(name='A', email='a@klnce.edu', password_hash=pw, role='admin',
                          college='both', is_active=True)
        self.admin.save()
        other = User(name='B', email='b@klnce.edu', password_hash=pw, role='admin',
                     college='both', is_active=True)
        other.save()
        self.h = {'Authorization': 'Bearer ' + create_access_token(identity=self.admin.email)}
        self.h2 = {'Authorization': 'Bearer ' + create_access_token(identity=other.email)}
        self.client = self.app.test_client()
        sch._UPLOAD_JOBS.clear()
        self.body = {'title': 't', 'trip_direction': 'incoming', 'college': 'both',
                     'effective_date': '2026-12-03', 'filename': 'x.png', 'async': True,
                     'file_base64': base64.b64encode(b'\x89PNG fake').decode()}

    def tearDown(self):
        self.ctx.pop()

    def _wait(self, job_id, headers=None, limit=5):
        end = time.time() + limit
        while time.time() < end:
            r = self.client.get(f'/api/schedules/upload/status/{job_id}', headers=headers or self.h)
            if r.get_json().get('status') != 'running':
                return r
            time.sleep(0.05)
        self.fail('job did not finish')

    def test_returns_202_then_done_with_draft(self):
        with patch.object(sch, '_extract_with_tesseract', return_value=ROWS):
            r = self.client.post('/api/schedules/upload', json=self.body, headers=self.h)
            self.assertEqual(r.status_code, 202)
            res = self._wait(r.get_json()['job_id'])
        data = res.get_json()
        self.assertEqual(data['status'], 'done')
        self.assertEqual(data['schedule']['status'], 'draft')
        self.assertEqual(self.db['schedule_documents'].count_documents({}), 1)
        self.assertEqual(self.db['bus_routes'].find_one({})['review_flags'], ['needs_review'])

    def test_slow_ocr_returns_immediately_and_reports_running(self):
        gate = threading.Event()
        def slow(*a, **k):
            gate.wait(5)
            return ROWS
        with patch.object(sch, '_extract_with_tesseract', side_effect=slow):
            t0 = time.time()
            r = self.client.post('/api/schedules/upload', json=self.body, headers=self.h)
            self.assertLess(time.time() - t0, 1)
            jid = r.get_json()['job_id']
            self.assertEqual(self.client.get(f'/api/schedules/upload/status/{jid}',
                                             headers=self.h).get_json()['status'], 'running')
            gate.set()
            self.assertEqual(self._wait(jid).get_json()['status'], 'done')

    def test_second_upload_while_running_is_busy_then_slot_released(self):
        gate = threading.Event()
        def slow(*a, **k):
            gate.wait(5)
            return ROWS
        with patch.object(sch, '_extract_with_tesseract', side_effect=slow):
            jid = self.client.post('/api/schedules/upload', json=self.body, headers=self.h).get_json()['job_id']
            busy = self.client.post('/api/schedules/upload', json=self.body, headers=self.h)
            self.assertEqual(busy.status_code, 503)
            gate.set()
            self._wait(jid)
            again = self.client.post('/api/schedules/upload', json=self.body, headers=self.h)
            self.assertEqual(again.status_code, 202)
            self._wait(again.get_json()['job_id'])

    def test_failures_are_reported_and_save_nothing(self):
        cases = [(TableNotFoundError('No table.'), 422, 'No table.'),
                 (TimeoutError('Took too long.'), 504, 'Took too long.'),
                 (ValueError('boom'), 500, 'boom')]
        for exc, code, text in cases:
            with patch.object(sch, '_extract_with_tesseract', side_effect=exc):
                jid = self.client.post('/api/schedules/upload', json=self.body, headers=self.h).get_json()['job_id']
                data = self._wait(jid).get_json()
            self.assertEqual(data['status'], 'failed')
            self.assertEqual(data['http_status'], code)
            self.assertIn(text, data['error'])
        self.assertEqual(self.db['schedule_documents'].count_documents({}), 0)

    def test_empty_result_fails_and_file_removed(self):
        with tempfile.TemporaryDirectory() as d:
            self.app.config['UPLOAD_FOLDER'] = d
            with patch.object(sch, '_extract_with_tesseract', return_value=[]):
                jid = self.client.post('/api/schedules/upload', json=self.body, headers=self.h).get_json()['job_id']
                self._wait(jid)
            self.assertEqual(os.listdir(d), [])

    def test_other_admin_and_unknown_id_cannot_read_job(self):
        with patch.object(sch, '_extract_with_tesseract', return_value=ROWS):
            jid = self.client.post('/api/schedules/upload', json=self.body, headers=self.h).get_json()['job_id']
            self._wait(jid)
        self.assertEqual(self.client.get(f'/api/schedules/upload/status/{jid}', headers=self.h2).status_code, 404)
        self.assertEqual(self.client.get('/api/schedules/upload/status/nope', headers=self.h).status_code, 404)
        self.assertEqual(self.client.get(f'/api/schedules/upload/status/{jid}').status_code, 401)

    def test_bad_file_type_still_rejected_before_job(self):
        self.body['filename'] = 'x.exe'
        r = self.client.post('/api/schedules/upload', json=self.body, headers=self.h)
        self.assertEqual(r.status_code, 400)
        self.assertEqual(len(sch._UPLOAD_JOBS), 0)

    def test_old_finished_jobs_are_purged(self):
        sch._UPLOAD_JOBS['old'] = {'status': 'done', 'admin_id': 1, 'started': 0,
                                   'finished': time.monotonic() - 99999, 'body': {}, 'http_status': 201}
        with sch._UPLOAD_JOBS_LOCK:
            sch._purge_old_jobs()
        self.assertNotIn('old', sch._UPLOAD_JOBS)


if __name__ == '__main__':
    unittest.main()
