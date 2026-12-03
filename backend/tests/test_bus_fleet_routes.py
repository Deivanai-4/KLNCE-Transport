"""
Regression tests for Bus Fleet & Route Mapping (GET /api/buses & ?scope=all).
"""

import os
import unittest
from datetime import datetime
from unittest.mock import patch

os.environ['FLASK_ENV'] = 'testing'

from flask_jwt_extended import create_access_token
from app import create_app
from config import TestingConfig
from models.bus_route import BusRoute
from models.database import get_db
from models.route_stop import RouteStop
from models.schedule import ScheduleDocument
from models.user import User
from services.schedule_visibility import IST


class BusFleetRouteMappingTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app(TestingConfig)
        self.app_context = self.app.app_context()
        self.app_context.push()

        self.db = get_db()
        for coll in ['users', 'schedule_documents', 'bus_routes', 'route_stops', 'counters']:
            self.db[coll].delete_many({})

        admin = User(
            name='Fleet Admin',
            email='fleet_admin@klnce.edu',
            password_hash='unused',
            role='admin',
        ).save()
        User(
            name='Fleet Student',
            email='fleet_student@klnce.edu',
            password_hash='unused',
            role='student',
        ).save()
        self.admin_headers = {
            'Authorization': f"Bearer {create_access_token(identity='fleet_admin@klnce.edu')}"
        }
        self.student_headers = {
            'Authorization': f"Bearer {create_access_token(identity='fleet_student@klnce.edu')}"
        }

        # Published outgoing schedule with 2 routes (e.g. K with 4 stops, I1 with 6 stops)
        self.pub_sched = ScheduleDocument(
            title='Published Outgoing',
            file_url='',
            file_type='image',
            trip_direction='outgoing',
            college='both',
            effective_date='2026-12-03',
            status='published',
            created_by=admin.id,
        ).save()

        # Empty incoming published schedule (simulating live Atlas sched 15)
        self.empty_incoming_sched = ScheduleDocument(
            title='Empty Incoming',
            file_url='',
            file_type='image',
            trip_direction='incoming',
            college='both',
            effective_date='2026-12-04',
            status='published',
            created_by=admin.id,
        ).save()

        # Archived historical schedule with another route
        self.arch_sched = ScheduleDocument(
            title='Archived Schedule',
            file_url='',
            file_type='image',
            trip_direction='incoming',
            college='both',
            effective_date='2026-11-10',
            status='archived',
            created_by=admin.id,
        ).save()

        r_k = BusRoute(
            schedule_id=self.pub_sched.id,
            bus_code='K',
            route_display_name='Thirunagar 8 to KLNCE Campus',
            departure_time='08:00',
            college='engineering',
            display_order=1,
        ).save()
        for idx, stop_name in enumerate(['Thirunagar 8', '1valaivu', 'Harvey Patti', 'TPK Park'], start=1):
            RouteStop(
                bus_route_id=r_k.id,
                stop_order=idx,
                stop_name_en=stop_name,
                stop_name_ta=stop_name,
                estimated_arrival_time=f'08:0{idx - 1}',
            ).save()

        r_i1 = BusRoute(
            schedule_id=self.pub_sched.id,
            bus_code='I1',
            route_display_name='TPK Amman Kovil to KLNCE Campus',
            departure_time='08:00',
            college='engineering',
            display_order=2,
        ).save()
        for idx in range(1, 7):
            RouteStop(
                bus_route_id=r_i1.id,
                stop_order=idx,
                stop_name_en=f'Stop {idx}',
                stop_name_ta=f'Stop {idx}',
            ).save()

        r_arch = BusRoute(
            schedule_id=self.arch_sched.id,
            bus_code='E',
            route_display_name='Alagappan Nagar to KLNCE Campus',
            departure_time='08:05',
            college='engineering',
            display_order=1,
        ).save()
        RouteStop(
            bus_route_id=r_arch.id,
            stop_order=1,
            stop_name_en='Alagappan Nagar',
            stop_name_ta='Alagappan Nagar',
        ).save()

        self.client = self.app.test_client()

    def tearDown(self):
        self.app_context.pop()

    def test_buses_endpoint_includes_route_name_and_all_stops(self):
        afternoon = datetime(2026, 12, 3, 15, 0, tzinfo=IST)
        with patch('models.schedule.active_trip_at', return_value='outgoing'):
            resp = self.client.get('/api/buses')

        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertFalse(data['is_fallback'])
        self.assertEqual(data['schedule_status'], 'published')
        self.assertEqual(data['effective_date'], '2026-12-03')
        self.assertEqual(data['trip_direction'], 'outgoing')
        buses = data['buses']
        self.assertEqual(len(buses), 2)

        bus_k = next(b for b in buses if b['bus_code'] == 'K')
        self.assertEqual(bus_k['route_display_name'], 'Thirunagar 8 to KLNCE Campus')
        self.assertEqual(bus_k['route_name'], 'Thirunagar 8 to KLNCE Campus')
        self.assertEqual(len(bus_k['stops']), 4)
        self.assertEqual(bus_k['stops'][0]['estimated_arrival_time'], '08:00')
        self.assertEqual(bus_k['stops'][0]['arrival_time'], '08:00')

        bus_i1 = next(b for b in buses if b['bus_code'] == 'I1')
        self.assertEqual(len(bus_i1['stops']), 6)

    def test_buses_endpoint_falls_back_when_active_slot_is_empty_or_overnight(self):
        # Simulate overnight closure (active_trip_at -> None)
        with patch('models.schedule.active_trip_at', return_value=None):
            night_resp = self.client.get('/api/buses')
        self.assertEqual(night_resp.status_code, 200)
        night_data = night_resp.get_json()
        self.assertEqual(len(night_data['buses']), 2)
        self.assertTrue(night_data['is_fallback'])
        self.assertEqual(night_data['schedule_id'], self.pub_sched.id)
        self.assertEqual(night_data['schedule_status'], 'published')
        self.assertEqual(night_data['effective_date'], '2026-12-03')
        self.assertEqual(night_data['trip_direction'], 'outgoing')

        # Simulate morning slot when empty incoming schedule is published
        with patch('models.schedule.active_trip_at', return_value='incoming'):
            morning_resp = self.client.get('/api/buses')
        self.assertEqual(morning_resp.status_code, 200)
        morning_data = morning_resp.get_json()
        self.assertEqual(len(morning_data['buses']), 2)
        self.assertTrue(morning_data['is_fallback'])
        self.assertEqual(morning_data['schedule_status'], 'published')
        self.assertEqual(morning_data['effective_date'], '2026-12-03')

    def test_buses_scope_all_requires_admin_and_returns_all_stored_route_records(self):
        unauth_resp = self.client.get('/api/buses?scope=all')
        self.assertEqual(unauth_resp.status_code, 401)

        student_resp = self.client.get('/api/buses?scope=all', headers=self.student_headers)
        self.assertEqual(student_resp.status_code, 403)

        resp = self.client.get('/api/buses?scope=all', headers=self.admin_headers)
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertEqual(data['total'], 3)
        names = {b['route_name'] for b in data['buses']}
        self.assertIn('Thirunagar 8 to KLNCE Campus', names)
        self.assertIn('TPK Amman Kovil to KLNCE Campus', names)
        self.assertIn('Alagappan Nagar to KLNCE Campus', names)
        arch_item = next(b for b in data['buses'] if b['bus_code'] == 'E')
        self.assertEqual(arch_item['schedule_status'], 'archived')
        self.assertEqual(arch_item['effective_date'], '2026-11-10')
