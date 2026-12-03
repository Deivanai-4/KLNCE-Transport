"""
Bus search and route discovery endpoints for students and staff.
Supports bilingual search (Tamil and English) and stop autocomplete.
PyMongo / MongoDB Atlas backed.
"""

import re
from flask import Blueprint, request, jsonify, current_app
from flask_jwt_extended import get_jwt_identity, verify_jwt_in_request
from pymongo.errors import PyMongoError
from models.database import get_db
from models.schedule import ScheduleDocument, _format_date
from models.bus_route import BusRoute, _doc_to_obj as _route_to_obj
from models.route_stop import RouteStop, _doc_to_obj as _stop_to_obj
from models.master_stop import MasterStop
from models.user import User
from services.schedule_visibility import ist_now, visibility_metadata

buses_bp = Blueprint('buses_bp', __name__, url_prefix='/api/buses')


@buses_bp.route('/search', methods=['GET'])
def search_buses_by_stop():
    """
    Core Student Feature:
    Search buses passing through a boarding point in Tamil or English.
    Query params:
        - stop: stop name query (e.g. 'Teppakulam', 'தெப்பக்குளம்', 'Thirunagar', 'Periyar')
        - trip: 'incoming' or 'outgoing' (defaults to the active IST window)
    """
    stop_query = request.args.get('stop', '').strip()
    trip_direction = request.args.get('trip')
    now = ist_now()
    metadata = visibility_metadata(now)

    if not stop_query:
        return jsonify({'error': 'Stop name query parameter is required'}), 400

    # 1. Fetch current active published schedule
    schedule = ScheduleDocument.get_published(
        trip_direction=trip_direction,
        now=now,
    )
    if not schedule:
        return jsonify({
            'message': 'No published schedule available',
            'buses': [],
            **metadata,
        }), 200

    db = get_db()

    try:
        # 2. Find bus routes in this schedule
        sched_routes = list(db['bus_routes'].find({'schedule_id': schedule.id}))
        if not sched_routes:
            return jsonify({
                'query': stop_query,
                'count': 0,
                'buses': [],
                **metadata,
            }), 200

        routes_by_id = {r['_id']: _route_to_obj(r) for r in sched_routes}
        route_ids = list(routes_by_id.keys())

        # 3. Search route_stops matching the query in English or Tamil
        term_pattern = re.compile(re.escape(stop_query), re.IGNORECASE)
        matching_stops = list(db['route_stops'].find({
            'bus_route_id': {'$in': route_ids},
            '$or': [
                {'stop_name_en': term_pattern},
                {'stop_name_ta': term_pattern},
            ]
        }))

        # 4. Batch-load stops for all matched routes in a single query (avoids N+1 queries)
        matched_route_ids = list({s['bus_route_id'] for s in matching_stops})
        all_stops_cursor = db['route_stops'].find(
            {'bus_route_id': {'$in': matched_route_ids}}
        ).sort('stop_order', 1)
        stops_by_route = {}
        for s in all_stops_cursor:
            stops_by_route.setdefault(s['bus_route_id'], []).append(_stop_to_obj(s))

        # 5. Group results by bus with full sequential stops populated
        buses_map = {}
        for stop_doc in matching_stops:
            b_route = routes_by_id.get(stop_doc['bus_route_id'])
            if b_route and b_route.bus_code not in buses_map:
                bus_data = b_route.to_dict(include_stops=False)
                bus_data['stops'] = [s.to_dict() for s in stops_by_route.get(b_route.id, [])]
                bus_data['matched_stop'] = _stop_to_obj(stop_doc).to_dict()
                buses_map[b_route.bus_code] = bus_data

        results = list(buses_map.values())
        return jsonify({
            'query': stop_query,
            'count': len(results),
            'buses': results,
            **metadata,
        }), 200
    except PyMongoError:
        current_app.logger.exception('DB error in search_buses_by_stop')
        return jsonify({'error': 'Search temporarily unavailable. Please try again.'}), 500


@buses_bp.route('/<bus_code>/route', methods=['GET'])
def get_bus_full_route(bus_code: str):
    """Returns sequential stop progression and timing for a specific bus."""
    try:
        schedule = ScheduleDocument.get_published()
        if not schedule:
            return jsonify({'error': 'No published schedule found'}), 404

        bus_route = BusRoute.find_by_code(schedule.id, bus_code)
        if not bus_route:
            return jsonify({'error': f'Bus {bus_code} not found in current schedule'}), 404

        return jsonify({'bus_route': bus_route.to_dict(include_stops=True)}), 200
    except PyMongoError:
        current_app.logger.exception('DB error in get_bus_full_route for bus %s', bus_code)
        return jsonify({'error': 'Could not load bus route details'}), 500


@buses_bp.route('', methods=['GET'])
def list_published_buses():
    """
    Lists buses currently operating under the published schedule.
    Falls back to the latest published schedule containing routes if the active
    IST slot has none (e.g. overnight or empty slot), and clearly identifies
    the returned schedule's status, effective date, and fallback state.
    Pass `?scope=all` (admin-only) to retrieve all stored bus_routes records.
    """
    try:
        scope = request.args.get('scope', 'active').strip().lower()
        db = get_db()
        is_fallback = False
        resolved_sched = None

        if scope == 'all':
            try:
                verify_jwt_in_request()
            except Exception:
                return jsonify({'error': 'Admin authentication required for scope=all'}), 401

            email = get_jwt_identity()
            user = User.find_by_email(email) if email else None
            if not user or not user.is_active or user.role != 'admin':
                return jsonify({'error': 'Forbidden: Admin access required'}), 403

            route_docs = list(
                db['bus_routes'].find({}).sort([('schedule_id', -1), ('display_order', 1)])
            )
            routes = [_route_to_obj(doc) for doc in route_docs]
            sched_map = {
                s['_id']: s
                for s in db['schedule_documents'].find(
                    {},
                    {
                        '_id': 1,
                        'title': 1,
                        'status': 1,
                        'trip_direction': 1,
                        'effective_date': 1,
                    },
                )
            }
        else:
            schedule = ScheduleDocument.get_published()
            routes = BusRoute.find_by_schedule(schedule.id) if schedule else []
            if routes and schedule:
                resolved_sched = {
                    'id': schedule.id,
                    'title': schedule.title,
                    'status': schedule.status,
                    'effective_date': schedule.effective_date,
                    'trip_direction': schedule.trip_direction,
                    'is_fallback': False,
                }
            else:
                # Fallback to most recent published schedule that actually has routes
                pub_docs = list(
                    db['schedule_documents']
                    .find({'status': 'published'})
                    .sort([('effective_date', -1), ('_id', -1)])
                )
                for p_doc in pub_docs:
                    candidate_routes = BusRoute.find_by_schedule(p_doc['_id'])
                    if candidate_routes:
                        routes = candidate_routes
                        is_fallback = True
                        resolved_sched = {
                            'id': int(p_doc['_id']),
                            'title': p_doc.get('title', ''),
                            'status': p_doc.get('status', 'published'),
                            'effective_date': _format_date(p_doc.get('effective_date')) or '',
                            'trip_direction': p_doc.get('trip_direction', ''),
                            'is_fallback': True,
                        }
                        break
            sched_map = {}

        if not routes:
            return jsonify({'buses': [], 'total': 0, 'is_fallback': False}), 200

        route_ids = [r.id for r in routes]
        all_stops = list(
            db['route_stops'].find({'bus_route_id': {'$in': route_ids}}).sort('stop_order', 1)
        )

        stops_by_route = {}
        for s in all_stops:
            stops_by_route.setdefault(s['bus_route_id'], []).append(_stop_to_obj(s))

        buses_data = []
        for r in routes:
            d = r.to_dict(include_stops=False)
            d['stops'] = [s.to_dict() for s in stops_by_route.get(r.id, [])]
            if scope == 'all':
                sched_info = sched_map.get(r.schedule_id, {})
                d['schedule_title'] = sched_info.get('title')
                d['schedule_status'] = sched_info.get('status')
                d['trip_direction'] = sched_info.get('trip_direction')
                d['effective_date'] = _format_date(sched_info.get('effective_date'))
            buses_data.append(d)

        payload = {
            'buses': buses_data,
            'total': len(buses_data),
            'is_fallback': is_fallback,
        }
        if resolved_sched is not None:
            payload.update({
                'schedule_id': resolved_sched['id'],
                'schedule_title': resolved_sched['title'],
                'schedule_status': resolved_sched['status'],
                'effective_date': resolved_sched['effective_date'],
                'trip_direction': resolved_sched['trip_direction'],
                'schedule': resolved_sched,
            })
        return jsonify(payload), 200
    except PyMongoError:
        current_app.logger.exception('Failed to load published buses')
        return jsonify({'error': 'Could not load bus list. Please try again.'}), 500


@buses_bp.route('/all-stops', methods=['GET'])
def get_all_stops():
    """Returns unique list of boarding stops for autocomplete."""
    try:
        q = request.args.get('q', '').strip()
        stops = MasterStop.search(q, limit=20 if q else 50)
        return jsonify({'stops': [s.to_dict() for s in stops]}), 200
    except PyMongoError:
        current_app.logger.exception('Failed to fetch stop list')
        return jsonify({'error': 'Could not load stops. Please try again.'}), 500
