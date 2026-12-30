# Protocol

What we know from observing a Grit X Pro and a Loop 2. The code is in [device.py](../src/nanuk_sync/device.py).

Requests and most files are protobuf messages. A **file operation** is a 16-bit little-endian header length, an
operation message (1: 0 get, 1 put, 2 merge, 3 remove; 2: path), then the content when writing. Reading a path that ends
in `/` lists it. A **query** is a 16-bit number with the top bit set, then its parameters.

Queries are the same on both kinds of devices.

| Query | Meaning |
|---|---|
| 1 | set the system time (UTC) |
| 3 | set the local time and offset |
| 4 | get the local time |
| 5 | get the disk space |
| 8 | get the battery level |

## Recent watches: serial port

The watch is a CDC-ACM port (`0da4:0014`). Each frame is one byte of flags, a 16-bit little-endian payload length, and
at most 509 bytes of payload.

| Flag | Meaning |
|---|---|
| 1 | first frame of a message (alone: a status code follows) |
| 2 | notification |
| 4 | data |
| 8 | more frames follow, or an empty request for the next one |

## Older devices: HID

The device (`0da4:0008`) uses reports of 64 bytes.

| Byte | Meaning |
|---|---|
| 0 | 1 to the device, 0x11 from it |
| 1 | (payload length + 1) × 4, plus 1 if more follows, plus 2 for a notification |
| 2 | packet number, from 0 |
| 3... | payload |

A message ends with an extra zero byte, counted in the length. A response starts with a 16-bit status code, 0 for
success. In both directions, the receiver acknowledges each packet that has more to follow with an empty packet: `01 05`
or `11 05`, and the number of that packet.

After its date changes, the Loop 2 answers 208 (wait for idling) for a short time; the request can be sent again. It also
updates its physical profile by itself, for example the maximum heart rate when the age changes.

## Files

| Path | Content |
|---|---|
| `/DEVICE.BPB` | model and serial number |
| `/U/0/S/UDEVSET.BPB` | device settings |
| `/U/0/S/PREFS.BPB` | units and formats |
| `/U/0/S/PHYSDATA.BPB` | weight, height, heart rate limits |
| `/U/0/<day>/DSUM/DSUM.BPB` | steps, distance, calories, and time at each intensity; can start again from zero after a restart |
| `/U/0/<day>/ACT/ASAMPL<n>.BPB` | steps of each minute, one file for each start of the watch |
| `/U/0/<day>/SLEEP/SLEEPRES.BPB` | sleep phases |
| `/U/0/<day>/NR/NR.BPB` | overnight recovery |
| `/U/0/<day>/E/<time>/TSESS.BPB` | summary of a session |
| `/U/0/<day>/E/<time>/00/` | one exercise: `BASE`, `SPORT`, `STATS`, `ZONES`, `LAPS`, `SAMPLES` and `ROUTE` |

`.GZB` files are the same messages compressed with gzip. The Grit X Pro refuses to create files (status 106).
