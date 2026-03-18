# DroneGuard — Syscall Observations

## Flow 2: RPi ↔ Ground Controller (TCP over Wi-Fi)

**Environment:** OP-TEE QEMU Normal World (aarch64, Linux 6.14.0, Python 3.13.3)
**Tool:** `strace -f -e trace=socket,connect,sendto,recvfrom,read,write -T`
**Script:** `vm_drone_client.py` (PID 164)
**Date:** 2026-03-18

### Syscall Trace — Annotated

```
PHASE: Python Startup
─────────────────────
read(3, "\177ELF\2\1\1\0...")        ← Kernel loads shared libs (libpython, libc)
read(3, "\363\r\r\n...")             ← Python reads .pyc bytecode cache files
read(3, "DroneGuard VM...")          ← Kernel reads vm_drone_client.py from ramdisk

PHASE: Socket Creation
──────────────────────
socket(AF_INET, SOCK_STREAM|SOCK_CLOEXEC, IPPROTO_IP) = 3    <0.000829>
│  Kernel: sys_socket() → inet_create() → tcp_v4_init_sock()
│  Returns fd=3 (first available after stdin/stdout/stderr)
│  SOCK_CLOEXEC flag set automatically by Python

PHASE: TCP Connect (3-way handshake)
─────────────────────────────────────
connect(3, {AF_INET, port=65432, addr="10.0.2.2"}, 16) = 0   <0.003354>
│  Kernel: sys_connect() → tcp_v4_connect() → tcp_connect()
│  SYN → SYN-ACK → ACK through QEMU SLiRP virtual network
│  3.3ms latency (virtual network overhead)
│  NO TLS handshake — connection is plaintext

PHASE: GPS Coordinates Sent (POINT B)
─────────────────────────────────────
sendto(3, "-35.3632622,149.1652375,0.50", 28, 0, NULL, 0) = 28   <0.001526>
│  Kernel: sys_sendto() → tcp_sendmsg() → tcp_push()
│  28 bytes plaintext GPS coordinates
│  Path: socket layer → TCP → IP → virtio-net driver → host NIC
│  No encryption, no HMAC, no sequence number

PHASE: RTL Command Received (POINT C)
─────────────────────────────────────
recvfrom(3, "RTL", 1024, 0, NULL, NULL) = 3   <0.000812>
│  Kernel: sys_recvfrom() → tcp_recvmsg() → skb_copy_datagram_msg()
│  3 bytes: 0x52 0x54 0x4C
│  No authentication of sender, no signing, no challenge-response

PHASE: RTL Acknowledgment
─────────────────────────
sendto(3, "RTL Executed", 12, 0, NULL, 0) = 12   <0.002068>
│  Same kernel path as GPS send
│  In real hardware: triggers vehicle.mode = VehicleMode("RTL")
│  which writes MAVLink SET_MODE to /dev/ttyACM0
```

### Key Findings

1. **Single fd=3** handles all security-critical communication. Hijack fd=3 → control the drone.
2. **No crypto syscalls observed** — no getrandom(), no TLS handshake, no key material loaded.
3. **Plaintext on wire** — `2d33352e333633323632322c3134392e313635323337352c302e3530` = `-35.3632622,149.1652375,0.50`
4. **RTL command is 3 raw bytes** — any process that can write to the socket can force RTL.
5. **Timing is deterministic** — syscall durations (~0.001s each) create fingerprint-able patterns.

### Attack Surface per Syscall

| Syscall | Kernel-level Attack | Userspace Attack |
|---|---|---|
| `socket()` | Rootkit hooks to redirect fd | Replace Python socket module |
| `connect()` | DNS/ARP spoof redirects to rogue controller | Modify CONTROLLER_HOST in script |
| `sendto()` | Rootkit modifies buffer before TCP send | Replace Drones.py to send fake coords |
| `recvfrom()` | Rootkit injects fake "OK" suppressing RTL | Kill process before recv returns |
| `write(1,...)` | Suppress logging to hide compromise | Redirect stdout to /dev/null |

---

## All 3 Flows: Complete Strace (vm_drone_full.py)

**Environment:** OP-TEE QEMU Normal World (aarch64, Linux 6.14.0, Python 3.13.3)
**Tool:** `strace -f -y -e trace=openat,read,write,socket,connect,sendto,recvfrom,close -T`
**Script:** `vm_drone_full.py` (PID 198)
**Date:** 2026-03-18
**Raw log:** `strace_flow123.log`

### File Descriptor Map

| fd | Device | Path | Flow | Syscalls |
|---|---|---|---|---|
| 0 | stdin | `/dev/ttyAMA0` | — | — |
| 1 | stdout | `/dev/ttyAMA0` | — | `write()` for logging |
| 2 | stderr | `/dev/ttyAMA0` | — | — |
| 3 | GPS serial | `/dev/serial0` → `/dev/pts/8` | Flow 1 | `openat()`, `read()` |
| 4 | Pixhawk serial | `/dev/ttyACM0` → `/dev/pts/9` | Flow 3 | `openat()`, `write()` |
| 5 | TCP socket | `socket:[3292]` → `10.0.2.2:65432` | Flow 2 | `socket()`, `connect()`, `sendto()`, `recvfrom()` |

### Phase 1: Python Runtime Loading (attack surface: code integrity)

```
openat("/usr/lib/libpython3.13.so.1.0", O_RDONLY)    → fd=3, read ELF header
openat("/lib/libm.so.6", O_RDONLY)                    → fd=3, read ELF header
openat("/lib/libc.so.6", O_RDONLY)                    → fd=3, read ELF header
openat("/root/vm_drone_full.py", O_RDONLY)            → fd=3, read 9980 bytes (script source)
openat("socket.cpython-313.pyc", O_RDONLY)            → 42219 bytes (socket module bytecode)
openat("_socket.cpython-313-aarch64-linux-gnu.so")    → native socket C extension
openat("selectors.cpython-313.pyc")                   → I/O multiplexing module
openat("struct.cpython-313.pyc")                      → binary packing (for MAVLink)
openat("_struct.cpython-313-aarch64-linux-gnu.so")    → native struct C extension
```

**Security relevance:** 13 shared libraries and bytecode files loaded from disk. Any of these can be replaced by an attacker with root access. A rootkit that replaces `_socket.cpython-313-aarch64-linux-gnu.so` controls all network I/O.

### Phase 2: Flow 1 — GPS Serial Read

```
openat("/dev/serial0", O_RDONLY|O_NOCTTY) = 3</dev/pts/8>     <0.001171>
│  Kernel: sys_openat() → vfs_open() → pts_open()
│  O_NOCTTY: don't make this the controlling terminal
│  Resolved symlink: /dev/serial0 → /dev/pts/8

read(3</dev/pts/8>, "$GPRMC,143011.00,A,3521.7957,S,1...", 4096) = 70   <0.001599>
read(3</dev/pts/8>, "\n", 4096) = 1                                      <0.000806>
read(3</dev/pts/8>, "$GPRMC,143012.00,A,3521.7957,S,1...", 4096) = 70   <0.000964>
read(3</dev/pts/8>, "\n", 4096) = 1                                      <0.001278>
read(3</dev/pts/8>, "$GPRMC,143013.00,A,3521.7957,S,1...", 4096) = 70   <0.000987>
  ... (drains buffer, keeps last GPRMC) ...
read(3</dev/pts/8>, "$GPRMC,143015.00,A,3521.7957,S,1...", 4096) = 70   <0.000918>
read(3</dev/pts/8>, "\n", 4096) = 1                                      <0.000865>
```

**Key observation:** Each NMEA sentence is 70 bytes + 1 byte newline. The kernel splits `\r\n` across reads due to pty line discipline. Data arrives as **unsigned, unencrypted ASCII** — the NMEA `*26` checksum is just XOR, trivially forgeable.

### Phase 3: Flow 2 — TCP to Controller (send GPS, receive RTL)

```
socket(AF_INET, SOCK_STREAM|SOCK_CLOEXEC, IPPROTO_IP) = 5<socket:[3292]>  <0.000926>
connect(5, {port=65432, addr="10.0.2.2"}, 16) = 0                          <0.004586>
│  4.6ms for TCP 3-way handshake through QEMU SLiRP

sendto(5<socket:[3292]>, "-35.3632617,149.1652383,0.50", 28, 0, NULL, 0) = 28  <0.002612>
│  28 bytes plaintext GPS → controller
│  Kernel: sys_sendto() → tcp_sendmsg() → tcp_push() → ip_output()

recvfrom(5<socket:[3292]>, "RTL", 1024, 0, NULL, NULL) = 3                      <0.001059>
│  3 bytes "RTL" received from controller
│  Kernel: sys_recvfrom() → tcp_recvmsg() → skb_copy_datagram_msg()
```

### Phase 4: Flow 3 — MAVLink to Pixhawk

```
openat("/dev/ttyACM0", O_WRONLY|O_NOCTTY) = 4</dev/pts/9>     <0.001072>
│  Write-only access to Pixhawk serial port

write(4</dev/pts/9>, "\376\6\0\377\0\v\1\321\6\0\0\0\350\1", 14) = 14  <0.001689>
│  14 bytes MAVLink v1 SET_MODE(RTL) command
│  Kernel: sys_write() → vfs_write() → pty_write()
│  Packet breakdown:
│    FE        = MAVLink v1 start byte
│    06        = payload length (6 bytes)
│    00        = sequence number
│    FF        = system ID (255 = GCS)
│    00        = component ID
│    0B        = message ID (11 = SET_MODE)
│    01 D1     = target_system=1, base_mode=209
│    06 00 00 00 = custom_mode=6 (RTL)
│    E8 01     = checksum
```

**Key observation:** MAVLink v1 has NO signing. Any process that can `write()` to fd=4 can send arbitrary commands to the Pixhawk. No authentication, no encryption, no sequence verification beyond the basic counter.

### Phase 5: Cleanup

```
sendto(5<socket:[3292]>, "RTL Executed", 12, 0, NULL, 0) = 12  <0.002214>
close(3</dev/pts/8>)   = 0    ← GPS serial closed
close(4</dev/pts/9>)   = 0    ← Pixhawk serial closed
close(5<socket:[3292]>) = 0   ← TCP socket closed
```

### Complete Data Flow Summary

```
GPS chip                    RPi OS (Linux)                         Ground        Pixhawk
─────────                   ──────────────                         ──────        ───────
NMEA bytes ──UART──→ read(fd=3</dev/serial0>) ──Python parse──→
                                                                  sendto(fd=5)
                     ←──────── TCP ────────── recvfrom(fd=5) ←── "RTL"

                     write(fd=4</dev/ttyACM0>) ──────UART──────────────────→ SET_MODE(RTL)
```

### Complete Attack Surface Map

| Phase | Syscall | fd | Attack Vector | Impact |
|---|---|---|---|---|
| Loading | `openat()` .so/.pyc files | 3 | Replace library on disk | Total code compromise |
| Flow 1 | `read(3</dev/serial0>)` | 3 | Inject NMEA on serial | Fake GPS coordinates |
| Flow 1 | — | — | Swap `/dev/serial0` symlink | Redirect GPS to attacker device |
| Flow 2 | `connect(5, 10.0.2.2:65432)` | 5 | ARP/DNS spoof | Connect to rogue controller |
| Flow 2 | `sendto(5, GPS, 28)` | 5 | Rootkit hooks sendto | Modify coordinates in-kernel |
| Flow 2 | `recvfrom(5, "RTL", 3)` | 5 | Rootkit hooks recvfrom | Suppress RTL, inject "OK" |
| Flow 3 | `write(4</dev/ttyACM0>, MAVLink, 14)` | 4 | Rootkit hooks write | Drop RTL command silently |
| Flow 3 | — | — | Direct write to fd=4 from another process | Send arbitrary MAVLink |
| All | `write(1, logs)` | 1 | Redirect stdout | Hide evidence of compromise |

### What's Still Missing

- **Kernel-internal path:** `ftrace`/`eBPF` traces for what happens INSIDE the kernel between syscall entry and hardware driver
- **Library-level calls:** `ltrace` output showing Python → libc function calls
- **GDB:** Python-level variable inspection during NMEA parsing (data transformation visibility)
