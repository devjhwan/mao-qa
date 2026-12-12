from hypothesis import settings

from lib import LIMITS


def test_default_hypothesis_profile_uses_the_pyproject_limit():
    assert LIMITS["hypothesis-max-examples"] == 25
    assert settings.default.max_examples == 25
    assert settings.default.derandomize
