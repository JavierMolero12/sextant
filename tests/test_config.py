from pathlib import Path

from sextant.config import load_settings


def test_defaults():
    s = load_settings({})
    assert s.model == "claude-sonnet-5-5"
    assert s.max_steps == 20
    assert s.aws_profile == "sextant-readonly"
    assert s.aws_region == "eu-north-1"
    assert s.infra_dir is None


def test_overrides():
    s = load_settings({"INFRA_DIR": "C:/x", "SEXTANT_MAX_STEPS": "5"})
    assert s.infra_dir == Path("C:/x")
    assert s.max_steps == 5


def test_blank_secret_is_missing():
    assert load_settings({"ANTHROPIC_API_KEY": "  "}).anthropic_api_key is None


def test_state_bucket_is_optional():
    assert load_settings({}).tf_state_bucket is None
    assert load_settings({"TF_STATE_BUCKET": "  "}).tf_state_bucket is None
    assert load_settings({"TF_STATE_BUCKET": " my-bucket "}).tf_state_bucket == "my-bucket"


def test_demo_mode_is_off_unless_asked():
    assert load_settings({}).demo is False
    for on in ("1", "true", "sí", "yes", " TRUE "):
        assert load_settings({"SEXTANT_DEMO": on}).demo is True
    for off in ("0", "false", "no", ""):
        assert load_settings({"SEXTANT_DEMO": off}).demo is False
