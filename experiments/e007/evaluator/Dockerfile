FROM python:3.12-slim@sha256:5e2bdb1b0d542d5039cffb8181c65930093949194a65c365dfb1b0fe13a4fa5b

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

RUN python -m pip install --no-cache-dir "cryptography==46.0.3" "psycopg[binary]==3.2.13"

WORKDIR /opt/m3-evaluator
COPY . /opt/m3-evaluator
USER 10001:10001

