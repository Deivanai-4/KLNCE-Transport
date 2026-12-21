"""
Schedules management routes: upload, OCR processing, split-screen review, and publishing.
PyMongo / MongoDB Atlas backed with multi-document transactions.
"""

import gc
import os
import time
import base64
import threading
import uuid
from contextlib import ExitStack
from datetime import datetime, date
from flask import Blueprint, request, jsonify, send_from_directory, current_app
from flask_jwt_extended import get_jwt_identity, verify_jwt_in_request
from pymongo.errors import ConfigurationError, OperationFailure, PyMongoError

from models.database import get_db, get_mongo_client, get_next_sequence
from models.schedule import ScheduleDocument, _doc_to_obj
from models.bus_route import BusRoute
from models.route_stop import RouteStop
from models.user import User
from routes.auth import admin_required, get_authenticated_user
from services.schedule_visibility import (
    is_trip_visible,
    ist_now,
    visibility_metadata,
)
from services.storage_service import save_uploaded_file, save_uploaded_bytes, get_file_path
from services.firebase_service import send_notification_to_all
from ocr.pdf_converter import iter_pdf_page_images, PdfPageLimitError
from ocr.extractor import (
    ocr_execution_slot,
    OcrConcurrencyBusyError,
    OcrEngineUnavailableError,
)
from ocr.row_parser import parse_rows
from ocr.table_ocr import TableNotFoundError, read_timetable

MAX_OCR_SECONDS = 120
ALLOWED_UPLOAD_EXTENSIONS = {'.jpg', '.jpeg', '.png', '.pdf'}

schedules_bp = Blueprint('schedules_bp', __name__, url_prefix='/api/schedules')


def _optional_user():
    """Return the active user for a valid Bearer token, otherwise None."""
    try:
        verify_jwt_in_request()
        user = User.find_by_email(get_jwt_identity())
    except Exception:
        return None
    return user if user and user.is_active else None


def _transactions_unsupported(exc) -> bool:
    # MongoDB code 20: "Transaction numbers are only allowed on a replica set member or mongos"
    return getattr(exc, 'code', None) == 20 and 'Transaction numbers' in str(exc)


def _run_atomically(client, in_transaction, without_transaction):
    """
    Run a write inside a transaction. The non-transactional path is used ONLY when
    the server cannot do transactions at all; every other failure is raised so that
    the aborted transaction leaves existing data untouched.
    """
    try:
        session = client.start_session()
    except (NotImplementedError, ConfigurationError):
        without_transaction()
        return
    try:
        with session:
            with session.start_transaction():
                in_transaction(session)
    except OperationFailure as exc:
        if not _transactions_unsupported(exc):
            raise
        without_transaction()


def _delete_routes(db, route_ids):
    if route_ids:
        db['route_stops'].delete_many({'bus_route_id': {'$in': route_ids}})
        db['bus_routes'].delete_many({'_id': {'$in': route_ids}})


def _insert_routes_or_clean_up(db, route_docs, stop_docs):
    """Insert new routes and stops; remove only these new documents on failure."""
    try:
        if route_docs:
            db['bus_routes'].insert_many(route_docs)
        if stop_docs:
            db['route_stops'].insert_many(stop_docs)
    except Exception:
        _delete_routes(db, [d['_id'] for d in route_docs])
        raise


def _known_codes_and_stops():
    """Existing bus codes and stop names, read only, used to flag unfamiliar OCR values."""
    db = get_db()
    published = [d['_id'] for d in db['schedule_documents'].find({'status': 'published'}, {'_id': 1})]
    codes = db['bus_routes'].distinct('bus_code', {'schedule_id': {'$in': published}})
    stops = []
    for doc in db['master_stops'].find({}, {'standard_name_en': 1, 'standard_name_ta': 1}):
        stops += [doc.get('standard_name_en'), doc.get('standard_name_ta')]
    return codes, [s for s in stops if s]


def _extract_with_tesseract(saved_path, file_type, trip_direction, college, deadline):
    if file_type == 'pdf':
        rows = []
        for page_path in iter_pdf_page_images(saved_path, dpi=220):
            rows += read_timetable(page_path, deadline)
    else:
        rows = read_timetable(saved_path, deadline)
    codes, stops = _known_codes_and_stops()
    return parse_rows(rows, trip_direction, college, codes, stops)


@schedules_bp.route('/published', methods=['GET'])
def get_published_schedule():
    """Returns the verified, published timetable accessible to students & mobile offline sync."""
    trip = request.args.get('trip')
    college = request.args.get('college')
    now = ist_now()
    metadata = visibility_metadata(now)

    schedule = ScheduleDocument.get_published(
        trip_direction=trip,
        college=college,
        now=now,
    )

    return jsonify({
        'schedule': schedule.to_dict(include_routes=True) if schedule else None,
        **metadata,
    }), 200


@schedules_bp.route('', methods=['GET'])
@admin_required
def list_all_schedules():
    """Lists all schedule documents (drafts, published, archived) for admin management."""
    db = get_db()
    try:
        # Collect docs as a list first — avoids exhausting a cursor across two iterations
        docs = list(db['schedule_documents'].find().sort('created_at', -1))
    except PyMongoError:
        current_app.logger.exception('Failed to fetch schedule list')
        return jsonify({'error': 'Could not load schedule list'}), 500

    results = []
    for d in docs:
        try:
            sched_obj = _doc_to_obj(d)
            results.append(sched_obj.to_dict(include_routes=False))
        except Exception as exc:
            current_app.logger.warning(
                'Skipping malformed schedule doc _id=%s: %s',
                d.get('_id'),
                exc,
                exc_info=True,
            )

    return jsonify({'schedules': results, 'total': len(results)}), 200


@schedules_bp.route('/<int:schedule_id>', methods=['GET'])
def get_schedule_detail(schedule_id: int):
    """Returns schedule details with all parsed bus routes and sequence of stops."""
    now = ist_now()
    schedule = ScheduleDocument.find_by_id(schedule_id)
    if not schedule:
        return jsonify({'error': 'Schedule not found'}), 404
    user = _optional_user()
    if not (user and user.role == 'admin'):
        if schedule.status != 'published':
            if user is None:
                return jsonify({'error': 'A valid Bearer token is required'}), 401
            return jsonify({'error': 'Forbidden: Admin access required'}), 403
        if not is_trip_visible(schedule.trip_direction, now):
            return jsonify({'error': 'Schedule is not currently available'}), 404
    return jsonify({'schedule': schedule.to_dict(include_routes=True)}), 200


@schedules_bp.route('/manual', methods=['POST'])
@admin_required
def create_manual_schedule():
    """Creates an editable draft timetable entered by an administrator."""
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify({'error': 'Schedule details must be sent as an object'}), 400

    raw_title = data.get('title')
    title = raw_title.strip() if isinstance(raw_title, str) else ''
    trip_direction = data.get('trip_direction')
    college = data.get('college')
    routes_data = data.get('routes')

    if not title:
        return jsonify({'error': 'Schedule title is required'}), 400
    if (
        not isinstance(trip_direction, str)
        or trip_direction not in {'incoming', 'outgoing'}
    ):
        return jsonify({'error': 'Trip direction must be incoming or outgoing'}), 400
    if (
        not isinstance(college, str)
        or college not in {'engineering', 'arts_science', 'both'}
    ):
        return jsonify({'error': 'Select a valid college'}), 400
    if len(title) > 200:
        return jsonify({'error': 'Schedule title must be 200 characters or fewer'}), 400
    if not isinstance(routes_data, list) or not routes_data:
        return jsonify({'error': 'Add at least one route'}), 400

    raw_date = data.get('effective_date', '')
    try:
        parsed_date = datetime.strptime(str(raw_date).strip(), '%Y-%m-%d').date()
        effective_date_str = parsed_date.strftime('%Y-%m-%d')
    except (TypeError, ValueError):
        return jsonify({'error': 'Effective date must use YYYY-MM-DD format'}), 400

    # Validate replacement data completely before touching database
    validated_routes = []
    for index, route_data in enumerate(routes_data, start=1):
        if not isinstance(route_data, dict):
            return jsonify({'error': f'Route {index} is invalid'}), 400

        raw_bus_code = route_data.get('bus_code')
        raw_departure_time = route_data.get('departure_time')
        bus_code = raw_bus_code.strip().upper() if isinstance(raw_bus_code, str) else ''
        departure_time = (
            raw_departure_time.strip()
            if isinstance(raw_departure_time, str)
            else ''
        )
        route_college = route_data.get('college', 'engineering')
        raw_route_name = route_data.get('route_display_name')
        route_name = (
            raw_route_name.strip() if isinstance(raw_route_name, str) else ''
        )
        stops_data = route_data.get('stops')

        if not bus_code or len(bus_code) > 10:
            return jsonify({'error': f'Enter a valid bus code for route {index}'}), 400
        if not departure_time or len(departure_time) > 10:
            return jsonify({'error': f'Enter a departure time for route {index}'}), 400
        if (
            not isinstance(route_college, str)
            or route_college not in {'engineering', 'arts_science'}
        ):
            return jsonify({'error': f'Select a valid campus for route {index}'}), 400
        if len(route_name) > 200:
            return jsonify({'error': f'Route {index} name must be 200 characters or fewer'}), 400
        if not isinstance(stops_data, list) or not stops_data:
            return jsonify({'error': f'Add at least one stop to route {index}'}), 400

        stops = []
        for stop_data in stops_data:
            if isinstance(stop_data, str):
                stop_name = stop_data.strip()
                stop_name_ta = None
            elif isinstance(stop_data, dict):
                raw_name = stop_data.get('stop_name_en')
                raw_name_ta = stop_data.get('stop_name_ta')
                stop_name = raw_name.strip() if isinstance(raw_name, str) else ''
                stop_name_ta = (
                    raw_name_ta.strip() or None
                    if isinstance(raw_name_ta, str)
                    else None
                )
            else:
                stop_name = ''
                stop_name_ta = None

            if not stop_name:
                return jsonify({'error': f'Route {index} contains an empty stop'}), 400
            if (
                len(stop_name) > 200
                or (stop_name_ta is not None and len(stop_name_ta) > 200)
            ):
                return jsonify({'error': f'Route {index} has a stop name that is too long'}), 400
            stops.append((stop_name, stop_name_ta))

        validated_routes.append({
            'bus_code': bus_code,
            'departure_time': departure_time,
            'college': route_college,
            'route_name': route_name,
            'stops': stops,
        })

    # Prepare documents with concurrency-safe integer IDs
    admin_id = get_authenticated_user().id
    schedule_id = get_next_sequence('schedule_documents')
    now_utc = datetime.utcnow()

    schedule_doc = {
        '_id': schedule_id,
        'id': schedule_id,
        'title': title,
        'file_url': '',
        'file_type': 'image',
        'trip_direction': trip_direction,
        'college': college,
        'effective_date': effective_date_str,
        'status': 'draft',
        'created_by': admin_id,
        'verified_by': None,
        'verified_at': None,
        'published_at': None,
        'created_at': now_utc,
    }

    bus_route_docs = []
    route_stop_docs = []

    for index, route_data in enumerate(validated_routes, start=1):
        br_id = get_next_sequence('bus_routes')
        bus_route_docs.append({
            '_id': br_id,
            'id': br_id,
            'schedule_id': schedule_id,
            'bus_code': route_data['bus_code'],
            'route_display_name': route_data['route_name'] or None,
            'departure_time': route_data['departure_time'],
            'college': route_data['college'],
            'display_order': index,
            'created_at': now_utc,
        })

        for stop_order, (stop_name, stop_name_ta) in enumerate(route_data['stops'], start=1):
            rs_id = get_next_sequence('route_stops')
            route_stop_docs.append({
                '_id': rs_id,
                'id': rs_id,
                'bus_route_id': br_id,
                'stop_order': stop_order,
                'stop_name_en': stop_name[:200],
                'stop_name_ta': stop_name_ta[:200] if stop_name_ta else None,
                'estimated_arrival_time': None,
                'master_stop_id': None,
            })

    # Execute insert inside MongoDB session
    client = get_mongo_client()
    db = get_db()

    def _insert_in_transaction(session):
        db['schedule_documents'].insert_one(schedule_doc, session=session)
        db['bus_routes'].insert_many(bus_route_docs, session=session)
        db['route_stops'].insert_many(route_stop_docs, session=session)

    def _insert_without_transaction():
        _insert_routes_or_clean_up(db, bus_route_docs, route_stop_docs)
        try:
            db['schedule_documents'].insert_one(schedule_doc)
        except Exception:
            _delete_routes(db, [d['_id'] for d in bus_route_docs])
            raise

    try:
        _run_atomically(client, _insert_in_transaction, _insert_without_transaction)
    except Exception:
        current_app.logger.exception('Failed to create manual schedule draft')
        return jsonify({'error': 'Could not save the manual schedule'}), 500

    saved_schedule = ScheduleDocument.find_by_id(schedule_id)
    return jsonify({
        'message': 'Manual schedule draft created successfully',
        'schedule': saved_schedule.to_dict(include_routes=True),
    }), 201


_UPLOAD_JOBS = {}
_UPLOAD_JOBS_LOCK = threading.Lock()
_JOB_KEEP_SECONDS = 30 * 60
_JOB_MAX_STORED = 50


def _process_upload(saved_path, file_url, file_type, title, trip_direction,
                    college, effective_date_val, admin_id):
    """
    Run OCR and save the draft. Returns (body_dict, http_status).
    Deletes the saved file on every failure. Used by both the normal
    request and the background job, so the rules are identical.
    """
    def _cleanup_saved_file():
        if saved_path and os.path.exists(saved_path):
            try:
                os.remove(saved_path)
            except OSError:
                pass

    ocr_started = time.monotonic()
    current_app.logger.info(
        'OCR STARTED file_type=%s budget_seconds=%s',
        file_type,
        MAX_OCR_SECONDS,
    )
    try:
        parsed_routes = _extract_with_tesseract(
            saved_path, file_type, trip_direction, college,
            ocr_started + MAX_OCR_SECONDS,
        )
        current_app.logger.info(
            'OCR COMPLETED elapsed_seconds=%.2f routes_found=%s',
            time.monotonic() - ocr_started,
            len(parsed_routes),
        )
        if not parsed_routes:
            _cleanup_saved_file()
            return {
                'error': 'Text was detected, but no valid bus routes could be parsed. Please try a clearer image or use Manual Entry.'
            }, 422
    except TableNotFoundError as e:
        _cleanup_saved_file()
        return {'error': f'{e} Please use a flat, clear scan or Manual Entry.'}, 422
    except PdfPageLimitError as e:
        _cleanup_saved_file()
        return {'error': str(e)}, 400
    except TimeoutError as e:
        _cleanup_saved_file()
        return {'error': str(e)}, 504
    except OcrEngineUnavailableError as e:
        _cleanup_saved_file()
        return {'error': str(e)}, 503
    except RuntimeError as e:
        _cleanup_saved_file()
        return {'error': str(e)}, 503
    except Exception as e:
        _cleanup_saved_file()
        current_app.logger.exception('Unexpected OCR failure during upload')
        return {'error': f'OCR processing failed: {str(e)}'}, 500

    # Persist draft only after OCR and parsing succeed
    schedule = ScheduleDocument(
        title=title,
        file_url=file_url,
        file_type=file_type,
        trip_direction=trip_direction,
        college=college,
        effective_date=effective_date_val,
        status='draft',
        created_by=admin_id,
    )
    try:
        schedule.save()
        for idx, r_data in enumerate(parsed_routes):
            b_route = BusRoute(
                schedule_id=schedule.id,
                bus_code=r_data['bus_code'],
                route_display_name=r_data['route_display_name'],
                departure_time=r_data['departure_time'],
                college=r_data.get('college', 'engineering'),
                display_order=idx + 1,
            )
            b_route.save()
            if r_data.get('review_flags'):
                get_db()['bus_routes'].update_one(
                    {'_id': b_route.id}, {'$set': {'review_flags': r_data['review_flags']}}
                )
            for s_idx, stop_name in enumerate(r_data.get('stops', [])):
                RouteStop(
                    bus_route_id=b_route.id,
                    stop_order=s_idx + 1,
                    stop_name_en=stop_name,
                    stop_name_ta=stop_name,
                ).save()
    except Exception as db_err:
        try:
            schedule.delete()
        except Exception:
            pass
        _cleanup_saved_file()
        current_app.logger.exception('Failed saving OCR draft to MongoDB')
        return {'error': f'Could not save extracted schedule draft: {str(db_err)}'}, 500

    return {
        'message': 'File uploaded and timetable data extracted successfully as draft',
        'schedule': schedule.to_dict(include_routes=True),
    }, 201


def _purge_old_jobs():
    """Drop finished jobs that are old. Caller must hold the lock."""
    now = time.monotonic()
    for jid in [j for j, v in _UPLOAD_JOBS.items()
                if v['status'] != 'running' and now - v['finished'] > _JOB_KEEP_SECONDS]:
        del _UPLOAD_JOBS[jid]
    while len(_UPLOAD_JOBS) > _JOB_MAX_STORED:
        finished = [j for j, v in _UPLOAD_JOBS.items() if v['status'] != 'running']
        if not finished:
            break
        del _UPLOAD_JOBS[min(finished, key=lambda j: _UPLOAD_JOBS[j]['finished'])]


def _start_upload_job(slot_holder, admin_id, job_args):
    """Start OCR in a background thread. slot_holder is closed when the job ends."""
    app = current_app._get_current_object()
    job_id = uuid.uuid4().hex
    with _UPLOAD_JOBS_LOCK:
        _purge_old_jobs()
        _UPLOAD_JOBS[job_id] = {
            'status': 'running', 'admin_id': admin_id,
            'started': time.monotonic(), 'finished': None,
            'body': None, 'http_status': None,
        }

    def _worker():
        try:
            with app.app_context():
                body, status = _process_upload(**job_args)
        except Exception as e:  # never leave a job stuck on "running"
            body, status = {'error': f'OCR processing failed: {e}'}, 500
        finally:
            slot_holder.close()
            gc.collect()
        with _UPLOAD_JOBS_LOCK:
            job = _UPLOAD_JOBS[job_id]
            job['body'], job['http_status'] = body, status
            job['status'] = 'done' if status == 201 else 'failed'
            job['finished'] = time.monotonic()

    threading.Thread(target=_worker, name=f'ocr-job-{job_id[:8]}', daemon=True).start()
    return job_id


@schedules_bp.route('/upload/status/<job_id>', methods=['GET'])
@admin_required
def upload_job_status(job_id: str):
    """Poll a background OCR job started with async=true."""
    admin_id = get_authenticated_user().id
    with _UPLOAD_JOBS_LOCK:
        job = _UPLOAD_JOBS.get(job_id)
        if not job or job['admin_id'] != admin_id:
            return jsonify({
                'status': 'unknown',
                'error': 'This upload was not found. The server may have restarted. Please upload the file again.',
            }), 404
        if job['status'] == 'running':
            return jsonify({
                'status': 'running',
                'elapsed_seconds': int(time.monotonic() - job['started']),
            }), 200
        body, http_status, state = job['body'], job['http_status'], job['status']
    if state == 'done':
        return jsonify({'status': 'done', **body}), 200
    return jsonify({'status': 'failed', 'http_status': http_status, 'error': body.get('error', 'Upload failed.')}), 200


@schedules_bp.route('/upload', methods=['POST'])
@admin_required
def upload_and_extract_schedule():
    """
    Step 1 & 2 of the OCR Workflow:
    Admin uploads image (JPG, PNG) or PDF. Text extracted via OCR and saved as draft in MongoDB.
    """
    current_app.logger.info(
    "UPLOAD FUNCTION ENTERED content_length=%s is_json=%s",
    request.content_length,
    request.is_json,
    )
    saved_path = None
    file_url = None
    original_filename = "schedule.png"
    max_bytes = int(current_app.config.get('MAX_CONTENT_LENGTH') or (10 * 1024 * 1024))

    def _cleanup_saved_file():
        if saved_path and os.path.exists(saved_path):
            try:
                os.remove(saved_path)
            except OSError:
                pass

    try:
        with ExitStack() as slot_stack:
            slot_stack.enter_context(ocr_execution_slot())
            want_async = False
            if request.is_json:
                data = request.get_json(silent=True) or {}
                file_base64 = data.get('file_base64')
                original_filename = str(data.get('filename') or 'schedule.png')
                title = data.get('title', 'KLNCE Bus Route Schedule')
                trip_direction = data.get('trip_direction', 'incoming')
                college = data.get('college', 'both')
                effective_date_str = data.get('effective_date')
                want_async = bool(data.get('async'))

                if not file_base64 or not isinstance(file_base64, str):
                    return jsonify({'error': 'No file content provided in request'}), 400

                ext = os.path.splitext(original_filename)[1].lower() or '.png'
                if ext not in ALLOWED_UPLOAD_EXTENSIONS:
                    return jsonify({'error': f'Unsupported file type "{ext}". Upload JPG, PNG, or PDF.'}), 400

                try:
                    if ',' in file_base64:
                        file_base64 = file_base64.split(',', 1)[1]
                    raw_bytes = base64.b64decode(file_base64, validate=False)
                    current_app.logger.info(
                    "UPLOAD BASE64 DECODED bytes=%s",
                    len(raw_bytes),
)
                except Exception as e:
                    return jsonify({'error': f'Failed to decode uploaded file: {str(e)}'}), 400

                if not raw_bytes:
                    return jsonify({'error': 'Uploaded file is empty.'}), 400
                if len(raw_bytes) > max_bytes:
                    return jsonify({'error': 'Uploaded file exceeds the 10 MB limit.'}), 413

                saved_path, file_url = save_uploaded_bytes(raw_bytes, original_filename)
                current_app.logger.info(
                "UPLOAD FILE SAVED path=%s size=%s",
                saved_path,
                os.path.getsize(saved_path),
            )
                del raw_bytes, file_base64, data

            elif 'file' in request.files:
                file = request.files['file']
                if not file.filename:
                    return jsonify({'error': 'Empty filename'}), 400
                original_filename = file.filename
                ext = os.path.splitext(original_filename)[1].lower()
                if ext not in ALLOWED_UPLOAD_EXTENSIONS:
                    return jsonify({'error': f'Unsupported file type "{ext}". Upload JPG, PNG, or PDF.'}), 400

                title = request.form.get('title', 'KLNCE Bus Route Schedule')
                trip_direction = request.form.get('trip_direction', 'incoming')
                college = request.form.get('college', 'both')
                effective_date_str = request.form.get('effective_date')
                want_async = str(request.form.get('async', '')).lower() in ('1', 'true', 'yes')
                saved_path, file_url = save_uploaded_file(file, original_filename)
                if os.path.getsize(saved_path) <= 0:
                    _cleanup_saved_file()
                    return jsonify({'error': 'Uploaded file is empty.'}), 400
                if os.path.getsize(saved_path) > max_bytes:
                    _cleanup_saved_file()
                    return jsonify({'error': 'Uploaded file exceeds the 10 MB limit.'}), 413
            else:
                return jsonify({'error': 'No file uploaded'}), 400

            try:
                parsed_dt = datetime.strptime(str(effective_date_str).strip(), '%Y-%m-%d').date() if effective_date_str else datetime.utcnow().date()
                effective_date_val = parsed_dt.strftime('%Y-%m-%d')
            except Exception:
                effective_date_val = datetime.utcnow().strftime('%Y-%m-%d')

            ext = os.path.splitext(original_filename)[1].lower()
            file_type = 'pdf' if ext == '.pdf' else 'image'
            admin_id = get_authenticated_user().id

            job_args = dict(
                saved_path=saved_path, file_url=file_url, file_type=file_type,
                title=title, trip_direction=trip_direction, college=college,
                effective_date_val=effective_date_val, admin_id=admin_id,
            )

            if want_async:
                # The OCR slot and the saved file now belong to the background job.
                job_id = _start_upload_job(slot_stack.pop_all(), admin_id, job_args)
                saved_path = None
                return jsonify({
                    'job_id': job_id,
                    'status': 'running',
                    'message': 'File received. Reading the timetable in the background.',
                }), 202

            body, status = _process_upload(**job_args)
            return jsonify(body), status

    except OcrConcurrencyBusyError as busy_err:
        return jsonify({'error': str(busy_err)}), 503
    finally:
        gc.collect()


@schedules_bp.route('/<int:schedule_id>/routes', methods=['PUT'])
@admin_required
def update_draft_routes(schedule_id: int):
    """
    Step 4 & 5: Admin modifies extracted records before publishing.
    Protected update: validates all replacement data BEFORE deleting existing records.
    Uses MongoDB multi-document transactions on Atlas to preserve original data on failure.
    """
    schedule = ScheduleDocument.find_by_id(schedule_id)
    if not schedule:
        return jsonify({'error': 'Schedule not found'}), 404

    data = request.get_json(silent=True) or {}
    routes_data = data.get('routes')
    if not isinstance(routes_data, list):
        return jsonify({'error': 'Routes list is required'}), 400
    if not routes_data and schedule.status == 'published':
        return jsonify({'error': 'A published schedule cannot be saved with no routes'}), 400

    # Saving edits must not silently take a published timetable away from students.
    new_status = 'published' if schedule.status == 'published' else 'verified'

    # 1. Full Pre-Validation: validate every single route and stop before touching database
    validated_routes = []
    for idx, r in enumerate(routes_data, start=1):
        if not isinstance(r, dict):
            return jsonify({'error': f'Route {idx} format is invalid'}), 400

        bus_code = str(r.get('bus_code') or '').strip().upper()
        departure_time = str(r.get('departure_time') or '').strip()
        college = r.get('college', 'engineering')
        route_display_name = str(r.get('route_display_name', '')).strip()
        stops = r.get('stops', [])

        if not bus_code or len(bus_code) > 10:
            return jsonify({'error': f'Route {idx}: enter a valid bus code (max 10 chars)'}), 400
        if not departure_time or len(departure_time) > 10:
            return jsonify({'error': f'Route {idx}: enter a departure time'}), 400

        validated_stops = []
        for s_idx, stop in enumerate(stops, start=1):
            if isinstance(stop, str):
                s_en = stop.strip()
                s_ta = s_en
            elif isinstance(stop, dict):
                s_en = str(stop.get('stop_name_en', '')).strip()
                s_ta = str(stop.get('stop_name_ta', s_en)).strip() or s_en
            else:
                s_en = ''
                s_ta = ''

            if not s_en:
                return jsonify({'error': f'Route {idx}: stop {s_idx} name cannot be empty'}), 400
            validated_stops.append((s_en, s_ta))

        validated_routes.append({
            'bus_code': bus_code,
            'departure_time': departure_time,
            'college': college,
            'route_display_name': route_display_name,
            'stops': validated_stops,
        })

    # An OCR draft must not be saved with a route whose stops were never filled in.
    if get_db()['bus_routes'].count_documents({'schedule_id': schedule.id, 'review_flags.0': {'$exists': True}}):
        for idx, vr in enumerate(validated_routes, start=1):
            if not vr['stops']:
                return jsonify({'error': f'Route {idx}: add at least one stop'}), 400

    # 2. Prepare new documents with sequence IDs
    db = get_db()
    client = get_mongo_client()
    now_utc = datetime.utcnow()

    new_bus_route_docs = []
    new_route_stop_docs = []

    for idx, vr in enumerate(validated_routes, start=1):
        br_id = get_next_sequence('bus_routes')
        new_bus_route_docs.append({
            '_id': br_id,
            'id': br_id,
            'schedule_id': schedule.id,
            'bus_code': vr['bus_code'],
            'route_display_name': vr['route_display_name'],
            'departure_time': vr['departure_time'],
            'college': vr['college'],
            'display_order': idx,
            'created_at': now_utc,
        })

        for s_idx, (s_en, s_ta) in enumerate(vr['stops'], start=1):
            rs_id = get_next_sequence('route_stops')
            new_route_stop_docs.append({
                '_id': rs_id,
                'id': rs_id,
                'bus_route_id': br_id,
                'stop_order': s_idx,
                'stop_name_en': s_en,
                'stop_name_ta': s_ta,
                'estimated_arrival_time': None,
                'master_stop_id': None,
            })

    # 3. Swap old routes for new ones
    def _old_route_ids(**kwargs):
        return [r['_id'] for r in db['bus_routes'].find({'schedule_id': schedule.id}, {'_id': 1}, **kwargs)]

    def _swap_in_transaction(session):
        old_ids = _old_route_ids(session=session)
        if old_ids:
            db['route_stops'].delete_many({'bus_route_id': {'$in': old_ids}}, session=session)
            db['bus_routes'].delete_many({'_id': {'$in': old_ids}}, session=session)
        if new_bus_route_docs:
            db['bus_routes'].insert_many(new_bus_route_docs, session=session)
        if new_route_stop_docs:
            db['route_stops'].insert_many(new_route_stop_docs, session=session)
        db['schedule_documents'].update_one(
            {'_id': schedule.id}, {'$set': {'status': new_status}}, session=session
        )

    def _swap_without_transaction():
        # Write the replacement first, so a failure never loses the existing routes.
        old_ids = _old_route_ids()
        _insert_routes_or_clean_up(db, new_bus_route_docs, new_route_stop_docs)
        _delete_routes(db, old_ids)
        db['schedule_documents'].update_one({'_id': schedule.id}, {'$set': {'status': new_status}})

    try:
        _run_atomically(client, _swap_in_transaction, _swap_without_transaction)
    except Exception:
        current_app.logger.exception('Failed to update draft routes for schedule %s', schedule_id)
        return jsonify({'error': 'Could not update draft routes'}), 500

    return jsonify({'message': 'Draft routes saved and verified successfully'}), 200


@schedules_bp.route('/<int:schedule_id>/publish', methods=['POST'])
@admin_required
def publish_schedule(schedule_id: int):
    """
    Step 6: Publish schedule and notify all students via FCM.
    """
    schedule = ScheduleDocument.find_by_id(schedule_id)
    if not schedule:
        return jsonify({'error': 'Schedule not found'}), 404

    admin_id = get_authenticated_user().id
    now_utc = datetime.utcnow()
    db = get_db()

    # An OCR draft with flagged values must be reviewed and saved before publishing.
    if db['bus_routes'].count_documents({'schedule_id': schedule.id, 'review_flags.0': {'$exists': True}}):
        return jsonify({'error': 'Review and save the flagged routes before publishing'}), 400

    # Publish this schedule first, so students are never left with nothing
    schedule.status = 'published'
    schedule.verified_by = admin_id
    schedule.verified_at = now_utc
    schedule.published_at = now_utc
    schedule.save()

    # Archive what it replaces: same direction and same college.
    # A 'both' schedule replaces every college's schedule for that direction.
    replaced = {
        '_id': {'$ne': schedule.id},
        'status': 'published',
        'trip_direction': schedule.trip_direction,
    }
    if schedule.college != 'both':
        replaced['college'] = schedule.college
    db['schedule_documents'].update_many(replaced, {'$set': {'status': 'archived'}})

    # Trigger FCM notification
    send_notification_to_all(
        title="🚌 New Bus Schedule Published!",
        body=f"{schedule.title} (Effective: {schedule.effective_date}) is now live in the KLNCE app.",
        data={'schedule_id': str(schedule.id), 'type': 'schedule_update'}
    )

    return jsonify({
        'message': 'Schedule verified, published to student apps, and notification broadcasted',
        'schedule': schedule.to_dict(include_routes=True)
    }), 200


@schedules_bp.route('/files/<filename>', methods=['GET'])
@admin_required
def get_uploaded_file(filename: str):
    """Serves the original uploaded image or PDF document."""
    from services.storage_service import UPLOAD_FOLDER
    return send_from_directory(UPLOAD_FOLDER, filename)


@schedules_bp.route('/<int:schedule_id>', methods=['DELETE'])
@admin_required
def delete_schedule(schedule_id: int):
    """Deletes an unverified draft schedule and cascades to its routes and stops."""
    schedule = ScheduleDocument.find_by_id(schedule_id)
    if not schedule:
        return jsonify({'error': 'Schedule not found'}), 404

    schedule.delete()
    return jsonify({'message': 'Schedule deleted successfully'}), 200
