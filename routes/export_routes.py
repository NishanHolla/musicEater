"""Background MP3 exports of the signed-in tenant's stored media."""

import os
import shutil
import subprocess
import tempfile
import threading
import zipfile
from uuid import UUID, uuid4

from flask import Blueprint, jsonify, request, send_file
from werkzeug.utils import secure_filename

from db import get_db_connection
from minio_client import minio_client
from routes.auth_routes import current_tenant, login_required

export_bp = Blueprint("export", __name__)
EXPORTS = {}
EXPORTS_LOCK = threading.Lock()
# Limit CPU and temporary disk usage across tenants.
EXPORT_WORKER_LOCK = threading.Lock()
EXPORT_LIFETIME = 60 * 60


def public_export(job):
    return {key: job[key] for key in (
        "id", "status", "total", "processed", "completed", "failed", "message"
    )}


def update_export(job_id, **changes):
    with EXPORTS_LOCK:
        EXPORTS[job_id].update(changes)


def expire_export(job_id):
    with EXPORTS_LOCK:
        job = EXPORTS.pop(job_id, None)
    if job and job.get("directory"):
        shutil.rmtree(job["directory"], ignore_errors=True)


def build_export(job_id, tenant):
    directory = None
    try:
        with EXPORT_WORKER_LOCK:
            conn = get_db_connection()
            try:
                with conn.cursor() as cur:
                    selected_ids = EXPORTS[job_id].get("song_ids")
                    selection = " AND id IN %s" if selected_ids else ""
                    cur.execute(
                        f"""
                        SELECT id, title, s3_bucket, s3_key
                        FROM songs WHERE tenant = %s{selection}
                        ORDER BY created_at, id
                        """,
                        (tenant, tuple(selected_ids)) if selected_ids else (tenant,),
                    )
                    rows = cur.fetchall()
            finally:
                conn.close()
            if selected_ids and len(rows) != len(selected_ids):
                update_export(job_id, status="failed", message="Some selected items are no longer available. Reopen Export MP3 and select again.")
                return
            if not rows:
                update_export(job_id, status="failed", message="Your library is empty.")
                return

            directory = tempfile.mkdtemp(prefix="musiceater_export_")
            archive_path = os.path.join(directory, "musiceater-mp3.zip")
            update_export(job_id, status="processing", total=len(rows), directory=directory)
            completed = 0
            errors = []
            with zipfile.ZipFile(archive_path, "w", compression=zipfile.ZIP_STORED, allowZip64=True) as archive:
                for index, (song_id, title, bucket, key) in enumerate(rows, 1):
                    title = title or "Untitled"
                    update_export(job_id, message=f"Converting {index}/{len(rows)}: {title}")
                    source = os.path.join(directory, "source")
                    output = os.path.join(directory, "output.mp3")
                    try:
                        if not bucket or not key:
                            raise ValueError("Stored media is missing")
                        minio_client.fget_object(bucket, key, source)
                        result = subprocess.run(
                            [
                                "ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error",
                                "-y", "-i", source, "-map", "0:a:0", "-vn",
                                "-c:a", "libmp3lame", "-b:a", "192k",
                                "-metadata", f"title={title}", output,
                            ],
                            capture_output=True, timeout=1800,
                        )
                        if result.returncode:
                            raise ValueError("Could not convert audio (file may have no audio track)")
                        # A unique prefix also handles duplicate and sanitized titles.
                        filename = f"{index:04d}-{secure_filename(title)[:140] or 'Untitled'}.mp3"
                        archive.write(output, filename)
                        completed += 1
                    except Exception as error:
                        errors.append(f"{title} [{song_id}]: {error}")
                    finally:
                        for path in (source, output):
                            if os.path.exists(path):
                                os.remove(path)
                    update_export(
                        job_id, processed=index, completed=completed, failed=len(errors)
                    )
                if errors:
                    archive.writestr("export-errors.txt", "\n".join(errors))
            if not completed:
                update_export(job_id, status="failed", message="No files could be converted. Check that your stored files contain playable audio.")
                return
            update_export(
                job_id, status="done", path=archive_path,
                message=f"Export ready: {completed} MP3(s)" + (f", {len(errors)} failed (see export-errors.txt)." if errors else "."),
            )
    except Exception:
        update_export(job_id, status="failed", message="Could not prepare the export. Please try again.")
    finally:
        with EXPORTS_LOCK:
            failed = EXPORTS[job_id]["status"] == "failed"
        if failed and directory:
            shutil.rmtree(directory, ignore_errors=True)
        timer = threading.Timer(EXPORT_LIFETIME, expire_export, args=(job_id,))
        timer.daemon = True
        timer.start()


@export_bp.route("/api/exports/items")
@login_required
def export_items():
    conn = get_db_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, title, uploader, media_kind
                FROM songs WHERE tenant = %s
                ORDER BY title, id
                """,
                (current_tenant(),),
            )
            rows = cur.fetchall()
    finally:
        conn.close()
    return jsonify([
        {"id": str(row[0]), "title": row[1] or "Untitled",
         "uploader": row[2] or "Unknown", "media_kind": row[3] or "audio"}
        for row in rows
    ])


@export_bp.route("/api/exports", methods=["POST"])
@login_required
def start_export():
    tenant = current_tenant()
    payload = request.get_json(silent=True)
    selected_ids = None
    if payload is not None:
        if not isinstance(payload, dict) or not isinstance(payload.get("song_ids"), list) or not payload["song_ids"]:
            return jsonify(error="Select at least one item to export."), 400
        try:
            selected_ids = sorted({str(UUID(value)) for value in payload["song_ids"]})
        except (ValueError, TypeError, AttributeError):
            return jsonify(error="Invalid item selection."), 400
    if not shutil.which("ffmpeg"):
        return jsonify(error="FFmpeg is required for MP3 export. Install FFmpeg and try again."), 503
    with EXPORTS_LOCK:
        for job in EXPORTS.values():
            if job["tenant"] == tenant and job["status"] in ("queued", "processing"):
                if job.get("song_ids") != selected_ids:
                    return jsonify(error="An export is already running. Wait for it to finish before exporting another selection."), 409
                return jsonify(public_export(job)), 202
        job = {
            "id": str(uuid4()), "tenant": tenant, "status": "queued",
            "total": 0, "processed": 0, "completed": 0, "failed": 0,
            "message": "Waiting to export selected items…" if selected_ids else "Waiting to export all music and videos…",
            "song_ids": selected_ids,
        }
        EXPORTS[job["id"]] = job
        payload = public_export(job)
    threading.Thread(target=build_export, args=(job["id"], tenant), daemon=True).start()
    return jsonify(payload), 202


@export_bp.route("/api/exports/<job_id>")
@login_required
def export_status(job_id):
    with EXPORTS_LOCK:
        job = EXPORTS.get(job_id)
        if not job or job["tenant"] != current_tenant():
            return jsonify(error="Export not found or expired."), 404
        return jsonify(public_export(job))


@export_bp.route("/api/exports/<job_id>/download")
@login_required
def download_export(job_id):
    with EXPORTS_LOCK:
        job = EXPORTS.get(job_id)
        if not job or job["tenant"] != current_tenant():
            return jsonify(error="Export not found or expired."), 404
        if job["status"] != "done":
            return jsonify(error="Export is not ready."), 409
        # Open under the lock so expiry cannot remove the file before it is opened.
        handle = open(job["path"], "rb")
        size = os.fstat(handle.fileno()).st_size
    response = send_file(
        handle, mimetype="application/zip", as_attachment=True,
        download_name="musiceater-mp3.zip", max_age=0,
    )
    response.content_length = size
    response.headers["Cache-Control"] = "no-store"
    response.call_on_close(handle.close)
    return response
