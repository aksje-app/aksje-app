"""Test private PostgreSQL reachability without logging in."""
import ipaddress
import json
import socket
import struct

TARGETS = {
    "inside_production": "dpg-d7p6hvn7f7vs73dlgd40-a",
    "outside_production_control": "dpg-dce80a6gekts73au205g-a",
}

results = {}
for label, host in TARGETS.items():
    try:
        with socket.create_connection((host, 5432), timeout=5) as connection:
            private = ipaddress.ip_address(connection.getpeername()[0]).is_private
            connection.sendall(struct.pack("!II", 8, 80877103))
            results[label] = {
                "resource_id": host,
                "private_postgresql_reachable": private and connection.recv(1) == b"S",
            }
    except OSError as error:
        results[label] = {
            "resource_id": host,
            "private_postgresql_reachable": False,
            "error_type": type(error).__name__,
        }
print(json.dumps({"probe": "production-private-network", "results": results}))
raise SystemExit(0 if all(result["private_postgresql_reachable"] for result in results.values()) else 1)
