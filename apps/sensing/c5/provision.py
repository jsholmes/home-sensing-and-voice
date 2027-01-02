"""Generate a private NVS identity with the ESP-IDF environment."""

import ipaddress
import re
import sys
from getpass import getpass
from pathlib import Path


def make_image(folder, address, ssid, password):
    from esp_idf_nvs_partition_gen import nvs_partition_gen as nvs

    if not 1 <= len(ssid.encode()) <= 32 or not 8 <= len(password.encode()) <= 63:
        raise ValueError("Expected SSID and WPA2/3 personal passphrase")
    if "\0" in ssid + password:
        raise ValueError("NUL in input")
    host = ipaddress.IPv4Address(address)
    if not host.is_private or host.is_loopback:
        raise ValueError("Supply a private receiver address")
    token = (folder / "token").read_text().strip()
    if not re.fullmatch("[a-f0-9]{64}", token):
        raise ValueError("Expected a 32-byte token in hex")
    ca = (folder / "anchor.pem").read_text()
    if (
        "PRIVATE" in ca
        or not ca.startswith("-----BEGIN CERTIFICATE-----")
        or len(ca) > 2046
    ):
        raise ValueError("Invalid public CA")
    path = folder / "identity.bin"
    if folder.stat().st_mode & 0o077:
        raise ValueError("Use a private directory (0700)")
    with path.open("xb") as out:
        path.chmod(0o600)
        # The last 4 KiB is reserved by the NVS writer.
        with nvs.nvs_open(out, 0x5000, nvs.Page.VERSION2) as part:
            part.write_namespace("node")
            for key, value in [
                ("ssid", ssid),
                ("pass", password),
                ("host", str(host)),
                ("token", "Bearer " + token),
                ("anchor", ca),
            ]:
                part.write_entry(key, value, "string")
    if path.stat().st_size != 0x6000:
        raise ValueError("Unexpected image size")


if __name__ == "__main__":
    make_image(
        Path(sys.argv[1]), sys.argv[2], getpass("SSID: "), getpass("Wi-Fi passphrase: ")
    )
