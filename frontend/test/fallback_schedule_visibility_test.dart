import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:klnce_transport/config/app_config.dart';
import 'package:klnce_transport/screens/admin/announcement_composer_screen.dart';
import 'package:klnce_transport/screens/admin/daily_schedule_management_screen.dart';
import 'package:klnce_transport/services/announcement_service.dart';
import 'package:klnce_transport/services/api_service.dart';
import 'package:klnce_transport/services/bus_service.dart';
import 'package:klnce_transport/services/daily_schedule_service.dart';
import 'package:klnce_transport/services/student_service.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

class _FakeFallbackHttpOverrides extends HttpOverrides {
  final Map<String, dynamic> Function(Uri uri, String method) handler;
  _FakeFallbackHttpOverrides(this.handler);

  @override
  HttpClient createHttpClient(SecurityContext? context) {
    return _FakeHttpClient(handler);
  }
}

class _FakeHttpClient implements HttpClient {
  final Map<String, dynamic> Function(Uri uri, String method) handler;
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
    return _FakeHttpClientRequest(url, method, handler);
  }

  @override
  Future<HttpClientRequest> getUrl(Uri url) => openUrl('GET', url);

  @override
  Future<HttpClientRequest> postUrl(Uri url) => openUrl('POST', url);

  @override
  void close({bool force = false}) {}

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _FakeHttpClientRequest implements HttpClientRequest {
  @override
  final Uri uri;
  @override
  final String method;
  final Map<String, dynamic> Function(Uri uri, String method) handler;
  final _headers = _FakeHttpHeaders();

  _FakeHttpClientRequest(this.uri, this.method, this.handler);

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
    final payload = jsonEncode(handler(uri, method));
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

  final sampleBuses = [
    {
      'id': 451,
      'schedule_id': 12,
      'bus_code': 'K',
      'route_display_name': 'Thirunagar 8 to KLNCE Campus',
      'departure_time': '08:00',
      'college': 'engineering',
      'stops': [
        {
          'id': 1,
          'bus_route_id': 451,
          'stop_order': 1,
          'stop_name_en': 'Thirunagar 8',
          'estimated_arrival_time': '08:00',
        },
      ],
    },
  ];

  group('BusService fallback metadata parsing', () {
    test('parses fallback, active, and missing metadata safely', () async {
      SharedPreferences.setMockInitialValues({});
      await ApiService.clearToken();
      final prevOverrides = HttpOverrides.current;

      late Map<String, dynamic> busesPayload;
      HttpOverrides.global = _FakeFallbackHttpOverrides((uri, _) {
        if (uri.path == '/api/buses') return busesPayload;
        return {};
      });

      try {
        await AppConfig.setCustomApiUrl('http://localhost/api');
        final svc = BusService();

        // 1. Fallback response
        busesPayload = {
          'buses': sampleBuses,
          'total': 1,
          'is_fallback': true,
          'schedule_status': 'published',
          'effective_date': '2026-11-13',
          'trip_direction': 'outgoing',
        };
        await svc.fetchAllRoutes();
        expect(svc.routes.length, 1);
        expect(svc.isFallbackRoutes, isTrue);
        expect(svc.routesEffectiveDate, '2026-11-13');
        expect(svc.routesScheduleStatus, 'published');
        expect(svc.routesTripDirection, 'outgoing');

        // 2. Active non-fallback response
        busesPayload = {
          'buses': sampleBuses,
          'total': 1,
          'is_fallback': false,
          'schedule_status': 'published',
          'effective_date': '2026-12-03',
          'trip_direction': 'incoming',
        };
        await svc.fetchAllRoutes();
        expect(svc.isFallbackRoutes, isFalse);
        expect(svc.routesEffectiveDate, '2026-12-03');
        expect(svc.routesScheduleStatus, 'published');
        expect(svc.routesTripDirection, 'incoming');

        // 3. Missing / null metadata
        busesPayload = {
          'buses': sampleBuses,
          'is_fallback': null,
          'schedule_status': null,
          'effective_date': '',
          'trip_direction': null,
        };
        await svc.fetchAllRoutes();
        expect(svc.routes.length, 1);
        expect(svc.isFallbackRoutes, isFalse);
        expect(svc.routesEffectiveDate, isNull);
        expect(svc.routesScheduleStatus, isNull);
        expect(svc.routesTripDirection, isNull);
      } finally {
        await AppConfig.setCustomApiUrl(null);
        HttpOverrides.global = prevOverrides;
      }
    });
  });

  group('DailyScheduleManagementScreen fallback visibility', () {
    Future<void> pumpDailySchedule(
      WidgetTester tester, {
      required Map<String, dynamic> busesResponse,
    }) async {
      SharedPreferences.setMockInitialValues({});
      await ApiService.clearToken();
      await AppConfig.setCustomApiUrl('http://localhost/api');

      HttpOverrides.global = _FakeFallbackHttpOverrides((uri, _) {
        if (uri.path == '/api/buses') return busesResponse;
        if (uri.path == '/api/buses/all-stops') return {'stops': []};
        if (uri.path == '/api/daily-schedules') return {'daily_schedules': []};
        return {};
      });

      await tester.pumpWidget(
        MultiProvider(
          providers: [
            ChangeNotifierProvider(create: (_) => BusService()),
            ChangeNotifierProvider(create: (_) => DailyScheduleService()),
          ],
          child: const MaterialApp(home: DailyScheduleManagementScreen()),
        ),
      );
      await tester.pumpAndSettle();
    }

    testWidgets(
        'shows amber fallback warning, date, and direction in Load Fleet dialog and Insert Bus sheet',
        (tester) async {
      final prevOverrides = HttpOverrides.current;
      try {
        await pumpDailySchedule(
          tester,
          busesResponse: {
            'buses': sampleBuses,
            'total': 1,
            'is_fallback': true,
            'schedule_status': 'published',
            'effective_date': '2026-11-13',
            'trip_direction': 'outgoing',
          },
        );

        // Open Load Fleet confirmation dialog
        await tester.tap(find.text('Load Fleet'));
        await tester.pumpAndSettle();

        expect(
          find.text(
              'Fallback published schedule — active time slot has no routes.'),
          findsOneWidget,
        );
        expect(
          find.text('Source: PUBLISHED · Effective 2026-11-13 · OUTGOING'),
          findsOneWidget,
        );
        expect(find.textContaining('active fleet buses'), findsNothing);

        // Dismiss dialog and open Insert Bus bottom sheet
        await tester.tap(find.text('Cancel'));
        await tester.pumpAndSettle();

        await tester.tap(find.text('Insert Bus'));
        await tester.pumpAndSettle();

        expect(
          find.text(
              'Fallback published schedule — active time slot has no routes.'),
          findsOneWidget,
        );
        expect(
          find.text('Source: PUBLISHED · Effective 2026-11-13 · OUTGOING'),
          findsOneWidget,
        );
        expect(find.textContaining('active fleet buses'), findsNothing);
      } finally {
        await AppConfig.setCustomApiUrl(null);
        HttpOverrides.global = prevOverrides;
      }
    });

    testWidgets(
        'shows active schedule context without fallback warning when is_fallback is false',
        (tester) async {
      final prevOverrides = HttpOverrides.current;
      try {
        await pumpDailySchedule(
          tester,
          busesResponse: {
            'buses': sampleBuses,
            'total': 1,
            'is_fallback': false,
            'schedule_status': 'published',
            'effective_date': '2026-12-03',
            'trip_direction': 'incoming',
          },
        );

        await tester.tap(find.text('Load Fleet'));
        await tester.pumpAndSettle();

        expect(
          find.text(
              'Active fleet schedule (PUBLISHED · Effective 2026-12-03 · INCOMING)'),
          findsOneWidget,
        );
        expect(
          find.textContaining('Fallback published schedule'),
          findsNothing,
        );

        await tester.tap(find.text('Cancel'));
        await tester.pumpAndSettle();

        await tester.tap(find.text('Insert Bus'));
        await tester.pumpAndSettle();

        expect(
          find.text(
              'Active fleet schedule (PUBLISHED · Effective 2026-12-03 · INCOMING)'),
          findsOneWidget,
        );
        expect(
          find.textContaining('Fallback published schedule'),
          findsNothing,
        );
      } finally {
        await AppConfig.setCustomApiUrl(null);
        HttpOverrides.global = prevOverrides;
      }
    });

    testWidgets('handles missing metadata safely without crashing',
        (tester) async {
      final prevOverrides = HttpOverrides.current;
      try {
        await pumpDailySchedule(
          tester,
          busesResponse: {'buses': sampleBuses},
        );

        await tester.tap(find.text('Load Fleet'));
        await tester.pumpAndSettle();
        expect(find.text('Pre-fill Fleet Buses?'), findsOneWidget);
        expect(
          find.textContaining('Fallback published schedule'),
          findsNothing,
        );

        await tester.tap(find.text('Cancel'));
        await tester.pumpAndSettle();

        await tester.tap(find.text('Insert Bus'));
        await tester.pumpAndSettle();
        expect(find.text('Insert Bus to Daily Schedule'), findsOneWidget);
        expect(
          find.textContaining('Fallback published schedule'),
          findsNothing,
        );
      } finally {
        await AppConfig.setCustomApiUrl(null);
        HttpOverrides.global = prevOverrides;
      }
    });
  });

  group('AnnouncementComposerScreen fallback warning', () {
    Future<void> pumpComposer(
      WidgetTester tester, {
      required Map<String, dynamic> busesResponse,
    }) async {
      SharedPreferences.setMockInitialValues({});
      await ApiService.clearToken();
      await AppConfig.setCustomApiUrl('http://localhost/api');

      HttpOverrides.global = _FakeFallbackHttpOverrides((uri, method) {
        if (uri.path == '/api/buses') return busesResponse;
        if (uri.path.contains('preview-recipients')) {
          return {'recipient_count': 0, 'duplicates_prevented': 0};
        }
        return {};
      });

      await tester.pumpWidget(
        MultiProvider(
          providers: [
            ChangeNotifierProvider(create: (_) => BusService()),
            ChangeNotifierProvider(create: (_) => AnnouncementService()),
            ChangeNotifierProvider(create: (_) => StudentService()),
          ],
          child: const MaterialApp(home: AnnouncementComposerScreen()),
        ),
      );
      await tester.pumpAndSettle();
    }

    testWidgets(
        'shows fallback warning with date and direction under both Route and Bus dropdowns',
        (tester) async {
      final prevOverrides = HttpOverrides.current;
      try {
        await pumpComposer(
          tester,
          busesResponse: {
            'buses': sampleBuses,
            'is_fallback': true,
            'schedule_status': 'published',
            'effective_date': '2026-11-13',
            'trip_direction': 'outgoing',
          },
        );

        await tester.tap(find.text('By Route'));
        await tester.pumpAndSettle();
        expect(
          find.text(
              'Fallback published schedule (Effective 2026-11-13 · OUTGOING) — active time slot has no routes.'),
          findsOneWidget,
        );

        await tester.tap(find.text('By Bus'));
        await tester.pumpAndSettle();
        expect(
          find.text(
              'Fallback published schedule (Effective 2026-11-13 · OUTGOING) — active time slot has no routes.'),
          findsOneWidget,
        );
      } finally {
        await AppConfig.setCustomApiUrl(null);
        HttpOverrides.global = prevOverrides;
      }
    });

    testWidgets('hides fallback warning when is_fallback is false',
        (tester) async {
      final prevOverrides = HttpOverrides.current;
      try {
        await pumpComposer(
          tester,
          busesResponse: {
            'buses': sampleBuses,
            'is_fallback': false,
            'schedule_status': 'published',
            'effective_date': '2026-12-03',
            'trip_direction': 'incoming',
          },
        );

        await tester.tap(find.text('By Route'));
        await tester.pumpAndSettle();
        expect(
          find.textContaining('Fallback published schedule'),
          findsNothing,
        );

        await tester.tap(find.text('By Bus'));
        await tester.pumpAndSettle();
        expect(
          find.textContaining('Fallback published schedule'),
          findsNothing,
        );
      } finally {
        await AppConfig.setCustomApiUrl(null);
        HttpOverrides.global = prevOverrides;
      }
    });
  });
}
