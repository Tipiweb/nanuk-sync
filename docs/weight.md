# Body weight

`nanuk weight` and the *Overview* tab of the web app keep the weigh-ins of each device, in kilograms, taken with a
paired Polar Balance scale. This was tested with one Polar Balance (firmware 1.00); no other scale has been tried.

## Pairing (Linux)

Step on the scale, wait for the beep and the flashing Bluetooth icon, then pick "Polar Scale" in the Bluetooth
settings of the computer. The scale wakes up when someone steps on it, connects to the paired computers, says one
weight and hangs up a few seconds later. According to Polar's manual it holds up to 7 paired devices, and an eighth
replaces the first.

## Weighing in

Press the *Weigh in* button of the *Overview* tab, or run:

```
nanuk weight --weigh     # wait two minutes for the scale, and keep the weight for this device
```

Keep the computer near the scale, and step on it within two minutes. Weighing in works on Linux only.

The scale sends **one weight**, keeps no history as far as we know, and does not know who is on it. A weigh-in is
therefore started from one device and belongs to the person of that device: weigh in from the page of your own watch,
not from someone else's. The web app allows only one weigh-in at a time, for the whole app.

## The weigh-ins

- `nanuk weight` lists the last 30, oldest first, each with the difference from the previous one.
- A wrong weigh-in is removed with the *Remove* button of the history in the web app, or with
  `nanuk weight --remove ID`, where ID is the first column of the list.
- Each weigh-in is one small file in `<serial>/weight/`, named after its local time, so that backups made on
  different computers merge without a conflict and a restore never replaces an existing file. Weigh-ins are saved in
  backups too, even for a device whose watch was never copied.
- Kilograms only: a scale set to pounds is refused, and so is a weight outside 15 to 300 kg.
- The [start date](../README.md) hides the weigh-ins before it, without deleting them.
