import 'package:camera/camera.dart';
import 'package:flutter/material.dart';

enum FrameShape { card, passport, oval, none }

/// A camera preview filling its box, with a dimmed mask around a card or face-oval cut-out.
/// The parent reads [CameraPaneState.controller] to take pictures.
class CameraPane extends StatefulWidget {
  const CameraPane({super.key, required this.lens, required this.preset, required this.shape, this.ringColor, this.overlay});

  final CameraLensDirection lens;
  final ResolutionPreset preset;
  final FrameShape shape;
  final Color? ringColor;
  final Widget? overlay;

  @override
  State<CameraPane> createState() => CameraPaneState();
}

class CameraPaneState extends State<CameraPane> with WidgetsBindingObserver {
  CameraController? controller;
  String? problem;

  bool get ready => controller?.value.isInitialized ?? false;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    _open();
  }

  Future<void> _open() async {
    try {
      final cameras = await availableCameras();
      if (cameras.isEmpty) throw CameraException('none', 'No camera');
      final camera = cameras.firstWhere((item) => item.lensDirection == widget.lens, orElse: () => cameras.first);
      final next = CameraController(camera, widget.preset, enableAudio: false, imageFormatGroup: ImageFormatGroup.jpeg);
      await next.initialize();
      try {
        await next.setFlashMode(FlashMode.off);
      } on CameraException {
        // Not every camera has a flash.
      }
      if (!mounted) {
        await next.dispose();
        return;
      }
      setState(() {
        controller = next;
        problem = null;
      });
    } on CameraException catch (error) {
      if (mounted) {
        setState(() => problem = error.code == 'CameraAccessDenied' || error.code == 'CameraAccessDeniedWithoutPrompt'
            ? 'Camera access is off. Allow it in Settings, or upload a photo.'
            : 'No camera here. Upload a photo instead.');
      }
    }
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.inactive || state == AppLifecycleState.paused) {
      final old = controller;
      if (mounted) setState(() => controller = null);
      old?.dispose();
    } else if (state == AppLifecycleState.resumed && controller == null) {
      _open();
    }
  }

  /// A JPEG of the current view, or null when the camera is not ready.
  Future<List<int>?> capture() async {
    final current = controller;
    if (current == null || !current.value.isInitialized || current.value.isTakingPicture) return null;
    final file = await current.takePicture();
    return file.readAsBytes();
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    controller?.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final current = controller;
    return ClipRRect(
      borderRadius: BorderRadius.circular(24),
      child: ColoredBox(
        color: Colors.black,
        child: Stack(fit: StackFit.expand, children: [
          if (current != null && current.value.isInitialized)
            FittedBox(
              fit: BoxFit.cover,
              child: SizedBox(
                // The sensor reports a landscape size; the phone is held upright.
                width: current.value.previewSize!.height,
                height: current.value.previewSize!.width,
                child: CameraPreview(current),
              ),
            )
          else
            Center(
              child: problem == null
                  ? const CircularProgressIndicator(color: Colors.white)
                  : Padding(
                      padding: const EdgeInsets.all(24),
                      child: Text(problem!, textAlign: TextAlign.center, style: const TextStyle(color: Colors.white70)),
                    ),
            ),
          if (widget.shape != FrameShape.none) CustomPaint(painter: _MaskPainter(widget.shape, widget.ringColor ?? Colors.white)),
          if (widget.overlay != null) widget.overlay!,
        ]),
      ),
    );
  }
}

class _MaskPainter extends CustomPainter {
  _MaskPainter(this.shape, this.ring);
  final FrameShape shape;
  final Color ring;

  Rect hole(Size size) {
    if (shape == FrameShape.oval) {
      final width = size.width * .68, height = width * 1.3;
      return Rect.fromCenter(center: Offset(size.width / 2, size.height * .45), width: width, height: height);
    }
    final ratio = shape == FrameShape.passport ? 1.42 : 1.586;
    final width = size.width * .88;
    return Rect.fromCenter(center: Offset(size.width / 2, size.height / 2), width: width, height: width / ratio);
  }

  @override
  void paint(Canvas canvas, Size size) {
    final rect = hole(size);
    final cut = shape == FrameShape.oval
        ? (Path()..addOval(rect))
        : (Path()..addRRect(RRect.fromRectAndRadius(rect, const Radius.circular(16))));
    final mask = Path.combine(PathOperation.difference, Path()..addRect(Offset.zero & size), cut);
    canvas.drawPath(mask, Paint()..color = Colors.black.withValues(alpha: .55));
    canvas.drawPath(cut, Paint()
      ..color = ring
      ..style = PaintingStyle.stroke
      ..strokeWidth = 3);
  }

  @override
  bool shouldRepaint(_MaskPainter old) => old.shape != shape || old.ring != ring;
}
