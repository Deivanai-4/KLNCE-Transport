import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:klnce_transport/config/app_config.dart';
import 'package:klnce_transport/models/bus_route.dart';
import 'package:klnce_transport/screens/admin/fleet_management_screen.dart';
import 'package:klnce_transport/screens/student/bus_detail_screen.dart';
import 'package:klnce_transport/services/api_service.dart';
import 'package:klnce_transport/widgets/bus_card.dart';
import 'package:shared_preferences/shared_preferences.dart';

class _FakeFleetHttpOverrides extends HttpOverrides {
  final Map<String, dynamic> Function(Uri uri) handler;
  _FakeFleetHttpOverrides(this.handler);

  @override
  HttpClient createHttpClient(SecurityContext? context) {
    return _FakeHttpClient(handler);
  }
}

class _FakeHttpClient implements HttpClient {
  final Map<String, dynamic> Function(Uri uri) handler;
  _FakeHttpClient(this.handler);

  @override
  bool autoUncompress = true;

  @override
  Duration? connectionTimeout;

  @override
  Duration idleTimeout = const Duration(seconds: 15);

  @override
  int? maxConnectionsPerHost;

  @override
  String? userAgent;

  @override
  Future<HttpClientRequest> openUrl(String method, Uri url) async {
    return _FakeHttpClientRequest(url, handler);
  }

  @override
  Future<HttpClientRequest> getUrl(Uri url) => openUrl('GET', url);

  @override
  void close({bool force = false}) {}

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _FakeHttpClientRequest implements HttpClientRequest {
  @override
  final Uri uri;
  final Map<String, dynamic> Function(Uri uri) handler;
  final _headers = _FakeHttpHeaders();

  _FakeHttpClientRequest(this.uri, this.handler);

  @override
  HttpHeaders get headers => _headers;

  @override
  Encoding encoding = utf8;

  @override
  bool followRedirects = true;

  @override
  int maxRedirects = 5;

  @override
  bool persistentConnection = true;

  @override
  int contentLength = -1;

  @override
  void add(List<int> data) {}

  @override
  Future<void> addStream(Stream<List<int>> stream) async {}

  @override
  Future<HttpClientResponse> close() async {
    final payload = jsonEncode(handler(uri));
    return _FakeHttpClientResponse(utf8.encode(payload));
  }

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _FakeHttpClientResponse extends Stream<List<int>>
    implements HttpClientResponse {
  final List<int> _bytes;
  final _headers = _FakeHttpHeaders();

  _FakeHttpClientResponse(this._bytes);

  @override
  int get statusCode => 200;

  @override
  int get contentLength => _bytes.length;

  @override
  HttpHeaders get headers => _headers;

  @override
  HttpClientResponseCompressionState get compressionState =>
      HttpClientResponseCompressionState.notCompressed;

  @override
  bool get isRedirect => false;

  @override
  bool get persistentConnection => false;

  @override
  String get reasonPhrase => 'OK';

  @override
  List<RedirectInfo> get redirects => const [];

  @override
  StreamSubscription<List<int>> listen(
    void Function(List<int> event)? onData, {
    Function? onError,
    void Function()? onDone,
    bool? cancelOnError,
  }) {
    return Stream<List<int>>.fromIterable([_bytes]).listen(
      onData,
      onError: onError,
      onDone: onDone,
      cancelOnError: cancelOnError,
    );
  }

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _FakeHttpHeaders implements HttpHeaders {
  @override
  void set(String name, Object value, {bool preserveHeaderCase = false}) {}

  @override
  void add(String name, Object value, {bool preserveHeaderCase = false}) {}

  @override
  void forEach(void Function(String name, List<String> values) action) {}

  @override
  String? value(String name) => name.toLowerCase() == 'content-type'
      ? 'application/json; charset=utf-8'
      : null;

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  test('BusRoute.fromJson maps both route_display_name and route_name aliases',
      () {
    final fromDisplay = BusRoute.fromJson({
      'id': 451,
      'schedule_id': 12,
      'bus_code': 'K',
      'route_display_name': 'Thirunagar 8 to KLNCE Campus',
      'departure_time': '08:00',
      'stops': [
        {
          'id': 1,
          'bus_route_id': 451,
          'stop_order': 1,
          'stop_name_en': 'Thirunagar 8',
          'estimated_arrival_time': '08:00',
        }
      ],
    });
    expect(fromDisplay.routeName, 'Thirunagar 8 to KLNCE Campus');
    expect(fromDisplay.stops.first.arrivalTime, '08:00');

    final fromRouteNameOnly = BusRoute.fromJson({
      'id': 452,
      'schedule_id': 12,
      'bus_code': 'E',
      'route_name': 'Alagappan Nagar to KLNCE Campus',
      'departure_time': '08:05',
      'stops': [
        {
          'id': 2,
          'bus_route_id': 452,
          'stop_order': 1,
          'stop_name_en': 'TVS Park',
          'arrival_time': '08:05',
        }
      ],
    });
    expect(fromRouteNameOnly.routeName, 'Alagappan Nagar to KLNCE Campus');
    expect(fromRouteNameOnly.stops.first.arrivalTime, '08:05');
  });

  testWidgets(
      'FleetManagementScreen renders route names, expands stops, and navigates on bus arrow tap',
      (tester) async {
    SharedPreferences.setMockInitialValues({});
    await ApiService.clearToken();
    final activeBuses = [
      {
        'id': 451,
        'schedule_id': 12,
        'bus_code': 'K',
        'route_display_name': 'Thirunagar 8 to KLNCE Campus',
        'departure_time': '08:00',
        'college': 'engineering',
        'stops': [
          {'id': 1, 'stop_order': 1, 'stop_name_en': 'Thirunagar 8'},
          {'id': 2, 'stop_order': 2, 'stop_name_en': '1valaivu'},
          {'id': 3, 'stop_order': 3, 'stop_name_en': 'Harvey Patti'},
          {'id': 4, 'stop_order': 4, 'stop_name_en': 'TPK Park'},
        ],
      },
      {
        'id': 453,
        'schedule_id': 12,
        'bus_code': 'E',
        'route_display_name': 'Alagappan Nagar to KLNCE Campus',
        'departure_time': '08:05',
        'college': 'engineering',
        'stops': [
          {'id': 5, 'stop_order': 1, 'stop_name_en': 'Alagappan Nagar'},
          {'id': 6, 'stop_order': 2, 'stop_name_en': 'TVS Park'},
          {'id': 7, 'stop_order': 3, 'stop_name_en': 'TVS Nagar School'},
          {'id': 8, 'stop_order': 4, 'stop_name_en': 'Jeeva Nagar'},
          {'id': 9, 'stop_order': 5, 'stop_name_en': 'Mahal'},
        ],
      },
    ];

    final allDbRoutes = [
      ...activeBuses,
      {
        'id': 101,
        'schedule_id': 1,
        'bus_code': 'Z',
        'route_display_name': 'Tallakulam to KLNCE Campus',
        'departure_time': '08:10',
        'college': 'engineering',
        'schedule_status': 'archived',
        'stops': [
          {'id': 10, 'stop_order': 1, 'stop_name_en': 'Tallakulam'},
        ],
      },
    ];

    final prevOverrides = HttpOverrides.current;
    HttpOverrides.global = _FakeFleetHttpOverrides((uri) {
      if (uri.path == '/api/buses' && uri.queryParameters['scope'] == 'all') {
        return {'buses': allDbRoutes, 'total': 3};
      }
      if (uri.path == '/api/buses') {
        return {
          'buses': activeBuses,
          'total': 2,
          'is_fallback': true,
          'schedule_status': 'published',
          'effective_date': '2026-12-03',
          'trip_direction': 'outgoing',
        };
      }
      return {};
    });

    try {
      await AppConfig.setCustomApiUrl('http://localhost/api');

      await tester.pumpWidget(
        const MaterialApp(home: FleetManagementScreen(initialTab: 0)),
      );
      await tester.pumpAndSettle();

      // Fallback status + effective date banner must clearly identify schedule
      expect(
        find.text(
          'Fallback schedule (PUBLISHED · Effective 2026-12-03 · OUTGOING) — active time slot has no routes',
        ),
        findsOneWidget,
      );

      // Verifies actual route names render instead of 'Unknown Route'
      expect(find.text('Thirunagar 8 to KLNCE Campus'), findsOneWidget);
      expect(find.text('Alagappan Nagar to KLNCE Campus'), findsOneWidget);
      expect(find.text('Unknown Route'), findsNothing);
      expect(find.text('4 stops · Departs: 08:00'), findsOneWidget);

      // Tapping Bus K card/arrow opens BusDetailScreen with all 4 stops
      await tester.tap(find.text('Thirunagar 8 to KLNCE Campus'));
      await tester.pumpAndSettle();
      expect(find.byType(BusDetailScreen), findsOneWidget);
      expect(find.text('Bus K'), findsOneWidget);
      expect(find.text('Thirunagar 8'), findsOneWidget);
      expect(find.text('1valaivu'), findsOneWidget);
      expect(find.text('Harvey Patti'), findsOneWidget);
      expect(find.text('TPK Park'), findsOneWidget);

      // Navigate back and tap Bus E row/arrow -> BusDetailScreen shows all 5 stops
      await tester.pageBack();
      await tester.pumpAndSettle();
      await tester.tap(find.text('Alagappan Nagar to KLNCE Campus'));
      await tester.pumpAndSettle();
      expect(find.byType(BusDetailScreen), findsOneWidget);
      expect(find.text('Bus E'), findsOneWidget);
      expect(find.text('Alagappan Nagar'), findsOneWidget);
      expect(find.text('Mahal'), findsOneWidget);

      // Navigate back and switch to Routes & Stops tab
      await tester.pageBack();
      await tester.pumpAndSettle();
      await tester.tap(find.text('Routes & Stops'));
      await tester.pumpAndSettle();

      expect(find.text('Thirunagar 8 to KLNCE Campus'), findsOneWidget);
      await tester.tap(find.text('Thirunagar 8 to KLNCE Campus'));
      await tester.pumpAndSettle();
      expect(find.text('Harvey Patti'), findsOneWidget);

      // Switch to All Schedule Routes chip
      await tester.tap(find.text('All Schedule Routes (3)'));
      await tester.pumpAndSettle();
      expect(find.text('Tallakulam to KLNCE Campus'), findsOneWidget);
    } finally {
      await AppConfig.setCustomApiUrl(null);
      HttpOverrides.global = prevOverrides;
    }
  });

  testWidgets(
      'BusCard 4-stop preview does not truncate route stops passed to BusDetailScreen',
      (tester) async {
    final route = BusRoute.fromJson({
      'id': 453,
      'schedule_id': 12,
      'bus_code': 'E',
      'route_display_name': 'Alagappan Nagar to KLNCE Campus',
      'departure_time': '08:05',
      'college': 'engineering',
      'stops': [
        {'id': 5, 'stop_order': 1, 'stop_name_en': 'Alagappan Nagar'},
        {'id': 6, 'stop_order': 2, 'stop_name_en': 'TVS Park'},
        {'id': 7, 'stop_order': 3, 'stop_name_en': 'TVS Nagar School'},
        {'id': 8, 'stop_order': 4, 'stop_name_en': 'Jeeva Nagar'},
        {'id': 9, 'stop_order': 5, 'stop_name_en': 'Mahal'},
      ],
    });

    await tester.pumpWidget(
      MaterialApp(
        home: Scaffold(body: BusCard(route: route)),
      ),
    );
    await tester.pumpAndSettle();

    expect(find.text('+1 more'), findsOneWidget);
    expect(find.text('Mahal'), findsNothing);
    expect(route.stops.length, 5);

    await tester.tap(find.byType(BusCard));
    await tester.pumpAndSettle();
    expect(find.byType(BusDetailScreen), findsOneWidget);
    expect(find.text('Mahal'), findsOneWidget);
  });
}
