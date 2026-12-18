# syntax=docker/dockerfile:1
# OpsPilot AI backend (API and worker use the same image).
FROM python:3.15-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    HF_HOME=/app/data/huggingface

WORKDIR /app

# CPU-only PyTorch first: the default wheel is several GB bigger because it carries CUDA libraries we never use.
RUN pip install --index-url https://download.pytorch.org/whl/cpu torch

COPY requirements.txt .
RUN pip install -r requirements.txt

# Run as a normal user. /app/data holds the database, the vector store and the model cache: it is a volume.
RUN useradd --create-home --uid 10001 opspilot \
    && mkdir -p /app/data \
    && chown -R opspilot:opspilot /app
COPY --chown=opspilot:opspilot app ./app

USER opspilot
VOLUME ["/app/data"]
EXPOSE 8000

# No HEALTHCHECK here: the worker uses this image too and has no web port. docker-compose.yml checks the API.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]