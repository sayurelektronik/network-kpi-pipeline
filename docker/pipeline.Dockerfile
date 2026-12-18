FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends cron && rm -rf /var/lib/apt/lists/*
WORKDIR /opt/network-kpi
COPY pyproject.toml .
COPY src src
RUN pip install --no-cache-dir .
COPY docker/start-cron.sh /usr/local/bin/start-cron
RUN chmod +x /usr/local/bin/start-cron
CMD ["start-cron"]
