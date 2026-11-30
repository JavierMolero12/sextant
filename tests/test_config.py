from pathlib import Path

from sextant.config import load_settings


def test_defaults():
    s = load_settings({})
    assert s.model == "claude-sonnet-5-5"
    assert s.max_steps == 20
    assert s.aws_profile == "sextant-readonly"
    assert s.aws_region == "eu-south-2"
    assert s.infra_dir is None


def test_overrides():
    s = load_settings({"INFRA_DIR": "C:/x", "SEXTANT_MAX_STEPS": "5"})
    assert s.infra_dir == Path("C:/x")
    assert s.max_steps == 5


def test_blank_secret_is_missing():
    assert load_settings({"ANTHROPIC_API_KEY": "  "}).anthropic_api_key is None
