import re
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"
FRONTEND_DIR = REPO_ROOT / "frontend"


def test_single_pinned_requirements_file_and_no_scratch_scripts():
    assert not (REPO_ROOT / "requirements.txt").exists(), "Duplicate root requirements.txt should be removed"
    reqs_path = BACKEND_DIR / "requirements.txt"
    assert reqs_path.exists()
    lines = [
        ln.strip()
        for ln in reqs_path.read_text(encoding="utf-8").splitlines()
        if ln.strip() and not ln.strip().startswith("#")
    ]
    httpx_lines = [ln for ln in lines if ln.lower().startswith("httpx")]
    assert len(httpx_lines) == 1
    assert re.match(r"^httpx==\d+\.\d+\.\d+$", httpx_lines[0]), f"httpx must be pinned, got {httpx_lines[0]!r}"

    # No scratch scripts checked into backend/ and excluded in .dockerignore
    assert list(BACKEND_DIR.glob("scratch*.py")) == []
    assert "scratch*.py" in (BACKEND_DIR / ".dockerignore").read_text(encoding="utf-8")
    assert "scratch*.py" in (REPO_ROOT / ".dockerignore").read_text(encoding="utf-8")


def test_dockerfiles_use_non_root_and_reproducible_standalone_build():
    backend_df = (BACKEND_DIR / "Dockerfile").read_text(encoding="utf-8")
    assert "USER appuser" in backend_df
    assert "--no-install-recommends" in backend_df

    frontend_df = (FRONTEND_DIR / "Dockerfile").read_text(encoding="utf-8")
    assert "AS deps" in frontend_df
    assert "AS builder" in frontend_df
    assert "AS runner" in frontend_df
    assert "npm ci" in frontend_df
    assert ".next/standalone" in frontend_df
    assert "USER nextjs" in frontend_df
    assert 'CMD ["node", "server.js"]' in frontend_df

    next_cfg = (FRONTEND_DIR / "next.config.ts").read_text(encoding="utf-8")
    assert "output: 'standalone'" in next_cfg or 'output: "standalone"' in next_cfg


def test_dev_compose_binds_postgres_and_redis_to_localhost():
    dev_compose = (REPO_ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    assert '"127.0.0.1:5432:5432"' in dev_compose
    assert '"127.0.0.1:6379:6379"' in dev_compose
    assert '\n      - "5432:5432"' not in dev_compose
    assert '\n      - "6379:6379"' not in dev_compose
