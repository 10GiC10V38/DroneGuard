"""
DroneGuard SITL - Drone Side Script
Connects to ArduPilot SITL, reads GPS from the simulated vehicle,
and sends location data to the network controller via TCP socket.

Security Observation Points:
  Point A: GPS data read from vehicle (onboard integrity)
  Point B: s.sendall(location) - data in transit (transmission security)
  Point C: RTL command received from controller (command validation)

Usage: First launch SITL with `sim_vehicle.py -v ArduCopter --console --map`
       Then run this script: `python sitl_drones.py`
"""

from dronekit import connect, VehicleMode
import socket
import time
import struct

# ── Configuration ──────────────────────────────────────────────
SITL_CONNECTION = '127.0.0.1:14550'   # MAVLink SITL endpoint
CONTROLLER_HOST = '127.0.0.1'         # Network controller address
CONTROLLER_PORT = 65432
GPS_SEND_INTERVAL = 2                 # seconds between GPS reports

# ── Connect to SITL ───────────────────────────────────────────
print("[DRONE] Connecting to SITL at %s ..." % SITL_CONNECTION)
vehicle = connect(SITL_CONNECTION, wait_ready=True)
print("[DRONE] Connected. Vehicle status:")
print("  Firmware : %s" % vehicle.version)
print("  Mode     : %s" % vehicle.mode.name)
print("  Armed    : %s" % vehicle.armed)
print("  GPS fix  : %s" % vehicle.gps_0.fix_type)

# ── Connect to Network Controller ─────────────────────────────
print("[DRONE] Connecting to controller at %s:%d ..." % (CONTROLLER_HOST, CONTROLLER_PORT))
s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
s.connect((CONTROLLER_HOST, CONTROLLER_PORT))
print("[DRONE] Connected to controller.\n")


def send_location():
    """
    Read GPS from SITL vehicle and send to network controller.
    Returns False if RTL was triggered, True to keep running.
    """
    loc = vehicle.location.global_relative_frame
    lat = loc.lat
    lon = loc.lon
    alt = loc.alt if loc.alt else 0.0

    # ┌─────────────────────────────────────────────────────────┐
    # │  POINT A — Onboard Integrity                           │
    # │  Raw GPS values as read from the vehicle object.       │
    # │  SECURITY NOTE: In real hardware, this data comes from │
    # │  an unencrypted serial link (UART) between the GPS     │
    # │  module and the companion computer. An attacker with   │
    # │  physical access could inject fake NMEA sentences.     │
    # └─────────────────────────────────────────────────────────┘
    print("[POINT A] Raw GPS from vehicle:")
    print("          Lat = %.7f, Lon = %.7f, Alt = %.2f" % (lat, lon, alt))

    # Format location as plain-text string (matching original protocol)
    lat_str = "%.7f" % lat
    lon_str = "%.7f" % lon
    location_payload = "%s,%s,%.2f" % (lat_str, lon_str, alt)
    raw_bytes = location_payload.encode('utf-8')

    # ┌─────────────────────────────────────────────────────────┐
    # │  POINT B — Transmission Security                       │
    # │  Data sent as raw bytes over TCP.                      │
    # │  SECURITY NOTE: No encryption (TLS), no authentication,│
    # │  no integrity check (HMAC). Any MitM on the network    │
    # │  can read, modify, or replay these coordinates.        │
    # └─────────────────────────────────────────────────────────┘
    print("[POINT B] Sending over TCP (raw): %s" % raw_bytes)
    print("          Bytes on wire: %s" % raw_bytes.hex())
    s.sendall(raw_bytes)

    # Wait for controller response
    s.settimeout(5.0)
    try:
        response = s.recv(1024)
    except socket.timeout:
        print("[DRONE] No response from controller (timeout).\n")
        return True

    resp_text = response.decode('utf-8')

    # ┌─────────────────────────────────────────────────────────┐
    # │  POINT C — Command Validation                          │
    # │  Incoming command from the controller.                 │
    # │  SECURITY NOTE: No authentication on who sent this.    │
    # │  Any device that can reach this socket can send "RTL"  │
    # │  and force the drone to return home. No signing, no    │
    # │  challenge-response, no command sequence numbering.    │
    # └─────────────────────────────────────────────────────────┘
    print("[POINT C] Controller response: '%s'" % resp_text)
    print("          Raw bytes received: %s" % response.hex())

    if resp_text == "RTL":
        print("\n[ALERT] Drone is in Security-Sensitive Area!")
        print("[DRONE] Executing RTL (Return-To-Launch)...")
        vehicle.mode = VehicleMode("RTL")
        s.sendall(b"RTL Executed")
        print("[DRONE] RTL acknowledged to controller.")
        return False
    else:
        print("[DRONE] Status: OK — continuing mission.\n")
        return True


# ── Main Loop ─────────────────────────────────────────────────
print("=" * 60)
print("  DroneGuard SITL — Monitoring Data Flow")
print("  Watch Points A → B → C for security analysis")
print("=" * 60 + "\n")

try:
    while True:
        keep_going = send_location()
        if not keep_going:
            break
        time.sleep(GPS_SEND_INTERVAL)
except KeyboardInterrupt:
    print("\n[DRONE] Interrupted by user.")
finally:
    s.close()
    vehicle.close()
    print("[DRONE] Connections closed.")
