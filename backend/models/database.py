"""
models/database.py — PyMongo connection manager and concurrency-safe ID counter.

Provides:
  - init_db(app)                : initialise the MongoDB client once per Flask app
  - get_db()                    : return the active database handle
  - get_mongo_client()          : return the raw MongoClient (for session/transaction)
  - get_next_sequence(coll)     : atomically allocate the next integer _id
  - seed_counters_if_needed(db) : seed counter collection from existing max(_id) values
                                   using $setOnInsert — never resets an existing counter
"""

import logging
import os
from contextlib import contextmanager

from dotenv import load_dotenv
from pymongo import (
    ASCENDING,
    DESCENDING,
    IndexModel,
    MongoClient,
    ReturnDocument,
)
from pymongo.collection import Collection
from pymongo.errors import DuplicateKeyError, PyMongoError

load_dotenv()

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Module-level singletons (populated by init_db)
# ---------------------------------------------------------------------------
_client: MongoClient | None = None
_db = None  # pymongo.database.Database

# Collections that use auto-increment integer IDs
_SEQUENCE_COLLECTIONS = [
    "users",
    "bus_routes",
    "master_stops",
    "route_stops",
    "gps_locations",
    "notifications",
    "schedule_documents",
    "daily_schedules",
    "students",
    "sms_campaigns",
    "announcements",
]


# ---------------------------------------------------------------------------
# Initialisation
# ---------------------------------------------------------------------------

def init_db(app) -> None:
    """
    Initialise the PyMongo client using MONGODB_URI / MONGODB_DATABASE
    from the Flask application configuration.
    Call once per Flask app. Idempotent if already initialized.
    """
    global _client, _db

    if _db is not None:
        return

    is_testing = app.config.get("TESTING", False) or os.environ.get("FLASK_ENV") == "testing"
    uri = app.config.get("MONGODB_URI") or os.environ.get("MONGODB_URI", "")
    db_name = app.config.get("MONGODB_DATABASE") or os.environ.get("MONGODB_DATABASE", "klnce_transport")

    if is_testing or not uri:
        logger.info("Using mongomock for test environment.")
        import mongomock
        _client = mongomock.MongoClient()
        _db = _client[db_name]
    else:
        # Production / development MongoDB Atlas connection.
        # - serverSelectionTimeoutMS: how long to wait for a server to be found
        # - connectTimeoutMS: TCP connection timeout per attempt
        # - socketTimeoutMS: how long to wait for a socket read/write
        # - maxPoolSize: connection pool for gunicorn multi-worker Render deploy
        # - retryWrites: Atlas recommended setting for resilient writes
        _client = MongoClient(
            uri,
            serverSelectionTimeoutMS=15000,
            connectTimeoutMS=10000,
            socketTimeoutMS=30000,
            maxPoolSize=10,
            retryWrites=True,
            retryReads=True,
        )
        _db = _client[db_name]

    logger.info("MongoDB connected (database: %s)", db_name)

    # Seed counters without overwriting existing values
    seed_counters_if_needed(_db)

    # Create indexes
    _create_indexes(_db)


def get_db():
    """Return the active PyMongo database handle."""
    if _db is None:
        raise RuntimeError("MongoDB not initialised. Call init_db(app) first.")
    return _db


def get_mongo_client() -> MongoClient:
    """Return the raw MongoClient (needed for session/transaction management)."""
    if _client is None:
        raise RuntimeError("MongoDB client not initialised. Call init_db(app) first.")
    return _client


# ---------------------------------------------------------------------------
# Concurrency-safe Integer ID Counter
# ---------------------------------------------------------------------------

def seed_counters_if_needed(db) -> None:
    """
    Seed missing entries in the 'counters' collection from max(_id) of each
    data collection.
    Queries existing counter documents in a single round-trip and only scans/upserts
    collections whose counters do not yet exist. Uses $setOnInsert — an existing
    counter is NEVER reset or decremented. Safe to call on every startup.
    """
    existing_ids = {
        doc["_id"]
        for doc in db["counters"].find(
            {"_id": {"$in": _SEQUENCE_COLLECTIONS}},
            {"_id": 1},
        )
    }
    missing_collections = [
        coll_name for coll_name in _SEQUENCE_COLLECTIONS if coll_name not in existing_ids
    ]
    if not missing_collections:
        return

    for coll_name in missing_collections:
        highest_doc = db[coll_name].find_one(sort=[("_id", DESCENDING)])
        max_id = 0
        if highest_doc:
            raw = highest_doc.get("_id")
            try:
                max_id = int(raw)
            except (TypeError, ValueError):
                max_id = 0

        # $setOnInsert only fires when the document is first created (upsert).
        # If the counter document already exists, the update does nothing.
        try:
            db["counters"].update_one(
                {"_id": coll_name},
                {"$setOnInsert": {"seq": max_id}},
                upsert=True,
            )
        except DuplicateKeyError:
            # Another thread/worker inserted this counter concurrently; preserve it.
            pass
        logger.debug("Counter seeded for '%s': floor=%d", coll_name, max_id)


def get_next_sequence(collection_name: str) -> int:
    """
    Atomically increment and return the next integer ID for the given collection.
    Thread-safe and multi-process-safe via MongoDB find_one_and_update.
    Guarantees no ID collisions even if collections were pre-seeded or counters cleared.
    """
    db = get_db()

    # Ensure counter exists and is seeded from current max(_id) if missing
    counter = db["counters"].find_one({"_id": collection_name})
    if counter is None:
        highest_doc = db[collection_name].find_one(sort=[("_id", DESCENDING)])
        max_id = 0
        if highest_doc:
            raw = highest_doc.get("_id")
            try:
                max_id = int(raw)
            except (TypeError, ValueError):
                max_id = 0
        try:
            db["counters"].update_one(
                {"_id": collection_name},
                {"$setOnInsert": {"seq": max_id}},
                upsert=True,
            )
        except DuplicateKeyError:
            # Another thread/worker inserted the missing counter simultaneously.
            pass

    result = db["counters"].find_one_and_update(
        {"_id": collection_name},
        {"$inc": {"seq": 1}},
        return_document=ReturnDocument.AFTER,
        upsert=True,
    )
    seq = int(result["seq"])

    # Double-check collision safety: advance if ID already occupied in collection
    while db[collection_name].find_one({"_id": seq}) is not None:
        result = db["counters"].find_one_and_update(
            {"_id": collection_name},
            {"$inc": {"seq": 1}},
            return_document=ReturnDocument.AFTER,
            upsert=True,
        )
        seq = int(result["seq"])

    return seq


# ---------------------------------------------------------------------------
# Index Creation (idempotent — safe to run on every startup)
# ---------------------------------------------------------------------------

_COLLECTION_INDEXES: dict[str, list[IndexModel]] = {
    "users": [
        IndexModel([("email", ASCENDING)], unique=True, name="users_email_unique"),
        IndexModel([("role", ASCENDING)], name="users_role"),
        IndexModel([("is_active", ASCENDING)], name="users_is_active"),
    ],
    "bus_routes": [
        IndexModel([("schedule_id", ASCENDING)], name="bus_routes_schedule_id"),
        IndexModel([("bus_code", ASCENDING)], name="bus_routes_bus_code"),
    ],
    "route_stops": [
        IndexModel([("bus_route_id", ASCENDING)], name="route_stops_bus_route_id"),
        IndexModel(
            [("bus_route_id", ASCENDING), ("stop_order", ASCENDING)],
            name="route_stops_route_order",
        ),
        IndexModel([("stop_name_en", ASCENDING)], name="route_stops_name_en"),
        IndexModel([("stop_name_ta", ASCENDING)], name="route_stops_name_ta"),
    ],
    "gps_locations": [
        IndexModel([("bus_code", ASCENDING)], name="gps_bus_code"),
        IndexModel([("is_active_trip", ASCENDING)], name="gps_is_active"),
        IndexModel(
            [("bus_code", ASCENDING), ("recorded_at", DESCENDING)],
            name="gps_bus_time",
        ),
        IndexModel(
            [
                ("bus_code", ASCENDING),
                ("is_active_trip", ASCENDING),
                ("recorded_at", DESCENDING),
            ],
            name="gps_bus_active_time",
        ),
    ],
    "schedule_documents": [
        IndexModel([("status", ASCENDING)], name="sched_status"),
        IndexModel([("trip_direction", ASCENDING)], name="sched_direction"),
        IndexModel([("effective_date", ASCENDING)], name="sched_eff_date"),
    ],
    "notifications": [
        IndexModel([("sent_at", DESCENDING)], name="notif_sent_at"),
    ],
    "master_stops": [
        IndexModel([("standard_name_en", ASCENDING)], name="ms_name_en"),
    ],
    "daily_schedules": [
        IndexModel(
            [("date", ASCENDING), ("session", ASCENDING)],
            name="daily_sched_date_session",
        ),
        IndexModel([("status", ASCENDING)], name="daily_sched_status"),
    ],
    "students": [
        IndexModel(
            [("register_number", ASCENDING)],
            unique=True,
            name="students_reg_no_unique",
        ),
        IndexModel([("route_name", ASCENDING)], name="students_route_name"),
        IndexModel([("bus_number", ASCENDING)], name="students_bus_number"),
        IndexModel([("department", ASCENDING)], name="students_department"),
        IndexModel([("year", ASCENDING)], name="students_year"),
        IndexModel(
            [("is_transport_active", ASCENDING)],
            name="students_transport_active",
        ),
        IndexModel([("student_mobile", ASCENDING)], name="students_mobile"),
    ],
    "sms_campaigns": [
        IndexModel(
            [("created_at", DESCENDING)], name="sms_campaigns_created_at"
        ),
        IndexModel([("status", ASCENDING)], name="sms_campaigns_status"),
        IndexModel(
            [("target_type", ASCENDING)], name="sms_campaigns_target_type"
        ),
        IndexModel([("route_name", ASCENDING)], name="sms_campaigns_route_name"),
        IndexModel([("bus_number", ASCENDING)], name="sms_campaigns_bus_number"),
    ],
    "announcements": [
        IndexModel(
            [("created_at", DESCENDING)], name="announcements_created_at"
        ),
        IndexModel([("status", ASCENDING)], name="announcements_status"),
        IndexModel([("category", ASCENDING)], name="announcements_category"),
        IndexModel([("priority", ASCENDING)], name="announcements_priority"),
        IndexModel(
            [("target_type", ASCENDING)], name="announcements_target_type"
        ),
        IndexModel(
            [("target_route", ASCENDING)], name="announcements_target_route"
        ),
        IndexModel([("target_bus", ASCENDING)], name="announcements_target_bus"),
        IndexModel(
            [
                ("status", ASCENDING),
                ("priority", DESCENDING),
                ("created_at", DESCENDING),
            ],
            name="announcements_student_feed",
        ),
    ],
}


def _create_indexes(db) -> None:
    """Create performance and integrity indexes in one batch per collection. Idempotent."""
    try:
        for coll_name, models in _COLLECTION_INDEXES.items():
            db[coll_name].create_indexes(models)

        # Text indexes for bilingual stop search (kept in separate non-fatal blocks)
        try:
            db["route_stops"].create_indexes(
                [
                    IndexModel(
                        [("stop_name_en", "text"), ("stop_name_ta", "text")],
                        name="route_stops_text_search",
                    )
                ]
            )
        except PyMongoError as text_exc:
            logger.warning("route_stops text index skipped (non-fatal): %s", text_exc)

        try:
            db["master_stops"].create_indexes(
                [
                    IndexModel(
                        [
                            ("standard_name_en", "text"),
                            ("standard_name_ta", "text"),
                            ("aliases", "text"),
                        ],
                        name="master_stops_text_search",
                    )
                ]
            )
        except PyMongoError as text_exc:
            logger.warning("master_stops text index skipped (non-fatal): %s", text_exc)

        logger.info("MongoDB indexes created/verified.")
    except PyMongoError as exc:
        logger.warning("Index creation warning (non-fatal): %s", exc)
