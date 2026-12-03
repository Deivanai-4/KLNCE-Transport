import 'dart:io';
import 'dart:math' show Point;

import 'package:flutter/foundation.dart' show kIsWeb;
import 'package:flutter/services.dart';
import 'package:google_mlkit_text_recognition/google_mlkit_text_recognition.dart';

import '../../models/ocr_recognition_result.dart';

class _GoogleMlKitBackend implements TextRecognizerBackend {
  final TextRecognizer _recognizer;

  _GoogleMlKitBackend()
      : _recognizer = TextRecognizer(script: TextRecognitionScript.latin);

  @override
  Future<OcrRecognitionResult> processImagePath(String imagePath) async {
    final stopwatch = Stopwatch()..start();
    final inputImage = InputImage.fromFilePath(imagePath);
    final recognized = await _recognizer.processImage(inputImage);
    stopwatch.stop();

    final blocks = recognized.blocks
        .map((block) => _mapBlock(block))
        .toList(growable: false);

    return OcrRecognitionResult(
      fullText: recognized.text,
      blocks: blocks,
      processingTimeMs: stopwatch.elapsedMilliseconds,
      script: 'latin',
      sourceImagePath: imagePath,
    );
  }

  static OcrBlockResult _mapBlock(TextBlock block) {
    return OcrBlockResult(
      text: block.text,
      boundingBox: _mapRect(block.boundingBox),
      cornerPoints: _mapPoints(block.cornerPoints),
      recognizedLanguages: List<String>.from(block.recognizedLanguages),
      lines: block.lines.map(_mapLine).toList(growable: false),
    );
  }

  static OcrLineResult _mapLine(TextLine line) {
    return OcrLineResult(
      text: line.text,
      boundingBox: _mapRect(line.boundingBox),
      cornerPoints: _mapPoints(line.cornerPoints),
      recognizedLanguages: List<String>.from(line.recognizedLanguages),
      confidence: line.confidence,
      angle: line.angle,
      elements: line.elements.map(_mapElement).toList(growable: false),
    );
  }

  static OcrElementResult _mapElement(TextElement element) {
    return OcrElementResult(
      text: element.text,
      boundingBox: _mapRect(element.boundingBox),
      cornerPoints: _mapPoints(element.cornerPoints),
      recognizedLanguages: List<String>.from(element.recognizedLanguages),
      confidence: element.confidence,
      angle: element.angle,
    );
  }

  static OcrBoundingBox _mapRect(Rect rect) => OcrBoundingBox(
        left: rect.left,
        top: rect.top,
        right: rect.right,
        bottom: rect.bottom,
      );

  static List<OcrPoint> _mapPoints(List<Point<int>> points) => points
      .map((p) => OcrPoint(x: p.x, y: p.y))
      .toList(growable: false);

  @override
  Future<void> close() => _recognizer.close();
}

/// Reusable on-device Google ML Kit text recognition service (Latin script).
///
/// Extracts full text, blocks, lines, elements, and bounding box coordinates
/// offline on Android and iOS devices.
class MlKitOcrService {
  final TextRecognizerBackend Function()? _backendFactory;
  final bool? _supportOverride;

  TextRecognizerBackend? _backend;
  bool _isDisposed = false;

  MlKitOcrService({
    TextRecognizerBackend Function()? backendFactory,
    bool? supportOverride,
  })  : _backendFactory = backendFactory,
        _supportOverride = supportOverride;

  /// True on Android and iOS native builds (or when overridden in tests).
  bool get isSupported =>
      _supportOverride ?? (!kIsWeb && (Platform.isAndroid || Platform.isIOS));

  bool get isInitialized => _backend != null && !_isDisposed;

  bool get isDisposed => _isDisposed;

  /// Initializes the Latin-script [TextRecognizer] instance.
  Future<void> initialize() async {
    if (_isDisposed) {
      throw const MlKitOcrException(
        code: 'disposed',
        message: 'MlKitOcrService has already been disposed.',
      );
    }
    if (!isSupported) {
      throw const MlKitOcrException(
        code: 'unsupported_platform',
        message:
            'Google ML Kit on-device OCR is supported only on Android and iOS devices.',
      );
    }
    if (_backend != null) return;

    try {
      _backend = (_backendFactory ?? _GoogleMlKitBackend.new)();
    } catch (e) {
      throw MlKitOcrException(
        code: 'initialization_failed',
        message: 'Could not initialize Google ML Kit TextRecognizer.',
        cause: e,
      );
    }
  }

  /// Runs on-device Latin-script OCR on [imagePath] and returns structured blocks,
  /// lines, and bounding box coordinates.
  Future<OcrRecognitionResult> recognizeImageFile(String imagePath) async {
    final cleanPath = imagePath.trim();
    if (cleanPath.isEmpty) {
      throw const MlKitOcrException(
        code: 'invalid_file',
        message: 'Image file path is empty.',
      );
    }

    await initialize();

    final file = File(cleanPath);
    if (!await file.exists()) {
      throw MlKitOcrException(
        code: 'invalid_file',
        message: 'Image file does not exist at $cleanPath.',
      );
    }

    final sizeBytes = await file.length();
    if (sizeBytes <= 0) {
      throw const MlKitOcrException(
        code: 'empty_image',
        message: 'The selected image file is empty (0 bytes).',
      );
    }

    try {
      final result = await _backend!.processImagePath(cleanPath);
      return result;
    } on MlKitOcrException {
      rethrow;
    } on PlatformException catch (e) {
      throw MlKitOcrException(
        code: 'recognition_failed',
        message: e.message ?? 'ML Kit failed to process the image.',
        cause: e,
      );
    } catch (e) {
      throw MlKitOcrException(
        code: 'recognition_failed',
        message: 'Unexpected error during on-device OCR: $e',
        cause: e,
      );
    }
  }

  /// Closes the underlying ML Kit [TextRecognizer] and releases native resources.
  Future<void> dispose() async {
    if (_isDisposed) return;
    _isDisposed = true;
    final backend = _backend;
    _backend = null;
    if (backend != null) {
      try {
        await backend.close();
      } catch (_) {}
    }
  }
}
