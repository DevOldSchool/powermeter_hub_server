"""
Experimental: signed server->hub commands for Efergy H2/H3 hubs.

The OEM firmware (observed on H3, firmware 3.7.1) accepts a small set of
commands from the server in the body of the HTTP response to the hub's POST
to /h3 or /h3bulk. The command is authenticated with an MD5 of the hub MAC,
a fixed salt, the request timestamp (X-TS), the firmware version (X-Version)
and the command verb. The hub ignores a reply whose hash does not match.

Known verbs (from disassembly of the OEM image and the efergy-unchained
project, which verified HEXFILE and REBOOT against real hardware):

    PAIR         Clear the stored transmitter IDs and enter pairing mode so a
                 new transmitter can be learned (press its link button).
    PROMISCUOUS  Reported to make the hub accept/report all transmitters
                 regardless of the stored pair list. Not yet confirmed on
                 hardware -- treat as experimental.
    REBOOT       Reboot the hub.
    HEXFILE      Begin a firmware update (not emitted here).

This is OFF by default and gated behind config. It is intended for operators
who want to re-pair a second-hand hub without the (now dead) Efergy cloud.
See issue #33.
"""
import hashlib
import logging
import re

# Commands this server is willing to emit. HEXFILE is deliberately excluded:
# it starts a firmware transfer and needs an image, which is out of scope here.
SUPPORTED_COMMANDS = ("PAIR", "PROMISCUOUS", "REBOOT")

# Fixed salt baked into the OEM firmware. Overridable via config in case other
# firmware revisions differ.
DEFAULT_COMMAND_SALT = "6ya!89"

_MAC_RE = re.compile(r"^[0-9A-Fa-f]{12}$")


def mac_from_host(host: str) -> str | None:
    """
    Recover the hub MAC from the Host header.

    The hub uses hostnames like ``2A.A9.A5.5410EC.h3.sensornet.info`` where the
    MAC (``5410ECA5A92A``) is encoded as ``MAC[3].MAC[2].MAC[1].MAC[0:3]`` --
    i.e. the last three bytes (as a block) first, then bytes 2, 1, 0 reversed.

    Returns the 12-char uppercase MAC, or None if the host does not match.
    """
    if not host:
        return None
    parts = host.split(":", 1)[0].split(".")
    if len(parts) < 4:
        return None
    first = parts[:4]
    mac = (first[3] + first[2] + first[1] + first[0]).upper()
    return mac if _MAC_RE.match(mac) else None


def _timestamp_hex(x_ts: str) -> str:
    """
    Normalise the X-TS header to the 8-digit uppercase hex the hash expects.

    X-TS looks like ``69244940:46`` (uptime hex : offline seconds). Only the
    part before the colon is hashed.
    """
    raw = (x_ts or "").split(":", 1)[0].strip()
    value = int(raw, 16)
    return f"{value:08X}"


def build_signed_command(
    mac: str,
    x_ts: str,
    x_version: str,
    command: str,
    salt: str = DEFAULT_COMMAND_SALT,
) -> bytes:
    """
    Build the signed response body for a hub command.

    The body is ``md5hex(MAC + salt + TS + salt + VERSION + salt + CMD + salt)``
    followed by the plain command verb, matching the OEM firmware's verifier.

    Raises ValueError if required inputs are missing or malformed.
    """
    command = command.upper()
    if command not in SUPPORTED_COMMANDS:
        raise ValueError(f"Unsupported hub command: {command!r}")
    if not mac:
        raise ValueError("MAC is required to sign a hub command")

    ts_hex = _timestamp_hex(x_ts)
    payload = f"{mac.upper()}{salt}{ts_hex}{salt}{x_version}{salt}{command}{salt}"
    digest = hashlib.md5(payload.encode("ascii")).hexdigest()
    return digest.encode("ascii") + command.encode("ascii")


def resolve_command(host: str, x_ts: str, x_version: str, command: str,
                    salt: str = DEFAULT_COMMAND_SALT) -> bytes | None:
    """
    Convenience wrapper: derive the MAC from the Host header and build the
    signed command, logging and returning None on any problem rather than
    raising, so a misconfiguration can never break normal data handling.
    """
    try:
        mac = mac_from_host(host)
        if mac is None:
            logging.warning(
                "Hub command %s requested but MAC could not be read from Host %r",
                command, host,
            )
            return None
        return build_signed_command(mac, x_ts, x_version, command, salt)
    except (ValueError, KeyError) as e:
        logging.warning("Could not build hub command %s: %s", command, e)
        return None
