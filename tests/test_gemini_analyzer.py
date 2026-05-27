import asyncio
import sys
import types as py_types

google_stub = py_types.ModuleType("google")
genai_stub = py_types.ModuleType("google.genai")
errors_stub = py_types.ModuleType("google.genai.errors")
types_stub = py_types.ModuleType("google.genai.types")
errors_stub.APIError = Exception


class _Part:
    @staticmethod
    def from_bytes(*, data: bytes, mime_type: str):
        return {"data": data, "mime_type": mime_type}

    @staticmethod
    def from_text(*, text: str):
        return {"text": text}


class _GenerateContentConfig:
    def __init__(self, **kwargs):
        self.kwargs = kwargs


types_stub.Part = _Part
types_stub.GenerateContentConfig = _GenerateContentConfig
genai_stub.Client = object
genai_stub.errors = errors_stub
genai_stub.types = types_stub
google_stub.genai = genai_stub
sys.modules.setdefault("google", google_stub)
sys.modules["google.genai"] = genai_stub
sys.modules["google.genai.errors"] = errors_stub
sys.modules["google.genai.types"] = types_stub

from app.gemini_analyzer import GeminiAnalyzer, _build_selfie_liveness_prompt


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


def test_inline_analysis_uses_inline_part_without_files_api() -> None:
    class _Files:
        def upload(self, **kwargs):  # pragma: no cover - should never be called
            raise AssertionError("Files API should not be used")

    class _Models:
        def __init__(self) -> None:
            self.calls = []

        def generate_content(self, **kwargs):
            self.calls.append(kwargs)
            return py_types.SimpleNamespace(
                text="""
                {
                  "audio_language": {
                    "primary_locale": "en-IN",
                    "confidence": 0.91,
                    "alternatives": [],
                    "speech_present": true,
                    "is_mixed_language": false
                  },
                  "normal_post": {
                    "suggested_description": "A calm evening walk.",
                    "hashtags": ["evening"],
                    "topics": ["lifestyle"],
                    "category": "lifestyle"
                  }
                }
                """
            )

    analyzer = GeminiAnalyzer.__new__(GeminiAnalyzer)
    analyzer._cfg = py_types.SimpleNamespace(gemini=py_types.SimpleNamespace(model="gemini-test"))
    analyzer._client = py_types.SimpleNamespace(files=_Files(), models=_Models())

    result = asyncio.run(
        analyzer.analyze_inline_bytes(
            b"video",
            "preview.mp4",
            "video/mp4",
            job_type="normal_post",
            latitude=None,
            longitude=None,
        )
    )

    assert result["normal_post"]["suggested_description"] == "A calm evening walk."
    call = analyzer._client.models.calls[0]
    assert call["contents"][0] == {"data": b"video", "mime_type": "video/mp4"}
