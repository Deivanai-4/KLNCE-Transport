import 'package:flutter/material.dart';
import 'package:flutter/foundation.dart' show kIsWeb;
import 'package:provider/provider.dart';
import 'package:file_picker/file_picker.dart';
import 'package:image_picker/image_picker.dart';
import '../../main.dart';
import '../../services/schedule_service.dart';
import 'mlkit_ocr_test_screen.dart';
import 'ocr_review_screen.dart';

class UploadScheduleScreen extends StatefulWidget {
  const UploadScheduleScreen({super.key});

  @override
  State<UploadScheduleScreen> createState() => _UploadScheduleScreenState();
}

class _UploadScheduleScreenState extends State<UploadScheduleScreen> {
  final _titleCtrl = TextEditingController(
      text: 'College Bus Route Schedule for Staff & Student');
  String _tripDirection = 'incoming';
  String _college = 'both';
  DateTime _effectiveDate = DateTime.now();
  final ImagePicker _imagePicker = ImagePicker();
  String? _selectedFileName;
  String? _selectedFilePath;
  String? _selectedExtension;
  int _selectedFileSize = 0;
  List<int>? _fileBytes;
  bool _isProcessing = false;

  /// Non-null when a recoverable error has occurred (e.g. server cold-start).
  /// Set to null on the next successful attempt.
  String? _inlineError;

  @override
  void dispose() {
    _titleCtrl.dispose();
    super.dispose();
  }

  /// Returns a short, human-readable message from any exception type.
  static String _friendlyError(Object e) {
    final raw = e.toString();
    // Strip dart exception prefixes
    final cleaned = raw
        .replaceAll('ApiException (503): ', '')
        .replaceAll('ApiException (408): ', '')
        .replaceAll('ApiException (', '')
        .replaceAll('Exception: ', '');
    // If the message still contains HTML, replace it entirely
    if (cleaned.contains('<!DOCTYPE') || cleaned.contains('<html')) {
      return 'Server returned an unexpected response. Please wait a moment and tap Retry.';
    }
    // Truncate very long messages
    if (cleaned.length > 160) return '${cleaned.substring(0, 157)}…';
    return cleaned;
  }

  Future<void> _pickFile() async {
    await showModalBottomSheet<void>(
      context: context,
      shape: const RoundedRectangleBorder(
        borderRadius: BorderRadius.vertical(top: Radius.circular(20)),
      ),
      builder: (ctx) => SafeArea(
        child: Padding(
          padding: const EdgeInsets.symmetric(vertical: 12, horizontal: 8),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              const ListTile(
                title: Text(
                  'Select Timetable Source',
                  style: TextStyle(fontWeight: FontWeight.w700, fontSize: 16),
                ),
                dense: true,
              ),
              ListTile(
                leading: const Icon(Icons.camera_alt_outlined,
                    color: AppColors.emerald),
                title: const Text('Take Photo (Camera)'),
                subtitle: const Text('Capture printed bus timetable'),
                onTap: () {
                  Navigator.pop(ctx);
                  _pickFromImagePicker(ImageSource.camera);
                },
              ),
              ListTile(
                leading: const Icon(Icons.photo_library_outlined,
                    color: AppColors.navy),
                title: const Text('Choose Image from Gallery'),
                subtitle: const Text('Select JPG or PNG from photos'),
                onTap: () {
                  Navigator.pop(ctx);
                  _pickFromImagePicker(ImageSource.gallery);
                },
              ),
              ListTile(
                leading: const Icon(Icons.picture_as_pdf_outlined,
                    color: AppColors.amber),
                title: const Text('Browse PDF or Image File'),
                subtitle: const Text('Select JPG, PNG or PDF document'),
                onTap: () {
                  Navigator.pop(ctx);
                  _pickFromFilePicker();
                },
              ),
            ],
          ),
        ),
      ),
    );
  }

  Future<void> _pickFromImagePicker(ImageSource source) async {
    try {
      final XFile? picked = await _imagePicker.pickImage(
        source: source,
        imageQuality: 100,
      );
      if (picked == null) return;
      final bytes = await picked.readAsBytes();
      final name = picked.name;
      final ext = name.contains('.') ? name.split('.').last.toLowerCase() : 'jpg';
      if (!mounted) return;
      setState(() {
        _selectedFileName = name;
        _selectedFilePath = kIsWeb ? '' : picked.path;
        _selectedExtension = ext;
        _selectedFileSize = bytes.length;
        _fileBytes = bytes;
        _inlineError = null;
      });
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _inlineError = _friendlyError(e);
      });
    }
  }

  Future<void> _pickFromFilePicker() async {
    final result = await FilePicker.platform.pickFiles(
      type: FileType.custom,
      allowedExtensions: ['jpg', 'jpeg', 'png', 'pdf'],
      withData: true,
      withReadStream: true,
    );
    if (result != null && result.files.isNotEmpty) {
      final f = result.files.first;
      List<int>? bytes = f.bytes;
      if (bytes == null && f.readStream != null) {
        try {
          bytes = await f.readStream!.expand((chunk) => chunk).toList();
        } catch (_) {}
      }
      if (!mounted) return;
      setState(() {
        _selectedFileName = f.name;
        _selectedFilePath = kIsWeb ? '' : (f.path ?? '');
        _selectedExtension = f.extension?.toLowerCase();
        _selectedFileSize = bytes?.length ?? f.size;
        _fileBytes = bytes;
        _inlineError = null;
      });
    }
  }

  Future<void> _startOcr() async {
    if (_selectedFileName == null) {
      ScaffoldMessenger.of(context).showSnackBar(SnackBar(
        content: const Text('Please select an image or PDF timetable file.'),
        backgroundColor: AppColors.amber,
        behavior: SnackBarBehavior.floating,
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(10)),
        margin: const EdgeInsets.all(16),
      ));
      return;
    }

    setState(() {
      _isProcessing = true;
      _inlineError = null; // clear previous error on retry
    });
    final svc = Provider.of<ScheduleService>(context, listen: false);
    final dateStr =
        '${_effectiveDate.year}-${_effectiveDate.month.toString().padLeft(2, '0')}-${_effectiveDate.day.toString().padLeft(2, '0')}';

    try {
      final bytes = _fileBytes;
      final filePath = kIsWeb ? '' : (_selectedFilePath ?? '');
      final draft = await svc.uploadAndExtractSchedule(
        title: _titleCtrl.text.trim(),
        tripDirection: _tripDirection,
        college: _college,
        effectiveDate: dateStr,
        filePath: filePath,
        fileBytes: bytes,
        fileName: _selectedFileName!,
      );

      if (!mounted) return;
      if (draft != null) {
        Navigator.pushReplacement(
            context,
            MaterialPageRoute(
                builder: (_) => OcrReviewScreen(schedule: draft)));
      } else {
        setState(() {
          _inlineError =
              svc.errorMessage ?? 'Upload failed. Please try again.';
        });
      }
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _inlineError = _friendlyError(e);
      });
    } finally {
      if (mounted) {
        setState(() => _isProcessing = false);
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final hasFile = _selectedFileName != null;
    final isPdf = _selectedExtension == 'pdf';

    return Scaffold(
      backgroundColor: AppColors.navy,
      body: Column(
        children: [
          // ── Dark Header ─────────────────────────────────────
          Container(
            color: AppColors.navy,
            padding: EdgeInsets.fromLTRB(
                16, MediaQuery.of(context).padding.top + 12, 16, 20),
            child: Row(
              children: [
                GestureDetector(
                  onTap: () => Navigator.pop(context),
                  child: Container(
                    width: 38,
                    height: 38,
                    decoration: BoxDecoration(
                      color: Colors.white.withOpacity(0.1),
                      borderRadius: BorderRadius.circular(10),
                    ),
                    child: const Icon(Icons.arrow_back_ios_new_rounded,
                        color: Colors.white, size: 18),
                  ),
                ),
                const SizedBox(width: 12),
                const Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        'Update Timetable',
                        style: TextStyle(
                          color: Colors.white,
                          fontSize: 18,
                          fontWeight: FontWeight.w800,
                        ),
                      ),
                      Text(
                        'Upload transport schedule',
                        style: TextStyle(color: Colors.white54, fontSize: 11),
                      ),
                    ],
                  ),
                ),
                IconButton(
                  tooltip: 'Test ML Kit OCR (Isolated)',
                  onPressed: () => Navigator.push(
                    context,
                    MaterialPageRoute(
                      builder: (_) => const MlKitOcrTestScreen(),
                    ),
                  ),
                  icon: const Icon(
                    Icons.biotech_outlined,
                    color: Colors.white70,
                  ),
                ),
              ],
            ),
          ),

          // ── Light Content ──────────────────────────────────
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
                child: SingleChildScrollView(
                  padding: const EdgeInsets.fromLTRB(16, 20, 16, 32),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.stretch,
                    children: [
                      // Instructions Banner
                      Container(
                        padding: const EdgeInsets.all(14),
                        decoration: BoxDecoration(
                          color: AppColors.emerald.withOpacity(0.08),
                          borderRadius: BorderRadius.circular(14),
                          border: Border.all(
                              color: AppColors.emerald.withOpacity(0.2)),
                        ),
                        child: Row(
                          children: [
                            Container(
                              padding: const EdgeInsets.all(8),
                              decoration: BoxDecoration(
                                color: AppColors.emerald.withOpacity(0.12),
                                borderRadius: BorderRadius.circular(10),
                              ),
                              child: const Icon(Icons.document_scanner_rounded,
                                  color: AppColors.emeraldDark, size: 22),
                            ),
                            const SizedBox(width: 12),
                            const Expanded(
                              child: Column(
                                crossAxisAlignment: CrossAxisAlignment.start,
                                children: [
                                  Text('Automated Schedule Reader',
                                      style: TextStyle(
                                          fontWeight: FontWeight.w700,
                                          color: AppColors.emeraldDark,
                                          fontSize: 13)),
                                  SizedBox(height: 2),
                                  Text(
                                    'Upload official bus timetable (JPG, PNG or PDF). Routes, stops, and timings will be extracted.',
                                    style: TextStyle(
                                        fontSize: 11,
                                        color: AppColors.textSecondary),
                                  ),
                                ],
                              ),
                            ),
                          ],
                        ),
                      ),

                      const SizedBox(height: 18),

                      // File Upload Drop Box
                      GestureDetector(
                        onTap: _isProcessing ? null : _pickFile,
                        child: AnimatedContainer(
                          duration: const Duration(milliseconds: 200),
                          height: 160,
                          decoration: BoxDecoration(
                            color: hasFile
                                ? AppColors.emerald.withOpacity(0.06)
                                : Colors.white,
                            borderRadius: BorderRadius.circular(16),
                            border: Border.all(
                              color: hasFile
                                  ? AppColors.emerald
                                  : const Color(0xFFCBD5E1),
                              width: 2,
                              style: BorderStyle.solid,
                            ),
                          ),
                          child: Column(
                            mainAxisAlignment: MainAxisAlignment.center,
                            children: [
                              Container(
                                width: 54,
                                height: 54,
                                decoration: BoxDecoration(
                                  color: hasFile
                                      ? AppColors.emerald.withOpacity(0.15)
                                      : const Color(0xFFF1F5F9),
                                  shape: BoxShape.circle,
                                ),
                                child: Icon(
                                  hasFile
                                      ? (isPdf
                                          ? Icons.picture_as_pdf_rounded
                                          : Icons.image_rounded)
                                      : Icons.cloud_upload_outlined,
                                  size: 28,
                                  color: hasFile
                                      ? AppColors.emerald
                                      : AppColors.textSecondary,
                                ),
                              ),
                              const SizedBox(height: 12),
                              Text(
                                hasFile
                                    ? _selectedFileName!
                                    : 'Tap to capture or select Timetable',
                                style: TextStyle(
                                  fontWeight: FontWeight.w700,
                                  fontSize: 14,
                                  color: hasFile
                                      ? AppColors.emeraldDark
                                      : AppColors.textPrimary,
                                ),
                                textAlign: TextAlign.center,
                              ),
                              const SizedBox(height: 4),
                              Text(
                                hasFile
                                    ? '${(_selectedFileSize / 1024).toStringAsFixed(1)} KB • Tap to change file'
                                    : 'Camera, Gallery (JPG/PNG), or PDF up to 10 MB',
                                style: const TextStyle(
                                    fontSize: 12,
                                    color: AppColors.textSecondary),
                              ),
                            ],
                          ),
                        ),
                      ),

                      const SizedBox(height: 20),

                      // Metadata Card
                      Container(
                        padding: const EdgeInsets.all(16),
                        decoration: BoxDecoration(
                          color: Colors.white,
                          borderRadius: BorderRadius.circular(16),
                          border: Border.all(color: const Color(0xFFE2E8F0)),
                        ),
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            const Text(
                              'Schedule Details',
                              style: TextStyle(
                                  fontWeight: FontWeight.w700,
                                  fontSize: 14,
                                  color: AppColors.textPrimary),
                            ),
                            const SizedBox(height: 14),
                            TextField(
                              controller: _titleCtrl,
                              style: const TextStyle(fontSize: 14),
                              decoration: const InputDecoration(
                                labelText: 'Schedule Title',
                                prefixIcon: Icon(Icons.title_rounded, size: 20),
                              ),
                            ),
                            const SizedBox(height: 14),
                            Row(
                              children: [
                                Expanded(
                                  child: DropdownButtonFormField<String>(
                                    value: _tripDirection,
                                    decoration: const InputDecoration(
                                      labelText: 'Trip',
                                    ),
                                    items: const [
                                      DropdownMenuItem(
                                          value: 'incoming',
                                          child: Text('Morning Incoming',
                                              style: TextStyle(fontSize: 13))),
                                      DropdownMenuItem(
                                          value: 'outgoing',
                                          child: Text('Evening Outgoing',
                                              style: TextStyle(fontSize: 13))),
                                    ],
                                    onChanged: (v) {
                                      if (v != null) {
                                        setState(() => _tripDirection = v);
                                      }
                                    },
                                  ),
                                ),
                                const SizedBox(width: 12),
                                Expanded(
                                  child: DropdownButtonFormField<String>(
                                    value: _college,
                                    decoration: const InputDecoration(
                                      labelText: 'Campus',
                                    ),
                                    items: const [
                                      DropdownMenuItem(
                                          value: 'both',
                                          child: Text('Both Campuses',
                                              style: TextStyle(fontSize: 13))),
                                      DropdownMenuItem(
                                          value: 'engineering',
                                          child: Text('Engineering',
                                              style: TextStyle(fontSize: 13))),
                                      DropdownMenuItem(
                                          value: 'arts_science',
                                          child: Text('Arts & Science',
                                              style: TextStyle(fontSize: 13))),
                                    ],
                                    onChanged: (v) {
                                      if (v != null) {
                                        setState(() => _college = v);
                                      }
                                    },
                                  ),
                                ),
                              ],
                            ),
                            const SizedBox(height: 14),
                            InkWell(
                              onTap: () async {
                                final picked = await showDatePicker(
                                  context: context,
                                  initialDate: _effectiveDate,
                                  firstDate: DateTime(2025),
                                  lastDate: DateTime(2030),
                                );
                                if (picked != null) {
                                  setState(() => _effectiveDate = picked);
                                }
                              },
                              borderRadius: BorderRadius.circular(12),
                              child: InputDecorator(
                                decoration: const InputDecoration(
                                  labelText: 'Effective Date',
                                  prefixIcon: Icon(Icons.calendar_today_rounded,
                                      size: 18),
                                ),
                                child: Text(
                                  '${_effectiveDate.day}/${_effectiveDate.month}/${_effectiveDate.year}',
                                  style: const TextStyle(fontSize: 14),
                                ),
                              ),
                            ),
                          ],
                        ),
                      ),

                      const SizedBox(height: 24),

                      // Inline error banner (server unreachable / cold-start / etc.)
                      if (_inlineError != null) ...[
                        Container(
                          padding: const EdgeInsets.symmetric(
                              horizontal: 14, vertical: 12),
                          decoration: BoxDecoration(
                            color: Colors.red.shade50,
                            borderRadius: BorderRadius.circular(14),
                            border:
                                Border.all(color: Colors.red.shade200),
                          ),
                          child: Row(
                            crossAxisAlignment: CrossAxisAlignment.start,
                            children: [
                              Icon(Icons.error_outline_rounded,
                                  color: Colors.red.shade600, size: 20),
                              const SizedBox(width: 10),
                              Expanded(
                                child: Column(
                                  crossAxisAlignment:
                                      CrossAxisAlignment.start,
                                  children: [
                                    Text(
                                      _inlineError!,
                                      style: TextStyle(
                                        fontSize: 13,
                                        color: Colors.red.shade800,
                                        fontWeight: FontWeight.w600,
                                      ),
                                    ),
                                    const SizedBox(height: 8),
                                    GestureDetector(
                                      onTap: _isProcessing ? null : _startOcr,
                                      child: Text(
                                        'Tap here to Retry',
                                        style: TextStyle(
                                          fontSize: 13,
                                          fontWeight: FontWeight.w700,
                                          color: Colors.red.shade700,
                                          decoration:
                                              TextDecoration.underline,
                                        ),
                                      ),
                                    ),
                                  ],
                                ),
                              ),
                              GestureDetector(
                                onTap: () =>
                                    setState(() => _inlineError = null),
                                child: Icon(Icons.close_rounded,
                                    size: 18, color: Colors.red.shade400),
                              ),
                            ],
                          ),
                        ),
                        const SizedBox(height: 14),
                      ],

                      // Submit Button
                      SizedBox(
                        height: 52,
                        child: ElevatedButton.icon(
                          onPressed: _isProcessing ? null : _startOcr,
                          icon: _isProcessing
                              ? const SizedBox(
                                  width: 20,
                                  height: 20,
                                  child: CircularProgressIndicator(
                                      strokeWidth: 2.5,
                                      valueColor: AlwaysStoppedAnimation<Color>(
                                          Colors.white)))
                              : const Icon(Icons.document_scanner_rounded,
                                  size: 20),
                          label: Text(
                            _isProcessing
                                ? 'Reading the timetable… this can take a minute'
                                : 'Extract Schedule with OCR',
                            style: const TextStyle(fontSize: 15),
                          ),
                        ),
                      ),
                    ],
                  ),
                ),
              ),
            ),
          ),
        ],
      ),
    );
  }
}
