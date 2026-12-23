ARG BASE_IMAGE
FROM --platform=linux/amd64 ${BASE_IMAGE}

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app

WORKDIR /app
COPY python_shared/ /app/python_shared/
COPY schema/ /app/schema/
COPY fastapi/ /app/reference_app/

RUN python -m pip install --no-cache-dir --require-hashes -r /app/reference_app/requirements.lock

EXPOSE 8000
CMD ["uvicorn", "reference_app.main:app", "--host", "0.0.0.0", "--port", "8000"]
