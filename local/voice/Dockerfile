# Speech to text on this computer (Whisper). The model is part of the image, so the
# running container needs no internet, and is given none.
FROM python:3.12-slim-trixie

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1

RUN pip install "faster-whisper==1.2.*" "fastapi>=0.115" "uvicorn>=0.30"

# tiny, base, small, medium: each is slower and more accurate than the one before.
ARG VOICE_MODEL=small
RUN python -c "from faster_whisper import download_model; download_model('${VOICE_MODEL}', output_dir='/model')"

WORKDIR /app
COPY server.py .
RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin sagitra
USER sagitra

EXPOSE 8903
CMD ["uvicorn", "server:app", "--host", "0.0.0.0", "--port", "8903", "--no-access-log"]
