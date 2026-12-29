# musicEater

musicEater is a personal music and video library for YouTube, Spotify, and local files. Paste a video or playlist URL, and the app downloads the audio, stores it, and lets you play it in the browser.

Each login belongs to a **tenant**. You only see songs imported under your tenant.

## Run with Docker

You only need [Docker Desktop](https://www.docker.com/products/docker-desktop/).

```bash
docker compose up -d
```

That starts Postgres, MinIO, and the app. The database is seeded automatically.

Open [http://localhost:8080](http://localhost:8080).

Default login is **admin** / **admin**. You will be asked to change that password on first sign-in.

| Service | Address |
| --- | --- |
| App | [http://localhost:8080](http://localhost:8080) |
| MinIO API | [http://localhost:9100](http://localhost:9100) |
| MinIO console | [http://localhost:9101](http://localhost:9101) |

MinIO console login is `minioadmin` / `minioadmin`.

To stop:

```bash
docker compose down
```

Library data stays in Docker volumes until you remove them.

The image name is [`nishanholla/musiceater`](https://hub.docker.com/r/nishanholla/musiceater). Compose builds it locally; after `docker login` you can publish it with:

```bash
docker push nishanholla/musiceater:latest
```

## First login

1. Sign in with **admin** / **admin**.
2. Set a new password (at least 8 characters; not `admin`).
3. After that, you land on the library.

## Using the library

- **Import a song:** paste a YouTube video URL and click **Import**.
- **Import from Spotify:** in the Music tab, paste a Spotify track, album, or playlist link. Existing spotDL imports keep their progress and cancel controls. spotDL is installed with the app dependencies.
- **Import a playlist:** paste the playlist URL the same way. Each track is saved as soon as it downloads. If one video is unavailable, the rest still import.
- **Playlists:** **All** is the full library. Create more playlists with **+ New**, then use **Playlist** on a row to add items. Imports while a custom playlist is selected also land there.
- **Local files:** click **Add from Finder**, pick one or more files, and they are uploaded into MinIO and added to the current library (and playlist, if one is selected).
- **Export MP3s:** click **Export MP3** to open a popup listing your music and videos. Check individual items or use **Select all** at the top, then click **Export selected** to download a ZIP of 192 kbps MP3 files. The popup includes both libraries, regardless of the selected tab, playlist, or search. When processing finishes, click **Download MP3 ZIP** within one hour. Files that fail conversion are listed in `export-errors.txt` inside the ZIP. Exports run in the background and leave library originals unchanged. FFmpeg must be installed when running from source; it is included in Docker. Active exports are lost if the app restarts.
- **Chrome extension:** load the `extension` folder unpacked in `chrome://extensions`. On YouTube, **Save video** / **Save audio** sends only that video to musicEater (`&list=` is stripped).
- **Search:** type in the search box to filter your library.
- **Play:** click a song. Use **Play Next** or **Add** to control playback order.
- **Settings:** change password, toggle dark mode, and see songs added plus storage used.

Imports run in the background. Audio is staged briefly, uploaded to MinIO, then deleted locally.

### YouTube rate limits

YouTube may return **429 Too Many Requests** or *Sign in to confirm you’re not a bot* if too many downloads happen from the same IP, or if the downloader has no JavaScript runtime. The Docker image includes a JS runtime for that, and imports retry with a delay.

If YouTube still blocks downloads, export cookies from a signed-in browser as Netscape `cookies.txt` and save them as `data/cookies.txt`, then restart:

```bash
docker compose restart app
```

## Extra tenants

Songs are isolated by the `tenant` field on each user in the `auth` table. The seeded admin user lives in tenant `admin`. Add more rows in `auth` with a different `tenant` if you want separate libraries.

## Develop from source

```bash
cp .env.example .env
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
docker compose up -d postgres minio
python seed_db.py
python app.py
```

When the Flask app runs on the host instead of in Docker, set `POSTGRES_HOST=localhost`, `POSTGRES_PORT=5435`, and `MINIO_ENDPOINT=localhost:9100`.

## License

This project is licensed under the [MIT License](LICENSE).
