#!/bin/sh
set -e

python - <<'PY'
import os
import socket
import sys
import time


def wait_tcp(host, port, name, retries=60):
    for attempt in range(1, retries + 1):
        try:
            with socket.create_connection((host, int(port)), timeout=2):
                print(f"{name} is ready at {host}:{port}")
                return
        except OSError:
            print(f"Waiting for {name} at {host}:{port} ({attempt}/{retries})")
            time.sleep(1)
    sys.exit(f"{name} did not become ready")


postgres_host = os.getenv("POSTGRES_HOST", "postgres")
postgres_port = os.getenv("POSTGRES_PORT", "5432")
minio_endpoint = os.getenv("MINIO_ENDPOINT", "minio:9000")
minio_host, minio_port = minio_endpoint.rsplit(":", 1)

wait_tcp(postgres_host, postgres_port, "postgres")
wait_tcp(minio_host, minio_port, "minio")
PY

python seed_db.py

exec gunicorn --bind 0.0.0.0:5000 --workers 1 --threads 8 --timeout 1800 app:app
