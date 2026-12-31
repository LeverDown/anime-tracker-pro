import os
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

with patch("redis.Redis.ping", return_value=True):
    import database as db
    import main
    from core.security import create_access_token


def _mock_user_db(username: str):
    session = MagicMock()
    query = MagicMock()
    session.query.return_value = query
    query.filter.return_value = query
    query.first.return_value = (username,)
    return session


def test_profile_and_theme_reject_css_escapes_bad_urls_and_bad_colors():
    client = TestClient(main.app)
    main.limiter.enabled = False
    token = create_access_token(data={"sub": "Alice"})

    with (
        patch("utils.cache_manager.cache.get_sync", return_value=None),
        patch("database.get_db") as mock_get_db,
        patch("main.db.is_upload_owned_by", return_value=False),
        patch("main.db.update_user_profile") as mock_update_profile,
        patch("main.db.set_user_theme") as mock_set_theme,
    ):
        mock_get_db.return_value.__enter__.return_value = _mock_user_db("Alice")
        client.cookies.set("access_token", token)

        # CSS url() injection attempts must be rejected
        for bad_url in [
            "https://s4.anilist.co/img.jpg);background:red",
            "https://s4.anilist.co/img.jpg'onerror='alert(1)",
            'https://s4.anilist.co/img.jpg"onload="x',
            "https://s4.anilist.co/img\\29.jpg",
            "https://s4.anilist.co/img with space.jpg",
            "http://s4.anilist.co/not-https.jpg",
            "https://evil.example.com/payload.png",
            "javascript:alert(1)",
            "data:image/png;base64,AAAA",
        ]:
            r1 = client.post("/api/profile/update", json={"username": "Alice", "banner_url": bad_url})
            assert r1.status_code == 400, f"Expected 400 for {bad_url}, got {r1.status_code}"
            r2 = client.post("/api/user/theme", json={"username": "Alice", "theme_url": bad_url})
            assert r2.status_code == 400, f"Expected 400 for theme {bad_url}, got {r2.status_code}"

        # Unowned /uploads/... URL must be rejected with 403
        r_other = client.post(
            "/api/profile/update",
            json={"username": "Alice", "pfp_url": "/uploads/bobs-secret.png"},
        )
        assert r_other.status_code == 403

        # Invalid theme_color values must be rejected
        for bad_color in ["red", "#12345", "#ff0055;color:red", "rgb(1,2,3)", "#gggggg"]:
            r_col = client.post(
                "/api/profile/update",
                json={"username": "Alice", "theme_color": bad_color},
            )
            assert r_col.status_code == 400, f"Expected 400 for color {bad_color}"

        mock_update_profile.assert_not_called()
        mock_set_theme.assert_not_called()


def test_profile_and_theme_accept_owned_upload_allowlisted_https_and_valid_hex():
    client = TestClient(main.app)
    main.limiter.enabled = False
    token = create_access_token(data={"sub": "Alice"})

    with (
        patch("utils.cache_manager.cache.get_sync", return_value=None),
        patch("database.get_db") as mock_get_db,
        patch("main.db.is_upload_owned_by", return_value=True),
        patch("main.db.update_user_profile") as mock_update_profile,
        patch("main.db.set_user_theme") as mock_set_theme,
    ):
        mock_get_db.return_value.__enter__.return_value = _mock_user_db("Alice")
        client.cookies.set("access_token", token)

        r_prof = client.post(
            "/api/profile/update",
            json={
                "username": "Alice",
                "banner_url": "/uploads/alice-banner.png",
                "pfp_url": "https://s4.anilist.co/file/anilistcdn/user/avatar/large/123.jpg",
                "atmosphere_url": "",
                "theme_color": "#00d4ff",
            },
        )
        assert r_prof.status_code == 200
        mock_update_profile.assert_called_once_with(
            "Alice",
            banner_url="/uploads/alice-banner.png",
            pfp_url="https://s4.anilist.co/file/anilistcdn/user/avatar/large/123.jpg",
            theme_color="#00d4ff",
            atmosphere_url="",
        )

        r_theme = client.post(
            "/api/user/theme",
            json={"username": "Alice", "theme_url": "https://cdn.myanimelist.net/images/bg.jpg"},
        )
        assert r_theme.status_code == 200
        mock_set_theme.assert_called_once_with("Alice", "https://cdn.myanimelist.net/images/bg.jpg")


def test_cleanup_owned_upload_respects_ownership_and_remaining_references(tmp_path):
    owned_file = tmp_path / "owned.png"
    bobs_file = tmp_path / "bobs.png"
    owned_file.write_bytes(b"png")
    bobs_file.write_bytes(b"png")

    with patch("database.get_upload_dir", return_value=str(tmp_path)):
        # 1. File NOT owned by Alice -> must NOT delete bobs.png
        s1 = MagicMock()
        s1.query.return_value.filter.return_value.first.return_value = None
        db._cleanup_owned_upload_if_unreferenced(s1, "/uploads/bobs.png", "Alice")
        assert bobs_file.exists()

        # 2. File owned by Alice, still referenced on another profile field -> must NOT delete
        s2 = MagicMock()
        q_owned = MagicMock()
        q_ref = MagicMock()
        q_owned.filter.return_value.first.return_value = db.UploadedFile(filename="owned.png", owner_username="Alice")
        q_ref.filter.return_value.first.return_value = ("Alice",)
        s2.query.side_effect = [q_owned, q_ref]
        db._cleanup_owned_upload_if_unreferenced(s2, "/uploads/owned.png", "Alice")
        assert owned_file.exists()
        s2.delete.assert_not_called()

        # 3. File owned by Alice, zero remaining references -> MUST delete from disk & DB
        s3 = MagicMock()
        q_owned3 = MagicMock()
        q_ref3 = MagicMock()
        owned_row = db.UploadedFile(filename="owned.png", owner_username="Alice")
        q_owned3.filter.return_value.first.return_value = owned_row
        q_ref3.filter.return_value.first.return_value = None
        s3.query.side_effect = [q_owned3, q_ref3]
        db._cleanup_owned_upload_if_unreferenced(s3, "/uploads/owned.png", "Alice")
        assert not owned_file.exists()
        s3.delete.assert_called_once_with(owned_row)
