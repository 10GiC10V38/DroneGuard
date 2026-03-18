# DroneGuard — Security Research Plan
# From Communication Monitoring → Full System Attestation

---

## What We Have Now vs What We Need

```
CURRENT SETUP (what we can see)
────────────────────────────────────────────────────────────────────
  SITL ──MAVLink──► sitl_drones.py ──TCP──► sitl_controller.py
                         ↑
                   runs on your PC
                   no OS isolation
                   no kernel visibility
                   no process integrity

  We can observe: bytes on the wire, Python-level logic
  We cannot see:  what kernel calls are made, what files are opened,
                  whether the binary is tampered, whether the OS is clean


WHAT WE NEED (full visibility + security enforcement)
────────────────────────────────────────────────────────────────────
  SITL ──MAVLink──► [VM: RPi OS] ──TCP──► sitl_controller.py
                         ↑
                   isolated Linux environment
                   kernel-level tracing (eBPF, strace, auditd)
                   process integrity monitoring
                   control flow visibility
                   TrustZone / attestation simulation
```

---

## Phase 1 — Set Up the VM (RPi OS Replacement)

### What VM to use
Use QEMU with Raspberry Pi OS (64-bit, Debian Bookworm base).
Reason: exact same kernel, same libc, same systemd as real RPi 3.
Anything configured here transfers to real hardware with zero changes.

### What the VM replaces
```
Real Hardware          VM
───────────────────────────────────────
Raspberry Pi 3         QEMU ARM64 VM
/dev/ttyACM0           MAVLink UDP tunnel (socat bridge)
/dev/serial0           socat virtual serial pair into VM
Wi-Fi NIC              VM bridged/NAT network interface
```

### Install QEMU
```bash
sudo apt install qemu-system-arm qemu-utils
```

### Download RPi OS image
```
https://downloads.raspberrypi.com/raspios_lite_arm64/images/
```
Use: raspios_lite_arm64 (no desktop, lighter, matches real RPi headless setup)

### Boot the VM
```bash
qemu-system-aarch64 \
  -machine virt \
  -cpu cortex-a53 \
  -m 1G \
  -kernel vmlinuz \
  -initrd initrd.img \
  -drive file=raspios.img,format=raw \
  -append "root=/dev/vda2 console=ttyAMA0" \
  -nographic \
  -netdev user,id=net0,hostfwd=tcp::2222-:22,hostfwd=tcp::65433-:65432 \
  -device virtio-net-device,netdev=net0
```

SSH into it from your host:
```bash
ssh pi@localhost -p 2222
```

---

## Phase 2 — Observe the Complete Kernel Path

Once the VM is running Drones.py, we trace every layer from GPS input to TCP output.

### Layer 1 — Syscall level (strace)
What it shows: every OS call the Python process makes

```bash
# Inside VM
strace -f -tt -e trace=open,read,write,recv,send,connect,socket \
  python3 Drones.py 2>&1 | tee syscall_trace.log
```

What you will see:
```
12:34:01.123 socket(AF_INET, SOCK_STREAM, 0) = 5
12:34:01.124 connect(5, {AF_INET, 127.0.0.1, 65432}, 16) = 0
12:34:01.201 read(4, "$GPRMC,123519,A,...", 256) = 48    ← GPS serial read
12:34:01.202 write(5, "-35.363,149.165,-0.01", 21) = 21  ← TCP send to controller
```

This tells you: exactly what file descriptors are involved, exact bytes,
exact timing. If something suppresses the TCP write at kernel level, you see it here.

### Layer 2 — File access audit (auditd)
What it shows: who touches which files, detects tampering

```bash
# Inside VM — install auditd
sudo apt install auditd

# Watch the drone script itself
sudo auditctl -w /home/pi/Drones.py -p rwxa -k drone_script_access

# Watch the serial device
sudo auditctl -w /dev/serial0 -p rw -k gps_serial_access

# Watch for any process being killed
sudo auditctl -a always,exit -F arch=b64 -S kill -k process_kill

# Watch for new network connections
sudo auditctl -a always,exit -F arch=b64 -S connect -k network_connect

# Read the audit log
sudo ausearch -k drone_script_access
sudo aureport --summary
```

This tells you: if Drones.py is modified, if the serial port is accessed
by anything other than our script, if anyone kills the process.

### Layer 3 — eBPF tracing (deepest visibility)
What it shows: kernel internals, exact data path inside the kernel

```bash
# Inside VM — install bpftrace
sudo apt install bpftrace

# Trace every TCP send from our Python process
sudo bpftrace -e '
kprobe:tcp_sendmsg /comm == "python3"/ {
  printf("PID %d sending %d bytes to %s\n",
    pid, arg2, ntop(((struct sock*)arg0)->__sk_common.skc_daddr));
}'

# Trace serial port reads
sudo bpftrace -e '
kprobe:tty_read /comm == "python3"/ {
  printf("PID %d reading from TTY fd %d\n", pid, arg1);
}'

# Trace any modification to our script file
sudo bpftrace -e '
kprobe:vfs_write {
  if (str(arg0->f_path.dentry->d_name.name) == "Drones.py")
    printf("ALERT: Drones.py being written by PID %d (%s)\n", pid, comm);
}'
```

### Layer 4 — Network capture at VM boundary
What it shows: exact bytes leaving the VM, independent of what Python prints

```bash
# On HOST machine — capture traffic from VM
sudo tcpdump -i virbr0 tcp port 65432 -A -XX -w vm_capture.pcap

# Read it
wireshark vm_capture.pcap
```

### Layer 5 — Process integrity check
What it shows: whether the binary running is the known-good version

```bash
# On VM — hash the known-good script
sha256sum /home/pi/Drones.py > /etc/drone_integrity.sha256

# Check periodically (or via systemd timer)
sha256sum -c /etc/drone_integrity.sha256

# Also check the Python interpreter itself
sha256sum /usr/bin/python3 >> /etc/drone_integrity.sha256
```

---

## Phase 3 — The Complete Trace Map

After running Phase 2, you will have mapped this exact path:

```
GPS INPUT                              KERNEL PATH                        OUTPUT
───────────────────────────────────────────────────────────────────────────────

NMEA bytes arrive                      tty driver (tty_read)
on /dev/serial0                             │
                                            │ copy_to_user()
                                            ▼
                                       Python serial.readline()
                                       [userspace Drones.py]
                                            │
                                       parseGPS() / dronekit
                                       extracts lat, lon, alt
                                            │
                                       formats string payload
                                            │
                                       socket.sendall()
                                            │
                                            │ sys_sendmsg()
                                            ▼
                                       tcp_sendmsg() [kernel]
                                            │
                                       ip_queue_xmit()
                                            │
                                       NIC driver / loopback
                                            │
                                            ▼
                                                              TCP bytes arrive
                                                              at controller
```

Every arrow in this diagram is a point where:
- An attacker with kernel access can intercept and modify data
- A security control can be placed to detect/prevent tampering

---

## Phase 4 — Security Techniques to Apply

### Technique 1 — Control Flow Attestation (CFA)

**What it is:**
CFA verifies that a program executed the exact sequence of instructions
it was supposed to — not a modified or hijacked version.

**The problem it solves:**
An attacker could exploit a memory corruption bug in Drones.py or the Python
interpreter to redirect execution — the process is still running and appears
normal, but it is executing attacker-controlled code. CFA detects this.

**How it works:**
```
Normal execution path:
main() → connect_mavlink() → read_gps() → send_tcp() → recv_response() → execute_rtl()
  ↓            ↓                ↓             ↓              ↓                ↓
[hash]      [hash]           [hash]         [hash]         [hash]           [hash]
                    └──────────────────────────────────────────┘
                              measurement log sent to verifier

Tampered execution (ROP attack):
main() → connect_mavlink() → [jumps to attacker gadget] → [suppresses RTL]
                                       ↑
                              hash mismatch detected here
```

**Tools to implement CFA:**
- `CFI` (Control Flow Integrity) — compiler flag: `clang -fsanitize=cfi`
  Works on C/C++ (ArduPilot). Not directly for Python scripts.
- `ptrace`-based tracer — attach to Python process, log call sequence
- `eBPF` — instrument function entry/exit, send log to verifier

**In our context:**
- Apply to the ArduPilot binary (C++) — already has some CFI support
- For Python: use eBPF to trace function calls in Drones.py at kernel level
- Remote verifier (ground station) collects the trace and verifies it

---

### Technique 2 — Remote Attestation

**What it is:**
The drone proves to the ground station that it is running unmodified,
trusted software before any commands are accepted.

**The problem it solves:**
Ground station has no way to know if the RPi has been compromised.
An attacker could replace Drones.py with a version that ignores RTL.
Remote attestation makes the RPi cryptographically prove its integrity.

**How it works:**
```
Ground Station                          RPi (Prover)
──────────────                          ────────────
                  ── challenge (nonce) ──►
                                         measure running software:
                                         H = SHA256(Drones.py)
                                              + SHA256(python3)
                                              + SHA256(kernel)
                                              + boot log
                                         sign: sig = HMAC(H, secret_key)
                  ◄── (H, sig) ──────────
verify sig
compare H against known-good values
if match → accept GPS data
if mismatch → reject, alert operator
```

**Implementation options:**
- **Software only (no special hardware):** Use HMAC with a pre-shared key
  stored in a secure location on RPi. Hash critical files before each session.
- **TPM-based (stronger):** RPi 4 has a TPM header. TPM stores the key
  in hardware — even root access cannot extract it. Uses PCR registers
  to measure boot chain.
- **Simulated in VM:** Use a software TPM (swtpm) in QEMU to simulate
  this without real hardware.

---

### Technique 3 — TrustZone

**What it is:**
ARM TrustZone divides the CPU into two worlds:
- Normal World: Linux OS, Python scripts, everything untrusted
- Secure World: isolated execution environment, protected memory

**The problem it solves:**
Even if the Linux OS on RPi is fully compromised (rootkit, kernel exploit),
TrustZone can maintain a trusted execution environment that the attacker
cannot reach or modify.

**How it works on RPi:**
```
ARM Cortex-A53 (RPi 3 / RPi 4)
├── Normal World (Linux)
│   ├── kernel
│   ├── Drones.py
│   ├── everything we've discussed
│   └── ATTACKER CAN COMPROMISE THIS
│
└── Secure World (TrustZone / OP-TEE)
    ├── Trusted OS (OP-TEE OS)
    ├── Trusted Applications (TAs)
    │   ├── Key storage (RTL command signing keys live here)
    │   ├── Attestation logic
    │   └── Integrity monitor
    └── ATTACKER CANNOT REACH THIS
        even with root on Linux
```

**Practical use in our drone setup:**

```
WITHOUT TrustZone:
  RTL received → Drones.py checks it → executes → attacker can patch Drones.py

WITH TrustZone:
  RTL received → Drones.py passes to Secure World TA
              → TA verifies RTL signature with key stored in secure memory
              → TA sends MAVLink command directly (bypassing Normal World)
              → Attacker with root on Linux still cannot suppress RTL
```

**Implementation:**
- Real RPi 4: OP-TEE (Open Portable Trusted Execution Environment) runs on it
- QEMU: supports TrustZone simulation with OP-TEE → test without hardware
- Trusted Application (TA) written in C, runs in Secure World
- Normal World app calls TA via TEE Client API

**What to protect in Secure World:**
1. RTL command verification key
2. The actual MAVLink RTL send function
3. GPS coordinate signing/verification
4. Attestation measurement and reporting

---

### Technique 4 — Secure Boot Chain

**What it is:**
Each stage of boot verifies the next stage before running it.
Ensures the system boots only known-good software from the start.

```
ROM (immutable) → verifies bootloader signature
Bootloader      → verifies kernel signature
Kernel          → verifies init/systemd
systemd         → starts Drones.py with integrity check
Drones.py       → remote attestation to controller before sending data
```

If any stage fails verification → boot halts. Attacker cannot persist
a modified OS across reboots.

**On RPi:** RPi 4 supports secure boot via OTP fuses + signed bootloader
**In QEMU:** Simulate with UEFI Secure Boot (OVMF) in the VM

---

### Technique 5 — MAVLink v2 Signing

**What it is:**
MAVLink version 2 has a built-in signing mechanism for packets.
Every MAVLink message can carry a cryptographic signature.

**The problem it solves:**
Anyone with USB access to the Pixhawk can send MAVLink commands directly,
bypassing the RPi and all security logic.

**How it works:**
```python
# pymavlink signing setup
mav = mavutil.mavlink_connection('/dev/ttyACM0')
mav.signing.secret_key = b'<32-byte-shared-secret>'
mav.signing.sign_outgoing = True
mav.signing.allow_unsigned = False  # reject unsigned packets
```

With this enabled:
- RPi → Pixhawk: all MAVLink packets signed
- Pixhawk rejects unsigned packets (attacker with USB access fails)
- Ground station → Pixhawk direct: rejected (no key)

---

## Summary: What Each Technique Protects

```
Attack Scenario                         Defense
────────────────────────────────────────────────────────────────────────────
GPS coordinates spoofed on TCP          HMAC on GPS payload (comm security)
RTL command injected from attacker      Mutual TLS + signed commands
Drones.py replaced by attacker          Remote Attestation + auditd
RTL suppressed by kernel rootkit        eBPF monitoring + TrustZone TA
Python interpreter hijacked (ROP)       Control Flow Attestation
Pixhawk commanded via direct USB        MAVLink v2 signing
OS compromised (persistent)             Secure Boot chain
RPi hardware physically swapped         TPM-based device identity
```

---

## Execution Order (What to Build First)

```
Step 1  VM setup (QEMU + RPi OS)
        → Replaces RPi in the loop

Step 2  Kernel-level observation
        → strace, auditd, eBPF — map the complete data path

Step 3  Communication security (easiest, highest impact)
        → HMAC on GPS payload
        → MAVLink v2 signing

Step 4  Process integrity
        → File hash monitoring
        → Systemd watchdog + automatic restart

Step 5  Remote attestation (software)
        → Controller challenges RPi before accepting data
        → RPi measures and signs its own state

Step 6  TrustZone (OP-TEE in QEMU)
        → Move key storage and RTL execution to Secure World
        → Most complex, highest security guarantee

Step 7  Secure boot simulation
        → UEFI Secure Boot in QEMU
        → Transfer config to real RPi 4
```
