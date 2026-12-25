FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 ZTIN_DB=/var/lib/ztin/ztin-v03.db
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && useradd --create-home --uid 10001 ztin && mkdir -p /var/lib/ztin && chown ztin:ztin /var/lib/ztin
COPY ztin ./ztin
USER ztin
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health',timeout=3)"
CMD ["python","-m","uvicorn","ztin.app:app","--host","0.0.0.0","--port","8000"]
