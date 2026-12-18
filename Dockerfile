# Packs the assistant and LaneSure's data into one container for Google Cloud Run.
FROM python:3.12-slim
# Tesseract is the second reader used to judge whether a scanned page is legible.
RUN apt-get update && apt-get install -y --no-install-recommends tesseract-ocr && rm -rf /var/lib/apt/lists/*
WORKDIR /srv
COPY app/requirements.txt app/requirements.txt
RUN pip install --no-cache-dir -r app/requirements.txt
# The embedding model is baked into the image so startup needs no download.
ENV FASTEMBED_CACHE=/opt/fastembed
RUN python -c "from fastembed import TextEmbedding; TextEmbedding('BAAI/bge-small-en-v1.5', cache_dir='/opt/fastembed')"
COPY . .
# Keys are set as environment variables or secrets on the host, never in this file.
ENV LLM_CHAIN="https://api.groq.com/openai/v1|openai/gpt-oss-120b|GROQ_API_KEY,https://api.groq.com/openai/v1|qwen/qwen3.8-27b|GROQ_API_KEY,https://api.groq.com/openai/v1|openai/gpt-oss-20b|GROQ_API_KEY,https://openrouter.ai/api/v1|z-ai/glm-5.3:free|OPENROUTER_API_KEY,https://openrouter.ai/api/v1|nvidia/nemotron-3.5-super-vl:free|OPENROUTER_API_KEY"
CMD ["python", "app/app.py"]
