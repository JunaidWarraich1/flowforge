from pathlib import Path

FRONTEND_SRC = Path(__file__).resolve().parents[2] / "frontend" / "src"


def test_frontend_has_no_hardcoded_deployment_url():
    """A local build must never send its login token to someone's live server."""
    offenders = [
        path.name
        for path in FRONTEND_SRC.rglob("*.ts*")
        if "vercel.app" in path.read_text(encoding="utf-8")
    ]

    assert offenders == []
