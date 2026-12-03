/// Structured output models for on-device Google ML Kit OCR recognition.
///
/// Pure Dart data classes (no `dart:io` or native plugin imports) so they can
/// be shared safely across Android, iOS, Web, and unit tests.
class MlKitOcrException implements Exception {
  final String code;
  final String message;
  final Object? cause;

  const MlKitOcrException({
    required this.code,
    required this.message,
    this.cause,
  });

  @override
  String toString() => 'MlKitOcrException($code): $message';
}

class OcrPoint {
  final int x;
  final int y;

  const OcrPoint({required this.x, required this.y});

  Map<String, dynamic> toJson() => {'x': x, 'y': y};
}

class OcrBoundingBox {
  final double left;
  final double top;
  final double right;
  final double bottom;

  const OcrBoundingBox({
    required this.left,
    required this.top,
    required this.right,
    required this.bottom,
  });

  double get width => (right - left).clamp(0.0, double.infinity);
  double get height => (bottom - top).clamp(0.0, double.infinity);
  double get centerX => (left + right) / 2.0;
  double get centerY => (top + bottom) / 2.0;

  Map<String, dynamic> toJson() => {
        'left': left,
        'top': top,
        'right': right,
        'bottom': bottom,
        'width': width,
        'height': height,
      };

  @override
  String toString() =>
      '(${left.toStringAsFixed(1)}, ${top.toStringAsFixed(1)}, '
      '${right.toStringAsFixed(1)}, ${bottom.toStringAsFixed(1)})';
}

class OcrElementResult {
  final String text;
  final OcrBoundingBox boundingBox;
  final List<OcrPoint> cornerPoints;
  final List<String> recognizedLanguages;
  final double? confidence;
  final double? angle;

  const OcrElementResult({
    required this.text,
    required this.boundingBox,
    this.cornerPoints = const [],
    this.recognizedLanguages = const [],
    this.confidence,
    this.angle,
  });

  Map<String, dynamic> toJson() => {
        'text': text,
        'bounding_box': boundingBox.toJson(),
        'corner_points': cornerPoints.map((p) => p.toJson()).toList(),
        'recognized_languages': recognizedLanguages,
        'confidence': confidence,
        'angle': angle,
      };
}

class OcrLineResult {
  final String text;
  final OcrBoundingBox boundingBox;
  final List<OcrPoint> cornerPoints;
  final List<String> recognizedLanguages;
  final double? confidence;
  final double? angle;
  final List<OcrElementResult> elements;

  const OcrLineResult({
    required this.text,
    required this.boundingBox,
    this.cornerPoints = const [],
    this.recognizedLanguages = const [],
    this.confidence,
    this.angle,
    this.elements = const [],
  });

  Map<String, dynamic> toJson() => {
        'text': text,
        'bounding_box': boundingBox.toJson(),
        'corner_points': cornerPoints.map((p) => p.toJson()).toList(),
        'recognized_languages': recognizedLanguages,
        'confidence': confidence,
        'angle': angle,
        'elements': elements.map((e) => e.toJson()).toList(),
      };
}

class OcrBlockResult {
  final String text;
  final OcrBoundingBox boundingBox;
  final List<OcrPoint> cornerPoints;
  final List<String> recognizedLanguages;
  final List<OcrLineResult> lines;

  const OcrBlockResult({
    required this.text,
    required this.boundingBox,
    this.cornerPoints = const [],
    this.recognizedLanguages = const [],
    this.lines = const [],
  });

  Map<String, dynamic> toJson() => {
        'text': text,
        'bounding_box': boundingBox.toJson(),
        'corner_points': cornerPoints.map((p) => p.toJson()).toList(),
        'recognized_languages': recognizedLanguages,
        'lines': lines.map((l) => l.toJson()).toList(),
      };
}

class OcrRecognitionResult {
  final String fullText;
  final List<OcrBlockResult> blocks;
  final int processingTimeMs;
  final String script;
  final String sourceImagePath;

  const OcrRecognitionResult({
    required this.fullText,
    required this.blocks,
    required this.processingTimeMs,
    this.script = 'latin',
    this.sourceImagePath = '',
  });

  bool get isEmpty => fullText.trim().isEmpty && blocks.isEmpty;

  List<OcrLineResult> get allLines =>
      blocks.expand((block) => block.lines).toList(growable: false);

  int get totalLineCount =>
      blocks.fold(0, (sum, block) => sum + block.lines.length);

  int get totalElementCount => blocks.fold(
        0,
        (sum, block) =>
            sum + block.lines.fold(0, (lSum, line) => lSum + line.elements.length),
      );

  Map<String, dynamic> toJson() => {
        'full_text': fullText,
        'script': script,
        'processing_time_ms': processingTimeMs,
        'source_image_path': sourceImagePath,
        'block_count': blocks.length,
        'line_count': totalLineCount,
        'blocks': blocks.map((b) => b.toJson()).toList(),
      };
}

/// Abstract recognizer backend so ML Kit can be cleanly swapped or mocked in tests.
abstract class TextRecognizerBackend {
  Future<OcrRecognitionResult> processImagePath(String imagePath);
  Future<void> close();
}
