import '../../models/ocr_recognition_result.dart';

/// Web / non-IO stub for [MlKitOcrService].
///
/// Google ML Kit on-device text recognition supports Android and iOS only.
/// Keeping this stub behind a conditional import ensures Flutter Web builds
/// remain 100% clean without `dart:io` dependencies.
class MlKitOcrService {
  MlKitOcrService({
    TextRecognizerBackend Function()? backendFactory,
    bool? supportOverride,
  });

  bool get isSupported => false;

  bool get isInitialized => false;

  bool get isDisposed => false;

  Future<void> initialize() async {
    throw const MlKitOcrException(
      code: 'unsupported_platform',
      message:
          'Google ML Kit on-device OCR is supported only on Android and iOS devices.',
    );
  }

  Future<OcrRecognitionResult> recognizeImageFile(String imagePath) async {
    throw const MlKitOcrException(
      code: 'unsupported_platform',
      message:
          'Google ML Kit on-device OCR is supported only on Android and iOS devices.',
    );
  }

  Future<void> dispose() async {}
}
