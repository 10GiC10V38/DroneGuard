"""
DroneGuard VM — Full RPi Companion Computer Simulation
Exercises ALL THREE data flows through real syscalls:

  Flow 1: read()  from /dev/serial0   — GPS NMEA input
  Flow 2: sendto()/recvfrom() on TCP  — Controller communication
  Flow 3: write() to /dev/ttyACM0     — MAVLink command to Pixhawk

Run vm_serial_emulator.py first to create the virtual serial ports.
Run vm_controller.py on the host first.

Usage:
  # Basic:
  python3 vm_drone_full.py

  # Full strace (all 3 flows visible):
  strace -f -e trace=open,openat,read,write,socket,connect,sendto,recvfrom,close \
         -T python3 vm_drone_full.py

  # With file descriptor tracking:
  strace -f -y -T python3 vm_drone_full.py
         (-y shows fd paths like read(3</dev/serial0>, ...))
"""

import os
import socket
import time
import struct

# ── Configuration ──────────────────────────────────────────
GPS_SERIAL_PORT = "/dev/serial0"       # Flow 1: GPS UART input
PIXHAWK_SERIAL_PORT = "/dev/ttyACM0"   # Flow 3: MAVLink output
CONTROLLER_HOST = "10.0.2.2"           # Flow 2: Ground controller
CONTROLLER_PORT = 65432
GPS_READ_INTERVAL = 2


# ── Flow 1: GPS Serial Read ───────────────────────────────

def parse_gprmc(line):
    """
    Parse NMEA GPRMC sentence into lat/lon.
    Format: $GPRMC,time,status,lat,N/S,lon,E/W,...*checksum
    This is exactly what read_gps.py does on the real RPi.
    """
    if not line.startswith("$GPRMC"):
        return None

    parts = line.strip().split(",")
    if len(parts) < 7 or parts[2] != "A":  # A = valid fix
        return None

    # Convert NMEA ddmm.mmmm to decimal degrees
    raw_lat = float(parts[3])
    lat_deg = int(raw_lat / 100)
    lat_min = raw_lat - (lat_deg * 100)
    lat = lat_deg + lat_min / 60.0
    if parts[4] == "S":
        lat = -lat

    raw_lon = float(parts[5])
    lon_deg = int(raw_lon / 100)
    lon_min = raw_lon - (lon_deg * 100)
    lon = lon_deg + lon_min / 60.0
    if parts[6] == "W":
        lon = -lon

    return (lat, lon, 0.50)  # altitude not in GPRMC


def read_gps(gps_fd):
    """
    Read NMEA sentences from the GPS serial port.
    Drains buffered data and returns the LATEST complete sentence.
    Syscalls: read(gps_fd, ...) — uses bulk read for efficiency
    """
    # Read all available buffered data in one syscall
    import select
    buf = b""

    # Drain the buffer — read everything available
    while True:
        ready, _, _ = select.select([gps_fd], [], [], 0.0)
        if not ready:
            break
        chunk = os.read(gps_fd, 4096)
        if not chunk:
            break
        buf += chunk

    # If buffer was empty, wait for one fresh sentence
    if not buf:
        while True:
            byte = os.read(gps_fd, 1)
            if not byte:
                return None
            buf += byte
            if buf.endswith(b"\r\n"):
                break

    # Extract the LAST complete NMEA sentence (most recent GPS fix)
    lines = buf.decode("ascii", errors="replace").strip().split("\n")
    for line in reversed(lines):
        line = line.strip()
        if line.startswith("$GPRMC"):
            return line + "\r\n"

    return None


# ── Flow 3: MAVLink to Pixhawk ────────────────────────────

def build_mavlink_set_mode(mode_id):
    """
    Build a MAVLink v1 SET_MODE command.
    This is a simplified version of what dronekit does when you set:
      vehicle.mode = VehicleMode("RTL")

    MAVLink v1 packet structure:
      0xFE | payload_len | seq | sys_id | comp_id | msg_id | payload | crc
    """
    # MAVLink SET_MODE (msg_id=11)
    # Payload: target_system(1) + base_mode(1) + custom_mode(4)
    header = 0xFE           # MAVLink v1 start
    payload_len = 6
    seq = 0
    sys_id = 255            # GCS system ID
    comp_id = 0             # Component ID
    msg_id = 11             # SET_MODE

    # RTL mode = custom_mode 6 in ArduCopter
    target_system = 1
    base_mode = 209         # MAV_MODE_FLAG_CUSTOM_MODE_ENABLED | SAFETY_ARMED
    custom_mode = mode_id   # 6 = RTL

    payload = struct.pack("<BBi", target_system, base_mode, custom_mode)
    packet = struct.pack("<BBBBB", header, payload_len, seq, sys_id, comp_id)
    packet += struct.pack("<B", msg_id)
    packet += payload

    # Simplified CRC (real MAVLink uses X.25 CRC)
    crc = sum(packet[1:]) & 0xFFFF
    packet += struct.pack("<H", crc)

    return packet


def send_mavlink_rtl(pixhawk_fd):
    """
    Write MAVLink RTL command to Pixhawk serial port.
    Syscalls: write(pixhawk_fd, ...)
    """
    RTL_MODE_ID = 6
    packet = build_mavlink_set_mode(RTL_MODE_ID)

    print("[FLOW 3] Writing MAVLink SET_MODE(RTL) to Pixhawk")
    print("[FLOW 3]   fd: %d (%s)" % (pixhawk_fd, PIXHAWK_SERIAL_PORT))
    print("[FLOW 3]   Packet: %s" % packet.hex())
    print("[FLOW 3]   Length: %d bytes" % len(packet))

    os.write(pixhawk_fd, packet)
    return packet


# ── Main ───────────────────────────────────────────────────

print("=" * 60)
print("  DroneGuard VM — Full 3-Flow RPi Simulation")
print("  PID: %d" % os.getpid())
print("=" * 60 + "\n")

# ── Open Flow 1: GPS Serial Port ──────────────────────────
print("[FLOW 1] Opening GPS serial port: %s" % GPS_SERIAL_PORT)
try:
    gps_fd = os.open(GPS_SERIAL_PORT, os.O_RDONLY | os.O_NOCTTY)
    print("[FLOW 1] GPS fd = %d" % gps_fd)
except OSError as e:
    print("[FLOW 1] ERROR: Cannot open %s: %s" % (GPS_SERIAL_PORT, e))
    print("[FLOW 1] Did you start vm_serial_emulator.py first?")
    exit(1)

# ── Open Flow 3: Pixhawk Serial Port ─────────────────────
print("[FLOW 3] Opening Pixhawk serial port: %s" % PIXHAWK_SERIAL_PORT)
try:
    pixhawk_fd = os.open(PIXHAWK_SERIAL_PORT, os.O_WRONLY | os.O_NOCTTY)
    print("[FLOW 3] Pixhawk fd = %d" % pixhawk_fd)
except OSError as e:
    print("[FLOW 3] ERROR: Cannot open %s: %s" % (PIXHAWK_SERIAL_PORT, e))
    print("[FLOW 3] Did you start vm_serial_emulator.py first?")
    exit(1)

# ── Open Flow 2: TCP Socket to Controller ─────────────────
print("[FLOW 2] Creating TCP socket to controller")
tcp_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
tcp_fd = tcp_sock.fileno()
print("[FLOW 2] TCP fd = %d" % tcp_fd)
print("[FLOW 2] Connecting to %s:%d ..." % (CONTROLLER_HOST, CONTROLLER_PORT))
tcp_sock.connect((CONTROLLER_HOST, CONTROLLER_PORT))
print("[FLOW 2] Connected.\n")

# ── Summary of File Descriptors ───────────────────────────
print("─" * 60)
print("  FILE DESCRIPTOR MAP (what strace fd numbers mean)")
print("  fd=0  stdin")
print("  fd=1  stdout")
print("  fd=2  stderr")
print("  fd=%d  GPS serial  (%s)  ← Flow 1 read()" % (gps_fd, GPS_SERIAL_PORT))
print("  fd=%d  Pixhawk     (%s)  ← Flow 3 write()" % (pixhawk_fd, PIXHAWK_SERIAL_PORT))
print("  fd=%d  TCP socket  (%s:%d)      ← Flow 2 send/recv" % (tcp_fd, CONTROLLER_HOST, CONTROLLER_PORT))
print("─" * 60 + "\n")

# ── Main Loop ─────────────────────────────────────────────
cycle = 0
try:
    while True:
        cycle += 1
        print("━" * 60)
        print("  CYCLE %d" % cycle)
        print("━" * 60)

        # ── FLOW 1: Read GPS from serial ──────────────────
        print("\n[FLOW 1] Reading NMEA from GPS serial (fd=%d)..." % gps_fd)
        nmea_line = read_gps(gps_fd)
        if nmea_line is None:
            print("[FLOW 1] No data from GPS.")
            time.sleep(1)
            continue

        print("[FLOW 1] NMEA sentence: %s" % nmea_line.strip())
        print("[FLOW 1] Raw bytes: %s" % nmea_line.encode('ascii').hex())

        coords = parse_gprmc(nmea_line)
        if coords is None:
            print("[FLOW 1] Not a valid GPRMC fix, skipping.")
            continue

        lat, lon, alt = coords
        print("[FLOW 1] Parsed: lat=%.7f, lon=%.7f, alt=%.2f" % (lat, lon, alt))

        # ── FLOW 2: Send GPS to controller ────────────────
        payload = "%.7f,%.7f,%.2f" % (lat, lon, alt)
        raw_bytes = payload.encode('utf-8')

        print("\n[FLOW 2] Sending GPS to controller (fd=%d)" % tcp_fd)
        print("[FLOW 2] Payload: %s" % raw_bytes)
        print("[FLOW 2] Hex: %s" % raw_bytes.hex())
        tcp_sock.sendall(raw_bytes)

        # ── FLOW 2: Receive command from controller ───────
        tcp_sock.settimeout(5.0)
        try:
            response = tcp_sock.recv(1024)
        except socket.timeout:
            print("[FLOW 2] Timeout waiting for controller.")
            continue

        cmd = response.decode('utf-8')
        print("[FLOW 2] Response: '%s' (hex: %s)" % (cmd, response.hex()))

        if cmd == "RTL":
            print("\n[ALERT] ═══ RTL COMMAND RECEIVED ═══")

            # ── FLOW 3: Send MAVLink RTL to Pixhawk ───────
            packet = send_mavlink_rtl(pixhawk_fd)

            # Acknowledge to controller
            tcp_sock.sendall(b"RTL Executed")
            print("[FLOW 2] RTL acknowledged to controller.")
            print("\n[COMPLETE] All 3 flows exercised in this cycle.")
            break
        else:
            print("[FLOW 2] Status OK — continuing mission.\n")

        time.sleep(GPS_READ_INTERVAL)

except KeyboardInterrupt:
    print("\n[DRONE] Interrupted.")
finally:
    os.close(gps_fd)
    os.close(pixhawk_fd)
    tcp_sock.close()
    print("[DRONE] All file descriptors closed.")
