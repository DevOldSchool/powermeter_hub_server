import pytest

from hub_commands import (
    mac_from_host,
    build_signed_command,
    resolve_command,
    SUPPORTED_COMMANDS,
)

# Reference host/MAC pair taken from the OEM firmware's hostname format
# "MAC[3].MAC[2].MAC[1].MAC[0:3].h3.sensornet.info".
REF_HOST = "2A.A9.A5.5410EC.h3.sensornet.info"
REF_MAC = "5410ECA5A92A"
REF_TS = "69244940:46"
REF_VERSION = "3.7.1"
# Independently computed MD5 of
# MAC + salt + TS + salt + VERSION + salt + CMD + salt (salt "6ya!89").
REF_PAIR_DIGEST = "e64f902384ce143ea9f07491d85ac206"


def test_mac_from_host_decodes_oem_hostname():
    assert mac_from_host(REF_HOST) == REF_MAC


def test_mac_from_host_ignores_port_and_case():
    assert mac_from_host("2a.a9.a5.5410ec.h3.sensornet.info:443") == REF_MAC


@pytest.mark.parametrize("host", ["", "sensornet.info", "a.b.c", "not-a-host"])
def test_mac_from_host_rejects_bad_hosts(host):
    assert mac_from_host(host) is None


def test_build_signed_command_matches_reference_vector():
    body = build_signed_command(REF_MAC, REF_TS, REF_VERSION, "PAIR")
    assert body == (REF_PAIR_DIGEST + "PAIR").encode("ascii")


def test_build_signed_command_only_hashes_ts_before_colon():
    with_offline = build_signed_command(REF_MAC, "69244940:46", REF_VERSION, "PAIR")
    without_offline = build_signed_command(REF_MAC, "69244940", REF_VERSION, "PAIR")
    assert with_offline == without_offline


def test_build_signed_command_is_case_insensitive_on_verb():
    assert build_signed_command(REF_MAC, REF_TS, REF_VERSION, "pair") == \
        build_signed_command(REF_MAC, REF_TS, REF_VERSION, "PAIR")


@pytest.mark.parametrize("cmd", SUPPORTED_COMMANDS)
def test_build_signed_command_structure(cmd):
    body = build_signed_command(REF_MAC, REF_TS, REF_VERSION, cmd)
    # 32 hex chars of digest, then the plain verb.
    assert body.endswith(cmd.encode())
    digest = body[:32].decode()
    assert len(digest) == 32 and all(c in "0123456789abcdef" for c in digest)


def test_build_signed_command_rejects_unsupported_verb():
    with pytest.raises(ValueError):
        build_signed_command(REF_MAC, REF_TS, REF_VERSION, "HEXFILE")


def test_build_signed_command_requires_mac():
    with pytest.raises(ValueError):
        build_signed_command("", REF_TS, REF_VERSION, "PAIR")


def test_resolve_command_returns_none_on_bad_host():
    assert resolve_command("bad-host", REF_TS, REF_VERSION, "PAIR") is None


def test_resolve_command_returns_none_on_bad_timestamp():
    # Non-hex X-TS must be swallowed, not raised.
    assert resolve_command(REF_HOST, "not-hex", REF_VERSION, "PAIR") is None


def test_resolve_command_happy_path():
    assert resolve_command(REF_HOST, REF_TS, REF_VERSION, "PAIR") == \
        (REF_PAIR_DIGEST + "PAIR").encode("ascii")
