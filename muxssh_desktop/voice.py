"""OpenAI-compatible BYOK voice transcription & optional tech-term polish."""

from __future__ import annotations

import json
import re
import secrets
from typing import Any
import urllib.error
import urllib.request

VOICE_API_KEY_ACCOUNT = "__voice_api_key__"
MAX_VOICE_BYTES = 20 * 1024 * 1024
MIN_VOICE_BYTES = 64

DEFAULT_VOICE_PROMPT = (
    "SSH, tmux, git, Python, Swift, Docker, ProxyJump, Codex, Claude Code, Linux, macOS, Windows"
)

VOICE_PRESETS: dict[str, dict[str, Any]] = {
    "siliconflow": {
        "id": "siliconflow",
        "label": "SiliconFlow (硅基流动)",
        "base_url": "https://api.siliconflow.cn/v1",
        "model": "FunAudioLLM/SenseVoiceSmall",
        "polish_model": "Qwen/Qwen2.5-7B-Instruct",
        "requires_key": True,
    },
    "openai": {
        "id": "openai",
        "label": "OpenAI",
        "base_url": "https://api.openai.com/v1",
        "model": "gpt-4o-mini-transcribe",
        "polish_model": "gpt-4o-mini",
        "requires_key": True,
    },
    "groq": {
        "id": "groq",
        "label": "Groq (Whisper Turbo)",
        "base_url": "https://api.groq.com/openai/v1",
        "model": "whisper-large-v3-turbo",
        "polish_model": "llama-3.1-8b-instant",
        "requires_key": True,
    },
    "custom": {
        "id": "custom",
        "label": "Custom / Local Whisper",
        "base_url": "http://127.0.0.1:8000/v1",
        "model": "whisper-1",
        "polish_model": "",
        "requires_key": False,
    },
}

_SENSEVOICE_TAG_RE = re.compile(r"<\|[^|>]*\|>")


def strip_stt_tags(text: str) -> str:
    """Strip SenseVoice special tokens such as <|zh|><|NEUTRAL|><|Speech|> and trim."""
    cleaned = _SENSEVOICE_TAG_RE.sub("", text or "")
    return cleaned.strip()


def normalize_base_url(base_url: str) -> str:
    url = (base_url or "").strip().rstrip("/")
    if not (url.startswith("http://") or url.startswith("https://")):
        raise ValueError("Voice API base URL must start with http:// or https://")
    return url


def _sanitize_header_filename(filename: str) -> str:
    name = (filename or "voice.wav").strip().replace("\\", "/").split("/")[-1]
    name = re.sub(r"[^A-Za-z0-9._-]", "_", name)
    return name or "voice.wav"


def build_multipart_form(
    fields: list[tuple[str, str]],
    file_field: tuple[str, str, str, bytes],
) -> tuple[bytes, str]:
    """Build an RFC 7578 multipart/form-data payload using stdlib only."""
    boundary = f"----MuxSSHBoundary{secrets.token_hex(12)}"
    parts: list[bytes] = []
    for name, value in fields:
        parts.append(
            (
                f"--{boundary}\r\n"
                f'Content-Disposition: form-data; name="{name}"\r\n\r\n'
                f"{value}\r\n"
            ).encode("utf-8")
        )

    field_name, filename, content_type, data = file_field
    safe_name = _sanitize_header_filename(filename)
    safe_ct = (content_type or "application/octet-stream").split(";")[0].strip() or "application/octet-stream"
    parts.append(
        (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="{field_name}"; filename="{safe_name}"\r\n'
            f"Content-Type: {safe_ct}\r\n\r\n"
        ).encode("utf-8")
        + data
        + b"\r\n"
    )
    parts.append(f"--{boundary}--\r\n".encode("utf-8"))
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


def _extract_http_error(exc: urllib.error.HTTPError) -> str:
    try:
        raw = exc.read().decode("utf-8", errors="replace").strip()
    except Exception:
        raw = ""
    if raw:
        try:
            payload = json.loads(raw)
            err = payload.get("error")
            if isinstance(err, dict) and err.get("message"):
                return f"HTTP {exc.code}: {err['message']}"
            if isinstance(err, str) and err:
                return f"HTTP {exc.code}: {err}"
            if payload.get("message"):
                return f"HTTP {exc.code}: {payload['message']}"
        except json.JSONDecodeError:
            pass
        return f"HTTP {exc.code}: {raw[:240]}"
    return f"HTTP {exc.code}: {exc.reason}"


def transcribe_audio(
    audio_bytes: bytes,
    filename: str,
    content_type: str,
    *,
    base_url: str,
    model: str,
    api_key: str,
    prompt: str = "",
    timeout: float = 45.0,
) -> str:
    """Send recorded audio to an OpenAI-compatible /audio/transcriptions endpoint."""
    if len(audio_bytes) < MIN_VOICE_BYTES:
        raise ValueError("Recording is too short or empty.")
    if len(audio_bytes) > MAX_VOICE_BYTES:
        raise ValueError("Recording exceeds maximum allowed size (20 MB).")

    endpoint = normalize_base_url(base_url) + "/audio/transcriptions"
    clean_model = (model or "").strip()
    if not clean_model:
        raise ValueError("Voice transcription model is required.")

    def _send(include_prompt: bool) -> str:
        fields = [("model", clean_model)]
        if include_prompt and prompt.strip():
            fields.append(("prompt", prompt.strip()))
        body, multipart_ct = build_multipart_form(
            fields,
            ("file", filename, content_type, audio_bytes),
        )
        headers = {
            "Content-Type": multipart_ct,
            "Accept": "application/json",
            "User-Agent": "MuxSSH-Desktop/1.1.0",
        }
        if api_key.strip():
            headers["Authorization"] = f"Bearer {api_key.strip()}"
        req = urllib.request.Request(endpoint, data=body, headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace").strip()
        try:
            payload = json.loads(raw)
            if isinstance(payload, dict) and "text" in payload:
                return strip_stt_tags(str(payload.get("text") or ""))
        except json.JSONDecodeError:
            pass
        return strip_stt_tags(raw)

    try:
        return _send(include_prompt=bool(prompt.strip()))
    except urllib.error.HTTPError as exc:
        err_msg = _extract_http_error(exc)
        if prompt.strip() and exc.code in (400, 422) and "prompt" in err_msg.lower():
            try:
                return _send(include_prompt=False)
            except urllib.error.HTTPError as retry_exc:
                raise RuntimeError(_extract_http_error(retry_exc)) from retry_exc
        raise RuntimeError(err_msg) from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Network error: {exc.reason}") from exc


def polish_transcript(
    raw_text: str,
    *,
    base_url: str,
    polish_model: str,
    api_key: str,
    hotwords: str = "",
    timeout: float = 20.0,
) -> tuple[str, bool]:
    """Optionally clean filler words & fix developer terms via /chat/completions.

    Falls back gracefully to raw_text if the polish call fails for any reason.
    """
    text = (raw_text or "").strip()
    model = (polish_model or "").strip()
    if not text or not model:
        return text, False

    try:
        endpoint = normalize_base_url(base_url) + "/chat/completions"
        terms = (hotwords or "").strip() or DEFAULT_VOICE_PROMPT
        system_prompt = (
            "You are a concise voice dictation cleaner for software developers. "
            "Remove filler words (e.g., um, uh, 嗯, 那个, 就是) and fix misheard technical/CLI terms "
            f"using these hints when relevant: {terms}. "
            "Preserve the speaker's original language (Chinese, English, or mixed), meaning, and punctuation. "
            "Output ONLY the cleaned text with no explanations or quotes."
        )
        body = json.dumps(
            {
                "model": model,
                "temperature": 0,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": text},
                ],
            }
        ).encode("utf-8")
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "MuxSSH-Desktop/1.1.0",
        }
        if api_key.strip():
            headers["Authorization"] = f"Bearer {api_key.strip()}"
        req = urllib.request.Request(endpoint, data=body, headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8", errors="replace"))
        choices = payload.get("choices") or []
        if choices:
            content = str((choices[0].get("message") or {}).get("content") or "").strip()
            if content:
                return strip_stt_tags(content), True
    except Exception:
        pass
    return text, False
