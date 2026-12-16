import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import 'app_state.dart';
import 'screens/home_screen.dart';
import 'screens/login_screen.dart';
import 'theme.dart';

void main() {
  WidgetsFlutterBinding.ensureInitialized();
  SystemChrome.setPreferredOrientations([DeviceOrientation.portraitUp]);
  runApp(KycSimulatorApp(state: AppState()..restore()));
}

/// KYC Simulator: a partner developer signs in with their portal account and runs real sandbox
/// verifications from a phone (document, selfie, liveness), the way their own app would.
class KycSimulatorApp extends StatelessWidget {
  const KycSimulatorApp({super.key, required this.state});
  final AppState state;

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      title: 'KYC Simulator',
      debugShowCheckedModeBanner: false,
      theme: buildTheme(Brightness.light),
      darkTheme: buildTheme(Brightness.dark),
      home: ListenableBuilder(
        listenable: state,
        builder: (context, _) {
          if (state.restoring) return const Scaffold(body: Center(child: CircularProgressIndicator()));
          return state.signedIn ? HomeScreen(state: state) : LoginScreen(state: state);
        },
      ),
    );
  }
}
