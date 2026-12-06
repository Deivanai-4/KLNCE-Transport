# Backend image with Tesseract (Tamil + English) and Poppler.
# NOT YET BUILT OR DEPLOYED. render.yaml still uses the native Python runtime.
#   docker build -t klnce-backend backend
#   docker run --rm -p 10000:10000 --env-file your-test.env klnce-backend
FROM python:3.11-slim-bookworm

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        tesseract-ocr tesseract-ocr-eng tesseract-ocr-tam poppler-utils libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    OMP_THREAD_LIMIT=1

WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt \
    && tesseract --list-langs | grep -qx tam \
    && tesseract --list-langs | grep -qx eng

COPY . .
RUN useradd --create-home app && mkdir -p uploads && chown -R app uploads
USER app

EXPOSE 10000
CMD ["sh", "-c", "gunicorn app:app --bind 0.0.0.0:${PORT:-10000} --workers 1 --threads 2 --timeout 120"]
