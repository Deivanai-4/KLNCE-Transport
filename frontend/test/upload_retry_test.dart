import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:klnce_transport/config/app_config.dart';
import 'package:klnce_transport/services/api_service.dart';
import 'package:klnce_transport/services/schedule_service.dart';
import 'package:shared_preferences/shared_preferences.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  test('POST /schedules/upload does not retry on 503 while GET retries normally',
      () async {
    SharedPreferences.setMockInitialValues({});
    await ApiService.clearToken();

    final prevOverrides = HttpOverrides.current;
    HttpOverrides.global = null;

    final server = await HttpServer.bind(InternetAddress.loopbackIPv4, 0);
    var uploadHits = 0;
    var getHits = 0;

    server.listen((req) async {
      if (req.uri.path == '/api/schedules/upload') {
        uploadHits++;
        req.response.statusCode = 503;
        req.response.write('Worker busy');
      } else if (req.uri.path == '/api/ping-retry') {
        getHits++;
        if (getHits < 2) {
          req.response.statusCode = 503;
          req.response.write('Waking up');
        } else {
          req.response.statusCode = 200;
          req.response.write('{"ok":true}');
        }
      } else {
        req.response.statusCode = 404;
      }
      await req.response.close();
    });

    await HttpOverrides.runZoned(() async {
      try {
        await AppConfig.setCustomApiUrl(
          'http://klnce-transport.example:${server.port}/api',
        );

        final svc = ScheduleService();
        final draft = await svc.uploadAndExtractSchedule(
          title: 'Retry Test',
          tripDirection: 'incoming',
          college: 'both',
          effectiveDate: '2026-12-03',
          filePath: '',
          fileBytes: const [137, 80, 78, 71],
          fileName: 'test.png',
        );

        expect(draft, isNull);
        expect(uploadHits, equals(1), reason: 'error=${svc.errorMessage}');
        expect(svc.errorMessage, isNotNull);

        // Verify GET still uses normal cold-start retry
        final getRes = await ApiService.get('/ping-retry');
        expect(getRes['ok'], isTrue);
        expect(getHits, equals(2));
      } finally {
        await AppConfig.setCustomApiUrl(null);
        await server.close(force: true);
        HttpOverrides.global = prevOverrides;
      }
    }, findProxyFromEnvironment: (_, __) => 'PROXY 127.0.0.1:${server.port}');
  });
}
