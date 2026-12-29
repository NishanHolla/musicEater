CREATE TABLE songs (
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

CREATE TABLE IF NOT EXISTS playlists (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant TEXT NOT NULL,
    name TEXT NOT NULL,
    media_kind TEXT NOT NULL DEFAULT 'audio',
    is_system BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMP DEFAULT NOW()
);

CREATE UNIQUE INDEX IF NOT EXISTS playlists_tenant_kind_name_idx
ON playlists (tenant, media_kind, name);

CREATE TABLE IF NOT EXISTS playlist_items (
    playlist_id UUID NOT NULL REFERENCES playlists(id) ON DELETE CASCADE,
    song_id UUID NOT NULL REFERENCES songs(id) ON DELETE CASCADE,
    position INTEGER,
    created_at TIMESTAMP DEFAULT NOW(),
    PRIMARY KEY (playlist_id, song_id)
);
