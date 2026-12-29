import importlib
import io
import os
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
import zipfile
from unittest.mock import MagicMock, patch

from flask import Flask

# Import routes without connecting to external services.
with patch.dict(sys.modules, {
    "db": types.SimpleNamespace(get_db_connection=MagicMock()),
    "minio_client": types.SimpleNamespace(minio_client=MagicMock()),
}):
    exports = importlib.import_module("routes.export_routes")
    auth = importlib.import_module("routes.auth_routes")


class ExportTests(unittest.TestCase):
    def setUp(self):
        self.app = Flask(__name__)
        self.app.secret_key = "test"
        self.app.register_blueprint(auth.auth_bp)
        self.app.register_blueprint(exports.export_bp)
        self.client = self.app.test_client()
        with self.client.session_transaction() as session:
            session.update(user="owner", tenant="owner")
        exports.EXPORTS.clear()
        self.connection = MagicMock()
        self.cursor = self.connection.cursor.return_value.__enter__.return_value
        self.db_patch = patch.object(exports, "get_db_connection", return_value=self.connection)
        self.db_patch.start()
        self.timer_patch = patch.object(exports.threading, "Timer")
        self.timer_patch.start()
        self.addCleanup(self.db_patch.stop)
        self.addCleanup(self.timer_patch.stop)
        self.addCleanup(self.cleanup_exports)

    def cleanup_exports(self):
        for job_id in list(exports.EXPORTS):
            exports.expire_export(job_id)

    def job(self, **changes):
        job = dict(id="job", tenant="owner", status="queued", total=0,
                   processed=0, completed=0, failed=0, message="Waiting")
        job.update(changes)
        exports.EXPORTS[job["id"]] = job
        return job

    def test_requires_login_and_isolates_tenants(self):
        self.job(tenant="other", status="done", path="must-not-open")
        self.assertEqual(self.client.get("/api/exports/job").status_code, 404)
        self.assertEqual(self.client.get("/api/exports/job/download").status_code, 404)
        with self.client.session_transaction() as session:
            session.clear()
        self.assertEqual(self.client.post("/api/exports").status_code, 302)

    def test_reuses_active_export(self):
        self.job()
        with patch.object(exports.shutil, "which", return_value="ffmpeg"), patch.object(exports.threading, "Thread") as thread:
            response = self.client.post("/api/exports")
        self.assertEqual(response.status_code, 202)
        self.assertEqual(response.json["id"], "job")
        self.assertNotIn("tenant", response.json)
        thread.assert_not_called()

    def test_missing_ffmpeg(self):
        with patch.object(exports.shutil, "which", return_value=None):
            self.assertEqual(self.client.post("/api/exports").status_code, 503)

    def test_picker_lists_only_current_tenant_items(self):
        self.cursor.fetchall.return_value = [("song-id", "Title", "Artist", "video")]
        response = self.client.get("/api/exports/items")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json, [{"id": "song-id", "title": "Title", "uploader": "Artist", "media_kind": "video"}])
        self.assertEqual(self.cursor.execute.call_args.args[1], ("owner",))

    def test_rejects_empty_or_invalid_selection(self):
        for payload in ({"song_ids": []}, {"song_ids": ["bad-id"]}, {"song_ids": [None]}, {"song_ids": "all"}, []):
            with self.subTest(payload=payload):
                self.assertEqual(self.client.post("/api/exports", json=payload).status_code, 400)

    def test_selection_is_deduplicated_and_saved(self):
        song_id = "11111111-1111-4111-8111-111111111111"
        with patch.object(exports.shutil, "which", return_value="ffmpeg"), patch.object(exports.threading, "Thread"):
            response = self.client.post("/api/exports", json={"song_ids": [song_id, song_id]})
        self.assertEqual(response.status_code, 202)
        self.assertEqual(exports.EXPORTS[response.json["id"]]["song_ids"], [song_id])

    def test_different_selection_cannot_reuse_running_export(self):
        self.job()
        with patch.object(exports.shutil, "which", return_value="ffmpeg"):
            response = self.client.post("/api/exports", json={"song_ids": ["11111111-1111-4111-8111-111111111111"]})
        self.assertEqual(response.status_code, 409)

    def test_unavailable_or_unowned_selection_fails_before_conversion(self):
        job = self.job(song_ids=["11111111-1111-4111-8111-111111111111"])
        self.cursor.fetchall.return_value = []
        with patch.object(exports.minio_client, "fget_object") as fetch:
            exports.build_export("job", "owner")
        self.assertEqual(job["status"], "failed")
        self.assertIn("no longer available", job["message"])
        fetch.assert_not_called()
        self.assertEqual(self.cursor.execute.call_args.args[1], ("owner", tuple(job["song_ids"])))

    def test_starts_background_export_for_current_tenant(self):
        with patch.object(exports.shutil, "which", return_value="ffmpeg"), patch.object(exports.threading, "Thread") as thread:
            response = self.client.post("/api/exports")
        self.assertEqual(response.status_code, 202)
        job_id = response.json["id"]
        self.assertEqual(exports.EXPORTS[job_id]["tenant"], "owner")
        self.assertEqual(thread.call_args.kwargs["args"], (job_id, "owner"))
        thread.return_value.start.assert_called_once()

    def test_database_failure_is_reported(self):
        job = self.job()
        self.connection.cursor.side_effect = RuntimeError("Unavailable")
        exports.build_export("job", "owner")
        self.assertEqual(job["status"], "failed")
        self.connection.close.assert_called_once()

    def test_empty_library(self):
        job = self.job()
        self.cursor.fetchall.return_value = []
        exports.build_export("job", "owner")
        self.assertEqual(job["status"], "failed")
        self.assertIn("empty", job["message"])
        self.assertEqual(self.cursor.execute.call_args.args[1], ("owner",))
        self.connection.close.assert_called_once()

    def test_all_fail_and_cleanup(self):
        job = self.job()
        self.cursor.fetchall.return_value = [("1", "Missing", None, None)]
        exports.build_export("job", "owner")
        self.assertEqual(job["status"], "failed")
        self.assertEqual(job["failed"], 1)
        self.assertFalse(os.path.exists(job["directory"]))

    def test_not_ready_download(self):
        self.job()
        self.assertEqual(self.client.get("/api/exports/job/download").status_code, 409)

    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg required")
    def test_real_audio_video_conversion_partial_failure_and_download(self):
        job = self.job(song_ids=["1", "2", "3"])
        with tempfile.TemporaryDirectory() as fixtures:
            audio = os.path.join(fixtures, "audio.wav")
            video = os.path.join(fixtures, "video.mp4")
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
                            "anullsrc=r=44100:cl=stereo", "-t", "0.1", audio], check=True)
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
                            "color=c=black:s=16x16:d=0.1", "-i", audio,
                            "-c:v", "mpeg4", "-c:a", "aac", "-shortest", video], check=True)
            self.cursor.fetchall.return_value = [
                ("1", "../Same name", "songs", "audio"),
                ("2", "../Same name", "videos", "video"),
                ("3", "Missing", None, None),
            ]
            def fetch(bucket, key, destination):
                shutil.copyfile(audio if key == "audio" else video, destination)
            with patch.object(exports.minio_client, "fget_object", side_effect=fetch):
                exports.build_export("job", "owner")
        self.assertEqual(job["status"], "done")
        self.assertIn("AND id IN %s", self.cursor.execute.call_args.args[0])
        self.assertEqual(self.cursor.execute.call_args.args[1], ("owner", ("1", "2", "3")))
        self.assertEqual((job["completed"], job["failed"], job["processed"]), (2, 1, 3))
        response = self.client.get("/api/exports/job/download")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        with zipfile.ZipFile(io.BytesIO(response.data)) as archive:
            mp3s = [name for name in archive.namelist() if name.endswith(".mp3")]
            self.assertEqual(len(mp3s), 2)
            self.assertNotEqual(mp3s[0], mp3s[1])
            self.assertTrue(all("/" not in name for name in mp3s))
            self.assertIn("Missing", archive.read("export-errors.txt").decode())
            for name in mp3s:
                result = subprocess.run(["ffprobe", "-v", "error", "-show_entries",
                                         "stream=codec_name", "-of", "csv=p=0", "-i", "pipe:0"],
                                        input=archive.read(name), capture_output=True, check=True)
                self.assertIn(b"mp3", result.stdout)
        response.close()
        directory = job["directory"]
        exports.expire_export("job")
        self.assertFalse(os.path.exists(directory))
        self.assertEqual(self.client.get("/api/exports/job").status_code, 404)


if __name__ == "__main__":
    unittest.main()
