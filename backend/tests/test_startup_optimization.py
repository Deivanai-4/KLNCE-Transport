"""
Regression tests for Render startup optimization:
- Batched _create_indexes() preserving all 42 indexes (unique, compound, text)
- Single-query seed_counters_if_needed() & concurrent get_next_sequence()
- Lazy OpenCV/NumPy/Pillow imports in ocr.preprocessor
- Fast / liveness and bounded /api/health readiness checks
"""

import os
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import MagicMock, patch

os.environ["FLASK_ENV"] = "testing"

import mongomock
from pymongo import ASCENDING, DESCENDING
from pymongo.errors import DuplicateKeyError, PyMongoError

from app import create_app
from config import TestingConfig
from models import database as db_mod
from models.database import (
    _COLLECTION_INDEXES,
    _SEQUENCE_COLLECTIONS,
    _create_indexes,
    get_db,
    get_next_sequence,
    seed_counters_if_needed,
)
from ocr.preprocessor import preprocess_image


EXPECTED_INDEX_NAMES_BY_COLLECTION = {
    "users": {"users_email_unique", "users_role", "users_is_active"},
    "bus_routes": {"bus_routes_schedule_id", "bus_routes_bus_code"},
    "route_stops": {
        "route_stops_bus_route_id",
        "route_stops_route_order",
        "route_stops_name_en",
        "route_stops_name_ta",
        "route_stops_text_search",
    },
    "gps_locations": {
        "gps_bus_code",
        "gps_is_active",
        "gps_bus_time",
        "gps_bus_active_time",
    },
    "schedule_documents": {"sched_status", "sched_direction", "sched_eff_date"},
    "notifications": {"notif_sent_at"},
    "master_stops": {"ms_name_en", "master_stops_text_search"},
    "daily_schedules": {"daily_sched_date_session", "daily_sched_status"},
    "students": {
        "students_reg_no_unique",
        "students_route_name",
        "students_bus_number",
        "students_department",
        "students_year",
        "students_transport_active",
        "students_mobile",
    },
    "sms_campaigns": {
        "sms_campaigns_created_at",
        "sms_campaigns_status",
        "sms_campaigns_target_type",
        "sms_campaigns_route_name",
        "sms_campaigns_bus_number",
    },
    "announcements": {
        "announcements_created_at",
        "announcements_status",
        "announcements_category",
        "announcements_priority",
        "announcements_target_type",
        "announcements_target_route",
        "announcements_target_bus",
        "announcements_student_feed",
    },
}


class StartupOptimizationTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app(TestingConfig)
        self.app_context = self.app.app_context()
        self.app_context.push()
        self.db = get_db()
        for coll in _SEQUENCE_COLLECTIONS + ["counters"]:
            self.db[coll].delete_many({})
        self.client = self.app.test_client()

    def tearDown(self):
        self.app_context.pop()

    def test_all_42_indexes_created_with_expected_specs_and_idempotency(self):
        client = mongomock.MongoClient()
        db = client["isolated_index_test"]

        _create_indexes(db)
        # Repeated call must be safe and idempotent
        _create_indexes(db)

        total_custom_indexes = 0
        for coll_name, expected_names in EXPECTED_INDEX_NAMES_BY_COLLECTION.items():
            info = db[coll_name].index_information()
            actual_names = {name for name in info if name != "_id_"}
            self.assertEqual(
                actual_names,
                expected_names,
                f"Index mismatch on {coll_name}: {actual_names}",
            )
            total_custom_indexes += len(actual_names)

        self.assertEqual(total_custom_indexes, 42)

        # Verify exact uniqueness, compound keys, and sort directions
        users_idx = db["users"].index_information()
        self.assertTrue(users_idx["users_email_unique"]["unique"])
        self.assertEqual(
            list(users_idx["users_email_unique"]["key"]), [("email", ASCENDING)]
        )

        students_idx = db["students"].index_information()
        self.assertTrue(students_idx["students_reg_no_unique"]["unique"])
        self.assertEqual(
            list(students_idx["students_reg_no_unique"]["key"]),
            [("register_number", ASCENDING)],
        )

        self.assertEqual(
            list(db["route_stops"].index_information()["route_stops_route_order"]["key"]),
            [("bus_route_id", ASCENDING), ("stop_order", ASCENDING)],
        )
        self.assertEqual(
            list(db["gps_locations"].index_information()["gps_bus_active_time"]["key"]),
            [
                ("bus_code", ASCENDING),
                ("is_active_trip", ASCENDING),
                ("recorded_at", DESCENDING),
            ],
        )
        self.assertEqual(
            list(db["announcements"].index_information()["announcements_student_feed"]["key"]),
            [
                ("status", ASCENDING),
                ("priority", DESCENDING),
                ("created_at", DESCENDING),
            ],
        )
        self.assertIn(
            "route_stops_text_search",
            db["route_stops"].index_information(),
        )
        self.assertIn(
            "master_stops_text_search",
            db["master_stops"].index_information(),
        )

    def test_unique_constraints_reject_duplicate_email_and_register_number(self):
        self.db["users"].insert_one({"_id": 1, "email": "dup@klnce.edu", "role": "student"})
        with self.assertRaises(DuplicateKeyError):
            self.db["users"].insert_one(
                {"_id": 2, "email": "dup@klnce.edu", "role": "student"}
            )

        self.db["students"].insert_one(
            {"_id": 1, "register_number": "910622104001", "name": "Student A"}
        )
        with self.assertRaises(DuplicateKeyError):
            self.db["students"].insert_one(
                {"_id": 2, "register_number": "910622104001", "name": "Student B"}
            )

    def test_seed_counters_preserves_existing_counters_and_skips_extra_queries(self):
        for coll_name in _SEQUENCE_COLLECTIONS:
            self.db["counters"].insert_one({"_id": coll_name, "seq": 250})
        self.db["bus_routes"].insert_one({"_id": 10, "bus_code": "K"})

        with patch.object(
            self.db["bus_routes"],
            "find_one",
            side_effect=AssertionError("Existing counter collection should not be scanned"),
        ):
            seed_counters_if_needed(self.db)

        self.assertEqual(self.db["counters"].find_one({"_id": "bus_routes"})["seq"], 250)

    def test_seed_counters_initializes_missing_counters_with_max_id_floor(self):
        self.db["bus_routes"].insert_one({"_id": 42, "bus_code": "K"})
        self.db["users"].insert_one({"_id": 7, "email": "floor@klnce.edu"})

        seed_counters_if_needed(self.db)

        self.assertEqual(self.db["counters"].find_one({"_id": "bus_routes"})["seq"], 42)
        self.assertEqual(self.db["counters"].find_one({"_id": "users"})["seq"], 7)
        self.assertEqual(self.db["counters"].find_one({"_id": "students"})["seq"], 0)
        self.assertEqual(get_next_sequence("bus_routes"), 43)

    def test_concurrent_counter_init_and_monotonic_sequence_allocation(self):
        # Empty counters collection with pre-existing max _id in isolated test DB
        self.db["schedule_documents"].insert_one({"_id": 15, "title": "Base"})

        with ThreadPoolExecutor(max_workers=8) as pool:
            seed_futures = [
                pool.submit(seed_counters_if_needed, self.db) for _ in range(8)
            ]
            for f in seed_futures:
                f.result()

        self.assertEqual(
            self.db["counters"].count_documents({"_id": "schedule_documents"}), 1
        )
        self.assertEqual(
            self.db["counters"].find_one({"_id": "schedule_documents"})["seq"], 15
        )

        # Reset counter to test concurrent get_next_sequence race and monotonic output
        self.db["counters"].delete_many({"_id": "schedule_documents"})
        with ThreadPoolExecutor(max_workers=8) as pool:
            seqs = list(
                pool.map(lambda _: get_next_sequence("schedule_documents"), range(20))
            )

        self.assertEqual(sorted(seqs), list(range(16, 36)))
        self.assertEqual(
            self.db["counters"].count_documents({"_id": "schedule_documents"}), 1
        )

    def test_ocr_preprocessor_lazy_imports_and_processes_image(self):
        backend_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        probe = subprocess.run(
            [
                sys.executable,
                "-c",
                (
                    "import sys; import ocr.preprocessor as p; "
                    "assert 'cv2' not in sys.modules; "
                    "assert 'numpy' not in sys.modules; "
                    "assert 'PIL' not in sys.modules; "
                    "assert p.MAX_OCR_IMAGE_DIMENSION == 1600"
                ),
            ],
            cwd=backend_dir,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(probe.returncode, 0, msg=probe.stderr or probe.stdout)

        from PIL import Image, ImageDraw

        with tempfile.TemporaryDirectory() as tmpdir:
            src_path = os.path.join(tmpdir, "sample_timetable.png")
            img = Image.new("RGB", (400, 200), "white")
            draw = ImageDraw.Draw(img)
            draw.text((20, 20), "Bus K Thirunagar 08:00", fill="black")
            img.save(src_path)

            out_path = preprocess_image(src_path)
            try:
                self.assertTrue(os.path.exists(out_path))
                self.assertGreater(os.path.getsize(out_path), 0)
            finally:
                if os.path.exists(out_path):
                    os.remove(out_path)

    def test_root_liveness_and_health_readiness_endpoints(self):
        root_resp = self.client.get("/")
        self.assertEqual(root_resp.status_code, 200)
        self.assertEqual(root_resp.get_json()["status"], "online")

        ok_resp = self.client.get("/api/health")
        self.assertEqual(ok_resp.status_code, 200)
        self.assertEqual(ok_resp.get_json()["status"], "healthy")
        self.assertEqual(ok_resp.get_json()["database"], "connected")

        failing_db = MagicMock()
        failing_db.command.side_effect = PyMongoError("Atlas timeout")
        with patch("app.get_db", return_value=failing_db):
            err_resp = self.client.get("/api/health")
        self.assertEqual(err_resp.status_code, 503)
        self.assertEqual(err_resp.get_json()["status"], "degraded")
        self.assertIn("disconnected", err_resp.get_json()["database"])
        failing_db.command.assert_called_once_with("ping", maxTimeMS=2000)


if __name__ == "__main__":
    unittest.main()
