import 'package:flutter/material.dart';
import '../../main.dart';
import '../../models/bus_route.dart';
import '../../services/api_service.dart';
import '../student/bus_detail_screen.dart';

class FleetManagementScreen extends StatefulWidget {
  final int initialTab; // 0 for Buses, 1 for Routes

  const FleetManagementScreen({super.key, this.initialTab = 0});

  @override
  State<FleetManagementScreen> createState() => _FleetManagementScreenState();
}

class _FleetManagementScreenState extends State<FleetManagementScreen>
    with SingleTickerProviderStateMixin {
  late TabController _tabController;
  List<Map<String, dynamic>> _buses = [];
  List<Map<String, dynamic>> _allRoutes = [];
  bool _isFallbackSchedule = false;
  String? _scheduleStatus;
  String? _scheduleEffectiveDate;
  String? _scheduleTripDirection;
  bool _showAllDbRoutes = false;
  bool _isLoading = false;
  String? _error;
  String _searchQuery = '';
  final TextEditingController _searchCtrl = TextEditingController();

  @override
  void initState() {
    super.initState();
    _tabController = TabController(
      length: 2,
      vsync: this,
      initialIndex: widget.initialTab.clamp(0, 1),
    );
    _tabController.addListener(() {
      if (mounted) setState(() {});
    });
    _loadFleetData();
  }

  @override
  void dispose() {
    _tabController.dispose();
    _searchCtrl.dispose();
    super.dispose();
  }

  static String _extractRouteName(Map<String, dynamic> b) {
    final raw = (b['route_display_name'] ?? b['route_name'] ?? '').toString().trim();
    if (raw.isNotEmpty) return raw;
    final code = (b['bus_code'] ?? '').toString().trim();
    return code.isNotEmpty ? 'Bus $code Route' : 'Route';
  }

  Future<void> _loadFleetData() async {
    setState(() {
      _isLoading = true;
      _error = null;
    });
    try {
      final activeRes = await ApiService.get('/buses');
      final rawBuses = (activeRes['buses'] as List<dynamic>?) ?? [];
      final schedObj = activeRes['schedule'] as Map<String, dynamic>?;
      final isFallback = activeRes['is_fallback'] == true ||
          (schedObj?['is_fallback'] == true);
      final schedStatus =
          (activeRes['schedule_status'] ?? schedObj?['status'])?.toString();
      final effectiveDate =
          (activeRes['effective_date'] ?? schedObj?['effective_date'])
              ?.toString();
      final tripDirection =
          (activeRes['trip_direction'] ?? schedObj?['trip_direction'])
              ?.toString();
      List<dynamic> rawAllRoutes = rawBuses;
      try {
        final allRes = await ApiService.get('/buses?scope=all');
        final fetchedAll = allRes['buses'] as List<dynamic>?;
        if (fetchedAll != null && fetchedAll.isNotEmpty) {
          rawAllRoutes = fetchedAll;
        }
      } catch (_) {
        // Fallback silently to active buses if scope=all isn't available yet
      }
      if (!mounted) return;
      setState(() {
        _buses = rawBuses
            .whereType<Map>()
            .map((e) => Map<String, dynamic>.from(e))
            .toList();
        _allRoutes = rawAllRoutes
            .whereType<Map>()
            .map((e) => Map<String, dynamic>.from(e))
            .toList();
        _isFallbackSchedule = isFallback;
        _scheduleStatus = schedStatus;
        _scheduleEffectiveDate = effectiveDate;
        _scheduleTripDirection = tripDirection;
        _isLoading = false;
      });
    } catch (e) {
      if (!mounted) return;
      String msg = e.toString()
          .replaceAll('Exception: ', '')
          .replaceAll(RegExp(r'ApiException \(\d+\):\s*'), '');
      if (msg.contains('<!DOCTYPE') || msg.contains('<html')) {
        msg = 'Server returned an unexpected response. Please wait a moment and tap Retry.';
      }
      setState(() {
        _error = msg;
        _isLoading = false;
      });
    }
  }

  List<Map<String, dynamic>> _filterItems(List<Map<String, dynamic>> source) {
    if (_searchQuery.trim().isEmpty) return source;
    final q = _searchQuery.trim().toLowerCase();
    return source.where((b) {
      final code = (b['bus_code'] ?? '').toString().toLowerCase();
      final route = _extractRouteName(b).toLowerCase();
      final stops = (b['stops'] as List<dynamic>?) ?? [];
      final hasStop = stops.any((s) {
        final sNameEn = (s['stop_name_en'] ?? s['stop_name'] ?? '').toString().toLowerCase();
        final sNameTa = (s['stop_name_ta'] ?? '').toString().toLowerCase();
        return sNameEn.contains(q) || sNameTa.contains(q);
      });
      return code.contains(q) || route.contains(q) || hasStop;
    }).toList();
  }

  List<Map<String, dynamic>> get _filteredBuses => _filterItems(_buses);

  List<Map<String, dynamic>> get _filteredRoutes =>
      _filterItems(_showAllDbRoutes ? _allRoutes : _buses);

  @override
  Widget build(BuildContext context) {
    final isBusTab = _tabController.index == 0;
    final currentTitle = isBusTab ? 'Bus Fleet Management' : 'Route & Stops Fleet';

    return Scaffold(
      backgroundColor: AppColors.surface,
      appBar: AppBar(
        backgroundColor: AppColors.navy,
        titleTextStyle: AppColors.onNavyTitle,
        iconTheme: AppColors.onNavyIcons,
        systemOverlayStyle: AppColors.onNavyOverlay,
        foregroundColor: Colors.white,
        title: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(
              currentTitle,
              style: const TextStyle(fontWeight: FontWeight.w800, fontSize: 17),
            ),
            Text(
              isBusTab
                  ? '${_filteredBuses.length} Active Fleet Buses'
                  : '${_filteredRoutes.length} Routes with Boarding Points',
              style: const TextStyle(fontSize: 11, color: Colors.white70),
            ),
          ],
        ),
        bottom: TabBar(
          controller: _tabController,
          indicatorColor: AppColors.emerald,
          indicatorWeight: 3,
          labelColor: Colors.white,
          unselectedLabelColor: Colors.white60,
          labelStyle: const TextStyle(fontWeight: FontWeight.w700, fontSize: 13),
          tabs: const [
            Tab(text: 'Bus Fleet', icon: Icon(Icons.directions_bus_rounded, size: 20)),
            Tab(text: 'Routes & Stops', icon: Icon(Icons.alt_route_rounded, size: 20)),
          ],
        ),
        actions: [
          IconButton(
            icon: const Icon(Icons.refresh_rounded),
            tooltip: 'Refresh fleet',
            onPressed: _loadFleetData,
          ),
        ],
      ),
      body: _isLoading
          ? const Center(
              child: CircularProgressIndicator(color: AppColors.emerald),
            )
          : _error != null
              ? Center(
                  child: Padding(
                    padding: const EdgeInsets.all(24),
                    child: Column(
                      mainAxisSize: MainAxisSize.min,
                      children: [
                        const Icon(Icons.error_outline_rounded,
                            size: 48, color: AppColors.amber),
                        const SizedBox(height: 12),
                        Text(_error!,
                            textAlign: TextAlign.center,
                            style: const TextStyle(
                                color: AppColors.textSecondary)),
                        const SizedBox(height: 16),
                        ElevatedButton.icon(
                          onPressed: _loadFleetData,
                          icon: const Icon(Icons.refresh_rounded),
                          label: const Text('Retry'),
                          style: ElevatedButton.styleFrom(
                            backgroundColor: AppColors.navy,
                            foregroundColor: Colors.white,
                          ),
                        ),
                      ],
                    ),
                  ),
                )
              : _buses.isEmpty && _allRoutes.isEmpty
                  ? Center(
                      child: Padding(
                        padding: const EdgeInsets.all(32),
                        child: Column(
                          mainAxisSize: MainAxisSize.min,
                          children: [
                            const Icon(Icons.directions_bus_filled_outlined,
                                size: 52, color: AppColors.textSecondary),
                            const SizedBox(height: 14),
                            const Text(
                              'No published buses found',
                              style: TextStyle(
                                fontWeight: FontWeight.w700,
                                fontSize: 16,
                                color: AppColors.textPrimary,
                              ),
                            ),
                            const SizedBox(height: 6),
                            const Text(
                              'Publish a master schedule or daily schedule to populate the fleet.',
                              textAlign: TextAlign.center,
                              style: TextStyle(
                                fontSize: 12,
                                color: AppColors.textSecondary,
                              ),
                            ),
                          ],
                        ),
                      ),
                    )
                  : TabBarView(
                      controller: _tabController,
                      children: [
                        _buildBusList(),
                        _buildRouteList(),
                      ],
                    ),
    );
  }

  Widget _buildSearchBar(String hint) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 8),
      color: Colors.white,
      child: TextField(
        controller: _searchCtrl,
        onChanged: (val) => setState(() => _searchQuery = val),
        decoration: InputDecoration(
          hintText: hint,
          prefixIcon: const Icon(Icons.search_rounded, size: 20),
          suffixIcon: _searchQuery.isNotEmpty
              ? IconButton(
                  icon: const Icon(Icons.clear_rounded, size: 18),
                  onPressed: () {
                    _searchCtrl.clear();
                    setState(() => _searchQuery = '');
                  },
                )
              : null,
          filled: true,
          fillColor: const Color(0xFFF1F5F9),
          contentPadding: const EdgeInsets.symmetric(vertical: 0, horizontal: 16),
          border: OutlineInputBorder(
            borderRadius: BorderRadius.circular(12),
            borderSide: BorderSide.none,
          ),
        ),
      ),
    );
  }

  Widget _buildScheduleStatusBanner() {
    if (_scheduleStatus == null && (_scheduleEffectiveDate ?? '').isEmpty) {
      return const SizedBox.shrink();
    }
    final statusLabel = (_scheduleStatus ?? 'published').toUpperCase();
    final dateLabel = (_scheduleEffectiveDate ?? '').isNotEmpty
        ? 'Effective $_scheduleEffectiveDate'
        : 'Date N/A';
    final tripLabel = (_scheduleTripDirection ?? '').isNotEmpty
        ? ' · ${_scheduleTripDirection!.toUpperCase()}'
        : '';
    final text = _isFallbackSchedule
        ? 'Fallback schedule ($statusLabel · $dateLabel$tripLabel) — active time slot has no routes'
        : 'Active schedule ($statusLabel · $dateLabel$tripLabel)';

    return Container(
      width: double.infinity,
      padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 8),
      color: _isFallbackSchedule
          ? const Color(0xFFFEF3C7)
          : const Color(0xFFECFDF5),
      child: Row(
        children: [
          Icon(
            _isFallbackSchedule
                ? Icons.info_outline_rounded
                : Icons.verified_outlined,
            size: 16,
            color: _isFallbackSchedule
                ? const Color(0xFF92400E)
                : AppColors.emeraldDark,
          ),
          const SizedBox(width: 8),
          Expanded(
            child: Text(
              text,
              style: TextStyle(
                fontSize: 12,
                fontWeight: FontWeight.w600,
                color: _isFallbackSchedule
                    ? const Color(0xFF92400E)
                    : AppColors.emeraldDark,
              ),
            ),
          ),
        ],
      ),
    );
  }

  Widget _buildBusList() {
    final list = _filteredBuses;
    return Column(
      children: [
        _buildSearchBar('Search by bus number or route...'),
        _buildScheduleStatusBanner(),
        Expanded(
          child: list.isEmpty
              ? const Center(
                  child: Text(
                    'No matching buses found.',
                    style: TextStyle(color: AppColors.textSecondary),
                  ),
                )
              : ListView.builder(
                  padding: const EdgeInsets.all(14),
                  itemCount: list.length,
                  itemBuilder: (context, index) {
                    final b = list[index];
                    final busCode = b['bus_code']?.toString() ?? '—';
                    final routeName = _extractRouteName(b);
                    final stops = (b['stops'] as List<dynamic>?) ?? [];
                    final departure = b['departure_time']?.toString() ?? '';

                    return Container(
                      margin: const EdgeInsets.only(bottom: 10),
                      decoration: BoxDecoration(
                        color: Colors.white,
                        borderRadius: BorderRadius.circular(14),
                        border: Border.all(color: const Color(0xFFE2E8F0)),
                        boxShadow: [
                          BoxShadow(
                            color: Colors.black.withAlpha(8),
                            blurRadius: 6,
                            offset: const Offset(0, 2),
                          ),
                        ],
                      ),
                      child: Material(
                        color: Colors.transparent,
                        borderRadius: BorderRadius.circular(14),
                        child: InkWell(
                          borderRadius: BorderRadius.circular(14),
                          onTap: () {
                            Navigator.push(
                              context,
                              MaterialPageRoute(
                                builder: (_) => BusDetailScreen(
                                  route: BusRoute.fromJson(b),
                                ),
                              ),
                            );
                          },
                          child: Padding(
                            padding: const EdgeInsets.all(14),
                            child: Row(
                              children: [
                                Container(
                                  width: 48,
                                  height: 48,
                                  decoration: BoxDecoration(
                                    color: AppColors.navy.withAlpha(20),
                                    borderRadius: BorderRadius.circular(12),
                                  ),
                                  child: Center(
                                    child: Text(
                                      busCode,
                                      style: const TextStyle(
                                        fontSize: 16,
                                        fontWeight: FontWeight.w900,
                                        color: AppColors.navy,
                                      ),
                                    ),
                                  ),
                                ),
                                const SizedBox(width: 14),
                                Expanded(
                                  child: Column(
                                    crossAxisAlignment:
                                        CrossAxisAlignment.start,
                                    children: [
                                      Text(
                                        routeName,
                                        style: const TextStyle(
                                          fontWeight: FontWeight.w700,
                                          fontSize: 14,
                                          color: AppColors.textPrimary,
                                        ),
                                      ),
                                      const SizedBox(height: 3),
                                      Text(
                                        '${stops.length} stops · Departs: ${departure.isNotEmpty ? departure : 'N/A'}',
                                        style: const TextStyle(
                                          fontSize: 12,
                                          color: AppColors.textSecondary,
                                        ),
                                      ),
                                    ],
                                  ),
                                ),
                                const Icon(Icons.arrow_forward_ios_rounded,
                                    size: 14, color: AppColors.textSecondary),
                              ],
                            ),
                          ),
                        ),
                      ),
                    );
                  },
                ),
        ),
      ],
    );
  }

  Widget _buildRouteList() {
    final list = _filteredRoutes;
    return Column(
      children: [
        _buildSearchBar('Search route or boarding stop...'),
        if (!_showAllDbRoutes) _buildScheduleStatusBanner(),
        if (_allRoutes.length > _buses.length)
          Container(
            width: double.infinity,
            color: Colors.white,
            padding: const EdgeInsets.fromLTRB(14, 0, 14, 8),
            child: Wrap(
              spacing: 8,
              children: [
                ChoiceChip(
                  label: Text('Active Fleet (${_buses.length})'),
                  selected: !_showAllDbRoutes,
                  onSelected: (_) => setState(() => _showAllDbRoutes = false),
                ),
                ChoiceChip(
                  label: Text('All Schedule Routes (${_allRoutes.length})'),
                  selected: _showAllDbRoutes,
                  onSelected: (_) => setState(() => _showAllDbRoutes = true),
                ),
              ],
            ),
          ),
        Expanded(
          child: list.isEmpty
              ? const Center(
                  child: Text(
                    'No matching routes or stops found.',
                    style: TextStyle(color: AppColors.textSecondary),
                  ),
                )
              : ListView.builder(
                  padding: const EdgeInsets.all(14),
                  itemCount: list.length,
                  itemBuilder: (context, index) {
                    final b = list[index];
                    final busCode = b['bus_code']?.toString() ?? '—';
                    final routeName = _extractRouteName(b);
                    final stops = (b['stops'] as List<dynamic>?) ?? [];
                    final schedStatus = b['schedule_status']?.toString();

        return Padding(
          padding: const EdgeInsets.only(bottom: 10),
          child: Material(
            color: Colors.white,
            shape: RoundedRectangleBorder(
              borderRadius: BorderRadius.circular(14),
              side: const BorderSide(color: Color(0xFFE2E8F0)),
            ),
            clipBehavior: Clip.antiAlias,
            child: ExpansionTile(
            leading: const Icon(Icons.alt_route_rounded,
                color: AppColors.emerald, size: 24),
            title: Text(
              routeName,
              style: const TextStyle(
                fontWeight: FontWeight.w700,
                fontSize: 14,
                color: AppColors.textPrimary,
              ),
            ),
            subtitle: Text(
              'Bus $busCode · ${stops.length} boarding points'
              '${schedStatus != null && _showAllDbRoutes ? ' · ${schedStatus.toUpperCase()}' : ''}',
              style: const TextStyle(
                fontSize: 12,
                color: AppColors.textSecondary,
              ),
            ),
            children: [
              Padding(
                padding: const EdgeInsets.fromLTRB(16, 0, 16, 12),
                child: Column(
                  children: [
                    const Divider(height: 1),
                    const SizedBox(height: 8),
                    for (int sIdx = 0; sIdx < stops.length; sIdx++) ...[
                      Padding(
                        padding: const EdgeInsets.symmetric(vertical: 4),
                        child: Row(
                          children: [
                            Container(
                              width: 20,
                              height: 20,
                              decoration: BoxDecoration(
                                color: AppColors.navy.withAlpha(20),
                                shape: BoxShape.circle,
                              ),
                              child: Center(
                                child: Text(
                                  '${sIdx + 1}',
                                  style: const TextStyle(
                                    fontSize: 10,
                                    fontWeight: FontWeight.w700,
                                    color: AppColors.navy,
                                  ),
                                ),
                              ),
                            ),
                            const SizedBox(width: 10),
                            Expanded(
                              child: Text(
                                stops[sIdx]['stop_name_en']?.toString() ??
                                    stops[sIdx]['stop_name']?.toString() ??
                                    'Stop',
                                style: const TextStyle(
                                  fontSize: 12,
                                  fontWeight: FontWeight.w600,
                                  color: AppColors.textPrimary,
                                ),
                              ),
                            ),
                            Text(
                              (stops[sIdx]['estimated_arrival_time'] ??
                                      stops[sIdx]['arrival_time'] ??
                                      '')
                                  .toString(),
                              style: const TextStyle(
                                fontSize: 11,
                                fontWeight: FontWeight.w600,
                                color: AppColors.emerald,
                              ),
                            ),
                          ],
                        ),
                      ),
                    ],
                  ],
                ),
              ),
            ],
          ),
          ),
        );
      },
    ),
        ),
      ],
    );
  }
}
