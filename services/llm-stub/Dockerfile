FROM python:3.12-slim
RUN pip install --no-cache-dir "fastapi==0.115.*" "uvicorn==0.32.*"
WORKDIR /srv
COPY main.py .
EXPOSE 8200
HEALTHCHECK --interval=5s --timeout=3s --retries=10 CMD python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8200/healthz')"
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8200"]
