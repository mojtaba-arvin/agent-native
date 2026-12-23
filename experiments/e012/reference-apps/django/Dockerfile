ARG BASE_IMAGE
FROM --platform=linux/amd64 ${BASE_IMAGE}

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app:/app/django

WORKDIR /app
COPY python_shared/ /app/python_shared/
COPY schema/ /app/schema/
COPY django/ /app/django/

RUN python -m pip install --no-cache-dir --require-hashes -r /app/django/requirements.lock

WORKDIR /app/django
EXPOSE 8000
CMD ["gunicorn", "--bind", "0.0.0.0:8000", "app.wsgi:application"]
