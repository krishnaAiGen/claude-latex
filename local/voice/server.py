"""Turn a short recording into text. Nothing is stored and nothing is logged."""
from __future__ import annotations

import asyncio
import contextlib
import gc
import os
import time

import numpy as np
from fastapi import FastAPI, HTTPException, Request
from faster_whisper import WhisperModel

SAMPLE_RATE = 16_000
MAX_BYTES = 60 * SAMPLE_RATE * 2  # a minute of 16-bit sound
# The model takes several hundred MB. Give it back when nobody is dictating.
UNLOAD_AFTER_SECONDS = 600

_model: WhisperModel | None = None
_last_used = 0.0
_lock = asyncio.Lock()  # one at a time: a second run only slows the first


@contextlib.asynccontextmanager
async def _lifespan(_: FastAPI):
    task = asyncio.create_task(_unload_when_idle())
    yield
    task.cancel()


app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=_lifespan)


async def _unload_when_idle() -> None:
    global _model
    while True:
        await asyncio.sleep(60)
        async with _lock:
            if _model is not None and time.monotonic() - _last_used > UNLOAD_AFTER_SECONDS:
                _model = None
                gc.collect()


def _transcribe(pcm: bytes, language: str | None) -> dict:
    global _model
    if _model is None:
        _model = WhisperModel("/model", device="cpu", compute_type="int8",
                              cpu_threads=int(os.environ.get("VOICE_THREADS", "4")))
    if language not in _model.supported_languages:
        language = None  # work it out from the sound
    audio = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0
    segments, info = _model.transcribe(
        audio, language=language, beam_size=1, condition_on_previous_text=False,
        # Without this, silence comes back as invented words.
        vad_filter=True, vad_parameters={"min_silence_duration_ms": 400},
    )
    return {"text": " ".join(s.text.strip() for s in segments).strip(), "language": info.language}


@app.post("/transcribe")
async def transcribe(request: Request, language: str | None = None) -> dict:
    """Body: raw 16 kHz mono 16-bit little-endian samples."""
    global _last_used
    pcm = await request.body()
    if not pcm or len(pcm) % 2 or len(pcm) > MAX_BYTES:
        raise HTTPException(400, "Expected up to a minute of 16-bit samples.")
    async with _lock:
        _last_used = time.monotonic()
        return await asyncio.to_thread(_transcribe, pcm, language)


@app.get("/health")
async def health() -> dict:
    return {"status": "ok"}
