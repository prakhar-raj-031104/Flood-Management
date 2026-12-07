# Aapda Setu server: Django + gunicorn. Static files are served by whitenoise.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 \
    DATA_DIR=/data SQLITE_PATH=/data/db.sqlite3 MEDIA_ROOT=/data/media

WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY server/ /app/
RUN useradd --system --uid 1000 aapda && mkdir -p /data && chown -R aapda /data /app
USER aapda

# collectstatic needs a key only to start Django; it is not used at runtime.
RUN SECRET_KEY=build-only python manage.py collectstatic --noinput

VOLUME ["/data"]
EXPOSE 8000
COPY --chown=aapda docker-entrypoint.sh /docker-entrypoint.sh
ENTRYPOINT ["sh", "/docker-entrypoint.sh"]
# One worker with threads: SQLite-safe, and the console's drill button runs in-process.
# With PostgreSQL, raise --workers and run drills with `manage.py run_drill`.
CMD ["gunicorn", "aapda.wsgi:application", "--bind", "0.0.0.0:8000", "--workers", "1", "--threads", "8", "--timeout", "60", "--access-logfile", "-"]
