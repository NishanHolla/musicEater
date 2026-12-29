from werkzeug.security import generate_password_hash

from config import AUTH_PASSWORD, AUTH_TENANT, AUTH_USERNAME
from db import get_db_connection

CREATE_AUTH_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS auth (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    username TEXT UNIQUE NOT NULL,
    password TEXT NOT NULL,
    tenant TEXT NOT NULL,
    must_change_password BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMP DEFAULT NOW()
);
"""

ADD_MUST_CHANGE_PASSWORD_SQL = """
ALTER TABLE auth
ADD COLUMN IF NOT EXISTS must_change_password BOOLEAN NOT NULL DEFAULT TRUE;
"""

CREATE_SONGS_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS songs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    title TEXT,
    uploader TEXT,
    duration INTEGER,
    youtube_url TEXT,
    local_path TEXT,
    s3_bucket TEXT,
    s3_key TEXT,
    s3_url TEXT,
    thumbnail_url TEXT,
    tenant TEXT,
    file_size BIGINT,
    media_kind TEXT DEFAULT 'audio',
    created_at TIMESTAMP DEFAULT NOW()
);
"""

ADD_SONGS_TENANT_SQL = """
ALTER TABLE songs
ADD COLUMN IF NOT EXISTS tenant TEXT;
"""

ADD_SONGS_FILE_SIZE_SQL = """
ALTER TABLE songs
ADD COLUMN IF NOT EXISTS file_size BIGINT;
"""

ADD_SONGS_MEDIA_KIND_SQL = """
ALTER TABLE songs
ADD COLUMN IF NOT EXISTS media_kind TEXT DEFAULT 'audio';
"""

BACKFILL_MEDIA_KIND_SQL = """
UPDATE songs
SET media_kind = 'audio'
WHERE media_kind IS NULL;
"""

CREATE_PLAYLISTS_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS playlists (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant TEXT NOT NULL,
    name TEXT NOT NULL,
    media_kind TEXT NOT NULL DEFAULT 'audio',
    is_system BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMP DEFAULT NOW()
);
"""

CREATE_PLAYLIST_ITEMS_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS playlist_items (
    playlist_id UUID NOT NULL REFERENCES playlists(id) ON DELETE CASCADE,
    song_id UUID NOT NULL REFERENCES songs(id) ON DELETE CASCADE,
    position INTEGER,
    created_at TIMESTAMP DEFAULT NOW(),
    PRIMARY KEY (playlist_id, song_id)
);
"""

CREATE_PLAYLISTS_UNIQUE_SQL = """
CREATE UNIQUE INDEX IF NOT EXISTS playlists_tenant_kind_name_idx
ON playlists (tenant, media_kind, name);
"""

ENSURE_ALL_PLAYLIST_SQL = """
INSERT INTO playlists (tenant, name, media_kind, is_system)
VALUES (%s, 'All', %s, TRUE)
ON CONFLICT (tenant, media_kind, name) DO NOTHING;
"""

CREATE_SONGS_TENANT_INDEX_SQL = """
CREATE INDEX IF NOT EXISTS songs_tenant_idx ON songs (tenant);
"""

RENAME_NISHAN_USER_SQL = """
UPDATE auth
SET username = %s,
    password = %s,
    tenant = %s,
    must_change_password = TRUE
WHERE username = 'nishan'
  AND NOT EXISTS (
      SELECT 1 FROM auth WHERE username = %s
  );
"""

SEED_AUTH_USER_SQL = """
INSERT INTO auth (username, password, tenant, must_change_password)
VALUES (%s, %s, %s, TRUE)
ON CONFLICT (username) DO NOTHING;
"""

DELETE_NISHAN_USER_SQL = """
DELETE FROM auth
WHERE username = 'nishan';
"""

BACKFILL_SONGS_TENANT_SQL = """
UPDATE songs
SET tenant = %s
WHERE tenant IS NULL OR tenant = 'nishan';
"""


def seed_database():
    username = AUTH_USERNAME or "admin"
    password = AUTH_PASSWORD or "admin"
    tenant = AUTH_TENANT or username
    password_hash = generate_password_hash(password)

    conn = get_db_connection()
    try:
        with conn:
            with conn.cursor() as cursor:
                cursor.execute(CREATE_AUTH_TABLE_SQL)
                cursor.execute(ADD_MUST_CHANGE_PASSWORD_SQL)
                cursor.execute(CREATE_SONGS_TABLE_SQL)
                cursor.execute(ADD_SONGS_TENANT_SQL)
                cursor.execute(ADD_SONGS_FILE_SIZE_SQL)
                cursor.execute(ADD_SONGS_MEDIA_KIND_SQL)
                cursor.execute(BACKFILL_MEDIA_KIND_SQL)
                cursor.execute(CREATE_PLAYLISTS_TABLE_SQL)
                cursor.execute(CREATE_PLAYLIST_ITEMS_TABLE_SQL)
                cursor.execute(CREATE_PLAYLISTS_UNIQUE_SQL)
                for kind in ("audio", "video"):
                    cursor.execute(ENSURE_ALL_PLAYLIST_SQL, (tenant, kind))
                cursor.execute(CREATE_SONGS_TENANT_INDEX_SQL)
                cursor.execute(
                    RENAME_NISHAN_USER_SQL,
                    (username, password_hash, tenant, username),
                )
                cursor.execute(
                    SEED_AUTH_USER_SQL,
                    (username, password_hash, tenant),
                )
                cursor.execute(DELETE_NISHAN_USER_SQL)
                cursor.execute(BACKFILL_SONGS_TENANT_SQL, (tenant,))

        print("Auth and songs tables are ready.")
        print(f"Default login is '{username}' / '{password}'. You will be asked to change the password after first login.")
    finally:
        conn.close()


if __name__ == "__main__":
    seed_database()
