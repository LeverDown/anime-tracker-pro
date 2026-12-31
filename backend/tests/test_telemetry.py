from unittest.mock import patch

with patch("redis.Redis.ping", return_value=True):
    import main


def test_parse_sentry_sample_rate_bounds_and_defaults(monkeypatch):
    monkeypatch.delenv("SENTRY_TRACES_SAMPLE_RATE", raising=False)
    assert main._parse_sentry_sample_rate("SENTRY_TRACES_SAMPLE_RATE", 0.1) == 0.1

    monkeypatch.setenv("SENTRY_TRACES_SAMPLE_RATE", "invalid")
    assert main._parse_sentry_sample_rate("SENTRY_TRACES_SAMPLE_RATE", 0.1) == 0.1

    monkeypatch.setenv("SENTRY_TRACES_SAMPLE_RATE", "2.5")
    assert main._parse_sentry_sample_rate("SENTRY_TRACES_SAMPLE_RATE", 0.1) == 1.0

    monkeypatch.setenv("SENTRY_TRACES_SAMPLE_RATE", "-0.4")
    assert main._parse_sentry_sample_rate("SENTRY_TRACES_SAMPLE_RATE", 0.1) == 0.0

    monkeypatch.setenv("SENTRY_TRACES_SAMPLE_RATE", "0.25")
    assert main._parse_sentry_sample_rate("SENTRY_TRACES_SAMPLE_RATE", 0.1) == 0.25


def test_scrub_sentry_event_removes_credentials_cookies_and_pii():
    event = {
        "request": {
            "cookies": {"access_token": "jwt123", "refresh_token": "jwt456"},
            "headers": {
                "Authorization": "Bearer secret-jwt",
                "Cookie": "access_token=jwt123",
                "X-Internal-Api-Key": "internal-secret",
                "User-Agent": "Mozilla/5.0",
            },
            "data": {
                "username": "Alice",
                "password": "MyPassword123!",
                "nested": {"refresh_token": "tok"},
            },
            "query_string": "foo=bar&token=secret123&password=pw",
        },
        "user": {"username": "Alice", "email": "alice@example.com", "ip_address": "1.2.3.4"},
        "extra": {"jwt_secret": "dont-leak", "safe": "ok"},
    }

    scrubbed = main._scrub_sentry_event(event)
    assert scrubbed["request"]["cookies"] == "[Filtered]"
    assert scrubbed["request"]["headers"]["Authorization"] == "[Filtered]"
    assert scrubbed["request"]["headers"]["Cookie"] == "[Filtered]"
    assert scrubbed["request"]["headers"]["X-Internal-Api-Key"] == "[Filtered]"
    assert scrubbed["request"]["headers"]["User-Agent"] == "Mozilla/5.0"
    assert scrubbed["request"]["data"]["password"] == "[Filtered]"
    assert scrubbed["request"]["data"]["nested"]["refresh_token"] == "[Filtered]"
    assert scrubbed["request"]["data"]["username"] == "Alice"
    assert "secret123" not in scrubbed["request"]["query_string"]
    assert "pw" not in scrubbed["request"]["query_string"]
    assert "email" not in scrubbed["user"]
    assert "ip_address" not in scrubbed["user"]
    assert scrubbed["extra"]["jwt_secret"] == "[Filtered]"
    assert scrubbed["extra"]["safe"] == "ok"
