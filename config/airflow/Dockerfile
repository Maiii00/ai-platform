FROM apache/airflow:3.3.2

USER airflow

# 加裝 DockerOperator，constraints 檔依映像檔的 Python 版本自動選擇
RUN PY=$(python -c 'import sys; print(f"{sys.version_info[0]}.{sys.version_info[1]}")') \
 && pip install --no-cache-dir \
      --constraint "https://raw.githubusercontent.com/apache/airflow/constraints-3.3.2/constraints-${PY}.txt" \
      apache-airflow-providers-docker
