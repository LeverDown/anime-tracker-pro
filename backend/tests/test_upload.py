import os
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

with patch("redis.Redis.ping", return_value=True):
    import main
    from core.security import create_access_token


def _mock_user_db(username: str):
    session = MagicMock()
    query = MagicMock()
    session.query.return_value = query
    query.filter.return_value = query
    query.first.return_value = (username,)
    return session


def test_upload_dir_is_absolute():
    assert os.path.isabs(main.UPLOAD_DIR)


def test_upload_requires_authentication(tmp_path):
    client = TestClient(main.app)
    with patch("main.UPLOAD_DIR", str(tmp_path)):
        res = client.post(
            "/api/upload",
            files={"file": ("pic.png", b"\x89PNG\r\n\x1a\n12345678", "image/png")},
        )
    assert res.status_code == 401
    assert list(tmp_path.iterdir()) == []


def test_upload_rejects_spoofed_content_type_and_extension(tmp_path):
    client = TestClient(main.app)
    main.limiter.enabled = False
    token = create_access_token(data={"sub": "Alice"})

    with (
        patch("main.UPLOAD_DIR", str(tmp_path)),
        patch("utils.cache_manager.cache.get_sync", return_value=None),
        patch("database.get_db") as mock_get_db,
    ):
        mock_get_db.return_value.__enter__.return_value = _mock_user_db("Alice")
        client.cookies.set("access_token", token)
        res = client.post(
            "/api/upload",
            files={"file": ("evil.png", b"MZ\x90\x00not-an-image-payload", "image/png")},
        )

    assert res.status_code == 400
    assert list(tmp_path.iterdir()) == []


def test_upload_derives_extension_from_magic_bytes_and_returns_relative_url(tmp_path):
    client = TestClient(main.app)
    main.limiter.enabled = False
    token = create_access_token(data={"sub": "Alice"})

    png_bytes = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
    webp_bytes = b"RIFF\x24\x00\x00\x00WEBP" + b"\x00" * 16

    with (
        patch("main.UPLOAD_DIR", str(tmp_path)),
        patch("utils.cache_manager.cache.get_sync", return_value=None),
        patch("database.get_db") as mock_get_db,
    ):
        mock_get_db.return_value.__enter__.return_value = _mock_user_db("Alice")
        client.cookies.set("access_token", token)

        # Client claims .jpg and application/octet-stream, but magic bytes are PNG
        res_png = client.post(
            "/api/upload",
            files={"file": ("wrong.jpg", png_bytes, "application/octet-stream")},
        )
        assert res_png.status_code == 200
        url_png = res_png.json()["url"]
        assert url_png.startswith("/uploads/")
        assert url_png.endswith(".png")
        assert "localhost" not in url_png
        assert (tmp_path / os.path.basename(url_png)).read_bytes() == png_bytes

        # WebP check
        res_webp = client.post(
            "/api/upload",
            files={"file": ("pic.bin", webp_bytes, "image/webp")},
        )
        assert res_webp.status_code == 200
        assert res_webp.json()["url"].startswith("/uploads/")
        assert res_webp.json()["url"].endswith(".webp")


def test_upload_rejects_oversized_file_and_leaves_no_partial_files(tmp_path):
    client = TestClient(main.app)
    main.limiter.enabled = False
    token = create_access_token(data={"sub": "Alice"})

    oversized_png = b"\x89PNG\r\n\x1a\n" + (b"\x01" * (main.MAX_UPLOAD_SIZE + 1024))

    with (
        patch("main.UPLOAD_DIR", str(tmp_path)),
        patch("utils.cache_manager.cache.get_sync", return_value=None),
        patch("database.get_db") as mock_get_db,
    ):
        mock_get_db.return_value.__enter__.return_value = _mock_user_db("Alice")
        client.cookies.set("access_token", token)
        res = client.post(
            "/api/upload",
            files={"file": ("huge.png", oversized_png, "image/png")},
        )

    assert res.status_code == 413
    assert list(tmp_path.iterdir()) == []


def test_upload_rate_limits_per_user(tmp_path):
    client = TestClient(main.app)
    main.limiter.enabled = True
    main.limiter.reset()

    token_alice = create_access_token(data={"sub": "Alice"})
    token_bob = create_access_token(data={"sub": "Bob"})
    png_bytes = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16

    def make_db_for(name):
        return _mock_user_db(name)

    try:
        with (
            patch("main.UPLOAD_DIR", str(tmp_path)),
            patch("utils.cache_manager.cache.get_sync", return_value=None),
            patch("database.get_db") as mock_get_db,
        ):
            mock_get_db.return_value.__enter__.side_effect = lambda: make_db_for("Alice")
            client.cookies.set("access_token", token_alice)
            for _ in range(10):
                r = client.post("/api/upload", files={"file": ("a.png", png_bytes, "image/png")})
                assert r.status_code == 200

            # 11th request for Alice must be rate limited (429)
            r_limited = client.post("/api/upload", files={"file": ("a.png", png_bytes, "image/png")})
            assert r_limited.status_code == 429

            # Bob from the same IP must still succeed because rate limit is per user
            mock_get_db.return_value.__enter__.side_effect = lambda: make_db_for("Bob")
            client.cookies.set("access_token", token_bob)
            r_bob = client.post("/api/upload", files={"file": ("b.png", png_bytes, "image/png")})
            assert r_bob.status_code == 200
    finally:
        main.limiter.enabled = False
        main.limiter.reset()
