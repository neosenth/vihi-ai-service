import sys
import types as py_types

google_stub = py_types.ModuleType("google")
genai_stub = py_types.ModuleType("google.genai")
errors_stub = py_types.ModuleType("google.genai.errors")
types_stub = py_types.ModuleType("google.genai.types")
errors_stub.APIError = Exception
genai_stub.Client = object
genai_stub.errors = errors_stub
genai_stub.types = types_stub
google_stub.genai = genai_stub
sys.modules.setdefault("google", google_stub)
sys.modules["google.genai"] = genai_stub
sys.modules["google.genai.errors"] = errors_stub
sys.modules["google.genai.types"] = types_stub

from app.gemini_analyzer import _build_selfie_liveness_prompt


def test_selfie_liveness_prompt_includes_native_adaptive_capture_context() -> None:
    prompt = _build_selfie_liveness_prompt(
        12.9716,
        77.5946,
        {
            "liveness_mode": "passive_mlkit",
            "capture_profile_version": "selfie-native-adaptive-v1",
            "ml_kit_telemetry": {
                "capture_mode": "precheck_only_backend_validation",
                "capture_quality_profile": "480p_15fps_analysis_320p_6fps",
                "fallback_reason": "Parallel ML Kit analysis is not supported on this device.",
                "precheck": {"sample_count": 4},
                "recording": {"sample_count": 0},
            },
        },
    )

    assert "selfie-native-adaptive-v1" in prompt
    assert "precheck_only_backend_validation" in prompt
    assert "480p_15fps_analysis_320p_6fps" in prompt
    assert "validate the full uploaded video yourself" in prompt
    assert "no guided head-turn sequence" in prompt
