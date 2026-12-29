# routes/music_routes.py

import os
import shutil
import subprocess
import tempfile
import threading
from uuid import uuid4

from flask import Blueprint, jsonify, Response, request
from werkzeug.utils import secure_filename

from config import MINIO_ENDPOINT, bucket_for_kind
from db import get_db_connection
from minio_client import minio_client
from routes.auth_routes import current_tenant, login_required
from routes.download_routes import (
    JOBS,
    JOBS_LOCK,
    attach_to_playlist,
    content_type_for,
    create_job,
    job_cancelled,
    save_song,
    update_job,
    add_job_error,
    _public_job,
    _short_error,
)

music_bp = Blueprint("music", __name__)

AUDIO_EXTS = {".mp3", ".m4a", ".aac", ".ogg", ".opus", ".wav", ".flac"}
VIDEO_EXTS = {".mp4", ".webm", ".mkv", ".mov", ".m4v"}


def media_kind_from_request():
    kind = request.args.get("kind") or "audio"
    if kind not in ("audio", "video"):
        return "audio"
    return kind


def ensure_media_columns(cur, conn, tenant=None):
    cur.execute("ALTER TABLE songs ADD COLUMN IF NOT EXISTS file_size BIGINT")
    cur.execute("ALTER TABLE songs ADD COLUMN IF NOT EXISTS media_kind TEXT DEFAULT 'audio'")
    cur.execute("UPDATE songs SET media_kind = 'audio' WHERE media_kind IS NULL")
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS playlists (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant TEXT NOT NULL,
            name TEXT NOT NULL,
            media_kind TEXT NOT NULL DEFAULT 'audio',
            is_system BOOLEAN NOT NULL DEFAULT FALSE,
            created_at TIMESTAMP DEFAULT NOW()
        )
        """
    )
    cur.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS playlists_tenant_kind_name_idx
        ON playlists (tenant, media_kind, name)
        """
    )
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS playlist_items (
            playlist_id UUID NOT NULL REFERENCES playlists(id) ON DELETE CASCADE,
            song_id UUID NOT NULL REFERENCES songs(id) ON DELETE CASCADE,
            position INTEGER,
            created_at TIMESTAMP DEFAULT NOW(),
            PRIMARY KEY (playlist_id, song_id)
        )
        """
    )
    if tenant:
        for kind in ("audio", "video"):
            cur.execute(
                """
                INSERT INTO playlists (tenant, name, media_kind, is_system)
                VALUES (%s, 'All', %s, TRUE)
                ON CONFLICT (tenant, media_kind, name) DO NOTHING
                """,
                (tenant, kind),
            )
    conn.commit()


def playlist_memberships(cur, song_ids):
    if not song_ids:
        return {}
    cur.execute(
        """
        SELECT song_id::text, playlist_id::text
        FROM playlist_items
        WHERE song_id IN %s
        """,
        (tuple(song_ids),),
    )
    mapping = {str(song_id): [] for song_id in song_ids}
    for song_id, playlist_id in cur.fetchall():
        mapping.setdefault(song_id, []).append(playlist_id)
    return mapping


def get_playlist_row(cur, playlist_id, tenant, kind=None):
    if kind:
        cur.execute(
            """
            SELECT id, name, media_kind, is_system
            FROM playlists
            WHERE id = %s AND tenant = %s AND media_kind = %s
            """,
            (playlist_id, tenant, kind),
        )
    else:
        cur.execute(
            """
            SELECT id, name, media_kind, is_system
            FROM playlists
            WHERE id = %s AND tenant = %s
            """,
            (playlist_id, tenant),
        )
    return cur.fetchone()


def probe_duration(path):
    try:
        output = subprocess.check_output(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                path,
            ],
            text=True,
            timeout=30,
        )
        return int(float(output.strip()))
    except Exception:
        return None


def allowed_exts(kind):
    return VIDEO_EXTS if kind == "video" else AUDIO_EXTS


def import_local_file(path, tenant, kind, playlist_id=None, title=None):
    title = title or os.path.splitext(os.path.basename(path))[0]
    file_size = os.path.getsize(path)
    ext = os.path.splitext(path)[1] or (".mp4" if kind == "video" else ".mp3")
    s3_key = f"{uuid4()}{ext}"
    bucket = bucket_for_kind(kind)
    minio_client.fput_object(
        bucket,
        s3_key,
        path,
        content_type=content_type_for(path, kind),
    )
    song_id = save_song(
        title=title,
        uploader="Local",
        duration=probe_duration(path),
        youtube_url=None,
        s3_bucket=bucket,
        s3_key=s3_key,
        s3_url=f"http://{MINIO_ENDPOINT}/{bucket}/{s3_key}",
        thumbnail_url=None,
        tenant=tenant,
        file_size=file_size,
        media_kind=kind,
        local_path=path,
    )
    attach_to_playlist(song_id, playlist_id, tenant)
    return song_id


def start_local_import(job_id, items, tenant, kind, playlist_id=None, cleanup_dir=None):
    try:
        update_job(
            job_id,
            total=len(items),
            status="uploading",
            message=f"Uploading {len(items)} file(s)",
            progress=5,
        )
        if not items:
            update_job(job_id, status="failed", progress=0, message="No matching files selected")
            return

        for file_path, title in items:
            if job_cancelled(job_id):
                break
            update_job(job_id, status="uploading", current=title, message=title)
            try:
                import_local_file(file_path, tenant, kind, playlist_id, title=title)
                with JOBS_LOCK:
                    job = JOBS.get(job_id)
                    if job:
                        job["completed"] = job.get("completed", 0) + 1
                        if job["total"]:
                            job["progress"] = round(min(job["completed"] / job["total"] * 100, 99), 1)
            except Exception as error:
                print(error)
                add_job_error(job_id, file_path, _short_error(error))

        with JOBS_LOCK:
            job = JOBS.get(job_id)
            completed = job.get("completed", 0) if job else 0
            failed = job.get("failed", 0) if job else 0
            cancelled = bool(job and job.get("cancel"))

        if cancelled:
            skipped = max(len(items) - completed - failed, 0)
            update_job(
                job_id,
                status="cancelled",
                progress=100 if completed else 0,
                message=f"Stopped after {completed} saved"
                + (f", {skipped} skipped" if skipped else ""),
            )
        elif failed and not completed:
            update_job(job_id, status="failed", progress=0, message="Local import failed")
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
    except Exception as error:
        print(error)
        add_job_error(job_id, "local upload", _short_error(error))
        update_job(job_id, status="failed", message=_short_error(error))
    finally:
        if cleanup_dir:
            shutil.rmtree(cleanup_dir, ignore_errors=True)


def mime_for_key(object_name, kind):
    ext = (object_name or "").rsplit(".", 1)[-1].lower()
    types = {
        "mp3": "audio/mpeg",
        "m4a": "audio/mp4",
        "aac": "audio/aac",
        "ogg": "audio/ogg",
        "opus": "audio/ogg",
        "wav": "audio/wav",
        "flac": "audio/flac",
        "mp4": "video/mp4",
        "m4v": "video/mp4",
        "mov": "video/quicktime",
        "webm": "video/webm" if kind == "video" else "audio/webm",
        "mkv": "video/x-matroska",
    }
    return types.get(ext, "video/mp4" if kind == "video" else "audio/mpeg")


@music_bp.route("/api/songs", methods=["GET"])
@login_required
def get_songs():
    kind = media_kind_from_request()
    tenant = current_tenant()
    playlist_id = request.args.get("playlist_id")
    conn = get_db_connection()
    cur = conn.cursor()
    ensure_media_columns(cur, conn, tenant)

    params = []
    playlist_join = ""
    playlist_order = "songs.created_at DESC"
    if playlist_id:
        playlist = get_playlist_row(cur, playlist_id, tenant, kind)
        if not playlist:
            cur.close()
            conn.close()
            return jsonify({"error": "Playlist not found"}), 404
        if not playlist[3]:
            playlist_join = """
              JOIN playlist_items ON playlist_items.song_id = songs.id
               AND playlist_items.playlist_id = %s
            """
            params.append(playlist_id)
            playlist_order = "playlist_items.position ASC, songs.created_at DESC"
    params.extend([tenant, kind])

    cur.execute(
        f"""
        SELECT
            songs.id,
            songs.title,
            songs.uploader,
            songs.duration,
            songs.youtube_url,
            songs.s3_bucket,
            songs.s3_key,
            songs.thumbnail_url,
            songs.created_at,
            songs.media_kind
        FROM songs
        {playlist_join}
        WHERE songs.tenant = %s
          AND songs.media_kind = %s
        ORDER BY {playlist_order}
        """,
        tuple(params),
    )

    rows = cur.fetchall()
    song_ids = [row[0] for row in rows]
    memberships = playlist_memberships(cur, song_ids)
    cur.close()
    conn.close()

    songs = []
    for row in rows:
        song_id = str(row[0])
        songs.append({
            "id": song_id,
            "title": row[1],
            "uploader": row[2],
            "duration": row[3],
            "youtube_url": row[4],
            "s3_bucket": row[5],
            "s3_key": row[6],
            "thumbnail_url": row[7],
            "created_at": row[8].isoformat() if row[8] else None,
            "media_kind": row[9] or "audio",
            "playlist_ids": memberships.get(song_id, []),
        })

    return jsonify(songs)


@music_bp.route("/api/songs/<song_id>", methods=["DELETE"])
@login_required
def delete_song(song_id):
    conn = get_db_connection()
    cur = conn.cursor()
    ensure_media_columns(cur, conn)

    cur.execute(
        """
        SELECT s3_bucket, s3_key
        FROM songs
        WHERE id = %s
          AND tenant = %s
        """,
        (song_id, current_tenant()),
    )
    row = cur.fetchone()
    if not row:
        cur.close()
        conn.close()
        return jsonify({"error": "Not found"}), 404

    bucket_name, object_name = row
    try:
        minio_client.remove_object(bucket_name, object_name)
    except Exception as e:
        print(e)

    cur.execute(
        "DELETE FROM songs WHERE id = %s AND tenant = %s",
        (song_id, current_tenant()),
    )
    conn.commit()
    cur.close()
    conn.close()
    return jsonify({"ok": True})


@music_bp.route("/api/stats", methods=["GET"])
@login_required
def get_stats():
    kind = media_kind_from_request()
    conn = get_db_connection()
    cur = conn.cursor()
    ensure_media_columns(cur, conn)

    cur.execute(
        """
        SELECT id, s3_bucket, s3_key
        FROM songs
        WHERE tenant = %s
          AND media_kind = %s
          AND (file_size IS NULL OR file_size = 0)
        LIMIT 25
        """,
        (current_tenant(), kind),
    )
    missing = cur.fetchall()

    for song_id, bucket_name, object_name in missing:
        try:
            size = minio_client.stat_object(bucket_name, object_name).size
            cur.execute(
                "UPDATE songs SET file_size = %s WHERE id = %s",
                (size, song_id),
            )
        except Exception as e:
            print(e)

    conn.commit()

    cur.execute(
        """
        SELECT
            COUNT(*),
            COALESCE(SUM(file_size), 0)
        FROM songs
        WHERE tenant = %s
          AND media_kind = %s
        """,
        (current_tenant(), kind),
    )
    count, storage_bytes = cur.fetchone()

    cur.close()
    conn.close()

    return jsonify({
        "songs_added": int(count or 0),
        "storage_bytes": int(storage_bytes or 0),
        "kind": kind,
    })


@music_bp.route("/api/stream/<song_id>")
@login_required
def stream_song(song_id):
    conn = get_db_connection()
    cur = conn.cursor()
    ensure_media_columns(cur, conn)

    cur.execute(
        """
        SELECT
            s3_bucket,
            s3_key,
            media_kind
        FROM songs
        WHERE id = %s
          AND tenant = %s
        """,
        (song_id, current_tenant()),
    )

    row = cur.fetchone()
    cur.close()
    conn.close()

    if not row:
        return "Song not found", 404

    bucket_name, object_name, kind = row
    kind = kind or "audio"

    try:
        stat = minio_client.stat_object(bucket_name, object_name)
        file_size = stat.size
        range_header = request.headers.get("Range", None)

        start = 0
        end = file_size - 1

        if range_header:
            range_value = range_header.replace("bytes=", "")
            start_str, end_str = range_value.split("-")
            start = int(start_str)
            if end_str:
                end = int(end_str)

        length = end - start + 1
        data = minio_client.get_object(
            bucket_name,
            object_name,
            offset=start,
            length=length,
        )
        response_data = data.read()

        response = Response(
            response_data,
            status=206 if range_header else 200,
            mimetype=mime_for_key(object_name, kind),
        )
        response.headers["Accept-Ranges"] = "bytes"
        response.headers["Content-Length"] = str(length)
        response.headers["Content-Range"] = f"bytes {start}-{end}/{file_size}"
        return response

    except Exception as e:
        print(e)
        return "Streaming failed", 500


@music_bp.route("/api/playlists", methods=["GET", "POST"])
@login_required
def playlists():
    tenant = current_tenant()
    kind = media_kind_from_request()
    conn = get_db_connection()
    cur = conn.cursor()
    ensure_media_columns(cur, conn, tenant)

    if request.method == "POST":
        payload = request.get_json(silent=True) or request.form
        name = (payload.get("name") or "").strip()
        kind = payload.get("kind") or kind
        if kind not in ("audio", "video"):
            kind = "audio"
        if not name:
            cur.close()
            conn.close()
            return jsonify({"error": "Playlist name is required"}), 400
        if name.lower() == "all":
            cur.close()
            conn.close()
            return jsonify({"error": "All is reserved"}), 400
        try:
            cur.execute(
                """
                INSERT INTO playlists (tenant, name, media_kind, is_system)
                VALUES (%s, %s, %s, FALSE)
                RETURNING id, name, media_kind, is_system
                """,
                (tenant, name, kind),
            )
            row = cur.fetchone()
            conn.commit()
        except Exception as error:
            conn.rollback()
            cur.close()
            conn.close()
            print(error)
            return jsonify({"error": "Could not create playlist"}), 400
        cur.close()
        conn.close()
        return jsonify({
            "id": str(row[0]),
            "name": row[1],
            "media_kind": row[2],
            "is_system": bool(row[3]),
            "count": 0,
        }), 201

    cur.execute(
        """
        SELECT
            playlists.id,
            playlists.name,
            playlists.media_kind,
            playlists.is_system,
            CASE
                WHEN playlists.is_system THEN (
                    SELECT COUNT(*) FROM songs
                    WHERE songs.tenant = playlists.tenant
                      AND songs.media_kind = playlists.media_kind
                )
                ELSE (
                    SELECT COUNT(*) FROM playlist_items
                    WHERE playlist_items.playlist_id = playlists.id
                )
            END AS item_count
        FROM playlists
        WHERE playlists.tenant = %s
          AND playlists.media_kind = %s
        ORDER BY playlists.is_system DESC, playlists.created_at ASC
        """,
        (tenant, kind),
    )
    rows = cur.fetchall()
    cur.close()
    conn.close()
    return jsonify([
        {
            "id": str(row[0]),
            "name": row[1],
            "media_kind": row[2],
            "is_system": bool(row[3]),
            "count": int(row[4] or 0),
        }
        for row in rows
    ])


@music_bp.route("/api/playlists/<playlist_id>", methods=["DELETE"])
@login_required
def delete_playlist(playlist_id):
    tenant = current_tenant()
    conn = get_db_connection()
    cur = conn.cursor()
    ensure_media_columns(cur, conn, tenant)
    playlist = get_playlist_row(cur, playlist_id, tenant)
    if not playlist:
        cur.close()
        conn.close()
        return jsonify({"error": "Not found"}), 404
    if playlist[3]:
        cur.close()
        conn.close()
        return jsonify({"error": "The All playlist cannot be deleted"}), 400
    cur.execute(
        "DELETE FROM playlists WHERE id = %s AND tenant = %s",
        (playlist_id, tenant),
    )
    conn.commit()
    cur.close()
    conn.close()
    return jsonify({"ok": True})


@music_bp.route("/api/playlists/<playlist_id>/items", methods=["POST"])
@login_required
def add_playlist_item(playlist_id):
    tenant = current_tenant()
    payload = request.get_json(silent=True) or request.form
    song_id = payload.get("song_id")
    if not song_id:
        return jsonify({"error": "song_id is required"}), 400
    conn = get_db_connection()
    cur = conn.cursor()
    ensure_media_columns(cur, conn, tenant)
    playlist = get_playlist_row(cur, playlist_id, tenant)
    if not playlist:
        cur.close()
        conn.close()
        return jsonify({"error": "Not found"}), 404
    if playlist[3]:
        cur.close()
        conn.close()
        return jsonify({"ok": True})
    cur.execute(
        "SELECT id FROM songs WHERE id = %s AND tenant = %s",
        (song_id, tenant),
    )
    if not cur.fetchone():
        cur.close()
        conn.close()
        return jsonify({"error": "Item not found"}), 404
    cur.close()
    conn.close()
    attach_to_playlist(song_id, playlist_id, tenant)
    return jsonify({"ok": True})


@music_bp.route("/api/playlists/<playlist_id>/items/<song_id>", methods=["DELETE"])
@login_required
def remove_playlist_item(playlist_id, song_id):
    tenant = current_tenant()
    conn = get_db_connection()
    cur = conn.cursor()
    ensure_media_columns(cur, conn, tenant)
    playlist = get_playlist_row(cur, playlist_id, tenant)
    if not playlist:
        cur.close()
        conn.close()
        return jsonify({"error": "Not found"}), 404
    if playlist[3]:
        cur.close()
        conn.close()
        return jsonify({"error": "Remove from All deletes the library item instead"}), 400
    cur.execute(
        """
        DELETE FROM playlist_items
        WHERE playlist_id = %s AND song_id = %s
        """,
        (playlist_id, song_id),
    )
    conn.commit()
    cur.close()
    conn.close()
    return jsonify({"ok": True})


@music_bp.route("/api/local-import", methods=["POST"])
@login_required
def local_import():
    tenant = current_tenant()
    kind = request.form.get("kind") or "audio"
    if kind not in ("audio", "video"):
        kind = "audio"
    playlist_id = request.form.get("playlist_id") or None
    uploads = request.files.getlist("files")
    if not uploads:
        return jsonify({"error": "Choose one or more files"}), 400

    allowed = allowed_exts(kind)
    staging = tempfile.mkdtemp(prefix="local_import_")
    items = []
    skipped = 0
    try:
        for upload in uploads:
            original = os.path.basename(upload.filename or "")
            ext = os.path.splitext(original)[1].lower()
            if not original or ext not in allowed:
                skipped += 1
                continue
            safe = secure_filename(original) or f"file{ext}"
            dest = os.path.join(staging, f"{uuid4()}_{safe}")
            upload.save(dest)
            items.append((dest, os.path.splitext(original)[0]))
    except Exception as error:
        shutil.rmtree(staging, ignore_errors=True)
        return jsonify({"error": _short_error(error)}), 400

    if not items:
        shutil.rmtree(staging, ignore_errors=True)
        label = "video" if kind == "video" else "music"
        return jsonify({"error": f"No {label} files in that selection"}), 400

    job = create_job(f"{len(items)} local file(s)", tenant, playlist_id=playlist_id)
    if skipped:
        update_job(job["id"], message=f"Uploading {len(items)} file(s), skipped {skipped}")
    thread = threading.Thread(
        target=start_local_import,
        args=(job["id"], items, tenant, kind, playlist_id, staging),
        daemon=True,
    )
    thread.start()
    return jsonify(_public_job(job))
