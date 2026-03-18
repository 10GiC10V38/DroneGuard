# DroneGuard — Real Hardware Architecture & How Everything Works

---

## The Physical Hardware on the Drone

```
                        ┌─────────────────────────────────────────────────┐
                        │              DRONE FRAME (Flying)               │
                        │                                                 │
                        │   ┌─────────┐   ┌─────────┐   ┌─────────┐     │
                        │   │ Motor 1 │   │ Motor 2 │   │ Motor 3 │ ... │
                        │   └────┬────┘   └────┬────┘   └────┬────┘     │
                        │        │              │              │           │
                        │        └──────────────┴──────────────┘           │
                        │                       │ PWM signals               │
                        │                       │ (pulse width modulation)  │
                        │              ┌─────────┴──────────┐               │
                        │              │      PIXHAWK        │               │
                        │              │  (Flight Controller)│               │
                        │              │                     │               │
                        │              │  Contains:          │               │
                        │              │  - CPU (ARM chip)   │               │
                        │              │  - IMU (gyro+accel) │               │
                        │              │  - Barometer        │               │
                        │              │  - ArduPilot f/w    │               │
                        │              │  - Compass          │               │
                        │              └──┬──────────┬───────┘               │
                        │                 │          │                        │
                        │          UART   │          │  UART                  │
                        │    (ttyACM0)    │          │  (serial0)             │
                        │                 │          │                        │
                        │    ┌────────────┴──┐  ┌───┴──────────┐             │
                        │    │ Raspberry Pi 3│  │ L80-M39 GPS  │             │
                        │    │               │  │   Module     │             │
                        │    │ Drones.py     │  │              │             │
                        │    │ read_gps.py   │  │ Outputs NMEA │             │
                        │    │               │  │ sentences    │             │
                        │    └───────┬───────┘  └──────────────┘             │
                        │            │                                        │
                        │            │ Wi-Fi (TCP socket)                     │
                        └────────────┼────────────────────────────────────────┘
                                     │
                                     │  192.168.43.121:65432
                                     │
                        ┌────────────┴───────────────────┐
                        │      GROUND STATION (Laptop)   │
                        │                                │
                        │  drone_network_controller.py   │
                        │  (Security Gateway)            │
                        └────────────────────────────────┘
```

---

## What Each Component Does — In Plain Terms

### Pixhawk (Flight Controller)
- A dedicated circuit board with its own CPU, sensors, and memory
- Has an IMU (gyroscope + accelerometer) to know orientation every millisecond
- Has a barometer to know altitude
- Runs ArduPilot firmware — this is the actual flight software burned into it
- Sends PWM signals to ESCs (Electronic Speed Controllers) which spin the motors
- Receives commands via MAVLink protocol (from RPi or ground station directly)
- Makes ALL real-time flight decisions: stabilization, altitude hold, navigation

### ArduPilot (Firmware inside Pixhawk)
- Think of it as the "OS + flight app" running on the Pixhawk CPU
- Runs a control loop at ~400Hz reading IMU and adjusting motor speeds
- Handles flight modes: STABILIZE, GUIDED, AUTO, RTL, LOITER etc.
- Parses MAVLink messages and executes commands
- In SITL: the exact same C++ code compiled to run on your x86 PC instead

### L80-M39 GPS Module
- A small chip that receives signals from GPS satellites
- Outputs NMEA sentences over UART (serial) — plain text like:
  $GPRMC,123519,A,3521.77,S,14909.91,E,0.0,0.0,170325,,,A*68
- Connected to BOTH Pixhawk and RPi via separate UART lines
  - Pixhawk uses it for navigation and position hold
  - RPi uses it for security boundary monitoring

### Raspberry Pi 3 (Companion Computer)
- A small Linux computer physically mounted on the drone frame
- Runs Python scripts (Drones.py, read_gps.py)
- Talks to Pixhawk over USB/UART using MAVLink protocol
- Talks to GPS module over UART to read NMEA sentences
- Talks to ground station over Wi-Fi using TCP sockets
- It is the BRIDGE between Pixhawk and the ground station
- Does NOT control motors directly — it only sends high-level commands to Pixhawk

### Ground Station (Laptop / drone_network_controller.py)
- Runs on the operator's laptop on the ground
- Receives GPS coordinates from the drone (via RPi over Wi-Fi)
- Performs geofence check: is the drone in a restricted zone?
- Sends RTL command back to RPi if boundary is violated
- Has no direct connection to Pixhawk — everything goes through RPi

---

## What the RPi Does — Complete List

You asked if it is "just a mediator". It does more than that:

```
RPi Responsibilities
────────────────────────────────────────────────────────────
1. READ GPS        read_gps.py reads NMEA from /dev/serial0
                   parses $GPRMC sentences → extracts lat/lon

2. READ VEHICLE    Drones.py connects to Pixhawk via MAVLink
   STATE           reads mode, armed state, battery, altitude

3. SEND LOCATION   Formats lat/lon and sends to ground station
   TO CONTROLLER   over TCP every few seconds

4. RECEIVE         Listens for response from controller
   COMMANDS        "OK" → continue, "RTL" → act

5. EXECUTE RTL     If RTL received:
                   vehicle.mode = VehicleMode("RTL")
                   → sends MAVLink SET_MODE to Pixhawk
                   → Pixhawk takes over and flies back

6. AUTONOMY LOGIC  Could also send waypoints, trigger missions,
   (extensible)    geofence actions, payload control etc.
```

So RPi is not just a mediator — it is the security enforcement agent on the drone.
The ground controller decides, but the RPi executes.

---

## MAVLink — What It Is

MAVLink = Micro Air Vehicle Link

It is a binary communication protocol designed for drones.
It defines the format of messages exchanged between:
- Ground station ↔ Pixhawk
- RPi ↔ Pixhawk
- SITL ↔ any client

```
Example MAVLink message (SET_MODE):
┌──────┬──────┬──────┬──────────┬───────────┬──────────┐
│ STX  │ LEN  │ SEQ  │ SYS_ID   │ COMP_ID   │ MSG_ID   │ ... payload ... │ CRC │
│ 0xFD │ 6    │ 42   │ 1        │ 1         │ 11       │                 │     │
└──────┴──────┴──────┴──────────┴───────────┴──────────┘
```

Key MAVLink messages used in this system:
```
Message                  Direction              Purpose
────────────────────────────────────────────────────────────────────
HEARTBEAT                Pixhawk → RPi          "I am alive, current mode is X"
GLOBAL_POSITION_INT      Pixhawk → RPi          GPS position (lat, lon, alt)
SET_MODE                 RPi → Pixhawk          Change flight mode (e.g. RTL)
COMMAND_LONG             RPi → Pixhawk          Send commands (arm, takeoff etc.)
SYS_STATUS               Pixhawk → RPi          Battery, sensor health
```

MAVLink runs over:
- USB serial (real hardware: RPi ↔ Pixhawk via /dev/ttyACM0)
- UDP (SITL: port 14550)
- TCP (sometimes used for telemetry to ground station)

---

## MAVProxy — What It Is

MAVProxy is a ground control software written in Python.
In SITL it acts as a router and console for MAVLink traffic.

```
Without MAVProxy (real hardware, direct connection):
    RPi script ──USB serial─► Pixhawk

With MAVProxy (SITL):
    arducopter binary
         │
         │ TCP port 5760 (raw MAVLink out)
         ▼
    mavproxy.py  ◄─── you type commands here ("mode RTL", "arm throttle")
         │
         ├──► UDP 14550  ◄─── sitl_drones.py connects here (dronekit)
         ├──► map window     (shows drone position visually)
         └──► console window (shows telemetry: mode, battery, GPS)
```

MAVProxy in SITL does three things:
1. Routes MAVLink from arducopter to multiple clients simultaneously
2. Provides a text console where you can type commands manually
3. Shows the map and telemetry console windows

In real hardware you don't need MAVProxy on the drone — the RPi connects directly
to Pixhawk. MAVProxy is used on the ground station optionally for monitoring.

---

## Complete Command Flow: From Decision to Motor Spin

Here is exactly what happens when the ground controller sends RTL:

```
Step 1: GROUND CONTROLLER decides RTL
        drone_network_controller.py
        conn.sendall(b"RTL")
        → 3 bytes leave the laptop over Wi-Fi TCP

Step 2: RPi RECEIVES the command
        Drones.py: response = s.recv(1024) → "RTL"
        Drones.py: vehicle.mode = VehicleMode("RTL")
        → dronekit library formats a MAVLink SET_MODE message

Step 3: RPi SENDS MAVLink to Pixhawk
        MAVLink SET_MODE message sent over /dev/ttyACM0 (USB serial)
        Binary packet: FD 06 00 00 01 01 0B 00 00 00 06 00 04 59 B3
                       ↑ MAVLink v2 start byte

Step 4: PIXHAWK receives and parses MAVLink
        ArduPilot firmware reads the SET_MODE packet
        Switches internal state machine to RTL mode

Step 5: ARDUCOPILOT RTL logic runs
        - Reads current GPS position (from GPS module)
        - Reads launch position (stored at arm time)
        - Calculates direction and distance to home
        - Runs navigation controller

Step 6: ARDUCOPILOT sends PWM to motors
        - Outputs PWM signals to ESCs via Pixhawk output pins
        - Motor speeds adjusted every few milliseconds
        - Drone physically turns and flies toward home point

Step 7: DRONE LANDS at launch point
        ArduPilot automatically descends and cuts motors at ground
```

---

## Full System in SITL vs Real Hardware Side by Side

```
REAL HARDWARE                          SITL EQUIVALENT
═══════════════════════════════════════════════════════════════════

Physical drone frame                   No frame (physics simulated)
    │                                      │
    ├── Motors + ESCs                   Simulated in arducopter math
    │
    ├── Pixhawk board                   arducopter binary on your PC
    │       └── ArduPilot firmware      same code, compiled for x86
    │       └── IMU, barometer          simulated sensors in SITL
    │       └── USB port (/dev/ttyACM0) UDP socket port 14550
    │
    ├── L80-M39 GPS chip                sitl_gps_emulator.py
    │       └── UART to Pixhawk         SITL internal GPS simulation
    │       └── UART to RPi (/dev/serial0) virtual PTY (/dev/pts/X)
    │
    └── Raspberry Pi 3                  your PC running sitl_drones.py
            └── Drones.py              sitl_drones.py
            └── read_gps.py            (reads from SITL directly)
            └── Wi-Fi NIC              loopback 127.0.0.1

Ground station laptop                  your PC running sitl_controller.py
    └── drone_network_controller.py    sitl_controller.py
    └── Wi-Fi NIC                      loopback 127.0.0.1
    └── IP 192.168.43.121:65432        127.0.0.1:65432
```

---

## Who Sends Commands to Pixhawk?

Three things can send MAVLink commands to Pixhawk:

```
1. RC Transmitter (Radio Controller)
   Pilot holds a physical remote control
   Sends PPM/SBUS signals directly to Pixhawk receiver port
   Used for: manual flight, emergency override
   Bypasses RPi completely

2. Raspberry Pi (Companion Computer)
   Drones.py sends MAVLink over USB serial
   Used for: mode changes, waypoints, autonomous commands
   This is what our security system uses

3. Ground Control Software (Mission Planner / QGroundControl)
   Connects directly to Pixhawk via telemetry radio or USB
   Used for: uploading missions, parameter tuning, firmware updates
   Can bypass RPi if connected directly
```

This is important for security:
An attacker with physical USB access to the Pixhawk can send MAVLink commands
directly — completely bypassing the RPi and all of our security checks.
