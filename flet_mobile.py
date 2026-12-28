"""Mobile-safe platform, audio playback, microphone recording, and file helpers for Flet."""

from __future__ import annotations

import base64
import hashlib
import os
import tempfile
import time
import uuid
from typing import Any, Optional, Tuple, Union

import flet as ft
import flet_audio as fta
import flet_audio_recorder as ftar

MAX_MOBILE_UPLOAD_BYTES = 15 * 1024 * 1024
TTS_CACHE_MAX_BYTES = 60 * 1024 * 1024


def is_mobile(page: ft.Page) -> bool:
    return getattr(page, "platform", None) in (ft.PagePlatform.ANDROID, ft.PagePlatform.IOS)


def is_web(page: ft.Page) -> bool:
    return bool(getattr(page, "web", False))


def default_server_url(page: ft.Page) -> str:
    if not is_web(page) and getattr(page, "platform", None) == ft.PagePlatform.ANDROID:
        return "https://recall-web-production-56a64aa5.up.railway.app"
    return "http://127.0.0.1:8000"


def cleanup_temp_file(path: Optional[str]) -> None:
    if not path:
        return
    try:
        if os.path.exists(path):
            os.remove(path)
    except OSError:
        pass


def build_speaker_audio_context() -> fta.AudioContext:
    return fta.AudioContext(
        focus=fta.AudioFocus.DUCK_OTHERS,
        respect_silence=False,
    )


def _audio_ext_for_mime(mime_type: str = "", data: bytes = b"") -> str:
    low = (mime_type or "").lower()
    if "mpeg" in low or "mp3" in low:
        return ".mp3"
    if "opus" in low:
        return ".opus"
    if "aac" in low or "mp4" in low:
        return ".m4a"
    if "flac" in low:
        return ".flac"
    if "wav" in low:
        return ".wav"
    if data.startswith(b"RIFF"):
        return ".wav"
    if data.startswith(b"ID3") or (len(data) >= 2 and data[0] == 0xFF and (data[1] & 0xE0) == 0xE0):
        return ".mp3"
    if data.startswith(b"fLaC"):
        return ".flac"
    if data.startswith(b"OggS"):
        return ".opus"
    return ".wav"


def _mime_for_audio(ext: str = ".wav") -> str:
    return {
        ".mp3": "audio/mpeg",
        ".opus": "audio/opus",
        ".m4a": "audio/aac",
        ".aac": "audio/aac",
        ".flac": "audio/flac",
        ".wav": "audio/wav",
    }.get(ext.lower(), "audio/wav")


def prepare_tts_source(
    audio_bytes: bytes,
    web_mode: bool,
    mime_type: str = "",
) -> Tuple[Union[str, bytes], Optional[str]]:
    ext = _audio_ext_for_mime(mime_type, audio_bytes)
    mime = _mime_for_audio(ext)
    if web_mode:
        b64 = base64.b64encode(audio_bytes).decode("ascii")
        return f"data:{mime};base64,{b64}", None
    fd, temp_path = tempfile.mkstemp(prefix="recall_tts_", suffix=ext)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(audio_bytes)
    except Exception:
        cleanup_temp_file(temp_path)
        raise
    return temp_path, temp_path


def clamp_playback_rate(pace: float) -> float:
    try:
        val = float(pace)
    except (TypeError, ValueError):
        return 1.0
    return max(0.5, min(val, 2.0))


def get_tts_cache_dir() -> str:
    base = os.environ.get("FLET_APP_STORAGE_DATA") or os.path.expanduser("~")
    candidates = [
        os.path.join(base, "recall_tts_cache"),
        os.path.join(tempfile.gettempdir(), "recall_tts_cache"),
    ]
    for path in candidates:
        try:
            os.makedirs(path, exist_ok=True)
            return path
        except OSError:
            continue
    return tempfile.gettempdir()


def tts_cache_key(
    text: str,
    language: str = "en-IN",
    pace: float = 1.0,
    speaker: str = "",
    codec: str = "mp3",
) -> str:
    norm_text = " ".join((text or "").strip().split())
    norm_pace = f"{clamp_playback_rate(pace):.2f}"
    norm_codec = (codec or "mp3").strip().lower()
    raw = f"bulbul:v4-flash|{language}|{speaker}|{norm_pace}|{norm_codec}|{norm_text}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


def get_cached_tts_path(cache_key: str) -> Optional[str]:
    if not cache_key:
        return None
    cache_dir = get_tts_cache_dir()
    for ext in (".mp3", ".wav", ".opus", ".m4a", ".flac"):
        path = os.path.join(cache_dir, f"{cache_key}{ext}")
        try:
            if os.path.isfile(path) and os.path.getsize(path) > 0:
                now = time.time()
                os.utime(path, (now, now))
                return path
        except OSError:
            pass
    return None


def load_cached_tts(cache_key: str) -> Optional[bytes]:
    path = get_cached_tts_path(cache_key)
    if not path:
        return None
    try:
        with open(path, "rb") as fh:
            data = fh.read()
        return data or None
    except OSError:
        return None


def save_cached_tts(
    cache_key: str,
    audio_bytes: bytes,
    max_bytes: int = TTS_CACHE_MAX_BYTES,
    mime_type: str = "",
) -> Optional[str]:
    if not cache_key or not audio_bytes:
        return None
    cache_dir = get_tts_cache_dir()
    ext = _audio_ext_for_mime(mime_type, audio_bytes)
    dest = os.path.join(cache_dir, f"{cache_key}{ext}")
    tmp = f"{dest}.{uuid.uuid4().hex[:6]}.tmp"
    try:
        with open(tmp, "wb") as fh:
            fh.write(audio_bytes)
        os.replace(tmp, dest)
        entries = []
        total = 0
        for name in os.listdir(cache_dir):
            if not name.endswith((".mp3", ".wav", ".opus", ".m4a", ".flac")):
                continue
            full = os.path.join(cache_dir, name)
            try:
                st = os.stat(full)
                entries.append((st.st_mtime, st.st_size, full))
                total += st.st_size
            except OSError:
                continue
        if total > max_bytes:
            entries.sort(key=lambda item: item[0])
            for _mtime, sz, full in entries:
                if total <= max_bytes:
                    break
                if full == dest:
                    continue
                cleanup_temp_file(full)
                total -= sz
        return dest
    except OSError:
        cleanup_temp_file(tmp)
        return None


async def stop_and_release_audio(
    page: ft.Page,
    player: Optional[fta.Audio],
    temp_path: Optional[str],
) -> None:
    if player is not None:
        try:
            await player.pause()
        except Exception:
            pass
        try:
            await player.release()
        except Exception:
            pass
        services = getattr(page, "services", None)
        if services is not None and player in services:
            try:
                services.remove(player)
            except Exception:
                pass
    cleanup_temp_file(temp_path)


async def resolve_best_recorder_config(
    recorder: ftar.AudioRecorder,
    web_mode: bool = False,
) -> Tuple[Optional[str], str, ftar.AudioRecorderConfiguration]:
    wav_ok = False
    try:
        wav_ok = bool(await recorder.is_supported_encoder(ftar.AudioEncoder.WAV))
    except Exception:
        wav_ok = False

    if wav_ok:
        encoder = ftar.AudioEncoder.WAV
        ext = "wav"
    else:
        encoder = ftar.AudioEncoder.AACLC
        ext = "m4a"

    filename = f"recall_mic_{uuid.uuid4().hex[:8]}.{ext}"
    output_path: Optional[str] = None if web_mode else os.path.join(tempfile.gettempdir(), filename)

    config = ftar.AudioRecorderConfiguration(
        encoder=encoder,
        suppress_noise=True,
        cancel_echo=True,
        auto_gain=True,
        channels=1,
        sample_rate=16000,
        bit_rate=64000,
        android_configuration=ftar.AndroidRecorderConfiguration(
            audio_source=ftar.AndroidAudioSource.VOICE_RECOGNITION,
            manage_bluetooth=True,
            mute_audio=False,
        ),
    )
    return output_path, filename, config


def build_fallback_recorder_config(
    web_mode: bool = False,
) -> Tuple[Optional[str], str, ftar.AudioRecorderConfiguration]:
    filename = f"recall_mic_{uuid.uuid4().hex[:8]}.m4a"
    output_path: Optional[str] = None if web_mode else os.path.join(tempfile.gettempdir(), filename)
    config = ftar.AudioRecorderConfiguration(
        encoder=ftar.AudioEncoder.AACLC,
        suppress_noise=False,
        cancel_echo=False,
        auto_gain=False,
        channels=1,
        sample_rate=16000,
        bit_rate=64000,
        android_configuration=ftar.AndroidRecorderConfiguration(
            audio_source=ftar.AndroidAudioSource.DEFAULT_SOURCE,
            manage_bluetooth=False,
            mute_audio=False,
        ),
    )
    return output_path, filename, config


async def cancel_recording_safely(
    recorder: ftar.AudioRecorder,
    temp_path: Optional[str],
) -> None:
    try:
        if await recorder.is_recording():
            await recorder.cancel_recording()
    except Exception:
        pass
    cleanup_temp_file(temp_path)


def read_picked_file_bytes(
    picked_file: Any,
    max_bytes: int = MAX_MOBILE_UPLOAD_BYTES,
) -> Tuple[bytes, str]:
    filename = str(getattr(picked_file, "name", "") or "file")
    path = getattr(picked_file, "path", None)
    size_hint = getattr(picked_file, "size", None)
    if isinstance(size_hint, int) and size_hint > max_bytes:
        raise ValueError(f"File is too large ({size_hint // (1024 * 1024)} MB). Max allowed is {max_bytes // (1024 * 1024)} MB.")

    data: Optional[bytes] = None
    if path and os.path.exists(path):
        file_size = os.path.getsize(path)
        if file_size > max_bytes:
            raise ValueError(f"File is too large ({file_size // (1024 * 1024)} MB). Max allowed is {max_bytes // (1024 * 1024)} MB.")
        with open(path, "rb") as fh:
            data = fh.read()
    else:
        raw = getattr(picked_file, "bytes", None)
        if raw is not None:
            if len(raw) > max_bytes:
                raise ValueError(f"File is too large ({len(raw) // (1024 * 1024)} MB). Max allowed is {max_bytes // (1024 * 1024)} MB.")
            data = bytes(raw)

    if not data:
        raise ValueError("Could not read file bytes from picker.")
    return data, filename
