# Replacing OpenNI2: device protocol notes

Goal: talk to the Xtion without `OpenNI2.dll`. This documents what the device
exposes and what has been proven to work on the hardware (Xtion Pro Live,
VID `0x1d27` / PID `0x0601`).

## Status

| Step | Result |
|---|---|
| Enumerate/open the device through the PSDrv kernel driver | works |
| Query driver version / device speed / USB descriptors | works |
| Raw USB control transfers | works |
| Native firmware `GET_VERSION` (no OpenNI2) | works — firmware 5.8, chip `0x00212020` (PS1080A6) |
| Start a video stream and read frames | not yet — protocol mapped, see below |

`tools/psdrv_probe.py` is the working proof of concept. Run it with no other
process using the camera: its retry path may reset the device.

## Stack

```
OpenNI2.dll
  └─ PS1080.dll           host protocol + frame unpacking
       └─ psdrv3.sys      vendor kernel driver (installed with OpenNI2)
            └─ Xtion      USB 2.0, bulk IN streams + EP0 vendor control
```

Everything above `psdrv3.sys` is what we want to replace. The kernel driver
stays: it is the only component allowed to touch the hardware.

The PS1080 sources in `occipital/OpenNI2` (Apache-2.0) document the protocol:
`Source/Drivers/PS1080/Sensor` (host protocol), `ThirdParty/PSCommon/XnLib/Driver/Win32/Build/sys/PSDrvPublic.h`
(kernel interface). The kernel driver source itself is not in the repo (binary only).

## Device interface

- Device interface GUID: `{c3b5f022-5a42-1980-1909-ea72095601b1}` (`GUID_CLASS_PSDRV_USB`).
- Device path: `\\?\usb#vid_1d27&pid_0601&mi_00#...`
- Configuration descriptor: one interface, two **bulk IN** endpoints:
  - `0x81` — depth (OpenNI2 also probes it for isochronous)
  - `0x82` — image/color
  - max packet size 512, interval 1
- No bulk OUT endpoint: all commands go through EP0 vendor control transfers.
- Interface `MI_01` is a separate USB Audio device (microphone), unrelated.

## Kernel driver IOCTLs

`CTL_CODE(FILE_DEVICE_UNKNOWN=0x22, n, method, FILE_ANY_ACCESS)`:

| n | IOCTL | Method |
|---|---|---|
| 0 | `GET_CONFIG_DESCRIPTOR` | buffered |
| 1 | `RESET_DEVICE` | buffered |
| 2 | `RESET_PIPE` | buffered |
| 3 | `ABORT_PIPE` | buffered |
| 4 | `CONTROL_TRANSFER` | `METHOD_OUT_DIRECT` |
| 5 | `SET_PIPE_PROPERTY` | buffered |
| 6 | `GET_DRIVER_VERSION` | buffered |
| 7 | `GET_DEVICE_SPEED` | buffered |
| 8 | `SET_INTERFACE` | buffered |
| 9 | `GET_INTERFACE` | buffered |

Control transfers use a packed 11-byte struct:

```c
struct { u8 direction; u8 request_type; u8 request; u16 value; u16 index; u32 timeout_ms; }
// direction: 0 = host->device, 1 = device->host
// request_type: 0 = standard, 1 = class, 2 = vendor
```

For both directions the payload is passed as the DeviceIoControl **output**
buffer; for `host->device` the driver consumes it and reports the byte count
sent. The endpoint pipes are opened as `CreateFile("<device path>\\PIPE<id>")`
and configured with `SET_PIPE_PROPERTY` (index 1 = timeout).

## Firmware protocol

Framing (little-endian):

```
host -> device, V26 (firmware >= 1.2):
  u16 magic = 0x4D47 ("MG")
  u16 size  = payload size in 16-bit words (header excluded)
  u16 opcode
  u16 id    = incrementing request id

host -> device, V25 (older firmware): same + u16 crc16 = 0

device -> host:
  u16 magic = 0x4252 ("BR", V26) / 0x5350 ("SP", V25)
  u16 size, u16 opcode, u16 id
  u16 error          (0 = ACK)
  data[size*2 - 2]
```

Transport: vendor control request `0`, value `0`, index `0`. OpenNI2 retries
`GET_VERSION` once after a 2 s timeout because the first command often gets no
reply; a stalled control pipe is cleared with `RESET_DEVICE`.

**Recovery gotcha (verified on hardware):** `RESET_DEVICE` clears a stalled
control pipe, but it leaves the depth sensor uninitialized — color still
streams, depth never produces a frame. Recover with `SET_MODE` (opcode 6,
payload `u16 = 4`, `XN_HOST_PROTOCOL_MODE_REBOOT`) and wait ~8 s for the
firmware to re-enumerate. `python tools\psdrv_probe.py --reboot` does this.

Opcodes (`XnHostProtocol.h`, V26 table):

| opcode | command |
|---|---|
| 0 | `GET_VERSION` |
| 1 | `KEEP_ALIVE` |
| 2 / 3 | `GET_PARAM` / `SET_PARAM` |
| 4 | `GET_FIXED_PARAMS` |
| 5 / 6 | `GET_MODE` / `SET_MODE` |
| 7 | `GET_LOG` |
| 22 | `ALGORITHM_PARAMS` |
| 42 | `ENABLE_EMITTER` |

Verified exchange:

```
> 47 4D 00 00 00 00 00 00
< 52 42 07 00 00 00 00 00  00 00
  08 05 22 00 20 20 21 00  05 00 0c 00
```

`XnVersions` decodes as: major/minor are sent byte-swapped (`08 05` → 5.8),
build `0x22`, chip `0x00212020` = `XN_CHIP_VER_PS1080A6`, FPGA `0x21`, system
version 5.

## Starting a stream (next step)

1. `SET_PARAM` (`opcode 3`) with `(u16 param, u16 value)` pairs:
   - `5 PARAM_GENERAL_STREAM0_MODE` = `1` (color) or `2` (depth) / `3` (IR)
   - `6 PARAM_GENERAL_STREAM1_MODE` = `2` for depth
   - `13 PARAM_IMAGE_RESOLUTION`, `14 PARAM_IMAGE_FPS`, `12 PARAM_IMAGE_FORMAT`
   - `19 PARAM_DEPTH_RESOLUTION`, `20 PARAM_DEPTH_FPS`, `18 PARAM_DEPTH_FORMAT`
2. `SET_MODE` (`opcode 6`) with one `u16` mode value (no reply is expected while
   the firmware switches).
3. Read bulk endpoint `0x82` (color) / `0x81` (depth).

Data arrives as mini-packets with a 12-byte header:

```c
struct { u16 magic; u16 type; u16 packet_id; u16 buf_size; u32 timestamp; }
```

The first bytes on each endpoint are corrupt by firmware design and must be
discarded, then frames are assembled and decompressed. The formats
(uncompressed RGB/Bayer, 11/12-bit packed depth, PS-compressed depth, JPEG) are
implemented in `Source/Drivers/PS1080/Formats` and `Xn*Processor.cpp`;
`XnDeviceSensorProtocolUsbEpCb` is the packet state machine.

This last stage is the remaining work for a complete OpenNI2 replacement; the
command channel above is already proven.

## Tooling: REA

`npx rea-agents@latest` (v6.8.0) was installed and run. Current state:

- Node 26.10.0 is below REA's requirement (26.12.1+, or 22.23.4+/24.22.1+).
- No analysis engine configured: `rea doctor` reports Ghidra and Hopper missing,
  so `analyze` fails with `provider_unavailable`.
- To enable: install Ghidra 12.1.x, set `GHIDRA_INSTALL_DIR` (JDK 21+), and use a
  supported Node version. `psdrv3.sys` is the useful target — it is the one
  component without source (e.g. to confirm the control-transfer buffer
  semantics and to study its reset path).

## Notes

- Used as protocol reference: `occipital/OpenNI2` (Apache-2.0), which includes
  `PSDrvPublic.h` and the PS1080 host driver.
- This is interoperability work on hardware in hand; no firmware is modified.
