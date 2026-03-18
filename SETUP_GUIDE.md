# DroneGuard SITL — Complete Setup & Flow Guide

## What We Are Running and Why

This simulation replaces physical hardware with software equivalents.
Every component maps 1:1 to real hardware.

```
REAL HARDWARE                          SITL EQUIVALENT
─────────────────────────────────────────────────────────
Pixhawk (flight controller chip)  →   arducopter binary (compiled ArduPilot)
ArduPilot firmware (in Pixhawk)   →   same C++ code, compiled for your CPU
Raspberry Pi 3 (companion PC)     →   your PC running sitl_drones.py
L80-M39 GPS module (serial UART)  →   sitl_gps_emulator.py (virtual serial port)
Wi-Fi link (RPi → ground station) →   TCP on 127.0.0.1 (loopback)
Ground station laptop             →   your PC running sitl_controller.py
```

---

## Components and Their Roles

### Component 1 — ArduPilot SITL (replaces Pixhawk + ArduPilot firmware)

**Binary:** `~/ardupilot/build/sitl/bin/arducopter`
**Launched via:** `sim_vehicle.py` (MAVProxy wrapper)

What it does:
- Runs the exact same ArduPilot flight firmware that runs on a Pixhawk chip
- Simulates physics: motors, gravity, wind, GPS satellite fixes
- Exposes a MAVLink endpoint on UDP port 5760 (internal)
- MAVProxy forwards that to UDP port 14550 (what our scripts connect to)
- Opens a map window showing the drone's simulated position

What it does NOT do:
- It does not run our security logic
- It does not talk to the controller
- It just flies (or simulates flying) and responds to MAVLink commands

---

### Component 2 — sitl_controller.py (replaces ground station laptop)

**Script:** `~/Drone-Simulation/sitl_controller.py`
**Listens on:** TCP 127.0.0.1:65432

What it does:
- Opens a TCP server socket and waits for drone connections
- Receives GPS coordinates sent by the drone (as plain text bytes)
- Parses lat, lon, alt from the received string
- Checks if the coordinates fall inside the defined geofence box
- Sends back either b"OK" (safe) or b"RTL" (restricted zone)
- Waits for acknowledgment from drone after RTL

This must be started BEFORE the drone script.

---

### Component 3 — sitl_drones.py (replaces Raspberry Pi + Drones.py)

**Script:** `~/Drone-Simulation/sitl_drones.py`
**Connects to:** MAVLink at 127.0.0.1:14550 AND TCP at 127.0.0.1:65432

What it does:
- Connects to ArduPilot SITL via dronekit (MAVLink over UDP)
- Reads GPS coordinates from the simulated vehicle
- Formats them as a plain text string and sends over TCP to the controller
- Waits for the controller's response
- If response is "RTL" → tells ArduPilot to switch to RTL mode
- If response is "OK"  → waits 2 seconds and sends next coordinate update

This is the bridge between the flight controller and the ground controller.

---

### Component 4 — sitl_gps_emulator.py (replaces L80-M39 GPS module)

**Script:** `~/Drone-Simulation/sitl_gps_emulator.py`
**Creates:** A virtual serial port pair using Linux PTY

What it does:
- Creates a fake serial port (e.g. /dev/pts/3) on your system
- Generates realistic NMEA GPRMC sentences every 1 second
- Writes them to the virtual serial port as if a real GPS chip were transmitting
- read_gps.py reads from this port — it cannot tell the difference from real hardware

This is only needed if you want to test read_gps.py (the original hardware script).
sitl_drones.py reads GPS directly from ArduPilot and does not need this.

---

## Step-by-Step: How to Run the Full Simulation

### Terminal 1 — Launch ArduPilot SITL

```bash
~/ardupilot/Tools/autotest/sim_vehicle.py -v ArduCopter --console --map
```

What opens:
- A terminal showing ArduPilot boot logs and MAVProxy prompt
- A console window showing flight parameters (mode, battery, GPS)
- A map window showing the drone sitting at Canberra, Australia (-35.36, 149.16)

Wait until you see in the MAVProxy terminal:
```
GPS lock at 0 metres
Mode STABILIZE
```
This means SITL is ready and accepting MAVLink connections.

---

### Terminal 2 — Start the Ground Controller

```bash
cd ~/Drone-Simulation
python3 sitl_controller.py
```

What you see:
```
============================================================
  DroneGuard SITL — Network Controller
  Geofence: lat [-35.3700, -35.3600], lon [149.1600, 149.1700]
============================================================

[CTRL] Listening on 127.0.0.1:65432 ...
```

It is now waiting. Nothing else happens until the drone connects.
The geofence box shown is centered around the SITL default spawn location.
So as soon as the drone sends its first coordinate, RTL will trigger.

---

### Terminal 3 — Start the Drone Script

```bash
cd ~/Drone-Simulation
python3 sitl_drones.py
```

What happens in sequence:
1. Connects to SITL via MAVLink (dronekit handshake)
2. Prints vehicle status (firmware, mode, armed state, GPS fix)
3. Connects to controller via TCP
4. Enters the main loop:
   - Reads GPS from SITL vehicle
   - Prints it (Point A)
   - Sends it over TCP (Point B)
   - Waits for controller response
   - Prints response (Point C)
   - If RTL → sends mode change to ArduPilot

---

## Data Flow: Byte by Byte

```
Step 1: ArduPilot SITL generates GPS position internally
        Position: lat=-35.3632622, lon=149.1652375, alt=-0.01
        Protocol: MAVLink GLOBAL_POSITION_INT message (binary, over UDP)

Step 2: sitl_drones.py reads it via dronekit
        vehicle.location.global_relative_frame
        → Python floats: lat=-35.3632622, lon=149.1652375

Step 3: sitl_drones.py formats and sends to controller
        Formatted string : "-35.3632622,149.1652375,-0.01"
        Encoded to bytes : b'-35.3632622,149.1652375,-0.01'
        Hex on the wire  : 2d33352e333633323632322c3134392e313635323337352c2d302e3031
        Sent via         : TCP socket s.sendall(raw_bytes)

Step 4: sitl_controller.py receives bytes
        raw = conn.recv(1024)
        Decoded          : "-35.3632622,149.1652375,-0.01"
        Parsed           : lat=-35.3632622, lon=149.1652375, alt=-0.01

Step 5: sitl_controller.py runs geofence check
        Is -35.3700 <= -35.3632622 <= -35.3600 ?  YES
        Is 149.1600 <= 149.1652375 <= 149.1700 ?  YES
        → VIOLATION → send RTL

Step 6: sitl_controller.py sends RTL command
        conn.sendall(b"RTL")
        Hex on the wire : 52544c

Step 7: sitl_drones.py receives RTL
        response = s.recv(1024)
        Decoded : "RTL"
        → vehicle.mode = VehicleMode("RTL")
        → MAVLink SET_MODE message sent to ArduPilot

Step 8: ArduPilot receives SET_MODE, switches to RTL
        Drone (simulated) begins flying back to launch point
        Visible on the map window
```

---

## Port Map — What is Listening Where

```
Port       Protocol   Process                Purpose
────────────────────────────────────────────────────────────────
5760       TCP        arducopter (SITL)      Raw MAVLink (internal)
14550      UDP        mavproxy.py            MAVLink forwarded to clients
5501       UDP        arducopter (SITL)      SITL physics channel
65432      TCP        sitl_controller.py     GPS data + RTL commands
/dev/pts/X serial     sitl_gps_emulator.py   Virtual GPS serial port
```

---

## Security Observation Points — What to Watch

### Point A — Is GPS data trustworthy before it leaves the drone?
Watch Terminal 3 output:
```
[POINT A] Raw GPS from vehicle:
          Lat = -35.3632622, Lon = 149.1652375, Alt = -0.01
```
Question: Is this the real GPS or has something tampered with it before Python reads it?

### Point B — Is the data safe while traveling over the network?
Watch the hex bytes in Terminal 3:
```
[POINT B] Sending over TCP (raw): b'-35.3632622,149.1652375,-0.01'
          Bytes on wire: 2d33352e333633323632322c...
```
Question: Can someone intercept and modify these bytes mid-flight?
Test: Run tcpdump in a 4th terminal to see the same bytes independently.

### Point C — Is the RTL command authenticated?
Watch Terminal 2 and Terminal 3:
```
[POINT C] Controller response: 'RTL'
          Raw bytes received: 52544c
```
Question: How does the drone know this RTL came from the legitimate controller
and not from an attacker who connected to port 65432 and sent b"RTL"?

---

## How to Capture the Live Network Traffic

Open a 4th terminal any time the simulation is running:

```bash
# Watch GPS coordinates traveling from drone to controller
sudo tcpdump -i lo tcp port 65432 -A -XX

# Watch MAVLink between SITL and drone script
sudo tcpdump -i lo udp port 14550 -XX

# Save everything to a file for later analysis
sudo tcpdump -i lo -w capture.pcap
wireshark capture.pcap   # open in Wireshark GUI
```

---

## Alias for Convenience

Add to ~/.bashrc so sim_vehicle.py works from anywhere:

```bash
echo "alias sim_vehicle.py='~/ardupilot/Tools/autotest/sim_vehicle.py'" >> ~/.bashrc
source ~/.bashrc
```
