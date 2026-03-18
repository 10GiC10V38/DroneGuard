# DroneGuard — Securing Drone Communication with ARM TrustZone

Research project investigating the security of drone companion computer (Raspberry Pi) communication, with the goal of applying ARM TrustZone (OP-TEE) attestation to guarantee system integrity even when the Normal World OS is fully compromised.

---

## System Architecture

```
GPS Module (L80-M39)         Raspberry Pi 3              Ground Station
┌──────────────┐    UART     ┌──────────────┐    TCP     ┌──────────────────┐
│ NMEA GPRMC   │───────────►│ Drones.py    │───────────►│ Network          │
│ sentences    │ /dev/serial0│              │  Wi-Fi     │ Controller       │
│ (plaintext)  │   Flow 1   │              │◄───────────│ (Geofence check) │
└──────────────┘             │              │  Flow 2    └──────────────────┘
                             │              │  (RTL cmd)
                             │              │
                             └──────┬───────┘
                                    │ USB serial /dev/ttyACM0
                                    │ MAVLink SET_MODE
                                    │ Flow 3
                             ┌──────▼───────┐
                             │   Pixhawk    │
                             │ (ArduPilot)  │
                             └──────────────┘
```

## Three Data Flows Under Analysis

| Flow | Path | Protocol | Security Status |
|------|------|----------|----------------|
| **Flow 1** | GPS → RPi | UART serial, NMEA ASCII | No encryption, no authentication, XOR checksum only |
| **Flow 2** | RPi ↔ Ground Controller | TCP socket, plaintext | No TLS, no HMAC, no replay protection |
| **Flow 3** | RPi → Pixhawk | USB serial, MAVLink v1 | No signing, no encryption, no sequence verification |

## Research Approach

### Phase 1: Observe (Current)
Trace every byte at every layer — syscall, kernel, userspace — to identify all attack surfaces.

- **strace** with `-y` flag to map file descriptors to device paths
- All 3 flows traced end-to-end (see [OBSERVATIONS.md](OBSERVATIONS.md))
- File descriptor map: fd=3 GPS serial, fd=4 Pixhawk serial, fd=5 TCP socket

### Phase 2: Identify Attack Surfaces
Map attack vectors at each syscall boundary (see [SECURITY_ANALYSIS.md](SECURITY_ANALYSIS.md)).

### Phase 3: Protect with TrustZone
Move critical logic into OP-TEE Secure World Trusted Application:
- GPS coordinate verification
- Geofence check
- MAVLink command signing
- Secure I/O for serial ports

### Phase 4: Verify with Attestation
Implement Control Flow Attestation (CFA) and remote attestation to detect compromise at runtime.

---

## Repository Structure

### Scripts — SITL Simulation (runs on host PC)
| File | Role | Replaces |
|------|------|----------|
| `sitl_drones.py` | Drone companion computer logic | Raspberry Pi running Drones.py |
| `sitl_controller.py` | Ground station with geofence check | Laptop running drone_network_controller.py |
| `sitl_gps_emulator.py` | Virtual GPS serial port | L80-M39 GPS module |

### Scripts — OP-TEE QEMU VM (runs inside Normal World)
| File | Role | Purpose |
|------|------|---------|
| `vm_drone_full.py` | Full 3-flow drone simulation | Exercises all syscalls (read, sendto, recvfrom, write) |
| `vm_serial_emulator.py` | Virtual serial ports via PTY | Creates /dev/serial0 and /dev/ttyACM0 inside VM |
| `vm_drone_client.py` | Simplified Flow 2 only | Initial TCP-only testing |
| `vm_controller.py` | Ground controller (accepts VM connections) | Binds 0.0.0.0 for QEMU SLiRP network |

### Scripts — Original Hardware (reference)
| File | Role |
|------|------|
| `Drones.py` | Original RPi companion computer script |
| `read_gps.py` | Original GPS serial reader |
| `drone_network_controller.py` | Original ground station controller |

### Documentation
| File | Contents |
|------|----------|
| [OBSERVATIONS.md](OBSERVATIONS.md) | Annotated strace analysis of all 3 flows with attack surface map |
| [HARDWARE_ARCHITECTURE.md](HARDWARE_ARCHITECTURE.md) | How real hardware maps to simulation components |
| [SECURITY_ANALYSIS.md](SECURITY_ANALYSIS.md) | Identified vulnerabilities at Points A, B, C |
| [SECURITY_RESEARCH_PLAN.md](SECURITY_RESEARCH_PLAN.md) | Full research plan: CFA, remote attestation, TrustZone, secure boot |
| [SETUP_GUIDE.md](SETUP_GUIDE.md) | Step-by-step guide to run SITL simulation |
| [CHALLENGES.md](CHALLENGES.md) | Build issues encountered and their fixes |

### Trace Data
| File | Contents |
|------|----------|
| `strace_flow123.log` | Raw strace output from OP-TEE QEMU Normal World, all 3 flows |

---

## Key Finding: Everything is a File Descriptor

The drone's entire security reduces to 3 file descriptors in the Linux kernel:

```
fd   Device              Syscalls                  Attack if compromised
───  ──────────────────  ────────────────────────  ─────────────────────────
3    /dev/serial0 (GPS)  read()                    Fake GPS coordinates
4    /dev/ttyACM0 (FC)   write()                   Arbitrary MAVLink commands
5    TCP socket          sendto(), recvfrom()      Intercept/modify all comms
```

Any process with sufficient privileges — or a kernel rootkit — can read, write, or redirect these file descriptors. This is an **architectural vulnerability in Linux**, not a language or application bug. The same attack surface exists whether the code is written in Python, C, or any other language.

This is why TrustZone is the right solution: Secure World operations bypass the Normal World kernel entirely.

---

## Environment

- **SITL:** ArduPilot Software-In-The-Loop (`~/ardupilot`)
- **OP-TEE QEMU:** TrustZone-enabled VM (`~/Qemu-for-OPTEE`)
  - Build: `make all RUST_ENABLE=n`
  - Normal World: Linux 6.14.0, Python 3.13.3, aarch64
- **Host OS:** Ubuntu (x86_64)

## Quick Start

### SITL Simulation (communication security testing)
```bash
# Terminal 1: Launch ArduPilot SITL
~/ardupilot/Tools/autotest/sim_vehicle.py -v ArduCopter --console --map

# Terminal 2: Start ground controller
python3 sitl_controller.py

# Terminal 3: Start drone script
python3 sitl_drones.py
```

### OP-TEE VM (OS-level security testing with strace)
```bash
# Terminal 1: Start controller on host
python3 vm_controller.py

# Terminal 2: Inside OP-TEE QEMU Normal World
python3 vm_serial_emulator.py &
strace -f -y -e trace=openat,read,write,socket,connect,sendto,recvfrom,close -T \
  python3 vm_drone_full.py 2>strace.log
```
