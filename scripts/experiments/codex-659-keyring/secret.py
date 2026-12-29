"""Store or measure one synthetic secret in the fixture's keyring, for ``run.mjs``.

It stands for what any other program keeps in the same keyring. It asks the
Secret Service on the bus ``DBUS_SESSION_BUS_ADDRESS`` names, and refuses where
that bus is not in the fixture. ``store`` reads the value from standard input;
``length`` prints the length of the value it finds, never the value.
"""

from __future__ import annotations

import os
import sys

# The system Python's own module, in no environment of this checkout.
import dbus  # ty: ignore[import-not-found]

ATTRIBUTES = {"application": "dashpot-659-other-program"}
SERVICE = "org.freedesktop.secrets"
ROOT = "/org/freedesktop/secrets"


def main() -> None:
    address = os.environ["DBUS_SESSION_BUS_ADDRESS"]
    if "/dashpot-codex-659-keyring-" not in address:
        raise SystemExit("the session bus is not the fixture's")
    bus = dbus.bus.BusConnection(address)
    service = dbus.Interface(
        bus.get_object(SERVICE, ROOT), "org.freedesktop.Secret.Service"
    )
    _, session = service.OpenSession("plain", dbus.String("", variant_level=1))
    if sys.argv[1] == "store":
        collection = dbus.Interface(
            bus.get_object(SERVICE, service.ReadAlias("default")),
            "org.freedesktop.Secret.Collection",
        )
        collection.CreateItem(
            {
                "org.freedesktop.Secret.Item.Label": "Fixture",
                "org.freedesktop.Secret.Item.Attributes": dbus.Dictionary(
                    ATTRIBUTES, signature="ss"
                ),
            },
            dbus.Struct(
                (
                    session,
                    dbus.ByteArray(),
                    dbus.ByteArray(sys.stdin.buffer.read()),
                    "text/plain",
                ),
                signature="oayays",
            ),
            True,
        )
        return
    unlocked, _ = service.SearchItems(ATTRIBUTES)
    secrets = service.GetSecrets(unlocked, session)
    print(len(next(iter(secrets.values()))[2]))


if __name__ == "__main__":
    main()
