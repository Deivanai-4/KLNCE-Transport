"""Regression tests: access control, publish/archive scope and transaction safety (mongomock only)."""

import os
import unittest
from unittest import mock

os.environ['FLASK_ENV'] = 'testing'

from flask_jwt_extended import create_access_token
from pymongo.errors import OperationFailure

from app import create_app
from config import TestingConfig
from models.bus_route import BusRoute
from models.database import get_db
from models.route_stop import RouteStop
from models.schedule import ScheduleDocument
from models.user import User

NEW_ROUTES = {'routes': [{'bus_code': 'N1', 'departure_time': '08:05', 'stops': ['New stop']}]}


class _FailingSession:
    """A session whose transaction raises the given error on first write."""
    def __init__(self, error):
        self.error = error
    def __enter__(self):
        return self
    def __exit__(self, *args):
        return False
    def start_transaction(self):
        raise self.error


class SecurityDataSafetyTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app(TestingConfig)
        self.ctx = self.app.app_context()
        self.ctx.push()
        self.db = get_db()
        for name in ['users', 'schedule_documents', 'bus_routes', 'route_stops', 'counters']:
            self.db[name].delete_many({})
        self.client = self.app.test_client()
        self.headers = {}
        for role in ('admin', 'student'):
            User(name=role, email=f'{role}@klnce.edu', password_hash='x', role=role,
                 college='engineering', phone='9000000000', is_active=True).save()
            token = create_access_token(identity=f'{role}@klnce.edu')
            self.headers[role] = {'Authorization': f'Bearer {token}'}

    def tearDown(self):
        self.ctx.pop()

    def _schedule(self, status='draft', college='both', trip='incoming'):
        s = ScheduleDocument(title='T', status=status, college=college, trip_direction=trip,
                             effective_date='2026-12-01')
        s.save()
        r = BusRoute(schedule_id=s.id, bus_code='M1', departure_time='08:00')
        r.save()
        RouteStop(bus_route_id=r.id, stop_order=1, stop_name_en='Old stop').save()
        return s

    def _status(self, schedule):
        return ScheduleDocument.find_by_id(schedule.id).status

    def _codes(self, schedule):
        return [r.bus_code for r in BusRoute.find_by_schedule(schedule.id)]

    # access control
    def test_draft_detail_is_admin_only(self):
        url = f'/api/schedules/{self._schedule().id}'
        self.assertEqual(self.client.get(url).status_code, 401)
        self.assertEqual(self.client.get(url, headers=self.headers['student']).status_code, 403)
        self.assertEqual(self.client.get(url, headers=self.headers['admin']).status_code, 200)

    def test_uploaded_files_are_admin_only(self):
        url = '/api/schedules/files/any.png'
        self.assertEqual(self.client.get(url).status_code, 401)
        self.assertEqual(self.client.get(url, headers=self.headers['student']).status_code, 403)
        self.assertEqual(self.client.get(url, headers=self.headers['admin']).status_code, 404)

    def test_student_cannot_change_or_publish(self):
        s = self._schedule()
        h = self.headers['student']
        self.assertEqual(self.client.put(f'/api/schedules/{s.id}/routes', headers=h, json=NEW_ROUTES).status_code, 403)
        self.assertEqual(self.client.post(f'/api/schedules/{s.id}/publish', headers=h).status_code, 403)
        self.assertEqual(self.client.delete(f'/api/schedules/{s.id}', headers=h).status_code, 403)

    # published status
    def test_saving_a_published_schedule_keeps_it_published(self):
        s = self._schedule(status='published')
        resp = self.client.put(f'/api/schedules/{s.id}/routes', headers=self.headers['admin'], json=NEW_ROUTES)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(self._status(s), 'published')
        self.assertEqual(self._codes(s), ['N1'])

    def test_missing_routes_never_wipes_data(self):
        s = self._schedule(status='published')
        for body in ({}, {'routes': []}):
            resp = self.client.put(f'/api/schedules/{s.id}/routes', headers=self.headers['admin'], json=body)
            self.assertEqual(resp.status_code, 400)
        self.assertEqual(self._codes(s), ['M1'])

    def test_missing_time_is_rejected_not_invented(self):
        s = self._schedule()
        body = {'routes': [{'bus_code': 'N1', 'departure_time': None, 'stops': ['A']}]}
        resp = self.client.put(f'/api/schedules/{s.id}/routes', headers=self.headers['admin'], json=body)
        self.assertEqual(resp.status_code, 400)

    # archiving scope
    def _publish(self, schedule):
        return self.client.post(f'/api/schedules/{schedule.id}/publish', headers=self.headers['admin'])

    def test_publish_archives_only_the_same_college_and_direction(self):
        eng = self._schedule('published', 'engineering')
        arts = self._schedule('published', 'arts_science')
        evening = self._schedule('published', 'engineering', 'outgoing')
        self.assertEqual(self._publish(self._schedule('verified', 'engineering')).status_code, 200)
        self.assertEqual(self._status(eng), 'archived')
        self.assertEqual(self._status(arts), 'published')
        self.assertEqual(self._status(evening), 'published')

    def test_publishing_both_replaces_every_college(self):
        eng = self._schedule('published', 'engineering')
        arts = self._schedule('published', 'arts_science')
        self.assertEqual(self._publish(self._schedule('verified', 'both')).status_code, 200)
        self.assertEqual([self._status(eng), self._status(arts)], ['archived', 'archived'])

    def test_unreviewed_flagged_draft_cannot_be_published(self):
        live = self._schedule('published')
        draft = self._schedule('draft')
        self.db['bus_routes'].update_many({'schedule_id': draft.id}, {'$set': {'review_flags': ['missing_time']}})
        self.assertEqual(self._publish(draft).status_code, 400)
        self.assertEqual(self._status(live), 'published')

    # transaction safety
    def _put_with_session_error(self, error):
        s = self._schedule(status='published')
        client = mock.Mock()
        client.start_session.return_value = _FailingSession(error)
        with mock.patch('routes.schedules.get_mongo_client', return_value=client):
            resp = self.client.put(f'/api/schedules/{s.id}/routes', headers=self.headers['admin'], json=NEW_ROUTES)
        return s, resp

    def test_transaction_error_leaves_data_untouched(self):
        s, resp = self._put_with_session_error(OperationFailure('write conflict', code=112))
        self.assertEqual(resp.status_code, 500)
        self.assertEqual(self._codes(s), ['M1'])

    def test_server_without_transactions_still_saves(self):
        error = OperationFailure('Transaction numbers are only allowed on a replica set member or mongos', code=20)
        s, resp = self._put_with_session_error(error)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(self._codes(s), ['N1'])

    def test_failed_non_transactional_save_keeps_old_routes(self):
        s = self._schedule(status='published')
        stops = self.db['route_stops']
        with mock.patch.object(type(stops), 'insert_many', autospec=True) as insert:
            real_calls = []
            def fail_on_stops(collection, docs, *args, **kwargs):
                if collection.name == 'route_stops':
                    raise RuntimeError('disk full')
                real_calls.append(collection.name)
                for doc in docs:
                    collection.insert_one(doc)
            insert.side_effect = fail_on_stops
            resp = self.client.put(f'/api/schedules/{s.id}/routes', headers=self.headers['admin'], json=NEW_ROUTES)
        self.assertEqual(resp.status_code, 500)
        self.assertEqual(self._codes(s), ['M1'])
        self.assertEqual(stops.count_documents({}), 1)


if __name__ == '__main__':
    unittest.main()
