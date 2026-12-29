# minio_client.py

import time

from minio import Minio
from config import (
    MINIO_ENDPOINT,
    MINIO_ACCESS_KEY,
    MINIO_SECRET_KEY,
    MINIO_BUCKET,
    MINIO_VIDEO_BUCKET,
)


def connect_minio():
    last_error = None
    for attempt in range(1, 31):
        try:
            client = Minio(
                MINIO_ENDPOINT,
                access_key=MINIO_ACCESS_KEY,
                secret_key=MINIO_SECRET_KEY,
                secure=False,
            )
            for bucket in (MINIO_BUCKET, MINIO_VIDEO_BUCKET):
                if not client.bucket_exists(bucket):
                    client.make_bucket(bucket)
                    print(f"Created MinIO bucket: {bucket}")
            return client
        except Exception as error:
            last_error = error
            print(f"Waiting for MinIO ({attempt}/30): {error}")
            time.sleep(1)
    raise last_error


minio_client = connect_minio()
