# config.py

import os
from dotenv import load_dotenv

load_dotenv()

POSTGRES_CONFIG = {
    "host": os.getenv("POSTGRES_HOST", "localhost"),
    "port": int(os.getenv("POSTGRES_PORT", 5435)),
    "database": os.getenv("POSTGRES_DB", "musicEater"),
    "user": os.getenv("POSTGRES_USER", "postgres"),
    "password": os.getenv("POSTGRES_PASSWORD", "postgres"),
}

MINIO_ENDPOINT = os.getenv("MINIO_ENDPOINT", "localhost:9100")
MINIO_ACCESS_KEY = os.getenv("MINIO_ACCESS_KEY", "minioadmin")
MINIO_SECRET_KEY = os.getenv("MINIO_SECRET_KEY", "minioadmin")
MINIO_BUCKET = os.getenv("MINIO_BUCKET", "songs")
MINIO_VIDEO_BUCKET = os.getenv("MINIO_VIDEO_BUCKET", "videos")


def bucket_for_kind(kind):
    return MINIO_VIDEO_BUCKET if kind == "video" else MINIO_BUCKET

SECRET_KEY = os.getenv("FLASK_SECRET_KEY", "change-this-secret")
AUTH_USERNAME = os.getenv("AUTH_USERNAME", "admin")
AUTH_PASSWORD = os.getenv("AUTH_PASSWORD", "admin")
AUTH_TENANT = os.getenv("AUTH_TENANT", AUTH_USERNAME)

DOWNLOAD_DIR = os.getenv("DOWNLOAD_DIR", "temp_downloads")
YOUTUBE_COOKIES_FILE = os.getenv("YOUTUBE_COOKIES_FILE", "cookies.txt")
HOST_MEDIA_PREFIX = os.getenv("HOST_MEDIA_PREFIX", "")
LOCAL_MEDIA_ROOTS = [
    root
    for root in (
        os.getenv("LOCAL_MEDIA_ROOT", "/media"),
        "/data",
        "/media",
    )
    if root
]