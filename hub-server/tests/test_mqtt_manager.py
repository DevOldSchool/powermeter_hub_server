import pytest

import mqtt_manager
from mqtt_manager import MQTTManager


@pytest.fixture
def published():
    """(topic, payload) pairs the manager fixture publishes."""
    return []


@pytest.fixture
def manager(monkeypatch, published):
    """An MQTTManager with discovery enabled that records publishes instead of sending them."""
    monkeypatch.setattr(mqtt_manager, "HA_DISCOVERY", True)
    manager = MQTTManager()  # MQTT_ENABLED is false in tests, so no broker connection is made
    manager.enabled = True
    manager.discovery_enabled = True
    monkeypatch.setattr(manager, "publish", lambda topic, payload, retain=False: published.append((topic, payload)))
    return manager


def discovery_devices(published):
    """Return the device block of each power discovery payload, keyed by config topic."""
    return {
        topic: payload["device"]
        for topic, payload in published
        if isinstance(payload, dict) and payload.get("unique_id", "").endswith("_power")
    }


@pytest.mark.parametrize("firmware_version", [None, ""])
def test_power_discovery_omits_unknown_sw_version(manager, published, firmware_version):
    manager.publish_power_discovery(
        "efergy_h3_747952", "747952", "home/efergy/efergy_h3_747952/power", "h3", firmware_version
    )

    device = discovery_devices(published)["homeassistant/sensor/efergy_h3_747952/config"]
    assert "sw_version" not in device
    assert device["hw_version"] == "h3"


def test_power_discovery_includes_known_sw_version(manager, published):
    manager.publish_power_discovery(
        "efergy_h3_747952", "747952", "home/efergy/efergy_h3_747952/power", "h3", "3.0.1"
    )

    device = discovery_devices(published)["homeassistant/sensor/efergy_h3_747952/config"]
    assert device["sw_version"] == "3.0.1"


def test_startup_discovery_omits_sw_version_for_label_without_firmware(manager, published):
    """Labels stored before the firmware_version column existed have a None firmware (issue #30)."""
    labels = [{"label": "efergy_h3_747952", "firmware_version": None}]

    manager.publish_startup_discovery(labels)

    device = discovery_devices(published)["homeassistant/sensor/efergy_h3_747952/config"]
    assert "sw_version" not in device
