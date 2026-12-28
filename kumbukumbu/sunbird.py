"""Sunbird AI client: speech to text and translation for Ugandan languages.

Docs: https://docs.sunbird.ai. Only this module talks to Sunbird. The key comes
from SUNBIRD_API_KEY or a local file kept out of git; it is never shown or logged.
"""
from __future__ import annotations

import os
import pathlib
import re
import time
from dataclasses import dataclass

import httpx

BASE_URL = "https://api.sunbird.ai"
MAX_AUDIO_BYTES = 25_000_000

# ISO 639-3 codes from docs.sunbird.ai/languages. VOICE: speech to text works.
VOICE = {
    "lug": "Luganda", "ach": "Acholi", "nyn": "Runyankole", "cgg": "Rukiga", "teo": "Ateso",
    "lgg": "Lugbara", "xog": "Lusoga", "myx": "Lumasaba", "ttj": "Rutooro", "koo": "Rukonjo",
    "ruc": "Ruruuli", "rwm": "Kwamba", "kin": "Kinyarwanda", "swa": "Swahili", "eng": "English",
}
# Translation only: these can be typed or pasted, not spoken.
TEXT_ONLY = {
    "alz": "Alur", "laj": "Lango", "nyo": "Runyoro", "adh": "Jopadhola", "kdi": "Kumam",
    "kdj": "Karamojong", "mhi": "Ma'di", "keo": "Kakwa", "luc": "Aringa", "gwr": "Lugwere",
    "nuj": "Lunyole", "kpz": "Kupsabiny", "rub": "Lugungu",
}
LANGUAGES = {**VOICE, **TEXT_ONLY}


class SunbirdError(Exception):
    """Carries a message that is safe to show to the manager."""


@dataclass
class Transcript:
    text: str
    seconds: float = 0.0
    trimmed: bool = False


def key_file() -> pathlib.Path:
    return pathlib.Path(os.getenv("KUMBUKUMBU_SUNBIRD_KEY_FILE", "sunbird-key.txt"))


def load_key() -> str:
    env = os.getenv("SUNBIRD_API_KEY", "").strip()
    if env:
        return env
    try:
        return key_file().read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def save_key(key: str) -> None:
    key = key.strip()
    if not re.fullmatch(r"[\x21-\x7e]{16,4096}", key):
        raise SunbirdError("That does not look like a Sunbird key. Copy the whole key, with no spaces.")
    path = key_file()
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(key)


def audio_type(data: bytes) -> tuple[str, str] | None:
    """(extension, mime) judged from the content, not the name.

    WhatsApp voice notes named .opus are Ogg files, so they go out as .ogg."""
    if data[:4] == b"OggS":
        return "ogg", "audio/ogg"
    if data[:4] == b"RIFF" and data[8:12] == b"WAVE":
        return "wav", "audio/wav"
    if data[4:8] == b"ftyp":
        return "m4a", "audio/mp4"
    if data[:3] == b"ID3" or (len(data) > 1 and data[0] == 0xFF and data[1] & 0xE6 == 0xE2):
        return "mp3", "audio/mpeg"
    return None


class SunbirdClient:
    def __init__(self, key: str, transport: httpx.BaseTransport | None = None, retry_wait: float = 5.0):
        self.retry_wait = retry_wait
        # The first call after a quiet spell can take minutes while the model loads.
        self.http = httpx.Client(base_url=BASE_URL, transport=transport,
                                 headers={"Authorization": f"Bearer {key}"},
                                 timeout=httpx.Timeout(300, connect=20))

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.http.close()

    def _post(self, path: str, **kw) -> dict:
        for attempt in (1, 2):
            try:
                r = self.http.post(path, **kw)
            except httpx.TimeoutException:
                raise SunbirdError("Sunbird took too long to answer. Try again in a minute.") from None
            except httpx.HTTPError:
                raise SunbirdError("Could not reach Sunbird. Check the internet connection.") from None
            if r.status_code in (502, 503) and attempt == 1:
                time.sleep(self.retry_wait)
                continue
            break
        if r.status_code in (401, 403):
            raise SunbirdError("Sunbird refused the key. Save a new one from api.sunbird.ai/keys.")
        if r.status_code == 402 or r.status_code == 429:
            raise SunbirdError("Sunbird says the account limit is reached. Wait, or check your plan with Sunbird.")
        if r.status_code in (502, 503):
            raise SunbirdError("Sunbird is still starting up. Try again in two minutes.")
        if r.status_code >= 400:
            raise SunbirdError(f"Sunbird could not process this (error {r.status_code}).")
        try:
            data = r.json()
        except ValueError:
            data = None
        if not isinstance(data, dict):
            raise SunbirdError("Sunbird sent an answer that could not be read.")
        return data

    def transcribe(self, audio: bytes, language: str) -> Transcript:
        if language not in VOICE:
            name = LANGUAGES.get(language, "this language")
            raise SunbirdError(f"Sunbird cannot listen to {name} yet. Type or paste the message instead.")
        if len(audio) > MAX_AUDIO_BYTES:
            raise SunbirdError("The voice note is larger than 25 MB.")
        kind = audio_type(audio)
        if kind is None:
            raise SunbirdError("That file is not a voice note I can read. Use OGG/OPUS, MP3, M4A or WAV.")
        ext, mime = kind
        # A neutral file name: the original can carry a person's name or number.
        d = self._post("/tasks/audio/transcriptions", data={"language": language},
                       files={"audio": (f"note.{ext}", audio, mime)})
        text = (d.get("audio_transcription") or "").strip()
        if not text:
            raise SunbirdError("Sunbird heard no words in this voice note.")
        return Transcript(text, float(d.get("duration_seconds") or 0), bool(d.get("was_audio_trimmed")))

    def translate(self, text: str, source: str, target: str) -> str:
        if source == target or not text.strip():
            return text
        d = self._post("/tasks/translate",
                       json={"source_language": source, "target_language": target, "text": text})
        out = d.get("output") or {}
        result = (out.get("translated_text") or out.get("text") or "").strip()
        if out.get("Error") or not result:
            raise SunbirdError("Sunbird could not translate this message.")
        return result


def build_client() -> SunbirdClient:
    key = load_key()
    if not key:
        raise SunbirdError("Add your Sunbird key first.")
    return SunbirdClient(key)
