import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import 'app_state.dart';
import 'screens/home_screen.dart';
import 'screens/connect_screen.dart';
import 'sdk/sdk_style.dart';

void main() {
  WidgetsFlutterBinding.ensureInitialized();
  SystemChrome.setPreferredOrientations([DeviceOrientation.portraitUp]);
  runApp(KycSimulatorApp(state: AppState()..restore()));
}

/// KYC Simulator: an approved partner connects a SANDBOX key and runs real verifications from a
/// phone (document, selfie, liveness), the way their own app and backend would.
class KycSimulatorApp extends StatelessWidget {
  const KycSimulatorApp({super.key, required this.state});
  final AppState state;

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      title: 'KYC Simulator',
      debugShowCheckedModeBanner: false,
      // One white "liquid glass" look across the app, on a soft gradient behind every screen.
      theme: sdkTheme(),
      themeMode: ThemeMode.light,
      builder: (context, child) => GlassBackground(child: child ?? const SizedBox()),
      home: ListenableBuilder(
        listenable: state,
        builder: (context, _) {
          if (state.restoring) return const Scaffold(body: Center(child: CircularProgressIndicator()));
          return state.connected ? HomeScreen(state: state) : ConnectScreen(state: state);
        },
      ),
    );
  }
}
