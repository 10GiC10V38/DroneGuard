"""
Virtual Serial Port Emulator — runs inside OP-TEE Normal World VM

Creates two virtual serial port pairs:
  1. GPS serial pair   — simulates L80-M39 GPS module on /dev/serial0
  2. Pixhawk serial pair — simulates Pixhawk on /dev/ttyACM0

Each pair has a master (writer) side and a slave (reader) side.
The slave side is symlinked to the real device path so Drones.py
can open /dev/serial0 and /dev/ttyACM0 as if real hardware exists.

Usage:
  python3 vm_serial_emulator.py

  This creates:
    /tmp/gps_master     → write NMEA sentences here
    /tmp/gps_slave      → symlinked to /dev/serial0 (Drones.py reads this)
    /tmp/pixhawk_master → read MAVLink commands here
    /tmp/pixhawk_slave  → symlinked to /dev/ttyACM0 (Drones.py writes this)
"""

import os
import pty
import time
import threading
import select

# ── GPS NMEA Emulator ──────────────────────────────────────
# Simulates L80-M39 GPS module sending GPRMC sentences

def nmea_checksum(sentence):
    """Calculate NMEA checksum (XOR of all chars between $ and *)"""
    cs = 0
    for c in sentence:
        cs ^= ord(c)
    return "%02X" % cs


def gps_emulator(master_fd, slave_path):
    """
    Write NMEA GPRMC sentences to the master side of the GPS pty.
    The drone script reads from the slave side (symlinked to /dev/serial0).
    """
    print("[GPS-EMU] Started. Writing NMEA to master fd=%d" % master_fd)
    print("[GPS-EMU] Slave pty: %s → /dev/serial0" % slave_path)

    # SITL default location: -35.3632622, 149.1652375
    # NMEA format: ddmm.mmmm
    # -35.3632622 → 3521.7957 S
    # 149.1652375 → 14909.9143 E
    lat_nmea = "3521.7957"
    lat_dir = "S"
    lon_nmea = "14909.9143"
    lon_dir = "E"

    seq = 0
    while True:
        # Build GPRMC sentence (the same format read_gps.py parses)
        utc_time = time.strftime("%H%M%S.00", time.gmtime())
        date = time.strftime("%d%m%y", time.gmtime())

        body = "GPRMC,%s,A,%s,%s,%s,%s,0.0,0.0,%s,0.0,E,A" % (
            utc_time, lat_nmea, lat_dir, lon_nmea, lon_dir, date
        )
        cs = nmea_checksum(body)
        sentence = "$%s*%s\r\n" % (body, cs)

        try:
            raw = sentence.encode('ascii')
            os.write(master_fd, raw)
            seq += 1
            if seq <= 3 or seq % 10 == 0:
                print("[GPS-EMU] Sent #%d: %s" % (seq, sentence.strip()))
                print("[GPS-EMU]   Raw bytes: %s" % raw.hex())
        except OSError:
            print("[GPS-EMU] Slave disconnected, stopping.")
            break

        time.sleep(1)  # GPS modules typically send at 1Hz


# ── Pixhawk MAVLink Listener ──────────────────────────────
# Reads whatever the drone script writes to /dev/ttyACM0

def pixhawk_listener(master_fd, slave_path):
    """
    Read from the master side of the Pixhawk pty.
    Whatever Drones.py writes to /dev/ttyACM0 appears here.
    """
    print("[PIX-EMU] Started. Reading MAVLink from master fd=%d" % master_fd)
    print("[PIX-EMU] Slave pty: %s → /dev/ttyACM0" % slave_path)

    while True:
        try:
            ready, _, _ = select.select([master_fd], [], [], 1.0)
            if ready:
                data = os.read(master_fd, 4096)
                if not data:
                    break
                print("[PIX-EMU] Received %d bytes from drone script:" % len(data))
                print("[PIX-EMU]   Raw hex: %s" % data.hex())
                # Try to identify MAVLink header (0xFE for v1, 0xFD for v2)
                if data[0] == 0xFE:
                    print("[PIX-EMU]   MAVLink v1 message detected")
                elif data[0] == 0xFD:
                    print("[PIX-EMU]   MAVLink v2 message detected")
                else:
                    print("[PIX-EMU]   Raw data: %s" % data.decode('utf-8', errors='replace'))
        except OSError:
            print("[PIX-EMU] Connection lost.")
            break


# ── Main: Create PTY pairs ────────────────────────────────

def create_serial_pair(name, dev_path):
    """Create a pty pair and symlink the slave to the expected device path."""
    master_fd, slave_fd = pty.openpty()
    slave_path = os.ttyname(slave_fd)

    print("[SERIAL] Created pty pair for %s:" % name)
    print("[SERIAL]   Master fd  : %d" % master_fd)
    print("[SERIAL]   Slave pty  : %s" % slave_path)
    print("[SERIAL]   Symlink to : %s" % dev_path)

    # Create symlink (remove existing if any)
    if os.path.islink(dev_path):
        os.unlink(dev_path)
    try:
        os.symlink(slave_path, dev_path)
        print("[SERIAL]   Symlink created: %s → %s" % (dev_path, slave_path))
    except PermissionError:
        print("[SERIAL]   WARNING: Cannot create %s (not root?)" % dev_path)
        print("[SERIAL]   Use slave path directly: %s" % slave_path)

    return master_fd, slave_fd, slave_path


if __name__ == "__main__":
    print("=" * 60)
    print("  DroneGuard VM — Virtual Serial Port Emulator")
    print("  Creates GPS (/dev/serial0) and Pixhawk (/dev/ttyACM0)")
    print("=" * 60 + "\n")

    # Create GPS serial pair (Flow 1)
    gps_master, gps_slave, gps_slave_path = create_serial_pair(
        "GPS (L80-M39)", "/dev/serial0"
    )

    # Create Pixhawk serial pair (Flow 3)
    pix_master, pix_slave, pix_slave_path = create_serial_pair(
        "Pixhawk (FC)", "/dev/ttyACM0"
    )

    print("\n" + "─" * 60)
    print("Serial ports ready. Start vm_drone_full.py in another terminal.")
    print("─" * 60 + "\n")

    # Start GPS emulator in a thread
    gps_thread = threading.Thread(
        target=gps_emulator,
        args=(gps_master, gps_slave_path),
        daemon=True
    )
    gps_thread.start()

    # Run Pixhawk listener in main thread
    try:
        pixhawk_listener(pix_master, pix_slave_path)
    except KeyboardInterrupt:
        print("\n[SERIAL] Shutting down.")
    finally:
        os.close(gps_master)
        os.close(gps_slave)
        os.close(pix_master)
        os.close(pix_slave)
        # Clean up symlinks
        for path in ["/dev/serial0", "/dev/ttyACM0"]:
            if os.path.islink(path):
                os.unlink(path)
        print("[SERIAL] Cleaned up.")
