"""Gemini analysis logic for uploaded post media videos."""

from __future__ import annotations

import asyncio
import json
import logging
import os
from io import BytesIO
from os import PathLike

from google import genai
from google.genai import errors, types

from app.analysis_contract import (
    ANALYSIS_RESPONSE_SCHEMAS,
    JOB_TYPE_GIG_POST,
    JOB_TYPE_NORMAL_POST,
    JOB_TYPE_SELFIE_LIVENESS,
    SUPPORTED_AUDIO_LOCALES,
    validate_analysis_result,
)
from app.config import Config

logger = logging.getLogger(__name__)


class GeminiAnalyzer:
    _POLL_ATTEMPTS: int = 30
    _POLL_INTERVAL: float = 2.0
    _VIDEO_MIME_MAP: dict[str, str] = {
        ".mp4": "video/mp4",
        ".webm": "video/webm",
        ".mov": "video/quicktime",
    }

    def __init__(self, cfg: Config) -> None:
        self._cfg = cfg
        self._client = genai.Client(api_key=cfg.gemini.api_key)

    async def analyze(
        self,
        video_bytes: bytes,
        filename: str,
        *,
        job_type: str,
        latitude: float | None,
        longitude: float | None,
        liveness_context: dict | None = None,
    ) -> dict:
        return await self._analyze_uploadable(
            BytesIO(video_bytes),
            filename,
            job_type=job_type,
            latitude=latitude,
            longitude=longitude,
            liveness_context=liveness_context,
        )

    async def analyze_file(
        self,
        video_path: str | PathLike[str],
        filename: str,
        *,
        job_type: str,
        latitude: float | None,
        longitude: float | None,
        liveness_context: dict | None = None,
    ) -> dict:
        return await self._analyze_uploadable(
            os.fspath(video_path),
            filename,
            job_type=job_type,
            latitude=latitude,
            longitude=longitude,
            liveness_context=liveness_context,
        )

    async def analyze_inline_bytes(
        self,
        video_bytes: bytes,
        filename: str,
        content_type: str,
        *,
        job_type: str,
        latitude: float | None,
        longitude: float | None,
    ) -> dict:
        if job_type not in {JOB_TYPE_NORMAL_POST, JOB_TYPE_GIG_POST}:
            raise ValueError("inline video analysis is only supported for post media jobs")
        if not video_bytes:
            raise ValueError("analysis video is empty")

        prompt = self._build_prompt(job_type, latitude, longitude, None)
        schema = ANALYSIS_RESPONSE_SCHEMAS[job_type]
        mime_type = (content_type or "").strip() or self._mime_from_filename(filename)
        video_part = types.Part.from_bytes(data=video_bytes, mime_type=mime_type)

        logger.debug(
            "Analyzing inline preview video: %s (%s bytes, %s)",
            filename,
            len(video_bytes),
            mime_type,
        )
        try:
            resp = await asyncio.to_thread(
                self._client.models.generate_content,
                model=self._cfg.gemini.model,
                contents=[video_part, types.Part.from_text(text=prompt)],
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_schema=schema,
                ),
            )
        except errors.APIError as exc:
            logger.error(
                "Gemini inline generate_content failed code=%s status=%s message=%s",
                getattr(exc, "code", None),
                getattr(exc, "status", None),
                getattr(exc, "message", str(exc)),
            )
            raise

        return self._parse_json_response(resp.text, job_type)

    async def _analyze_uploadable(
        self,
        uploadable: object,
        filename: str,
        *,
        job_type: str,
        latitude: float | None,
        longitude: float | None,
        liveness_context: dict | None,
    ) -> dict:
        prompt = self._build_prompt(job_type, latitude, longitude, liveness_context)
        schema = ANALYSIS_RESPONSE_SCHEMAS[job_type]
        mime_type = self._mime_from_filename(filename)

        size_hint = _uploadable_size(uploadable)
        logger.debug("Uploading analysis video: %s (%s bytes)", filename, size_hint if size_hint >= 0 else "unknown")
        uploaded = await asyncio.to_thread(
            self._client.files.upload,
            file=uploadable,
            config=types.UploadFileConfig(mime_type=mime_type),
        )

        try:
            current = await self._wait_for_active(uploaded.name)
            try:
                resp = await asyncio.to_thread(
                    self._client.models.generate_content,
                    model=self._cfg.gemini.model,
                    contents=[current, prompt],
                    config=types.GenerateContentConfig(
                        response_mime_type="application/json",
                        response_schema=schema,
                    ),
                )
            except errors.APIError as exc:
                logger.error(
                    "Gemini generate_content failed code=%s status=%s message=%s",
                    getattr(exc, "code", None),
                    getattr(exc, "status", None),
                    getattr(exc, "message", str(exc)),
                )
                raise

            return self._parse_json_response(resp.text, job_type)
        finally:
            await self._delete_remote_file(uploaded.name)

    async def _wait_for_active(self, file_name: str) -> object:
        for attempt in range(self._POLL_ATTEMPTS):
            current = await asyncio.to_thread(self._client.files.get, name=file_name)
            state = str(current.state or "").upper()
            if state.endswith("ACTIVE"):
                logger.debug("File %s became ACTIVE after %d poll(s)", file_name, attempt + 1)
                return current
            if "FAILED" in state:
                raise RuntimeError(f"Gemini file {file_name!r} entered FAILED state")
            await asyncio.sleep(self._POLL_INTERVAL)
        raise RuntimeError(
            f"Gemini file {file_name!r} did not become ACTIVE after "
            f"{self._POLL_ATTEMPTS * self._POLL_INTERVAL:.0f}s"
        )

    async def _delete_remote_file(self, file_name: str) -> None:
        try:
            await asyncio.to_thread(self._client.files.delete, name=file_name)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Failed to delete remote Gemini file %s: %s", file_name, exc)

    @staticmethod
    def _mime_from_filename(filename: str) -> str:
        ext = f".{filename.lower().rpartition('.')[2]}"
        return GeminiAnalyzer._VIDEO_MIME_MAP.get(ext, "video/mp4")

    @staticmethod
    def _build_prompt(
        job_type: str,
        latitude: float | None,
        longitude: float | None,
        liveness_context: dict | None,
    ) -> str:
        if job_type == JOB_TYPE_SELFIE_LIVENESS:
            return _build_selfie_liveness_prompt(latitude, longitude, liveness_context or {})
        if job_type == JOB_TYPE_GIG_POST:
            return _build_gig_prompt(latitude, longitude)
        if job_type == JOB_TYPE_NORMAL_POST:
            return _build_normal_post_prompt(latitude, longitude)
        raise ValueError("unsupported job_type")

    @staticmethod
    def _parse_json_response(text: str | None, job_type: str) -> dict:
        text = (text or "").strip()
        if not text:
            raise ValueError("Gemini returned an empty JSON response")
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError as exc:
            logger.error("Gemini returned invalid JSON: %r - %s", text[:200], exc)
            raise ValueError("Gemini returned invalid JSON") from exc
        return validate_analysis_result(parsed, job_type)


def _uploadable_size(uploadable: object) -> int:
    if isinstance(uploadable, (str, os.PathLike)):
        try:
            return os.path.getsize(uploadable)
        except OSError:
            return -1
    if isinstance(uploadable, BytesIO):
        current = uploadable.tell()
        uploadable.seek(0, os.SEEK_END)
        size = uploadable.tell()
        uploadable.seek(current)
        return size
    return -1


def _locale_rules() -> str:
    locales = ", ".join(SUPPORTED_AUDIO_LOCALES)
    return f"""
AUDIO LANGUAGE RULES:
- Analyze the audio at normal 1x speed. Use spoken words as the primary signal.
- audio_language.primary_locale must be one of: {locales}.
- If no speech is present, set primary_locale to "", confidence to 0, speech_present to false, and alternatives to [].
- If speech is present but uncertain, still choose the best supported locale and use a low confidence score.
- alternatives may only contain supported locale codes and must not include primary_locale.
- Mark is_mixed_language true when multiple spoken languages materially appear.
""".strip()


def _location_context(latitude: float | None, longitude: float | None) -> str:
    lat = latitude if latitude is not None else 0.0
    lng = longitude if longitude is not None else 0.0
    return f"Latitude: {lat} | Longitude: {lng}"


def _build_normal_post_prompt(latitude: float | None, longitude: float | None) -> str:
    return f"""
You are an expert AI assistant for VIHI normal video posts.
Your job is to watch the uploaded analysis video and produce a helpful posting draft for a normal social post.

Use both audio and visuals:
- spoken words, tone, intent, and background context
- visible activity, people, place, objects, and scene changes
- on-screen text, signs, captions, products, or landmarks

{_locale_rules()}

LOCATION CONTEXT:
{_location_context(latitude, longitude)}
Use location only as context for understanding local language and scene; do not invent facts.

NORMAL POST WRITING RULES:
- suggested_description should sound like the user could post it directly.
- Keep it natural, concise, and friendly.
- Write suggested_description in the dominant spoken language/script when speech is present.
- If there is no speech, use the dominant on-screen text language; otherwise use the most plausible locale from visual/location context.
- hashtags should be short, relevant, and without '#'.
- topics should be normalized content topics, not hashtags.
- category should be 1-2 concise words.
- Do not create a service/gig request. This is a normal post, not a hiring post.
- Do not add unsupported claims.

OUTPUT:
Return ONLY valid JSON. No markdown. No explanation. No extra keys.
Return exactly:
{{
  "audio_language": {{
    "primary_locale": "",
    "confidence": 0,
    "alternatives": [],
    "speech_present": false,
    "is_mixed_language": false
  }},
  "normal_post": {{
    "suggested_description": "A concise caption for the post.",
    "hashtags": ["relevant"],
    "topics": ["relevant topic"],
    "category": "lifestyle"
  }}
}}
""".strip()


def _build_gig_prompt(latitude: float | None, longitude: float | None) -> str:
    return f"""
You are an expert AI analyzer for VIHI celebration-booking videos.
Your job is to understand what celebration service requirement the poster is expressing and convert it into a high-quality booking listing draft for makeup and decor services in Bangalore.

Watch the entire video carefully. Use both audio and visuals:
- spoken words, tone, and intent
- visible celebration setting, props, decor elements, and makeup looks
- people involved and who appears to need the service
- on-screen text, captions, signs, or brand names
- event context, scale, urgency, and quality expectations

{_locale_rules()}

LOCATION CONTEXT:
{_location_context(latitude, longitude)}
Use coordinates to reason about local currency, market pricing, service availability, and language context.

GIG POST RULES:
- Infer the actual buyer-side celebration service requirement, not just a broad category.
- title and description must be in the dominant spoken language/script when speech is present.
- If the video is a service offer or portfolio demo, convert it into the most likely buyer-side booking requirement.
- estimated_price must be a fair local market price in whole ISO 4217 currency units.
- category must be exactly one of: makeup, decor.
- gig_type must be exactly one of: onsite, remote, hybrid.
- urgency must be exactly one of: urgent, high_priority, regular.
- hashtags should be relevant and without '#'.
- Do not add unsupported facts.

OUTPUT:
Return ONLY valid JSON. No markdown. No explanation. No extra keys.
Return exactly:
{{
  "audio_language": {{
    "primary_locale": "",
    "confidence": 0,
    "alternatives": [],
    "speech_present": false,
    "is_mixed_language": false
  }},
  "gig_post": {{
    "category": "makeup",
    "title": "Clear buyer-side gig title",
    "description": "A concise description of the service the poster needs.",
    "estimated_price": 1,
    "currency": "INR",
    "hashtags": ["relevant"],
    "gig_type": "onsite",
    "estimated_duration": "1 hour",
    "urgency": "regular"
  }}
}}
""".strip()


def _build_selfie_liveness_prompt(latitude: float | None, longitude: float | None, context: dict) -> str:
    liveness_mode = str(context.get("liveness_mode") or "")
    capture_profile_version = str(context.get("capture_profile_version") or "")
    ml_kit_telemetry = context.get("ml_kit_telemetry") or {}
    capture_mode = str(ml_kit_telemetry.get("capture_mode") or "")
    capture_quality_profile = str(ml_kit_telemetry.get("capture_quality_profile") or "")
    fallback_reason = str(ml_kit_telemetry.get("fallback_reason") or "")
    telemetry_text = json.dumps(ml_kit_telemetry, ensure_ascii=True)[:12000]
    return f"""
You are an internal fraud-prevention video reviewer for VIHI selfie verification.
Your job is to inspect the uploaded front-camera passive selfie video and return a strict JSON assessment.

This is NOT biometric identity verification. Do not identify the person. Do not infer protected attributes, caste, religion, health, wealth, emotion, age, gender, or identity.

CAPTURE PROFILE:
- liveness_mode: {liveness_mode}
- capture_profile_version: {capture_profile_version}
- capture_mode: {capture_mode}
- capture_quality_profile: {capture_quality_profile}
- fallback_reason: {fallback_reason}
- expected capture: native adaptive passive selfie video, no guided head-turn sequence.

LOCATION CONTEXT:
{_location_context(latitude, longitude)}
Use location only as audit context. Do not infer address or identity.

CLIENT ML KIT TELEMETRY:
{telemetry_text}

PASS ONLY IF ALL HARD GATES PASS:
- exactly one visible human face is present for most of the capture
- in parallel_mlkit mode, recording telemetry agrees with the video for timing, face count, framing, blink/motion, and quality summary
- in precheck_only_backend_validation mode, precheck telemetry only proves the initial framing; validate the full uploaded video yourself
- the video shows acceptable framing, stable face tracking, and passive liveness evidence such as a natural blink or small continuous head/face motion
- head/face movement appears continuous and natural, not a static photo or obvious replay
- video is not too dark, too blurry, too short, abruptly cut, or heavily occluded
- there are no obvious spoof signals such as a printed photo, another phone/screen, static image, reflection-based replay, edited media, or multiple faces
- step_confidences can represent passive gates in this order: face_quality, tracking_stability, passive_liveness, telemetry_video_match
- quality_score and final score are high enough for an automated fraud-prevention gate

FAIL IF UNCERTAIN:
- If the video is inconclusive, ambiguous, low-quality, or telemetry disagrees with the video, return result "FAIL".
- There is no manual review result.

SCORING:
- score is your normalized confidence that the video passed passive liveness and is not an obvious spoof.
- quality_score measures lighting, blur, framing, duration, and visibility.
- spoof_suspicion_score is 0 when no spoof signal is visible and 1 when spoofing is obvious.

OUTPUT:
Return ONLY valid JSON. No markdown. No explanation. No extra keys.
Return exactly:
{{
  "result": "PASS",
  "score": 0.0,
  "face_count": 1,
  "liveness_completed": true,
  "observed_sequence": ["face_quality", "tracking_stability", "passive_liveness", "telemetry_video_match"],
  "step_confidences": [0.0, 0.0, 0.0, 0.0],
  "quality_score": 0.0,
  "spoof_suspicion_score": 0.0,
  "spoof_signals": [],
  "failure_code": "",
  "failure_reasons": []
}}

Allowed failure_code values when result is FAIL:
- no_face
- multiple_faces
- passive_liveness_failed
- telemetry_mismatch
- poor_quality
- video_too_short
- suspected_spoof
- inconclusive
""".strip()
