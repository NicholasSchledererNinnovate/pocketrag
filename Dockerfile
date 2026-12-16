# syntax=docker/dockerfile:1

# ---- build stage: install into a self-contained virtualenv ----------------------------
FROM python:3.12-slim AS build
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
RUN python -m venv /venv
WORKDIR /src
# Copy only what the install needs, so code edits don't bust the dependency layer.
COPY pyproject.toml README.md LICENSE ./
COPY src ./src
# The attention heat map needs torch + transformers (~1 GB). Build with WITH_ATTENTION=0 to
# leave them out; the page then says the feature isn't installed. CPU-only torch: Docker on a
# Mac has no GPU anyway, and it is about 1 GB smaller than the CUDA build.
ARG WITH_ATTENTION=1
RUN if [ "$WITH_ATTENTION" = "1" ]; then \
      /venv/bin/pip install --index-url https://download.pytorch.org/whl/cpu torch \
      && /venv/bin/pip install '.[server,pdf,attention]'; \
    else /venv/bin/pip install '.[server,pdf]'; fi

# ---- runtime stage: small image, non-root user, no compilers --------------------------
FROM python:3.12-slim
LABEL org.opencontainers.image.title="pocketrag" \
      org.opencontainers.image.description="Local RAG API: hybrid search, cited answers, eval harness" \
      org.opencontainers.image.licenses="MIT"
RUN useradd --create-home --uid 10001 app && mkdir -p /index /models && chown app /index /models
COPY --from=build /venv /venv
COPY --chown=app data /app/data
COPY --chown=app eval /app/eval
ENV PATH=/venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    POCKETRAG_DB=/index/pocketrag.db \
    HF_HOME=/models \
    POCKETRAG_OLLAMA_URL=http://host.docker.internal:11434
WORKDIR /app
USER app
VOLUME ["/index", "/models"]
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=3s --start-period=10s --retries=3 \
  CMD python -c "import urllib.request,sys; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=2)" || exit 1
# Inside a container 0.0.0.0 is required to be reachable; compose decides what is published.
CMD ["pocketrag", "serve", "--host", "0.0.0.0", "--port", "8000"]
