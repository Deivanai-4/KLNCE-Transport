import 'dart:typed_data';

import 'package:flutter/material.dart';
import 'package:image_picker/image_picker.dart';

import '../../main.dart';
import '../../models/ocr_recognition_result.dart';
import '../../services/ocr/mlkit_ocr_service.dart';

/// Isolated Phase 2 verification screen for on-device Google ML Kit OCR.
///
/// Does not modify schedules, call the backend OCR endpoint, or publish data.
class MlKitOcrTestScreen extends StatefulWidget {
  const MlKitOcrTestScreen({super.key});

  @override
  State<MlKitOcrTestScreen> createState() => _MlKitOcrTestScreenState();
}

class _MlKitOcrTestScreenState extends State<MlKitOcrTestScreen> {
  final ImagePicker _picker = ImagePicker();
  final MlKitOcrService _ocrService = MlKitOcrService();

  Uint8List? _imageBytes;
  String? _imageName;
  String? _imagePath;
  bool _isRunning = false;
  String? _error;
  OcrRecognitionResult? _result;

  @override
  void dispose() {
    _ocrService.dispose();
    super.dispose();
  }

  Future<void> _pickAndRun(ImageSource source) async {
    setState(() {
      _error = null;
    });

    try {
      final XFile? picked = await _picker.pickImage(
        source: source,
        imageQuality: 100,
      );
      if (picked == null) return;

      final bytes = await picked.readAsBytes();
      if (!mounted) return;
      setState(() {
        _imageBytes = bytes;
        _imageName = picked.name;
        _imagePath = picked.path;
        _result = null;
        _isRunning = true;
      });

      final ocrResult = await _ocrService.recognizeImageFile(picked.path);
      if (!mounted) return;
      setState(() {
        _result = ocrResult;
        _isRunning = false;
      });
    } on MlKitOcrException catch (e) {
      if (!mounted) return;
      setState(() {
        _error = e.message;
        _isRunning = false;
      });
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _error = 'Could not capture or process image: $e';
        _isRunning = false;
      });
    }
  }

  Future<void> _reRun() async {
    final path = _imagePath;
    if (path == null || path.isEmpty) return;

    setState(() {
      _isRunning = true;
      _error = null;
    });

    try {
      final ocrResult = await _ocrService.recognizeImageFile(path);
      if (!mounted) return;
      setState(() {
        _result = ocrResult;
        _isRunning = false;
      });
    } on MlKitOcrException catch (e) {
      if (!mounted) return;
      setState(() {
        _error = e.message;
        _isRunning = false;
      });
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _error = 'OCR re-run failed: $e';
        _isRunning = false;
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    final supported = _ocrService.isSupported;

    return Scaffold(
      backgroundColor: AppColors.navy,
      body: Column(
        children: [
          Container(
            color: AppColors.navy,
            padding: EdgeInsets.fromLTRB(
              16,
              MediaQuery.of(context).padding.top + 12,
              16,
              18,
            ),
            child: Row(
              children: [
                GestureDetector(
                  onTap: () => Navigator.pop(context),
                  child: Container(
                    width: 38,
                    height: 38,
                    decoration: BoxDecoration(
                      color: Colors.white.withValues(alpha: 0.1),
                      borderRadius: BorderRadius.circular(10),
                    ),
                    child: const Icon(
                      Icons.arrow_back_ios_new_rounded,
                      color: Colors.white,
                      size: 18,
                    ),
                  ),
                ),
                const SizedBox(width: 12),
                const Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        'ML Kit OCR Test Lab',
                        style: TextStyle(
                          color: Colors.white,
                          fontSize: 18,
                          fontWeight: FontWeight.w800,
                        ),
                      ),
                      Text(
                        'Isolated offline Latin script verification',
                        style: TextStyle(color: Colors.white60, fontSize: 11),
                      ),
                    ],
                  ),
                ),
                if (_imagePath != null && !_isRunning)
                  IconButton(
                    tooltip: 'Re-run OCR',
                    onPressed: _reRun,
                    icon: const Icon(Icons.refresh_rounded, color: Colors.white),
                  ),
              ],
            ),
          ),
          Expanded(
            child: Container(
              decoration: const BoxDecoration(
                color: AppColors.surface,
                borderRadius: BorderRadius.only(
                  topLeft: Radius.circular(28),
                  topRight: Radius.circular(28),
                ),
              ),
              child: ClipRRect(
                borderRadius: const BorderRadius.only(
                  topLeft: Radius.circular(28),
                  topRight: Radius.circular(28),
                ),
                child: ListView(
                  padding: const EdgeInsets.fromLTRB(16, 18, 16, 28),
                  children: [
                    _buildStatusBanner(supported),
                    const SizedBox(height: 14),
                    Row(
                      children: [
                        Expanded(
                          child: ElevatedButton.icon(
                            onPressed: _isRunning
                                ? null
                                : () => _pickAndRun(ImageSource.gallery),
                            icon: const Icon(Icons.photo_library_outlined, size: 18),
                            label: const Text('Gallery'),
                          ),
                        ),
                        const SizedBox(width: 10),
                        Expanded(
                          child: OutlinedButton.icon(
                            onPressed: _isRunning
                                ? null
                                : () => _pickAndRun(ImageSource.camera),
                            icon: const Icon(Icons.camera_alt_outlined, size: 18),
                            label: const Text('Camera'),
                            style: OutlinedButton.styleFrom(
                              padding: const EdgeInsets.symmetric(vertical: 14),
                            ),
                          ),
                        ),
                      ],
                    ),
                    if (_imageBytes != null) ...[
                      const SizedBox(height: 14),
                      _buildImagePreview(),
                    ],
                    if (_isRunning) ...[
                      const SizedBox(height: 24),
                      const Center(child: CircularProgressIndicator()),
                      const SizedBox(height: 10),
                      const Center(
                        child: Text(
                          'Running on-device ML Kit Latin recognizer…',
                          style: TextStyle(
                            fontSize: 12,
                            color: AppColors.textSecondary,
                          ),
                        ),
                      ),
                    ],
                    if (_error != null) ...[
                      const SizedBox(height: 14),
                      Container(
                        padding: const EdgeInsets.all(14),
                        decoration: BoxDecoration(
                          color: Colors.red.shade50,
                          borderRadius: BorderRadius.circular(14),
                          border: Border.all(color: Colors.red.shade200),
                        ),
                        child: Text(
                          _error!,
                          style: TextStyle(
                            color: Colors.red.shade800,
                            fontSize: 13,
                            fontWeight: FontWeight.w600,
                          ),
                        ),
                      ),
                    ],
                    if (_result != null) ...[
                      const SizedBox(height: 16),
                      _buildSummaryCard(_result!),
                      const SizedBox(height: 14),
                      _buildCombinedTextCard(_result!),
                      const SizedBox(height: 14),
                      _buildBlocksCard(_result!),
                    ],
                  ],
                ),
              ),
            ),
          ),
        ],
      ),
    );
  }

  Widget _buildStatusBanner(bool supported) {
    final bgColor = supported
        ? AppColors.emerald.withValues(alpha: 0.1)
        : AppColors.amber.withValues(alpha: 0.12);
    final fgColor = supported ? AppColors.emeraldDark : AppColors.amberDark;

    return Container(
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: bgColor,
        borderRadius: BorderRadius.circular(14),
        border: Border.all(color: fgColor.withValues(alpha: 0.3)),
      ),
      child: Row(
        children: [
          Icon(
            supported ? Icons.offline_bolt_outlined : Icons.info_outline_rounded,
            color: fgColor,
            size: 20,
          ),
          const SizedBox(width: 10),
          Expanded(
            child: Text(
              supported
                  ? 'On-device ML Kit (Latin script) ready. Works offline; English text and timings supported (Tamil script is not supported by Latin ML Kit).'
                  : 'ML Kit OCR runs on Android/iOS devices only. On Web/Desktop this screen verifies graceful platform fallback.',
              style: TextStyle(
                fontSize: 12,
                color: fgColor,
                fontWeight: FontWeight.w600,
              ),
            ),
          ),
        ],
      ),
    );
  }

  Widget _buildImagePreview() {
    return Container(
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: Colors.white,
        borderRadius: BorderRadius.circular(16),
        border: Border.all(color: const Color(0xFFE2E8F0)),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(
            _imageName ?? 'Selected Image',
            style: const TextStyle(
              fontWeight: FontWeight.w700,
              fontSize: 13,
              color: AppColors.textPrimary,
            ),
          ),
          const SizedBox(height: 4),
          Text(
            '${(_imageBytes!.length / 1024).toStringAsFixed(1)} KB',
            style: const TextStyle(
              fontSize: 11,
              color: AppColors.textSecondary,
            ),
          ),
          const SizedBox(height: 10),
          ClipRRect(
            borderRadius: BorderRadius.circular(10),
            child: Image.memory(
              _imageBytes!,
              height: 180,
              width: double.infinity,
              fit: BoxFit.contain,
            ),
          ),
        ],
      ),
    );
  }

  Widget _buildSummaryCard(OcrRecognitionResult result) {
    return Container(
      padding: const EdgeInsets.all(14),
      decoration: BoxDecoration(
        color: Colors.white,
        borderRadius: BorderRadius.circular(16),
        border: Border.all(color: const Color(0xFFE2E8F0)),
      ),
      child: Row(
        mainAxisAlignment: MainAxisAlignment.spaceAround,
        children: [
          _MetricItem(label: 'Blocks', value: '${result.blocks.length}'),
          _MetricItem(label: 'Lines', value: '${result.totalLineCount}'),
          _MetricItem(label: 'Elements', value: '${result.totalElementCount}'),
          _MetricItem(label: 'Time', value: '${result.processingTimeMs} ms'),
        ],
      ),
    );
  }

  Widget _buildCombinedTextCard(OcrRecognitionResult result) {
    return Container(
      padding: const EdgeInsets.all(14),
      decoration: BoxDecoration(
        color: Colors.white,
        borderRadius: BorderRadius.circular(16),
        border: Border.all(color: const Color(0xFFE2E8F0)),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          const Text(
            'Combined Recognized Text',
            style: TextStyle(
              fontWeight: FontWeight.w700,
              fontSize: 13,
              color: AppColors.textPrimary,
            ),
          ),
          const SizedBox(height: 8),
          SelectableText(
            result.isEmpty
                ? '(No readable Latin text detected in image)'
                : result.fullText,
            style: const TextStyle(
              fontSize: 12,
              height: 1.4,
              color: AppColors.textPrimary,
            ),
          ),
        ],
      ),
    );
  }

  Widget _buildBlocksCard(OcrRecognitionResult result) {
    return Container(
      padding: const EdgeInsets.all(14),
      decoration: BoxDecoration(
        color: Colors.white,
        borderRadius: BorderRadius.circular(16),
        border: Border.all(color: const Color(0xFFE2E8F0)),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          const Text(
            'Blocks, Lines & Bounding Boxes',
            style: TextStyle(
              fontWeight: FontWeight.w700,
              fontSize: 13,
              color: AppColors.textPrimary,
            ),
          ),
          const SizedBox(height: 10),
          if (result.blocks.isEmpty)
            const Text(
              'No blocks returned.',
              style: TextStyle(fontSize: 12, color: AppColors.textSecondary),
            )
          else
            for (var bIdx = 0; bIdx < result.blocks.length; bIdx++) ...[
              Container(
                margin: const EdgeInsets.only(bottom: 10),
                padding: const EdgeInsets.all(10),
                decoration: BoxDecoration(
                  color: AppColors.surface,
                  borderRadius: BorderRadius.circular(10),
                  border: Border.all(color: const Color(0xFFE2E8F0)),
                ),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      'Block ${bIdx + 1} • Box ${result.blocks[bIdx].boundingBox}',
                      style: const TextStyle(
                        fontSize: 11,
                        fontWeight: FontWeight.w700,
                        color: AppColors.navy,
                      ),
                    ),
                    const SizedBox(height: 6),
                    for (var lIdx = 0;
                        lIdx < result.blocks[bIdx].lines.length;
                        lIdx++)
                      Padding(
                        padding: const EdgeInsets.only(bottom: 6),
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            Text(
                              'Line ${lIdx + 1}: ${result.blocks[bIdx].lines[lIdx].text}',
                              style: const TextStyle(
                                fontSize: 12,
                                fontWeight: FontWeight.w600,
                                color: AppColors.textPrimary,
                              ),
                            ),
                            Text(
                              'Rect: ${result.blocks[bIdx].lines[lIdx].boundingBox}'
                              '${result.blocks[bIdx].lines[lIdx].confidence != null ? ' • conf=${result.blocks[bIdx].lines[lIdx].confidence!.toStringAsFixed(2)}' : ''}'
                              '${result.blocks[bIdx].lines[lIdx].angle != null ? ' • angle=${result.blocks[bIdx].lines[lIdx].angle!.toStringAsFixed(1)}°' : ''}',
                              style: const TextStyle(
                                fontSize: 10,
                                color: AppColors.textSecondary,
                              ),
                            ),
                          ],
                        ),
                      ),
                  ],
                ),
              ),
            ],
        ],
      ),
    );
  }
}

class _MetricItem extends StatelessWidget {
  final String label;
  final String value;

  const _MetricItem({required this.label, required this.value});

  @override
  Widget build(BuildContext context) {
    return Column(
      children: [
        Text(
          value,
          style: const TextStyle(
            fontWeight: FontWeight.w800,
            fontSize: 15,
            color: AppColors.navy,
          ),
        ),
        const SizedBox(height: 2),
        Text(
          label,
          style: const TextStyle(
            fontSize: 11,
            color: AppColors.textSecondary,
          ),
        ),
      ],
    );
  }
}
