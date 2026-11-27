# Contrôleur SDN : Ryu 4.34 + application RiskRouter (Python 3.9)
FROM python:3.9-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1

RUN apt-get update \
 && apt-get install -y --no-install-recommends curl tcpdump sqlite3 \
 && rm -rf /var/lib/apt/lists/*

# Ryu 4.34 exige un setuptools ancien et eventlet 0.30.2 (API ALREADY_HANDLED)
COPY requirements.txt /tmp/requirements.txt
RUN pip install "setuptools==57.5.0" wheel \
 && pip install --no-build-isolation ryu==4.34 \
 && pip install -r /tmp/requirements.txt

WORKDIR /app
COPY . /app

ENV PYTHONPATH=/app \
    RISK_DB=/data/journal.db \
    RISK_CONFIG=/app/config/params.json

EXPOSE 6653 8080 8000
CMD ["ryu-manager", "--ofp-listen-host", "0.0.0.0", "--ofp-tcp-listen-port", "6653", \
     "--wsapi-host", "0.0.0.0", "--wsapi-port", "8080", "--observe-links", \
     "apps/risk_router_app.py"]
