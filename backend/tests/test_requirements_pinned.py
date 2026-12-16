from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parent.parent


@pytest.mark.parametrize("filename", ["requirements.txt", "requirements-test.txt"])
def test_every_dependency_is_pinned_to_an_exact_version(filename):
    lines = (BACKEND_DIR / filename).read_text(encoding="utf-8").splitlines()
    requirements = [line.strip() for line in lines if line.strip() and not line.startswith("#")]

    assert requirements, f"{filename} has no dependencies"
    for requirement in requirements:
        assert "==" in requirement, f"{requirement} in {filename} is not pinned with =="
        assert not any(op in requirement for op in (">=", "<=", "~=", ">", "<")), requirement
