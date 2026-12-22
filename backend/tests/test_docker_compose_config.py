from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
REQUIRED_VARIABLE = "${POSTGRES_PASSWORD:?"


def test_compose_has_no_hardcoded_database_password():
    compose = (REPO_ROOT / "docker-compose.yml").read_text(encoding="utf-8")

    assert "flowforge_dev" not in compose
    assert f"POSTGRES_PASSWORD: {REQUIRED_VARIABLE}" in compose
    assert f"flowforge:{REQUIRED_VARIABLE}" in compose


def test_ci_docker_build_provides_the_database_password():
    """`docker compose build` fails when a required variable is missing."""
    ci = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")

    assert "POSTGRES_PASSWORD:" in ci


def test_env_example_documents_the_database_password():
    example = (REPO_ROOT / ".env.example").read_text(encoding="utf-8")

    assert "POSTGRES_PASSWORD=" in example
