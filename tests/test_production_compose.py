from pathlib import Path

import yaml


def test_production_web_alias_is_attached_to_app_service():
    compose_path = Path(__file__).parents[1] / "compose.pileated.yaml"
    compose = yaml.safe_load(compose_path.read_text())

    app = compose["services"]["app"]
    assert app["ports"] == ["127.0.0.1:8085:8000"]
    assert app["networks"]["web"]["aliases"] == ["holiday-characters"]
    assert app["networks"]["app_private"] == {}
    assert app["networks"]["inference"] == {}
    assert compose["networks"]["web"] == {"external": True, "name": "web"}
