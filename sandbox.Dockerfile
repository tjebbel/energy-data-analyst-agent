# Image for the container executor (ANALYST_SANDBOX=docker): only what analysis code needs.
# Build: docker build -t analyst-sandbox -f sandbox.Dockerfile .
FROM python:3.12-slim
RUN pip install --no-cache-dir "pandas>=2.2" "numpy>=1.26" "pyarrow>=17" "scipy>=1.13" \
    && useradd --create-home --uid 10001 analyst
USER analyst
WORKDIR /work
