# routes/download_routes.py

from flask import Blueprint, jsonify, render_template, request, session
from urllib.parse import parse_qs, urlparse

import yt_dlp
import threading
import os
import time

from uuid import uuid4

from config import (
    DOWNLOAD_DIR,
    MINIO_ENDPOINT,
    YOUTUBE_COOKIES_FILE,
    bucket_for_kind,
)

from db import get_db_connection
from minio_client import minio_client
from routes.auth_routes import current_tenant, login_required
from spotify import parse_spotify_link

download_bp = Blueprint("download", __name__)

os.makedirs(DOWNLOAD_DIR, exist_ok=True)

JOBS = {}
JOBS_LOCK = threading.Lock()
DOWNLOAD_LOCK = threading.Lock()
MAX_JOBS = 20
ACTIVE_STATUSES = {
    "queued",
    "listing",
    "downloading",
    "processing",
    "uploading",
    "retrying",
}


class ImportCancelled(Exception):
    pass


def _public_job(job):
    return {
        "id": job["id"],
        "url": job["url"],
        "status": job["status"],
        "message": job["message"],
        "progress": job["progress"],
        "current": job["current"],
        "total": job["total"],
        "completed": job["completed"],
        "failed": job["failed"],
        "errors": job["errors"][-5:],
        "cancel": bool(job.get("cancel")),
    }


def create_job(url, tenant, playlist_id=None):
    job = {
        "id": str(uuid4()),
        "tenant": tenant,
        "url": url,
        "status": "queued",
        "message": "Waiting to start…",
        "progress": 0,
        "current": url,
        "total": 0,
        "completed": 0,
        "failed": 0,
        "errors": [],
        "cancel": False,
        "playlist_id": playlist_id,
    }
    with JOBS_LOCK:
        JOBS[job["id"]] = job
        owned = [item for item in JOBS.values() if item["tenant"] == tenant]
        extra = owned[:-MAX_JOBS]
        for item in extra:
            JOBS.pop(item["id"], None)
    return job


def update_job(job_id, **changes):
    with JOBS_LOCK:
        job = JOBS.get(job_id)
        if not job:
            return
        job.update(changes)


def job_cancelled(job_id):
    with JOBS_LOCK:
        job = JOBS.get(job_id)
        if not job:
            return True
        return bool(job.get("cancel"))


def request_cancel(job_id, tenant):
    with JOBS_LOCK:
        job = JOBS.get(job_id)
        if not job or job.get("tenant") != tenant:
            return None
        if job.get("status") not in ACTIVE_STATUSES:
            return job
        job["cancel"] = True
        job["message"] = "Stopping remaining items…"
        process = job.get("process")
        if process and process.poll() is None:
            process.terminate()
        return job


def job_playlist_id(job_id):
    with JOBS_LOCK:
        job = JOBS.get(job_id) or {}
        return job.get("playlist_id")


def attach_to_playlist(song_id, playlist_id, tenant):
    if not song_id or not playlist_id:
        return
    conn = get_db_connection()
    try:
        with conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT id, is_system
                    FROM playlists
                    WHERE id = %s AND tenant = %s
                    """,
                    (playlist_id, tenant),
                )
                row = cur.fetchone()
                if not row or row[1]:
                    return
                cur.execute(
                    """
                    INSERT INTO playlist_items (playlist_id, song_id, position)
                    VALUES (
                        %s,
                        %s,
                        COALESCE(
                            (SELECT MAX(position) FROM playlist_items WHERE playlist_id = %s),
                            0
                        ) + 1
                    )
                    ON CONFLICT (playlist_id, song_id) DO NOTHING
                    """,
                    (playlist_id, song_id, playlist_id),
                )
    except Exception as error:
        print(f"ERROR: could not add song to playlist: {error}")
    finally:
        conn.close()


def add_job_error(job_id, url, error):
    with JOBS_LOCK:
        job = JOBS.get(job_id)
        if not job:
            return
        job["failed"] = job.get("failed", 0) + 1
        job["errors"].append({"url": url, "error": error})


def get_tenant_jobs(tenant):
    with JOBS_LOCK:
        jobs = [job for job in JOBS.values() if job["tenant"] == tenant]
    jobs.reverse()
    return [_public_job(job) for job in jobs]


def _short_error(error):
    text = str(error).strip().splitlines()[-1]
    for prefix in ("ERROR: ", "[youtube] "):
        text = text.replace(prefix, "")
    return text[:240]


def _progress_hook(job_id):
    def hook(event):
        status = event.get("status")
        filename = os.path.basename(event.get("filename") or "")
        if status == "downloading":
            total = event.get("total_bytes") or event.get("total_bytes_estimate") or 0
            downloaded = event.get("downloaded_bytes") or 0
            file_progress = (downloaded / total * 100) if total else 0
            speed = (event.get("_speed_str") or "").strip()
            eta = (event.get("_eta_str") or "").strip()
            with JOBS_LOCK:
                job = JOBS.get(job_id)
                if not job or job.get("cancel"):
                    raise ImportCancelled()
                overall = file_progress
                if job["total"]:
                    overall = ((job["completed"] + file_progress / 100) / job["total"]) * 100
                job["status"] = "downloading"
                job["progress"] = round(min(overall, 99), 1)
                job["current"] = filename or job["current"]
                parts = [p for p in (event.get("_percent_str", "").strip(), speed, f"ETA {eta}" if eta else "") if p]
                job["message"] = " · ".join(parts) or "Downloading…"
        elif status == "finished":
            update_job(
                job_id,
                status="processing",
                message="Converting audio…",
                current=filename or "",
            )
        elif status == "error":
            update_job(job_id, message="Download failed")

    return hook

# =========================================
# HOME
# =========================================

@download_bp.route("/")
@login_required
def home():
    return render_template("index.html", user=session.get("user"))

# =========================================
# SAVE SONG
# =========================================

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
    file_size=None,
    media_kind="audio",
    local_path=None,
):

    try:

        conn = get_db_connection()
        cur = conn.cursor()

        cur.execute(
            '''
            INSERT INTO songs (
                title,
                uploader,
                duration,
                youtube_url,
                local_path,
                s3_bucket,
                s3_key,
                s3_url,
                thumbnail_url,
                tenant,
                file_size,
                media_kind
            )
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
            RETURNING id
            ''',
            (
                title,
                uploader,
                duration,
                youtube_url,
                local_path,
                s3_bucket,
                s3_key,
                s3_url,
                thumbnail_url,
                tenant,
                file_size,
                media_kind,
            )
        )

        song_id = cur.fetchone()[0]
        conn.commit()

        print(f"SUCCESS: PostgreSQL insert completed for '{title}'")

        cur.close()
        conn.close()
        return str(song_id)

    except Exception as e:

        print(f"ERROR: PostgreSQL insert failed for '{title}'")
        print(e)
        return None

# =========================================
# PROCESS SONG
# =========================================

def cleanup_local_files(video_id):
    if not video_id or not os.path.isdir(DOWNLOAD_DIR):
        return

    prefix = f"{video_id}."
    for name in os.listdir(DOWNLOAD_DIR):
        if name == f"{video_id}.mp3" or name.startswith(prefix):
            path = os.path.join(DOWNLOAD_DIR, name)
            try:
                os.remove(path)
                print(f"Deleted local file: {path}")
            except OSError as e:
                print(f"ERROR: could not delete {path}: {e}")


def find_downloaded_file(video_id, kind):
    preferred = [".mp4", ".webm", ".mkv"] if kind == "video" else [".mp3", ".m4a", ".opus", ".webm"]
    for ext in preferred:
        path = os.path.join(DOWNLOAD_DIR, f"{video_id}{ext}")
        if os.path.exists(path):
            return path
    if os.path.isdir(DOWNLOAD_DIR):
        for name in os.listdir(DOWNLOAD_DIR):
            if name.startswith(f"{video_id}."):
                return os.path.join(DOWNLOAD_DIR, name)
    return None


def content_type_for(path, kind):
    ext = os.path.splitext(path)[1].lower()
    types = {
        ".mp3": "audio/mpeg",
        ".m4a": "audio/mp4",
        ".aac": "audio/aac",
        ".ogg": "audio/ogg",
        ".opus": "audio/ogg",
        ".wav": "audio/wav",
        ".flac": "audio/flac",
        ".mp4": "video/mp4",
        ".m4v": "video/mp4",
        ".mov": "video/quicktime",
        ".webm": "video/webm" if kind == "video" else "audio/webm",
        ".mkv": "video/x-matroska",
    }
    return types.get(ext, "video/mp4" if kind == "video" else "audio/mpeg")


def process_downloaded_song(info, tenant, kind="audio", playlist_id=None):
    title = info.get("title")
    uploader = info.get("uploader")
    duration = info.get("duration")
    webpage_url = info.get("webpage_url")
    thumbnail = info.get("thumbnail")
    video_id = info.get("id")
    local_path = find_downloaded_file(video_id, kind)

    try:
        if not local_path:
            print(f"ERROR: File missing for {video_id}")
            return

        file_size = os.path.getsize(local_path)
        ext = os.path.splitext(local_path)[1] or (".mp4" if kind == "video" else ".mp3")
        s3_key = f"{uuid4()}{ext}"
        bucket = bucket_for_kind(kind)
        print(f"Uploading '{title}' to MinIO bucket '{bucket}'...")

        minio_client.fput_object(
            bucket,
            s3_key,
            local_path,
            content_type=content_type_for(local_path, kind),
        )

        s3_url = f"http://{MINIO_ENDPOINT}/{bucket}/{s3_key}"
        print(f"SUCCESS: Uploaded to MinIO -> {s3_url}")

        song_id = save_song(
            title=title,
            uploader=uploader,
            duration=duration,
            youtube_url=webpage_url,
            s3_bucket=bucket,
            s3_key=s3_key,
            s3_url=s3_url,
            thumbnail_url=thumbnail,
            tenant=tenant,
            file_size=file_size,
            media_kind=kind,
        )
        attach_to_playlist(song_id, playlist_id, tenant)
    finally:
        cleanup_local_files(video_id)

# =========================================
# DOWNLOAD WORKER
# =========================================

def ydl_base_opts(**extra):
    opts = {
        "retries": 10,
        "fragment_retries": 10,
        "extractor_retries": 3,
        "sleep_interval": 2,
        "max_sleep_interval": 8,
        "sleep_interval_requests": 1.5,
        "source_address": "0.0.0.0",
        "remote_components": ["ejs:github"],
        "js_runtimes": {"node": {}},
        "extractor_args": {
            "youtube": {
                "player_client": ["tv", "web_safari", "android"],
            }
        },
    }
    cookies_file = YOUTUBE_COOKIES_FILE
    if cookies_file and os.path.isfile(cookies_file):
        opts["cookiefile"] = cookies_file
        print(f"Using YouTube cookies from {cookies_file}")
    opts.update(extra)
    return opts


def ydl_download_opts(kind, job_id):
    extra = {
        "outtmpl": f"{DOWNLOAD_DIR}/%(id)s.%(ext)s",
        "noplaylist": True,
        "ignoreerrors": False,
        "keepvideo": False,
        "progress_hooks": [_progress_hook(job_id)],
    }
    if kind == "video":
        extra["format"] = (
            "bestvideo[height<=1080][ext=mp4]+bestaudio[ext=m4a]/"
            "bestvideo[height<=1080]+bestaudio/"
            "best[height<=1080][ext=mp4]/"
            "best[height<=1080]"
        )
        extra["merge_output_format"] = "mp4"
    else:
        extra["format"] = "bestaudio/best"
        extra["postprocessors"] = [
            {
                "key": "FFmpegExtractAudio",
                "preferredcodec": "mp3",
                "preferredquality": "192",
            }
        ]
    return ydl_base_opts(**extra)

YDL_LIST_OPTS = ydl_base_opts(
    extract_flat=True,
    skip_download=True,
    quiet=True,
    noplaylist=False,
    ignoreerrors=True,
)


def _entry_url(entry):
    webpage = entry.get("webpage_url") or entry.get("original_url")
    if webpage:
        return webpage

    video_id = entry.get("id")
    ie_key = (entry.get("ie_key") or entry.get("extractor_key") or "").lower()
    url = entry.get("url")

    if video_id and "youtube" in ie_key:
        return f"https://www.youtube.com/watch?v={video_id}"

    if url and str(url).startswith("http"):
        return url

    if video_id:
        return f"https://www.youtube.com/watch?v={video_id}"

    return url


def is_playlist_url(url):
    lowered = (url or "").lower()
    if "watch?" in lowered and "v=" in lowered:
        return False
    return "list=" in lowered or "/playlist" in lowered or "/sets/" in lowered


def collect_entry_urls(url):
    if not is_playlist_url(url):
        return [url]

    with yt_dlp.YoutubeDL(YDL_LIST_OPTS) as ydl:
        info = ydl.extract_info(url, download=False)

    if not info:
        return [url]

    entries = info.get("entries")
    if not entries:
        return [info.get("webpage_url") or info.get("original_url") or url]

    urls = []
    for entry in entries:
        if not entry:
            print("Skipping unavailable playlist entry")
            continue

        entry_url = _entry_url(entry)
        if entry_url:
            urls.append(entry_url)
        else:
            print(f"Skipping playlist entry with no URL: {entry}")

    return urls


def normalize_youtube_url(url):
    url = (url or "").replace("music.youtube.com", "www.youtube.com")
    try:
        parsed = urlparse(url)
        parts = [part for part in (parsed.path or "").split("/") if part]
        host = (parsed.hostname or "").replace("www.", "")
        if host == "youtu.be" and parts:
            return f"https://www.youtube.com/watch?v={parts[0]}"
        if parts and parts[0] in ("shorts", "live", "embed") and len(parts) > 1:
            return f"https://www.youtube.com/watch?v={parts[1]}"
        video_id = (parse_qs(parsed.query).get("v") or [None])[0]
        if video_id:
            return f"https://www.youtube.com/watch?v={video_id}"
    except Exception:
        return url
    return url


def download_one(url, tenant, job_id, kind="audio", attempts=4):
    if job_cancelled(job_id):
        return False
    url = normalize_youtube_url(url)
    print(f"Downloading '{url}' as {kind}...")
    info = None
    update_job(job_id, status="downloading", current=url, message="Starting download…")

    opts = ydl_download_opts(kind, job_id)

    for attempt in range(1, attempts + 1):
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(url, download=True)

            if not info:
                add_job_error(job_id, url, "No metadata returned")
                print(f"ERROR: no metadata for '{url}', skipping")
                return False

            update_job(job_id, status="uploading", message="Saving to library…")
            process_downloaded_song(info, tenant, kind, playlist_id=job_playlist_id(job_id))
            with JOBS_LOCK:
                job = JOBS.get(job_id)
                if job:
                    job["completed"] = job.get("completed", 0) + 1
            return True
        except Exception as e:
            if info and info.get("id"):
                cleanup_local_files(info.get("id"))
            info = None
            if isinstance(e, ImportCancelled) or job_cancelled(job_id):
                print(f"Import cancelled during '{url}'")
                return False
            message = str(e)
            print(f"ERROR: download attempt {attempt}/{attempts} failed for '{url}'")
            print(e)
            if attempt < attempts and (
                "429" in message
                or "Too Many Requests" in message
                or "not a bot" in message.lower()
            ):
                wait = min(15 * attempt, 60)
                update_job(
                    job_id,
                    status="retrying",
                    message=f"YouTube rate limited. Retrying in {wait}s…",
                )
                print(f"YouTube rate-limited this request. Waiting {wait}s before retrying...")
                for _ in range(wait):
                    if job_cancelled(job_id):
                        return False
                    time.sleep(1)
                continue
            add_job_error(job_id, url, _short_error(e))
            print(f"ERROR: skipping unavailable or failed download '{url}'")
            return False
    return False


def start_download(job_id, url, tenant, kind="audio"):
    try:
        print(f"Import job {job_id} started as {kind}")
        update_job(job_id, status="queued", message="Waiting for other imports to finish…")
        with DOWNLOAD_LOCK:
            if job_cancelled(job_id):
                update_job(job_id, status="cancelled", progress=0, message="Stopped")
                return

            update_job(job_id, status="listing", message="Looking up tracks…", progress=2)
            entry_urls = collect_entry_urls(normalize_youtube_url(url))
            total = max(len(entry_urls), 1)
            print(f"Found {len(entry_urls)} item(s) to download")
            update_job(
                job_id,
                total=total,
                status="downloading",
                message=f"Found {total} item(s)",
                progress=5,
            )

            for index, entry_url in enumerate(entry_urls):
                if job_cancelled(job_id):
                    print(f"Import {job_id} stopped; skipping remaining items")
                    break
                if index:
                    time.sleep(1)
                    if job_cancelled(job_id):
                        break
                download_one(entry_url, tenant, job_id, kind)

        with JOBS_LOCK:
            job = JOBS.get(job_id)
            completed = job.get("completed", 0) if job else 0
            failed = job.get("failed", 0) if job else 0
            cancelled = bool(job and job.get("cancel"))

        if cancelled:
            skipped = max(total - completed - failed, 0)
            extra = f", {failed} failed" if failed else ""
            update_job(
                job_id,
                status="cancelled",
                progress=100 if completed else 0,
                message=f"Stopped after {completed} saved{extra}"
                + (f", {skipped} skipped" if skipped else ""),
            )
        elif failed and not completed:
            update_job(job_id, status="failed", progress=0, message="Import failed")
        elif failed:
            update_job(
                job_id,
                status="done",
                progress=100,
                message=f"Imported {completed}, {failed} failed",
            )
        else:
            update_job(
                job_id,
                status="done",
                progress=100,
                message=f"Imported {completed} item{'s' if completed != 1 else ''}",
            )
    except Exception as e:
        print(f"ERROR: playlist processing failed for '{url}'")
        print(e)
        add_job_error(job_id, url, _short_error(e))
        update_job(job_id, status="failed", message=_short_error(e))

# =========================================
# DOWNLOAD ROUTE
# =========================================

@download_bp.route("/download", methods=["POST"])
@login_required
def download():

    url = request.form.get("url", "").strip()
    tenant = current_tenant()
    kind = request.form.get("kind") or "audio"
    if kind not in ("audio", "video"):
        kind = "audio"

    if not url:
        return "Missing URL"

    if not tenant:
        return "Missing tenant", 400

    try:
        spotify_item = parse_spotify_link(url)
    except ValueError as error:
        return jsonify(error=str(error)), 400
    if spotify_item and kind != "audio":
        return jsonify(error="Use the Music tab to import Spotify links."), 400

    print(f"Import requested as {kind}: {url}")
    job = create_job(url, tenant, playlist_id=request.form.get("playlist_id") or None)
    if spotify_item:
        from spotify_import import run_spotify_import

        item_type, spotify_id = spotify_item
        url = f"https://open.spotify.com/{item_type}/{spotify_id}"
        thread = threading.Thread(
            target=run_spotify_import,
            args=(url, tenant, job["id"]),
            daemon=True,
        )
    else:
        thread = threading.Thread(
            target=start_download,
            args=(job["id"], url, tenant, kind),
            daemon=True,
        )
    thread.start()

    return jsonify(_public_job(job))


@download_bp.route("/api/jobs", methods=["GET"])
@login_required
def list_jobs():
    return jsonify(get_tenant_jobs(current_tenant()))


@download_bp.route("/api/jobs/<job_id>/cancel", methods=["POST"])
@login_required
def cancel_job(job_id):
    job = request_cancel(job_id, current_tenant())
    if not job:
        return jsonify({"ok": False}), 404
    return jsonify(_public_job(job))


@download_bp.route("/api/jobs/<job_id>", methods=["DELETE"])
@login_required
def dismiss_job(job_id):
    with JOBS_LOCK:
        job = JOBS.get(job_id)
        if job and job.get("tenant") == current_tenant():
            if job.get("status") in ACTIVE_STATUSES:
                job["cancel"] = True
                job["message"] = "Stopping remaining items…"
                process = job.get("process")
                if process and process.poll() is None:
                    process.terminate()
            else:
                JOBS.pop(job_id, None)
    return jsonify({"ok": True})
