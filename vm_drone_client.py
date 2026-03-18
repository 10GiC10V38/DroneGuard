"""
DroneGuard VM - Drone Client (runs inside OP-TEE Normal World)
Simulates the RPi companion computer behavior:
  1. Reads GPS from a serial port (simulated via /dev/ttyAMA1 or stdin)
  2. Sends coordinates over TCP to the controller on the host
  3. Receives RTL or OK commands

This script is meant to be run under strace to observe
the exact kernel syscall path for each operation.

Usage:
  # Basic run:
  python3 vm_drone_client.py

  # Under strace (observe all syscalls):
  strace -f -e trace=read,write,recv,send,connect,socket,open,openat \
         -T python3 vm_drone_client.py

  # With timing per syscall:
  strace -f -T -r python3 vm_drone_client.py
"""

import socket
import time
import os

# ── Configuration ──────────────────────────────────────────
# Host machine IP from inside QEMU SLiRP network
CONTROLLER_HOST = '10.0.2.2'
CONTROLLER_PORT = 65432
GPS_SEND_INTERVAL = 2

# Simulated GPS coordinates (same as SITL default location)
# In real RPi, these come from /dev/serial0 (GPS UART)
SIMULATED_GPS = [
    (-35.3632622, 149.1652375, 0.50),   # Inside geofence → RTL
    (-35.3580000, 149.1650000, 1.00),   # Outside geofence → OK
    (-35.3650000, 149.1650000, 1.50),   # Inside geofence → RTL
]

def read_gps_simulated(index):
    """
    Simulate reading GPS from serial port.
    In real hardware: open(/dev/serial0) → read() → parse NMEA GPRMC
    Here we return pre-defined coordinates.
    """
    coords = SIMULATED_GPS[index % len(SIMULATED_GPS)]
    print("[POINT A] GPS Read (simulated serial /dev/serial0):")
    print("          Lat = %.7f, Lon = %.7f, Alt = %.2f" % coords)
    return coords


def send_to_controller(sock, lat, lon, alt):
    """
    Send GPS coordinates to ground controller over TCP.
    This is the exact same format as the real Drones.py
    """
    payload = "%.7f,%.7f,%.2f" % (lat, lon, alt)
    raw_bytes = payload.encode('utf-8')

    print("[POINT B] Sending over TCP (raw): %s" % raw_bytes)
    print("          Bytes on wire: %s" % raw_bytes.hex())
    print("          Socket fd: %d" % sock.fileno())
    print("          Dest: %s:%d" % (CONTROLLER_HOST, CONTROLLER_PORT))

    sock.sendall(raw_bytes)
    return raw_bytes


def receive_command(sock):
    """
    Receive command from controller.
    Watch strace: this is recv() syscall on the TCP socket fd
    """
    sock.settimeout(5.0)
    try:
        response = sock.recv(1024)
    except socket.timeout:
        print("[DRONE] No response (timeout).\n")
        return None

    resp_text = response.decode('utf-8')
    print("[POINT C] Controller response: '%s'" % resp_text)
    print("          Raw bytes received: %s" % response.hex())
    return resp_text


# ── Main ─────────────────────────────────────────────────
print("=" * 60)
print("  DroneGuard VM — RPi Companion Computer Simulation")
print("  PID: %d" % os.getpid())
print("  Observe syscalls with strace for kernel-level flow")
print("=" * 60 + "\n")

# Step 1: Create TCP socket
print("[DRONE] Creating TCP socket...")
s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
print("[DRONE] Socket created, fd=%d" % s.fileno())

# Step 2: Connect to controller on host
print("[DRONE] Connecting to controller at %s:%d ..." % (CONTROLLER_HOST, CONTROLLER_PORT))
s.connect((CONTROLLER_HOST, CONTROLLER_PORT))
print("[DRONE] Connected.\n")

# Step 3: GPS read → TCP send → command receive loop
try:
    index = 0
    while True:
        print("─" * 40)
        print("[CYCLE %d]" % (index + 1))

        # POINT A: Read GPS
        lat, lon, alt = read_gps_simulated(index)

        # POINT B: Send to controller
        send_to_controller(s, lat, lon, alt)

        # POINT C: Receive command
        cmd = receive_command(s)
        if cmd is None:
            index += 1
            continue

        if cmd == "RTL":
            print("\n[ALERT] RTL received from controller!")
            print("[DRONE] In real hardware: vehicle.mode = VehicleMode('RTL')")
            print("[DRONE] This would trigger MAVLink COMMAND_LONG → Pixhawk")
            s.sendall(b"RTL Executed")
            print("[DRONE] RTL acknowledged.\n")
            break
        else:
            print("[DRONE] Status: OK — continuing.\n")

        index += 1
        time.sleep(GPS_SEND_INTERVAL)

except KeyboardInterrupt:
    print("\n[DRONE] Interrupted.")
finally:
    s.close()
    print("[DRONE] Socket closed.")
