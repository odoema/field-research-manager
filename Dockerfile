FROM python:3.12-slim
WORKDIR /app
COPY pyproject.toml ./
RUN pip install --no-cache-dir fastapi "sqlalchemy>=2" uvicorn anthropic httpx python-multipart "psycopg[binary]"
COPY kumbukumbu ./kumbukumbu
ENV PORT=8000
# bind to all interfaces inside the container; put it behind HTTPS and keep the admin token secret
CMD ["sh", "-c", "python -m kumbukumbu init-db && python -m kumbukumbu serve --host 0.0.0.0 --port ${PORT}"]
