FROM python:3.12-slim@sha256:5e2bdb1b0d542d5039cffb8181c65930093949194a65c365dfb1b0fe13a4fa5b

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

RUN python -m pip install --no-cache-dir "cryptography==46.0.3" "psycopg[binary]==3.2.13"

WORKDIR /opt/m3-evaluator
COPY . /opt/m3-evaluator
RUN python -c "from pathlib import Path; import secrets; key = Path('/opt/m3-evaluator/.private-evidence.key'); key.write_bytes(secrets.token_bytes(32)); key.chmod(0o400)" \\
    && chown 10001:10001 /opt/m3-evaluator/.private-evidence.key
ENV M3_PRIVATE_EVIDENCE_KEY_PATH=/opt/m3-evaluator/.private-evidence.key

USER 10001:10001
