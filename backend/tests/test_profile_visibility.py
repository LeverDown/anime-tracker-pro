from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

with patch("redis.Redis.ping", return_value=True):
    import database as db
    import main
    from core.security import create_access_token


def _mock_user_session(user_obj, items=None):
    session = MagicMock()
    items = items or []

    def fake_query(*entities):
        q = MagicMock()
        q.join.return_value = q
        q.filter.return_value = q
        if len(entities) == 1 and entities[0] is db.User:
            q.first.return_value = user_obj
            q.update.return_value = 1
        elif len(entities) == 1 and getattr(entities[0], "key", None) == "username":
            q.first.return_value = (user_obj.username,) if user_obj else None
        else:
            q.all.return_value = items
        return q

    session.query.side_effect = fake_query
    ctx = MagicMock()
    ctx.__enter__.return_value = session
    return ctx, session


def test_single_profile_route_registered():
    profile_get_routes = [
        r for r in main.app.routes
        if getattr(r, "path", None) == "/api/profile/{username}" and "GET" in getattr(r, "methods", set())
    ]
    assert len(profile_get_routes) == 1


def test_profile_and_list_visibility_enforcement():
    sample_anime = SimpleNamespace(
        anilist_id=101,
        mal_id=202,
        title_romaji="Frieren",
        image_url="https://s4.anilist.co/frieren.jpg",
        genres=[{"name": "Fantasy"}],
    )
    sample_entry = SimpleNamespace(status="Completed", score=9.5, episodes_watched=28)

    private_user = SimpleNamespace(
        username="Alice",
        banner_url=None,
        pfp_url=None,
        theme_color="#ff0055",
        atmosphere_url=None,
        is_public=False,
        list_is_public=False,
    )
    public_profile_private_list_user = SimpleNamespace(
        username="Alice",
        banner_url="/uploads/b.png",
        pfp_url=None,
        theme_color="#00d4ff",
        atmosphere_url=None,
        is_public=True,
        list_is_public=False,
    )

    client = TestClient(main.app)

    # 1. Anonymous request to private profile -> 404
    ctx, _ = _mock_user_session(private_user, [(sample_entry, sample_anime)])
    with patch("database.get_db", return_value=ctx):
        res_anon = client.get("/api/profile/Alice")
    assert res_anon.status_code == 404

    # 2. Authenticated non-owner (Bob) to Alice's private profile -> 404
    bob_token = create_access_token({"sub": "Bob"})
    ctx_bob = MagicMock()
    bob_session = MagicMock()

    def bob_side_effect(*entities):
        q = MagicMock()
        q.join.return_value = q
        q.filter.return_value = q
        if len(entities) == 1 and entities[0] is db.User:
            q.first.return_value = private_user
        else:
            q.first.return_value = ("Bob",)
        return q

    bob_session.query.side_effect = bob_side_effect
    ctx_bob.__enter__.return_value = bob_session

    with (
        patch("database.get_db", return_value=ctx_bob),
        patch("utils.cache_manager.cache.get_sync", return_value=None),
    ):
        res_bob = client.get("/api/profile/Alice", headers={"Authorization": f"Bearer {bob_token}"})
    assert res_bob.status_code == 404

    # 3. Owner (Alice) requesting own private profile -> 200 with full list stats
    alice_token = create_access_token({"sub": "Alice"})
    ctx_alice, _ = _mock_user_session(private_user, [(sample_entry, sample_anime)])
    with (
        patch("database.get_db", return_value=ctx_alice),
        patch("utils.cache_manager.cache.get_sync", return_value=None),
    ):
        res_owner = client.get("/api/profile/alice", headers={"Authorization": f"Bearer {alice_token}"})
    assert res_owner.status_code == 200
    body_owner = res_owner.json()
    assert body_owner["username"] == "Alice"
    assert body_owner["is_public"] is False
    assert body_owner["list_is_public"] is False
    assert body_owner["profile_visibility"] == "PRIVATE"
    assert body_owner["list_visibility"] == "PRIVATE"
    assert body_owner["total_titles"] == 1
    assert len(body_owner["completed_shows"]) == 1

    # 4. Anonymous request when profile is public but list is private -> 200 with redacted list stats
    ctx_redacted, _ = _mock_user_session(public_profile_private_list_user, [(sample_entry, sample_anime)])
    with patch("database.get_db", return_value=ctx_redacted):
        res_pub_priv_list = client.get("/api/profile/Alice")
    assert res_pub_priv_list.status_code == 200
    body_pub = res_pub_priv_list.json()
    assert body_pub["is_public"] is True
    assert body_pub["list_is_public"] is False
    assert body_pub["total_titles"] == 0
    assert body_pub["completed_shows"] == []
    assert body_pub["top_genres"] == []


def test_update_profile_persists_visibility_flags():
    client = TestClient(main.app)
    main.app.dependency_overrides[main.get_current_user] = lambda: "Alice"
    try:
        with patch("database.update_user_profile") as mock_update:
            res = client.post(
                "/api/profile/update",
                json={
                    "username": "Alice",
                    "theme_color": "#00d4ff",
                    "is_public": False,
                    "list_is_public": False,
                },
            )
            assert res.status_code == 200
            mock_update.assert_called_once_with(
                "Alice",
                banner_url=None,
                pfp_url=None,
                theme_color="#00d4ff",
                atmosphere_url=None,
                is_public=False,
                list_is_public=False,
            )

            bad = client.post(
                "/api/profile/update",
                json={"username": "Alice", "profile_visibility": "FRIENDS_ONLY"},
            )
            assert bad.status_code == 400
    finally:
        main.app.dependency_overrides.clear()
