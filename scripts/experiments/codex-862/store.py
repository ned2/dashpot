"""Store the fixture's ``gh`` token in the fixture's keyring, for ``run.mjs``.

No ``gh auth login`` runs here. This writes the two entries it would: the service
``gh:<host>`` with the account's name, and with an empty name for the active
account. It asks the Secret Service on the bus that
``DBUS_SESSION_BUS_ADDRESS`` names, and refuses where that bus is not the
fixture's. The token comes on standard input and is never printed.

    python3 -I store.py <fixture root> <host> <account>
"""

from __future__ import annotations

import os
import sys

# The system Python's own module, in no environment of this checkout.
import dbus  # ty: ignore[import-not-found]

SERVICE = "org.freedesktop.secrets"
ROOT = "/org/freedesktop/secrets"


def main() -> None:
    root, host, account = sys.argv[1:]
    address = os.environ.get("DBUS_SESSION_BUS_ADDRESS")
    if "/dashpot-codex-862-" not in root or address != f"unix:path={root}/run/bus":
        raise SystemExit("the session bus is not the fixture's")
    token = sys.stdin.buffer.read()
    bus = dbus.bus.BusConnection(address)
    service = dbus.Interface(
        bus.get_object(SERVICE, ROOT), "org.freedesktop.Secret.Service"
    )
    _, session = service.OpenSession("plain", dbus.String("", variant_level=1))
    collection = dbus.Interface(
        bus.get_object(SERVICE, service.ReadAlias("default")),
        "org.freedesktop.Secret.Collection",
    )
    for username in ("", account):
        attributes = {"service": f"gh:{host}", "username": username}
        collection.CreateItem(
            {
                "org.freedesktop.Secret.Item.Label": "Fixture",
                "org.freedesktop.Secret.Item.Attributes": dbus.Dictionary(
                    attributes, signature="ss"
                ),
            },
            dbus.Struct(
                (session, dbus.ByteArray(), dbus.ByteArray(token), "text/plain"),
                signature="oayays",
            ),
            True,
        )


if __name__ == "__main__":
    main()
