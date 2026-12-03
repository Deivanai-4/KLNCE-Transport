import 'dart:async';
import 'package:flutter/foundation.dart';
import 'package:http/http.dart' as http;

import '../models/user.dart';
import 'api_service.dart';
import 'notification_service.dart';

class AuthService extends ChangeNotifier {
  User? _currentUser;
  bool _isLoading = false;
  String? _errorMessage;

  // Monotonically increasing epoch counter to discard late responses from timed-out requests
  int _sessionEpoch = 0;
  // Deduplicates in-flight auto-login requests
  Future<bool>? _inFlightAutoLogin;

  User? get currentUser => _currentUser;
  bool get isLoading => _isLoading;
  String? get errorMessage => _errorMessage;
  bool get isLoggedIn => _currentUser != null;
  bool get isAdmin => _currentUser?.isAdmin ?? false;
  bool get isDriver => _currentUser?.isDriver ?? false;

  /// Attempt to restore a saved session using the stored JWT token.
  /// Deduplicates concurrent requests and enforces a strict caller timeout.
  Future<bool> tryAutoLogin({
    Duration timeout = const Duration(milliseconds: 4500),
  }) async {
    // If there is no saved token, nothing to restore.
    final token = ApiService.savedToken;
    if (token == null || token.isEmpty) return false;

    // Deduplicate concurrent calls to avoid duplicate network requests
    if (_inFlightAutoLogin != null) {
      return _inFlightAutoLogin!;
    }

    final requestEpoch = ++_sessionEpoch;
    _inFlightAutoLogin = _performAutoLogin(requestEpoch, token, timeout);

    try {
      return await _inFlightAutoLogin!;
    } finally {
      _inFlightAutoLogin = null;
    }
  }

  Future<bool> _performAutoLogin(
    int epoch,
    String tokenAtStart,
    Duration timeout,
  ) async {
    try {
      final response = await ApiService.get(
        '/auth/me',
        timeout: timeout,
      ).timeout(timeout);

      // Guard: Discard late response if session epoch changed or token was replaced
      if (epoch != _sessionEpoch || ApiService.savedToken != tokenAtStart) {
        debugPrint('[AuthService] Stale auto-login response discarded.');
        return false;
      }

      final userJson = response['user'];
      if (userJson is! Map<String, dynamic>) return false;

      _currentUser = User.fromJson(userJson);
      // Non-blocking device token registration
      NotificationService.registerDeviceToken();
      notifyListeners();
      return true;
    } on TimeoutException {
      debugPrint('[AuthService] Auto-login timed out ($timeout). Preserving saved token.');
      if (_sessionEpoch == epoch) {
        _sessionEpoch++;
      }
      return false;
    } on ApiException catch (error) {
      // Clear token only if server explicitly rejected authentication (expired / invalid: 401 or 403)
      if (error.statusCode == 401 || error.statusCode == 403) {
        debugPrint('[AuthService] Session explicitly rejected (${error.statusCode}). Clearing invalid token.');
        await _clearInvalidToken();
      } else {
        debugPrint('[AuthService] Auto-login deferred due to server status ${error.statusCode}. Preserving token.');
      }
      return false;
    } catch (error) {
      // Network or cold-start issue during auto-login — do not wipe saved token
      debugPrint('[AuthService] Auto-login deferred (network issue): $error');
      return false;
    }
  }

  /// Safely clears an invalid / expired token from memory and SharedPreferences
  /// BEFORE auxiliary notification cleanup, ensuring no requests use the rejected token.
  Future<void> _clearInvalidToken() async {
    _sessionEpoch++;
    await ApiService.clearToken();
    _currentUser = null;
    notifyListeners();
  }

  /// Log in with email and password against the backend.
  Future<bool> login(String email, String password) async {
    _sessionEpoch++;
    _isLoading = true;
    _errorMessage = null;
    notifyListeners();

    try {
      final response = await ApiService.postLogin(
        email: email.trim(),
        password: password,
      );

      final token = response['token'] as String?;
      final userJson = response['user'];

      if (token == null || token.isEmpty) {
        _errorMessage = 'Server did not return a session token.';
        return false;
      }
      if (userJson is! Map<String, dynamic>) {
        _errorMessage = 'Server returned an invalid user profile.';
        return false;
      }

      await ApiService.saveToken(token);
      _currentUser = User.fromJson(userJson);
      NotificationService.registerDeviceToken();
      return true;
    } on ApiException catch (error) {
      // Dedicated messages based on HTTP status code
      _errorMessage = error.message;
    } on http.ClientException catch (e) {
      debugPrint('[AuthService] HTTP ClientException: $e');
      _errorMessage =
          'Unable to reach the transport server. It may be starting up. Please tap Sign In again in a few moments.';
    } catch (error) {
      debugPrint('Unexpected login error: $error');
      _errorMessage =
          'Unable to sign in. Please verify your connection and try again.';
    } finally {
      _isLoading = false;
      notifyListeners();
    }

    return _currentUser != null;
  }

  Future<void> logout() async {
    _sessionEpoch++;
    // Clear invalid / active token from memory and SharedPreferences first
    await ApiService.clearToken();
    _currentUser = null;
    notifyListeners();

    // Auxiliary notification cleanup: with ApiService.savedToken cleared,
    // clearDeviceToken will not attempt to fire authenticated requests.
    try {
      await NotificationService.clearDeviceToken();
    } catch (e) {
      debugPrint('[AuthService] Auxiliary notification cleanup error: $e');
    }
  }
}
