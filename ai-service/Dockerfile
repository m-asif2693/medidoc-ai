# MediDoc AI service: FastAPI + Tesseract OCR + poppler
FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    TIKTOKEN_CACHE_DIR=/opt/tiktoken-cache \
    HF_HOME=/opt/hf-cache \
    # Tolerate slow or flaky networks during the build.
    PIP_DEFAULT_TIMEOUT=120 \
    PIP_RETRIES=10 \
    HF_HUB_DOWNLOAD_TIMEOUT=120

# OCR system dependencies: Tesseract (+ English model) and poppler (pdfinfo/pdftoppm).
RUN apt-get update \
    && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-eng poppler-utils \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Dependencies first so this layer is cached across code changes.
COPY requirements.txt .
RUN pip install -r requirements.txt \
    # Bake the tokenizer and the local embedding model (bge-small, int8 ONNX, 32 MB)
    # into the image: no internet access needed at runtime.
    && python -c "import tiktoken; tiktoken.get_encoding('cl100k_base')" \
    && python -c "from huggingface_hub import hf_hub_download as get; \
[get('Xenova/bge-small-en-v1.5', f) for f in ('onnx/model_quantized.onnx', 'tokenizer.json')]" \
    && chmod -R a+rX /opt/hf-cache

# Never reach out to the Hugging Face Hub at runtime: the model above is the model.
ENV HF_HUB_OFFLINE=1

COPY app ./app

# Run as an unprivileged user.
RUN useradd --system --uid 10001 --no-create-home appuser
USER appuser

EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
