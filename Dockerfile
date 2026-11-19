# CiVion: api, worker, jobs и telegram в одном образе. Команда задаётся в docker-compose.yml.
FROM python:3.12-slim

# curl – загрузчики данных (системное хранилище сертификатов); chromium – печать PDF-отчётов (python -m worker jobs)
RUN apt-get update && apt-get install -y --no-install-recommends curl chromium fonts-dejavu fonts-liberation \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --uid 1000 --create-home --shell /usr/sbin/nologin civion

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY --chown=civion:civion . .
RUN mkdir -p data uploads reports logs && chown -R civion:civion /app
ENV PYTHONIOENCODING=utf-8 PYTHONUNBUFFERED=1 CIVION_BROWSER=/usr/bin/chromium
USER civion
EXPOSE 8000
# данные (data/), загрузки (uploads/), отчёты (reports/) и логи (logs/) – в томах, см. docker-compose.yml
CMD ["python", "-m", "api", "--host", "0.0.0.0", "--port", "8000"]
