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

The device (`0da4:0008`) uses reports of 64 bytes. Byte 0 is the report id on Linux hidraw and on macOS
alike — IOKit also takes it as its own argument — and macos.py only puts it back when a report arrives without
it, so the protocol code is the same.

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

## Bluetooth

The same requests and answers go over Bluetooth Low Energy, in the service `FEEE`. A Grit X Pro that was paired with a
Linux computer answered the clock query and listed its folders this way, with nothing sent before. What follows was read
in the source of Polar's [BLE SDK](https://github.com/polarofficial/polar-ble-sdk), then confirmed by those answers for
short requests; requests longer than one packet have not been sent to a watch.

| Characteristic | Use |
|---|---|
| `FB005C51-02E7-F387-1CAD-8ACD2D8DF0C8` | requests (write without response) and answers (notifications) |
| `FB005C52-...` | notifications of the watch |
| `FB005C53-...` | notifications to the watch: start and end of a sync, but also a reset |

Each packet is one byte, then a part of the message. Nobody asks for the next packet.

| Bits | Meaning |
|---|---|
| 0 | 0 for the first packet of a message, 1 for the others |
| 1-2 | 0: a 16-bit status code follows; 1: last packet; 3: more packets follow |
| 4-7 | packet number, from 0 to 15 and again |

Without the announcement of a sync, a Grit X Pro ends the connection after 66 seconds, whatever is read, sends about
2.4 kB per second, and then refused two new connections. With it, the connection held for a whole copy of 5.8 MB in under
seven minutes, about 15 kB per second. A packet can still be lost: it happened once in four reads of a file of 134 kB.

| Order | Message | Bytes |
|---|---|---|
| 1 | query 13, may a sync start (on `FB005C51`, answered) | `0d 80` |
| 2 | notification 8, open a session (on `FB005C53`, like the next ones) | `08` |
| 3 | notification 0, start the sync | `00` |
| 4 | notification 1, stop the sync, with field 1 = 1: completed, or 0: not completed | `01 08 01` or `01 08 00` |
| 5 | notification 9, close the session | `09` |

**Notification 2 resets the watch.** A Grit X Pro was sent message 4 with 0, then with 1 after a later copy. What
either of them changes for the next sync with Polar Flow is not known. According to Polar's documentation, the watch writes the
activity of the day to its files at midnight, when the USB cable is connected, or when a sync starts.

## Files

| Path | Content |
|---|---|
| `/DEVICE.BPB` | model and serial number |
| `/U/0/S/UDEVSET.BPB` | device settings |
| `/U/0/S/PREFS.BPB` | units and formats |
| `/U/0/S/PHYSDATA.BPB` | weight, height, heart rate limits |
| `/U/0/<day>/DSUM/DSUM.BPB` | steps, distance, calories, and time at each intensity; can start again from zero after a restart. Field 7 holds eight durations (messages of hours, minutes, seconds): 1 not worn, 2 sleep, 3 sedentary, 4 light, 5 and 6 moderate, 7 and 8 vigorous — the activity class plus one, with not worn first. Checked against the activity classes on 46 days |
| `/U/0/<day>/ACT/ASAMPL<n>.BPB` | steps of each minute (field 5) and activity classes (field 7); one file for each start of the watch |
| `/U/0/<day>/SLEEP/SLEEPRES.BPB` | sleep phases; absent on devices such as the Loop 2, which write activity classes only |
| `/U/0/<day>/NR/NR.BPB` | overnight recovery, from half an hour to four and a half hours of sleep: mean beat interval (8, ms), RMSSD (9, ms) and breathing interval (10, ms); the balance of the nervous system against the person's own nights (3, about -10 to +10, -100 when not computed). Named in [Polar's published definition](https://github.com/polarofficial/polar-ble-sdk/blob/master/sources/Android/android-communications/library/src/sdk/proto/nightly_recovery.proto); on one watch the breathing stayed within a few breaths a minute from night to night |
| `/U/0/<day>/NR/AUTOS.BPB`, `/U/0/AUTOS/AUTOS<nnn>.BPB` | heart rate the watch measures by itself; [below](#automatic-heart-rate) |
| `/U/0/<day>/E/<time>/TSESS.BPB` | summary of a session |
| `/U/0/<day>/E/<time>/00/` | one exercise: `BASE`, `SPORT`, `STATS`, `ZONES`, `LAPS`, `SAMPLES` and `ROUTE` |
| `/U/0/ROUTES/<n>/PROUTE.BPB` | a route: name, length, first point, one message per point |
| `/U/0/FAV/<nn>/ID.BPB`, `TST.BPB` | a favourite, which refers to a route |

`.GZB` files are the same messages compressed with gzip. The Grit X Pro refuses names it does not
expect (status 106).

## Routes (experimental)

Observed on a Grit X Pro only. A route is a folder `/U/0/ROUTES/<n>/` (n = 0, 1, 2...) holding
`PROUTE.BPB`, and a favourite that points to a route is a folder `/U/0/FAV/<nn>/` (two digits)
holding `ID.BPB` and `TST.BPB`. A folder is created by writing (PUT) empty content to its path
ending in `/`; writing into a folder that does not exist fails with status 200. The watch keeps at
most 500 points per route.

`PROUTE.BPB`:

| Field | Content |
|---|---|
| 1 | message {1 uint32 route id} |
| 2 | message {1 text name} |
| 3 | float32 length in metres, computed on the original track |
| 4 | message {1 double latitude, 2 double longitude} of the first point |
| 5 | float32 altitude of the first point |
| 6 | repeated message, one per point, the first point included (all zeros): {1 sint32 metres east of the first point, 2 sint32 metres north of it, 3 uint32 time offset in milliseconds, 4 sint32 altitude difference with the first point in metres}. sint32 is zigzag, and the offsets are from the first point, not from the previous one |
| 9 | uint 1 |
| 10, 11 | creation and change time, same message as the system time |
| 12 | text: a random UUID |

`ID.BPB`: 1 uint32 favourite id, 2 creation time, 3 change time, here with field 3 (trusted) = 0
instead of 1. `TST.BPB`: 2 message {1 text name}, then 6 message {1 uint 3, 2 optional message
{1 uint sport id}, 4 empty bytes, 5 message {1 uint32 route id}}, in this order.

A route may also have an `INSTRU.BPB` with turn by turn instructions; it is not written here.
A route and a favourite created this way show on the screen of a Grit X Pro (one test). They were not there when we first
looked, only later the same day; what made them appear is not known. REMOVE on the files, then on the
two folders, took them away again (one test): every other route and favourite was unchanged, byte for byte.
After the import the watch answered 202 (busy) to every folder listing, while the clock, the battery and `/DEVICE.BPB`
still answered. It answered again hours later, then was busy once more just before it was unplugged. The cause is not known.

`.GZB` files are the same messages compressed with gzip.

## Automatic heart rate

Found by comparing files of one Grit X Pro with its night summaries. Each file covers the day in field 1; the numbered files hold
the last days in more detail. Fields 2 and 3 repeat, and both begin with a trigger type (1) and a local time (2: hour, minute,
second, millisecond).

- Field 2: heart rates in field 3 (packed), one value alone or one a second, up to 900. 0 means that none was found.
- Field 3: a message with intervals between beats. Its field 1 holds their lengths in ms, field 2 an error estimate in ms, both
  zigzag encoded as differences from the previous one. Field 3 is the state of each interval: bit 0 seems to be skin contact, bit 1
  movement. Fields 2 and 3 are only in the numbered files and in some of the others.

A watch that stopped during a write leaves a file cut in its last entry; the entries before are good.

## Activity classes

In `ASAMPL<n>.BPB`, field 1 is the local date-time of the first sample, field 3 the interval between samples (a
message of hours, minutes and seconds, normally one minute), and field 5 the step count of each interval. A file thus
covers a known time only: from field 1, for as many intervals as it has counts. Field 7 repeats a message holding the
class (1 sleep, 2 sedentary, 3 light, 4 and 5 moderate, 6 and 7 vigorous, 8 not worn), the local date-time when this
class begins, and a float. The entries count in the order of the file, not of their times: a file opens with a
placeholder class 8 whose time can be half a minute after the true first class that follows it, and no entry ever
goes back in time. A class holds until the next entry of the same file or the end of that file, never beyond. Files
can overlap in time: where they do, a class other than 8 wins over 8, and between two others the lower file number
wins. Time that no file covers counts as not worn, except a gap of up to five minutes, which continues the class.
Files whose clock year is before 2000 or after 2100 are ignored. For the steps of a day, each minute counts the
largest value among the files, so that overlapping files do not count the same minutes twice. Nanuk derives the night
from these classes the way Polar's manual describes sleep time: the longest continuous rest between 18:00 and 18:00
the next day, breaks under one hour not ending it but not counted as sleep, a break of one hour or more ending it,
and at least two hours of sleep for a rest to count as a night. A night also needs a few steps in the same 24 hours,
and an uninterrupted sleep class of more than twelve hours, joined across files, is taken as a device lying still;
both limits are our conventions, not Polar's. Compared with SLEEPRES on ten nights of one watch, this sleep was about
15 to 60 minutes longer; other devices are untested.
