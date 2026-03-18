"""
DroneGuard SITL - GPS Serial Emulator
Creates a virtual serial port pair and writes NMEA GPRMC sentences,
simulating the L80-M39 GPS module for read_gps.py.

This lets you observe Point A (onboard integrity) — the handoff
between GPS hardware and the companion computer.

Usage:
  Terminal 1: python sitl_gps_emulator.py
  Terminal 2: python read_gps.py   (change port to the PTY path printed)

Requires: pip install pyserial
Optional: socat (for virtual serial port pair)
"""

import os
import time
import pty
import datetime


def generate_gprmc(lat, lon, speed_knots=0.0):
    """
    Build a GPRMC NMEA sentence from decimal-degree coordinates.

    SECURITY NOTE (Point A):
    Real GPS modules output NMEA over unencrypted, unauthenticated UART.
    This function shows how trivially fake sentences can be constructed.
    An attacker with access to the serial line can inject arbitrary
    positions — this is the basis of GPS spoofing attacks.
    """
    now = datetime.datetime.utcnow()
    time_str = now.strftime("%H%M%S.00")
    date_str = now.strftime("%d%m%y")

    # Convert decimal degrees to NMEA DDDMM.MMMM format
    lat_dir = 'N' if lat >= 0 else 'S'
    lon_dir = 'E' if lon >= 0 else 'W'
    lat = abs(lat)
    lon = abs(lon)

    lat_deg = int(lat)
    lat_min = (lat - lat_deg) * 60
    lat_nmea = "%02d%07.4f" % (lat_deg, lat_min)

    lon_deg = int(lon)
    lon_min = (lon - lon_deg) * 60
    lon_nmea = "%03d%07.4f" % (lon_deg, lon_min)

    # Build sentence without checksum
    body = "GPRMC,%s,A,%s,%s,%s,%s,%.1f,0.0,%s,,," % (
        time_str, lat_nmea, lat_dir, lon_nmea, lon_dir,
        speed_knots, date_str)

    # Calculate NMEA checksum (XOR of all chars between $ and *)
    checksum = 0
    for ch in body:
        checksum ^= ord(ch)

    sentence = "$%s*%02X\r\n" % (body, checksum)
    return sentence


def main():
    # Create a virtual serial port pair using PTY
    master_fd, slave_fd = pty.openpty()
    slave_name = os.ttyname(slave_fd)
    print("[GPS-EMU] Virtual serial port created: %s" % slave_name)
    print("[GPS-EMU] Point read_gps.py to this port.\n")

    # Default SITL location (Canberra, AU) with slight drift
    base_lat = -35.3632621
    base_lon = 149.1652374
    drift = 0.0001  # small position drift per cycle

    cycle = 0
    try:
        while True:
            # Simulate slight movement
            lat = base_lat + (drift * (cycle % 20))
            lon = base_lon + (drift * (cycle % 15))

            sentence = generate_gprmc(lat, lon, speed_knots=2.5)

            print("[GPS-EMU] [Point A — Raw NMEA on serial line]")
            print("          %s" % sentence.strip())
            print("          Hex: %s" % sentence.encode('ascii').hex())

            os.write(master_fd, sentence.encode('ascii'))

            # Also write some other NMEA sentences (like a real GPS would)
            # Only GPRMC is parsed by read_gps.py, others are ignored
            dummy = "$GPGGA,%s,0000.0000,N,00000.0000,E,1,08,1.0,100.0,M,,,,*00\r\n" % (
                datetime.datetime.utcnow().strftime("%H%M%S.00"))
            os.write(master_fd, dummy.encode('ascii'))

            cycle += 1
            time.sleep(1)

    except KeyboardInterrupt:
        print("\n[GPS-EMU] Stopped.")
    finally:
        os.close(master_fd)
        os.close(slave_fd)


if __name__ == '__main__':
    main()
