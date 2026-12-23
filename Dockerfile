FROM python:3.12-slim

WORKDIR /app
ENV PYTHONUNBUFFERED=1 DB_PATH=/data/debts.db

RUN pip install --no-cache-dir flask gunicorn pywebpush

COPY . .

VOLUME /data
EXPOSE 8000

# One worker keeps SQLite simple and safe for two users
CMD ["gunicorn", "-w", "1", "--threads", "4", "-b", "0.0.0.0:8000", "app:app"]
