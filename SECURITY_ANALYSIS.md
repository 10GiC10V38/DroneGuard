# DroneGuard — Security Analysis & Observation Points

## Data Flow Map

```
┌──────────────┐   UART/Serial    ┌──────────────┐   TCP Socket     ┌────────────────────┐
│  GPS Module  │ ──────────────► │   Drones.py  │ ──────────────► │ Network Controller │
│  (L80-M39)   │   Point A        │  (Companion) │   Point B        │  (Security GW)     │
│  NMEA plain  │                  │              │ ◄────────────── │                    │
└──────────────┘                  │              │   Point C (RTL)  │  Geofence check    │
                                  └──────────────┘                  └────────────────────┘
                                        │
                                        ▼ MAVLink
                                  ┌──────────────┐
                                  │ ArduPilot FC  │
                                  │ (SITL/Pixhawk)│
                                  └──────────────┘
```

## Identified Vulnerabilities

### Point A — Onboard Integrity (GPS → Companion Computer)

| Issue | Severity | Detail |
|-------|----------|--------|
| **GPS Spoofing** | Critical | NMEA sentences travel over unencrypted UART. An SDR transmitting stronger GPS signals can override real position. |
| **No input validation** | High | `parseGPS()` trusts all GPRMC data without checking checksum, field count, or value ranges. Malformed input → crash or wrong coordinates. |
| **No authentication** | High | The serial link has no way to verify the data actually came from the GPS module vs. an injected source. |

### Point B — Transmission Security (Drone → Controller)

| Issue | Severity | Detail |
|-------|----------|--------|
| **Plaintext TCP** | Critical | `s.sendall(location)` sends raw ASCII coordinates. Any network sniffer (Wireshark, tcpdump) sees exact drone position in cleartext. |
| **No TLS/encryption** | Critical | No confidentiality. MitM attacker can read all coordinates in real-time. |
| **No message authentication** | Critical | No HMAC or signature. Attacker can modify coordinates in transit (e.g., shift lat/lon to avoid triggering geofence). |
| **No replay protection** | High | No sequence numbers or timestamps. Attacker can capture a "safe" coordinate and replay it forever to mask actual position. |
| **Static IP/port** | Medium | Hardcoded `192.168.43.121:65432`. Predictable target for ARP spoofing or connection hijacking. |

### Point C — Command Validation (Controller → Drone)

| Issue | Severity | Detail |
|-------|----------|--------|
| **Unauthenticated commands** | Critical | Any TCP client that connects can send `b"RTL"` and force the drone to return home. No proof of identity. |
| **No command signing** | Critical | RTL command is a 3-byte plaintext string. Trivial to forge. |
| **No challenge-response** | High | Drone blindly trusts any "RTL" it receives — no nonce or verification handshake. |
| **Denial of Service** | High | Attacker can repeatedly send RTL to prevent the drone from ever completing a mission. |
| **No command sequencing** | Medium | No sequence numbers means duplicate or out-of-order commands can't be detected. |

### Architectural Issues

| Issue | Severity | Detail |
|-------|----------|--------|
| **Single point of failure** | High | One controller for all drones. If compromised, all drones are controllable. |
| **No mutual authentication** | High | Neither side verifies the other's identity at connection time. |
| **Bare `except` clause** | Medium | `Drones.py:42` catches all exceptions silently — masks errors and potential attacks. |
| **No logging/alerting** | Medium | Original scripts have no audit trail. Attacks leave no evidence. |
| **MAVLink unencrypted** | Medium | DroneKit ↔ SITL uses unsigned MAVLink v1. MAVLink v2 signing is not enabled. |

## Potential Security Techniques to Develop

Based on the above observations, these are techniques worth implementing:

1. **TLS Encryption (Point B)** — Wrap the TCP socket in `ssl.wrap_socket()` with mutual certificate auth
2. **HMAC Message Signing (Points B & C)** — Append `HMAC-SHA256(shared_secret, payload)` to every message
3. **GPS Checksum Validation (Point A)** — Verify NMEA checksum before parsing; reject invalid sentences
4. **Replay Protection** — Add monotonic sequence number + timestamp to each message
5. **MAVLink v2 Signing** — Enable message signing on the ArduPilot link
6. **Rate Limiting & Anomaly Detection** — Detect sudden position jumps that suggest spoofing
7. **Mutual TLS Authentication** — Both drone and controller present certificates at connection time
8. **Command Authorization Tokens** — RTL commands carry a signed token valid for a short time window
