"""Spotify import worker retained from the existing library implementation."""

import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from uuid import uuid4

from config import DOWNLOAD_DIR, MINIO_BUCKET, MINIO_ENDPOINT
from db import get_db_connection
from minio_client import minio_client
from routes.download_routes import (
    DOWNLOAD_LOCK, JOBS, JOBS_LOCK, job_cancelled,
    update_job as update_library_job,
)

MAX_TRACK_ATTEMPTS = 3


def update_job(job_id, **changes):
    state = changes.pop("state", None)
    if state:
        changes["status"] = {"running": "downloading", "completed": "done"}.get(state, state)
    if job_cancelled(job_id):
        changes.update(status="cancelled", message="Spotify import stopped")
    elif state == "completed":
        changes["progress"] = 100
    update_library_job(job_id, **changes)


def increment_job(job_id, field):
    with JOBS_LOCK:
        job = JOBS.get(job_id)
        if job:
            job[field] = job.get(field, 0) + 1
            total = job.get("total", 0)
            processed = sum(job.get(key, 0) for key in ("completed", "skipped", "failed"))
            job["progress"] = min(processed / total * 100, 99) if total else 0


def attach_process(job_id, process):
    with JOBS_LOCK:
        job = JOBS.get(job_id)
        cancelled = not job or job.get("cancel")
        if job:
            job["process"] = process
    if cancelled and process.poll() is None:
        process.terminate()


def is_cancel_requested(job_id):
    return job_cancelled(job_id)


def run_spotify_import(url, tenant, job_id):
    try:
        with DOWNLOAD_LOCK:
            if job_cancelled(job_id):
                update_job(job_id, state="cancelled", message="Spotify import stopped")
                return
            start_spotify_download(url, tenant, job_id)
    finally:
        with JOBS_LOCK:
            job = JOBS.get(job_id)
            if job:
                job.pop("process", None)
        if job_cancelled(job_id):
            update_job(job_id, state="cancelled", message="Spotify import stopped")


def save_song(
    title,
    uploader,
    duration,
    youtube_url,
    s3_bucket,
    s3_key,
    s3_url,
    thumbnail_url,
    tenant,
):

    try:

        conn = get_db_connection()
        cur = conn.cursor()

        cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (f"{tenant}:{youtube_url}",))
        cur.execute(
            "SELECT 1 FROM songs WHERE tenant = %s AND youtube_url = %s LIMIT 1",
            (tenant, youtube_url),
        )
        if cur.fetchone():
            conn.commit()
            return False

        cur.execute(
            '''
            INSERT INTO songs (
                title,
                uploader,
                duration,
                youtube_url,
                s3_bucket,
                s3_key,
                s3_url,
                thumbnail_url,
                tenant
            )
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)
            ''',
            (
                title,
                uploader,
                duration,
                youtube_url,
                s3_bucket,
                s3_key,
                s3_url,
                thumbnail_url,
                tenant,
            )
        )

        conn.commit()

        print(f"SUCCESS: PostgreSQL insert completed for '{title}'")

        cur.close()
        conn.close()
        return True

    except Exception as e:

        print(f"ERROR: PostgreSQL insert failed for '{title}'")
        print(e)
        return False


def song_exists(tenant, source_url):
    conn = get_db_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT 1 FROM songs WHERE tenant = %s AND youtube_url = %s LIMIT 1",
                (tenant, source_url),
            )
            return cur.fetchone() is not None
    finally:
        conn.close()


def start_spotify_download(url, tenant, job_id):
    try:
        update_job(job_id, state="running", message="Reading Spotify playlist")
        with TemporaryDirectory(prefix="spotify-", dir=DOWNLOAD_DIR) as temp_dir:
            output_dir = Path(temp_dir)
            spotdl_env = os.environ.copy()
            spotdl_env["USERPROFILE"] = str(output_dir)
            process = subprocess.Popen(
                [
                    sys.executable, "-m", "spotdl", "download", url,
                    "--format", "mp3",
                    "--lyrics",
                    "--max-retries", str(MAX_TRACK_ATTEMPTS),
                    "--output", str(output_dir / "{track-id}.{output-ext}"),
                    "--save-file", str(output_dir / "tracks.spotdl"),
                    "--simple-tui",
                ],
                stdin=subprocess.DEVNULL,
                env=spotdl_env,
            )
            attach_process(job_id, process)
            try:
                result_code = process.wait(timeout=3600)
            except subprocess.TimeoutExpired:
                process.terminate()
                result_code = process.wait()

            if is_cancel_requested(job_id):
                return
            if result_code:
                print(f"spotDL exited with status {result_code} for {url}")

            manifest = output_dir / "tracks.spotdl"
            if not manifest.is_file():
                print(f"spotDL did not produce track metadata for {url}")
                update_job(job_id, state="failed", message="spotDL did not return any tracks")
                return

            songs = json.loads(manifest.read_text(encoding="utf-8"))
            update_job(job_id, total=len(songs), message="Adding downloaded tracks to library")
            for song in songs:
                track_id = song.get("song_id")
                audio_path = output_dir / f"{track_id}.mp3"
                if not track_id or not audio_path.is_file() or not audio_path.stat().st_size:
                    increment_job(job_id, "failed")
                    continue

                info = {
                    "title": song.get("name"),
                    "uploader": ", ".join(song.get("artists") or []) or song.get("artist"),
                    "duration": song.get("duration"),
                    "webpage_url": song.get("url") or url,
                    "thumbnail": song.get("cover_url"),
                    "id": track_id,
                }
                s3_key = f"{uuid4()}.mp3"
                try:
                    if song_exists(tenant, info["webpage_url"]):
                        increment_job(job_id, "skipped")
                        continue
                    minio_client.fput_object(
                        MINIO_BUCKET, s3_key, str(audio_path), content_type="audio/mpeg"
                    )
                    saved = save_song(
                        title=info["title"],
                        uploader=info["uploader"],
                        duration=info["duration"],
                        youtube_url=info["webpage_url"],
                        s3_bucket=MINIO_BUCKET,
                        s3_key=s3_key,
                        s3_url=f"http://{MINIO_ENDPOINT}/{MINIO_BUCKET}/{s3_key}",
                        thumbnail_url=info["thumbnail"],
                        tenant=tenant,
                    )
                    if saved:
                        increment_job(job_id, "completed")
                    else:
                        minio_client.remove_object(MINIO_BUCKET, s3_key)
                        increment_job(job_id, "skipped")
                except Exception as error:
                    print(f"Could not store Spotify track {track_id}: {error}")
                    increment_job(job_id, "failed")

            update_job(job_id, state="completed", message="Import finished")

    except Exception as error:
        print(f"Spotify download failed for {url}: {error}")
        update_job(job_id, state="failed", message="Spotify import failed")
