FROM apache/airflow:3.4.1-python3.12
COPY --chown=airflow:root pyproject.toml /opt/network-kpi/
COPY --chown=airflow:root src /opt/network-kpi/src
# Repeating the Airflow version stops pip from upgrading or downgrading it.
RUN pip install --no-cache-dir "apache-airflow==${AIRFLOW_VERSION}" /opt/network-kpi
