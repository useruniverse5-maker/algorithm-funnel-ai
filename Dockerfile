FROM python:3.12-slim

WORKDIR /app

RUN adduser --disabled-password --gecos "" appuser

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .
RUN chown -R appuser:appuser /app && chmod -R a+rX /app

USER appuser

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
CMD python -c "import pathlib, urllib.request; cmd = pathlib.Path('/proc/1/cmdline').read_text(errors='ignore'); urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3) if 'uvicorn' in cmd else None" || exit 1
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]