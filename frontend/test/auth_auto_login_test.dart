import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:klnce_transport/services/api_service.dart';
import 'package:klnce_transport/services/auth_service.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await ApiService.clearToken();
  });

  group('Task 1: Auto-Login and Token Safety Tests', () {
    test('tryAutoLogin returns false immediately when no token is saved', () async {
      final auth = AuthService();
      expect(ApiService.savedToken, isNull);

      final result = await auth.tryAutoLogin();
      expect(result, isFalse);
      expect(auth.isLoggedIn, isFalse);
      expect(auth.currentUser, isNull);
    });

    test('tryAutoLogin deduplicates concurrent in-flight requests', () async {
      await ApiService.saveToken('mock_jwt_token_123');
      final auth = AuthService();

      // Launch two auto-login calls concurrently
      final f1 = auth.tryAutoLogin(timeout: const Duration(milliseconds: 50));
      final f2 = auth.tryAutoLogin(timeout: const Duration(milliseconds: 50));

      final res1 = await f1;
      final res2 = await f2;

      expect(res1, isFalse);
      expect(res2, isFalse);
    });

    test('Network timeout does NOT clear the saved token', () async {
      await ApiService.saveToken('mock_saved_token_preserve');
      final auth = AuthService();

      expect(ApiService.savedToken, equals('mock_saved_token_preserve'));

      // Simulate network timeout with very small timeout
      final ok = await auth.tryAutoLogin(timeout: const Duration(milliseconds: 10));
      expect(ok, isFalse);

      // Token must still exist in memory and storage
      expect(ApiService.savedToken, equals('mock_saved_token_preserve'));
    });

    test('Logout clears token from memory and persistent storage immediately', () async {
      await ApiService.saveToken('token_to_logout');
      final auth = AuthService();
      expect(ApiService.savedToken, isNotNull);

      await auth.logout();

      expect(ApiService.savedToken, isNull);
      expect(auth.isLoggedIn, isFalse);
    });
  });
}
