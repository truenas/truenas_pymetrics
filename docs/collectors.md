# Collectors

A collector reads one kernel source and returns the values exactly as the kernel gives them. It does not know about the
database or the daemon.

## Contract

The module of a collector has a `CollectorSpec` with:

- the name, which is also the start of its table names
- the interval of 5, 60 or 300 seconds
- the fields, each with a kind, a unit and a description. A `total` only goes up until the kernel starts it again, and a
  `gauge` is a value at one moment.
- the peaks, which are the highest rates between two reads
- the reset fields. A lower value in one of them means that the kernel started the totals again.
- the source fields. A change between null and a value in one of them means that the totals now come from another
  counter, which is also a reset.
- where it runs. A read in the main thread must not block. Any other read has its own thread.
- a class with `open()`, `read()` and `close()`

The interval is not a setting, because it decides the names of the tables and the times that a query looks up.

A new kernel must not stop the recording. A collector ignores values that it does not know and gives null for values
that the kernel does not have.

## How to add a collector

1. Write the module and a test with saved kernel text.
2. Add the `CollectorSpec` to `COLLECTORS` in `collectors/__init__.py`.

The tables and the queries come from the field list and need no change.

## Disk

The source is `/proc/diskstats`, and the entities are the disks from `truenas_pydisk`. The kernel gives the six times in
milliseconds with only 32 bits, and the daemon extends them to 64 bits.

The history of a disk belongs to a key and never to a name such as `sda`, because names can change at each boot and are
different on each controller. The key is the first of these that a disk has:

| Key | Disks |
|-----|-------|
| `{serial_lunid}` or `{serial}` | Almost all disks |
| `{uuid}` of its ZFS partition | A disk without a serial, or one that shares its serial and lunid with another disk, as behind some USB hubs |
| `{devicename}` | A disk that has none of these, or a copy with the same UUID. Its history can continue with another disk after a reboot. |

- `disks.py` gives the key and the current name of each disk. Use it to find a disk, and never the name in the database.
- The identities are read again when the list of devices changes, one minute after that because udev can be late, and
  when a total goes down. The last case is a swap that uses the same name again.
- The UUID needs a read of the disk, which can hang. Each such read has its own thread, and the disk has no row until
  the answer is there.
- After a change, the counts can be from the old disk and the key from the new one, so this disk has no row for one
  tick.

## CPU

The source is `/proc/stat`, with one entity for the whole system and one for each thread. There are no reset fields,
because `iowait` can go down.

## Rates

A client calculates each rate from two totals. `rates.py` has the rules, and a client in another language can use the
same test cases.

There is no rate between two points in these cases:

- One of the values is null. A client can leave out the points that are null and use the ones around them, because the
  difference of two totals is exact for any time.
- The second value is lower.
- A reset is after the first point and not after the second one.

CPU use is a share and not a rate:

```
busy  = user + nice + system + irq + softirq + steal
total = busy + idle + iowait
share = change of busy / change of total
```

Leave out `guest` and `guest_nice`, because the kernel already counts them in `user` and `nice`. Use the change of
`iowait` also when it is negative, because `idle` goes up by the same amount.
