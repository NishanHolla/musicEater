"""Checks for the existing Spotify flow alongside video and MP3 exports."""

import importlib
import sys
import types
import unittest
from unittest.mock import MagicMock, patch

with patch.dict(sys.modules, {
    "db": types.SimpleNamespace(get_db_connection=MagicMock()),
    "minio_client": types.SimpleNamespace(minio_client=MagicMock()),
}):
    downloads = importlib.import_module("routes.download_routes")
    spotify_import = importlib.import_module("spotify_import")
    app_module = importlib.import_module("app")


class MergeImportTests(unittest.TestCase):
    def setUp(self):
        module_patch = patch.dict(sys.modules, {"spotify_import": spotify_import})
        module_patch.start()
        self.addCleanup(module_patch.stop)
        self.client = app_module.app.test_client()
        with self.client.session_transaction() as session:
            session.update(user="owner", tenant="owner")
        downloads.JOBS.clear()
        self.addCleanup(downloads.JOBS.clear)
        self.url = "https://open.spotify.com/track/0123456789012345678901"

    def test_app_registers_both_export_and_import_routes(self):
        routes = {rule.rule for rule in app_module.app.url_map.iter_rules()}
        self.assertTrue({"/download", "/api/jobs", "/api/local-import", "/api/exports", "/api/exports/items"}.issubset(routes))

    def test_spotify_uses_existing_worker_and_shared_jobs(self):
        with patch.object(downloads.threading, "Thread") as thread:
            response = self.client.post("/download", data={"url": self.url, "kind": "audio"})
        self.assertEqual(response.status_code, 200)
        job_id = response.json["id"]
        self.assertIs(thread.call_args.kwargs["target"], spotify_import.run_spotify_import)
        self.assertEqual(thread.call_args.kwargs["args"], (self.url, "owner", job_id))
        jobs = self.client.get("/api/jobs").json
        self.assertEqual(jobs[0]["id"], job_id)
        thread.return_value.start.assert_called_once()

    def test_spotify_video_and_invalid_links_are_rejected(self):
        with patch.object(downloads.threading, "Thread") as thread:
            self.assertEqual(self.client.post("/download", data={"url": self.url, "kind": "video"}).status_code, 400)
            self.assertEqual(self.client.post("/download", data={"url": "spotify:track:invalid"}).status_code, 400)
        thread.assert_not_called()

    def test_youtube_retains_new_video_worker(self):
        with patch.object(downloads.threading, "Thread") as thread:
            response = self.client.post("/download", data={"url": "https://www.youtube.com/watch?v=test", "kind": "video"})
        self.assertEqual(response.status_code, 200)
        self.assertIs(thread.call_args.kwargs["target"], downloads.start_download)
        self.assertEqual(thread.call_args.kwargs["args"][-1], "video")

    def test_existing_worker_states_update_shared_progress(self):
        job = downloads.create_job(self.url, "owner")
        spotify_import.update_job(job["id"], state="running", total=2)
        spotify_import.increment_job(job["id"], "completed")
        spotify_import.increment_job(job["id"], "skipped")
        self.assertEqual(job["status"], "downloading")
        self.assertEqual(job["progress"], 99)
        spotify_import.update_job(job["id"], state="completed")
        self.assertEqual((job["status"], job["progress"]), ("done", 100))

    def test_shared_cancel_terminates_spotify_process(self):
        job = downloads.create_job(self.url, "owner")
        process = MagicMock()
        process.poll.return_value = None
        spotify_import.attach_process(job["id"], process)
        response = self.client.post(f"/api/jobs/{job['id']}/cancel")
        self.assertEqual(response.status_code, 200)
        process.terminate.assert_called_once()
        spotify_import.update_job(job["id"], state="completed")
        self.assertEqual(job["status"], "cancelled")
        self.assertNotIn("process", response.json)

    def test_cancel_before_start_skips_worker(self):
        job = downloads.create_job(self.url, "owner")
        downloads.request_cancel(job["id"], "owner")
        with patch.object(spotify_import, "start_spotify_download") as worker:
            spotify_import.run_spotify_import(self.url, "owner", job["id"])
        worker.assert_not_called()
        self.assertEqual(job["status"], "cancelled")


if __name__ == "__main__":
    unittest.main()
