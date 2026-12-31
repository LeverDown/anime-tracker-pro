import os
import tempfile
import uuid
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

with patch("redis.Redis.ping", return_value=True):
    import database as db
    import main
    from services import id_mapping_service


def test_get_db_rolls_back_on_exception_and_always_closes():
    mock_session = MagicMock()
    with patch.object(db, "SessionLocal", return_value=mock_session):
        with db.get_db() as s:
            assert s is mock_session
        mock_session.rollback.assert_not_called()
        mock_session.close.assert_called_once()

    failing_session = MagicMock()
    with patch.object(db, "SessionLocal", return_value=failing_session):
        with pytest.raises(RuntimeError, match="boom"):
            with db.get_db() as s:
                raise RuntimeError("boom")
        failing_session.rollback.assert_called_once()
        failing_session.close.assert_called_once()


def test_engine_pool_configured_from_env():
    # Defaults on loaded Postgres engine
    assert db.engine.pool.size() == db.DB_POOL_SIZE
    assert db.engine.pool._max_overflow == db.DB_MAX_OVERFLOW
    assert db.engine.pool._timeout == db.DB_POOL_TIMEOUT

    with patch.dict(
        os.environ,
        {
            "DB_POOL_SIZE": "16",
            "DB_MAX_OVERFLOW": "32",
            "DB_POOL_TIMEOUT": "45",
            "DB_POOL_RECYCLE": "600",
        },
    ):
        assert db._parse_int_env("DB_POOL_SIZE", 10, minimum=1) == 16
        assert db._parse_int_env("DB_MAX_OVERFLOW", 20, minimum=0) == 32
        assert db._parse_int_env("DB_POOL_TIMEOUT", 30, minimum=1) == 45
        assert db._parse_int_env("DB_POOL_RECYCLE", 300, minimum=1) == 600


def test_delete_user_account_single_transaction_and_disk_after_commit():
    get_db_calls = 0
    mock_session = MagicMock()

    with tempfile.NamedTemporaryFile(delete=False, suffix=".png") as tmp:
        tmp_path = tmp.name
        tmp_name = os.path.basename(tmp_path)

    user_row = SimpleNamespace(username="Alice", banner_url=f"/uploads/{tmp_name}", pfp_url=None, atmosphere_url=None, theme_url=None)
    upload_row = SimpleNamespace(filename=tmp_name)

    user_first_calls = [user_row, None]

    def _query_side_effect(model):
        q = MagicMock()
        if model is db.User or model is db.User.username:
            q.filter.return_value.first.side_effect = lambda: user_first_calls.pop(0) if user_first_calls else None
            q.filter.return_value.delete.return_value = 1
        elif model is db.UploadedFile:
            q.filter.return_value.all.return_value = [upload_row]
        else:
            q.filter.return_value.delete.return_value = 0
        return q

    mock_session.query.side_effect = _query_side_effect

    @contextmanager
    def _tracking_get_db():
        nonlocal get_db_calls
        get_db_calls += 1
        try:
            yield mock_session
        except Exception:
            mock_session.rollback()
            raise
        finally:
            mock_session.close()

    try:
        with patch.object(db, "get_db", _tracking_get_db), \
             patch.object(db, "get_upload_dir", return_value=os.path.dirname(tmp_path)):
            db.delete_user_account("Alice")

        assert get_db_calls == 1, "delete_user_account must use a single DB session/transaction"
        mock_session.commit.assert_called_once()
        mock_session.rollback.assert_not_called()
        assert not os.path.exists(tmp_path), "file should be removed after commit succeeds"
    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)

    # Now verify rollback preserves disk files and rolls back the whole transaction
    with tempfile.NamedTemporaryFile(delete=False, suffix=".png") as tmp2:
        tmp2_path = tmp2.name
        tmp2_name = os.path.basename(tmp2_path)
    user_row2 = SimpleNamespace(username="Alice", banner_url=f"/uploads/{tmp2_name}", pfp_url=None, atmosphere_url=None, theme_url=None)
    upload_row2 = SimpleNamespace(filename=tmp2_name)
    fail_session = MagicMock()

    def _fail_query(model):
        q = MagicMock()
        if model is db.User:
            q.filter.return_value.first.return_value = user_row2
            q.filter.return_value.delete.side_effect = RuntimeError("FK failure")
        elif model is db.UploadedFile:
            q.filter.return_value.all.return_value = [upload_row2]
        else:
            q.filter.return_value.delete.return_value = 1
        return q

    fail_session.query.side_effect = _fail_query

    @contextmanager
    def _failing_get_db():
        try:
            yield fail_session
        except Exception:
            fail_session.rollback()
            raise
        finally:
            fail_session.close()

    try:
        with patch.object(db, "get_db", _failing_get_db), \
             patch.object(db, "get_upload_dir", return_value=os.path.dirname(tmp2_path)):
            with pytest.raises(RuntimeError, match="FK failure"):
                db.delete_user_account("Alice")
        fail_session.commit.assert_not_called()
        fail_session.rollback.assert_called_once()
        assert os.path.exists(tmp2_path), "disk file must remain untouched when DB transaction fails"
    finally:
        if os.path.exists(tmp2_path):
            os.remove(tmp2_path)


def test_upsert_mapping_does_not_commit_outer_savepoint_and_is_isolated():
    mock_sess = MagicMock()
    id_mapping_service._upsert_mapping(mock_sess, 100, 200, "verified", "Show")
    mock_sess.execute.assert_called_once()
    mock_sess.commit.assert_not_called()

    # In batch_import_anime, failing optional _upsert_mapping must roll back ONLY its savepoint
    savepoint_events = []
    outer_session = MagicMock()
    anime_uuid = uuid.uuid4()
    outer_session.query.return_value.filter.return_value.first.return_value = ("Alice",)
    outer_session.execute.return_value.scalar.return_value = True

    class _NestedTx:
        def __init__(self, idx):
            self.idx = idx

        def __enter__(self):
            savepoint_events.append(("enter", self.idx))
            return self

        def __exit__(self, exc_type, exc, tb):
            if exc_type:
                savepoint_events.append(("rollback_savepoint", self.idx))
            else:
                savepoint_events.append(("commit_savepoint", self.idx))
            return False

    sp_counter = 0

    def _begin_nested():
        nonlocal sp_counter
        sp_counter += 1
        return _NestedTx(sp_counter)

    outer_session.begin_nested.side_effect = _begin_nested

    @contextmanager
    def _batch_get_db():
        yield outer_session

    existing_anime = SimpleNamespace(
        id=anime_uuid,
        mal_id=100,
        anilist_id=200,
        title_english="Show",
        title_romaji="Show",
        title_native=None,
        title_sort="Show",
        image_url="img.jpg",
        format="TV",
        season_year=2025,
        episodes=12,
    )

    with patch.object(db, "get_db", _batch_get_db), \
         patch.object(db, "_find_anime_by_ids", return_value=existing_anime), \
         patch("services.id_mapping_service._upsert_mapping", side_effect=RuntimeError("id_mapping error")):
        stats = db.batch_import_anime("Alice", [{"anilist_id": 200, "mal_id": 100, "status": "Watching", "score": 8.0}])

    assert stats == {"inserted": 1, "updated": 0, "failed": 0}
    assert ("rollback_savepoint", 1) in savepoint_events
    outer_session.commit.assert_called_once()


def test_progress_requires_existing_list_entry_and_updates_atomically():
    client = TestClient(main.app)
    main.app.dependency_overrides[main.get_current_user] = lambda: "Alice"

    anime_id = uuid.uuid4()
    anime_obj = SimpleNamespace(id=anime_id, episodes=12)

    try:
        # 1. Missing list entry -> 404, WatchHistory NEVER inserted, transaction rolled back
        missing_session = MagicMock()
        missing_session.query.return_value.filter.return_value.first.return_value = anime_obj
        upd_result = MagicMock()
        upd_result.first.return_value = None
        missing_session.execute.return_value = upd_result

        @contextmanager
        def _missing_db():
            try:
                yield missing_session
            except Exception:
                missing_session.rollback()
                raise
            finally:
                missing_session.close()

        with patch("database.get_db", _missing_db), \
             patch("database.resolve_anime_uuid", return_value=anime_id):
            resp = client.post(
                "/api/collection/progress",
                json={"username": "Alice", "anilist_id": 100, "episode_progress": 5, "seasons_json": "[]"},
            )
            assert resp.status_code == 404
            assert missing_session.execute.call_count == 1  # No WatchHistory INSERT
            missing_session.commit.assert_not_called()
            missing_session.rollback.assert_called_once()

        # 2. Existing list entry -> combined UPDATE + WatchHistory INSERT committed in 1 transaction
        ok_session = MagicMock()
        ok_session.query.return_value.filter.return_value.first.return_value = anime_obj
        ok_upd = MagicMock()
        ok_upd.first.return_value = ("Alice",)
        ok_session.execute.return_value = ok_upd

        @contextmanager
        def _ok_db():
            yield ok_session

        with patch("database.get_db", _ok_db), \
             patch("database.resolve_anime_uuid", return_value=anime_id):
            resp = client.post(
                "/api/collection/progress",
                json={"username": "Alice", "anilist_id": 100, "episode_progress": 12, "seasons_json": '[{"watched":12}]'},
            )
            assert resp.status_code == 200
            assert ok_session.execute.call_count == 2  # 1 unified UPDATE + 1 WatchHistory INSERT
            first_sql = str(ok_session.execute.call_args_list[0].args[0])
            second_sql = str(ok_session.execute.call_args_list[1].args[0])
            assert "SET seasons_json" in first_sql and "episodes_watched" in first_sql
            assert "INSERT INTO watch_history" in second_sql
            ok_session.commit.assert_called_once()
    finally:
        main.app.dependency_overrides.clear()
