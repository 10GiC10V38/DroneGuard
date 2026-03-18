"""
DroneGuard SITL - Network Controller Script
Acts as the security gateway. Receives GPS coordinates from drones,
performs geofence boundary checks, and sends RTL commands if violated.

Logs every byte received and sent for security analysis.

Usage: Run this BEFORE sitl_drones.py
       `python sitl_controller.py`
"""

import socket
import time

# ── Configuration ──────────────────────────────────────────────
HOST = '0.0.0.0'    # Listen on all interfaces (VM connects from 10.0.2.x)
PORT = 65432
DRONE_ID_START = 100

# ── Geofence Boundaries ───────────────────────────────────────
# Default SITL spawns the vehicle near -35.363261, 149.165230 (Canberra, AU)
# Adjust these to trigger RTL during your tests.
#
# Original boundary (from hardware version):
#   lat_min: 0.7100 <= lat <= 0.7999  (minute component)
#   lon_min: 20.4000 <= lon <= 20.8000
#
# For SITL testing, we use the full decimal-degree coordinates.
# Default SITL location is lat=-35.3632621, lon=149.1652374
# Set a geofence box around that area to test triggering:

GEOFENCE = {
    'lat_min': -35.3700,
    'lat_max': -35.3600,
    'lon_min': 149.1600,
    'lon_max': 149.1700,
}

print("=" * 60)
print("  DroneGuard SITL — Network Controller")
print("  Geofence: lat [%.4f, %.4f], lon [%.4f, %.4f]" % (
    GEOFENCE['lat_min'], GEOFENCE['lat_max'],
    GEOFENCE['lon_min'], GEOFENCE['lon_max']))
print("=" * 60 + "\n")


def check_geofence(lat, lon):
    """Returns True if drone is INSIDE the restricted zone."""
    return (GEOFENCE['lat_min'] <= lat <= GEOFENCE['lat_max'] and
            GEOFENCE['lon_min'] <= lon <= GEOFENCE['lon_max'])


# ── Server Loop ───────────────────────────────────────────────
drone_id = DRONE_ID_START

with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as srv:
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind((HOST, PORT))
    srv.listen(5)
    print("[CTRL] Listening on %s:%d ...\n" % (HOST, PORT))

    while True:
        conn, addr = srv.accept()
        drone_id += 1
        print("[CTRL] ── Drone #%d connected from %s ──" % (drone_id, addr))

        with conn:
            try:
                while True:
                    # Receive location payload
                    raw = conn.recv(1024)
                    if not raw:
                        print("[CTRL] Drone #%d disconnected.\n" % drone_id)
                        break

                    payload = raw.decode('utf-8')
                    print("\n[CTRL] ── Incoming Data ──")
                    print("  Raw bytes : %s" % raw.hex())
                    print("  Decoded   : '%s'" % payload)

                    # Parse "lat,lon,alt" format
                    try:
                        parts = payload.split(',')
                        lat = float(parts[0])
                        lon = float(parts[1])
                        alt = float(parts[2]) if len(parts) > 2 else 0.0
                    except (ValueError, IndexError) as e:
                        # ─── SECURITY NOTE ─────────────────────────────
                        # Malformed data could be a fuzzing/injection
                        # attempt. In production, log and drop.
                        # ───────────────────────────────────────────────
                        print("  [WARN] Failed to parse payload: %s" % e)
                        print("  [WARN] Possible malformed/injected data!")
                        conn.sendall(b"ERR")
                        continue

                    print("  Parsed    : lat=%.7f, lon=%.7f, alt=%.2f" % (lat, lon, alt))

                    # Geofence check
                    inside = check_geofence(lat, lon)
                    print("  Geofence  : %s" % ("VIOLATION" if inside else "OK"))

                    if inside:
                        print("\n  [ALERT] Drone #%d is in restricted zone!" % drone_id)
                        print("  [CTRL]  Sending RTL command...")
                        print("  [CTRL]  RTL bytes: %s" % b"RTL".hex())
                        conn.sendall(b"RTL")

                        # Wait for acknowledgment
                        ack = conn.recv(1024)
                        print("  [CTRL]  ACK received: '%s'" % ack.decode('utf-8'))
                        print("  [CTRL]  Drone #%d RTL confirmed.\n" % drone_id)
                        break
                    else:
                        conn.sendall(b"OK")

            except ConnectionResetError:
                print("[CTRL] Drone #%d connection reset.\n" % drone_id)
            except Exception as e:
                print("[CTRL] Error with drone #%d: %s\n" % (drone_id, e))

        print("[CTRL] Waiting for next drone...\n")
