# CiVion: api и worker в одном образе. Команда задаётся в docker-compose.yml.
FROM python:3.12-slim

# curl – загрузчики данных (системное хранилище сертификатов)
RUN apt-get update && apt-get install -y --no-install-recommends curl && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .
ENV PYTHONIOENCODING=utf-8 PYTHONUNBUFFERED=1
EXPOSE 8000
# данные (data/), отчёты (reports/) и логи (logs/) – в томах, см. docker-compose.yml
CMD ["python", "-m", "api", "--host", "0.0.0.0", "--port", "8000"]
