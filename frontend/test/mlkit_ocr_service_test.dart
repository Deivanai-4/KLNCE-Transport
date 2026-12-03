import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:klnce_transport/models/ocr_recognition_result.dart';
import 'package:klnce_transport/screens/admin/mlkit_ocr_test_screen.dart';
import 'package:klnce_transport/screens/admin/upload_screen.dart';
import 'package:klnce_transport/services/ocr/mlkit_ocr_service.dart';
import 'package:klnce_transport/services/schedule_service.dart';
import 'package:provider/provider.dart';

class _FakeRecognizerBackend implements TextRecognizerBackend {
  bool closed = false;
  int processCalls = 0;

  @override
  Future<OcrRecognitionResult> processImagePath(String imagePath) async {
    processCalls++;
    return OcrRecognitionResult(
      fullText: 'Route: Teppakkulam\nTeppakkulam 04:45 PM\nMelur 05:20 PM',
      processingTimeMs: 42,
      sourceImagePath: imagePath,
      blocks: const [
        OcrBlockResult(
          text: 'Route: Teppakkulam',
          boundingBox: OcrBoundingBox(left: 10, top: 20, right: 240, bottom: 52),
          recognizedLanguages: ['en'],
          lines: [
            OcrLineResult(
              text: 'Route: Teppakkulam',
              boundingBox:
                  OcrBoundingBox(left: 10, top: 20, right: 240, bottom: 52),
              recognizedLanguages: ['en'],
              confidence: 0.98,
              angle: 0.0,
            ),
          ],
        ),
        OcrBlockResult(
          text: 'Teppakkulam 04:45 PM\nMelur 05:20 PM',
          boundingBox:
              OcrBoundingBox(left: 10, top: 80, right: 320, bottom: 160),
          recognizedLanguages: ['en'],
          lines: [
            OcrLineResult(
              text: 'Teppakkulam 04:45 PM',
              boundingBox:
                  OcrBoundingBox(left: 10, top: 80, right: 320, bottom: 112),
              recognizedLanguages: ['en'],
              confidence: 0.95,
              angle: 0.2,
            ),
            OcrLineResult(
              text: 'Melur 05:20 PM',
              boundingBox:
                  OcrBoundingBox(left: 10, top: 124, right: 260, bottom: 158),
              recognizedLanguages: ['en'],
              confidence: 0.96,
              angle: 0.1,
            ),
          ],
        ),
      ],
    );
  }

  @override
  Future<void> close() async {
    closed = true;
  }
}

void main() {
  group('MlKitOcrService', () {
    late Directory tempDir;

    setUp(() async {
      tempDir = await Directory.systemTemp.createTemp('mlkit_ocr_test_');
    });

    tearDown(() async {
      if (await tempDir.exists()) {
        await tempDir.delete(recursive: true);
      }
    });

    test('extracts blocks, lines, bounding boxes, English text and timings',
        () async {
      final fakeBackend = _FakeRecognizerBackend();
      final imgFile = File('${tempDir.path}/sample.png');
      await imgFile.writeAsBytes([137, 80, 78, 71, 13, 10, 26, 10]);

      final service = MlKitOcrService(
        backendFactory: () => fakeBackend,
        supportOverride: true,
      );

      final result = await service.recognizeImageFile(imgFile.path);
      expect(service.isInitialized, isTrue);
      expect(fakeBackend.processCalls, 1);
      expect(result.script, 'latin');
      expect(result.blocks.length, 2);
      expect(result.totalLineCount, 3);
      expect(result.allLines[1].text, 'Teppakkulam 04:45 PM');
      expect(result.allLines[1].boundingBox.top, 80);
      expect(result.allLines[2].text, 'Melur 05:20 PM');

      await service.dispose();
      expect(fakeBackend.closed, isTrue);
      expect(service.isDisposed, isTrue);
    });

    test('throws MlKitOcrException for empty path, missing file, and 0-byte file',
        () async {
      final fakeBackend = _FakeRecognizerBackend();
      final emptyFile = File('${tempDir.path}/empty.png');
      await emptyFile.writeAsBytes(const []);

      final service = MlKitOcrService(
        backendFactory: () => fakeBackend,
        supportOverride: true,
      );

      await expectLater(
        service.recognizeImageFile('   '),
        throwsA(isA<MlKitOcrException>()
            .having((e) => e.code, 'code', 'invalid_file')),
      );

      await expectLater(
        service.recognizeImageFile('${tempDir.path}/missing.png'),
        throwsA(isA<MlKitOcrException>()
            .having((e) => e.code, 'code', 'invalid_file')),
      );

      await expectLater(
        service.recognizeImageFile(emptyFile.path),
        throwsA(isA<MlKitOcrException>()
            .having((e) => e.code, 'code', 'empty_image')),
      );

      await service.dispose();
    });

    test('throws unsupported_platform when supportOverride is false', () async {
      final service = MlKitOcrService(supportOverride: false);
      expect(service.isSupported, isFalse);

      await expectLater(
        service.initialize(),
        throwsA(isA<MlKitOcrException>()
            .having((e) => e.code, 'code', 'unsupported_platform')),
      );
      await service.dispose();
    });
  });

  testWidgets('UploadScheduleScreen shows Camera, Gallery and PDF/File options',
      (tester) async {
    await tester.pumpWidget(
      ChangeNotifierProvider<ScheduleService>(
        create: (_) => ScheduleService(),
        child: const MaterialApp(home: UploadScheduleScreen()),
      ),
    );
    await tester.pumpAndSettle();

    await tester.tap(find.text('Tap to capture or select Timetable'));
    await tester.pumpAndSettle();

    expect(find.text('Take Photo (Camera)'), findsOneWidget);
    expect(find.text('Choose Image from Gallery'), findsOneWidget);
    expect(find.text('Browse PDF or Image File'), findsOneWidget);
  });

  testWidgets('MlKitOcrTestScreen renders gallery and camera test actions',
      (tester) async {
    await tester.pumpWidget(
      const MaterialApp(home: MlKitOcrTestScreen()),
    );
    await tester.pumpAndSettle();

    expect(find.text('ML Kit OCR Test Lab'), findsOneWidget);
    expect(find.text('Gallery'), findsOneWidget);
    expect(find.text('Camera'), findsOneWidget);
  });
}
