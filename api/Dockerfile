FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /srv
COPY requirements.txt ./api/requirements.txt
RUN pip install --no-cache-dir -r api/requirements.txt \
    && groupadd --system api \
    && useradd --system --gid api --home-dir /srv/api api \
    && mkdir -p /srv/api/data \
    && chown -R api:api /srv/api
COPY --chown=api:api app ./api/app
COPY --chown=api:api manage_keys.py ./api/manage_keys.py
USER api
WORKDIR /srv
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/v1/ready', timeout=3)"
CMD ["uvicorn", "api.app.main:app", "--app-dir", "/srv", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
