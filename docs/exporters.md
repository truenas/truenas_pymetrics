# Exporters

An exporter sends the values of the collectors to another system, such as Graphite. Each one has its own thread in the
daemon, and `export.py` gives it the rows.

## When rows are sent

An exporter has an `interval`. At each multiple of it, the main thread puts all rows of this tick in the queue of the
exporter as one batch. The rows of a collector with a longer interval are sent each time they are new.

The interval is 5, 10, 15, 20, 30, 60 or 300 seconds. With another one, such as 35, most rows of the slower collectors
would never be in a batch.

The main thread never waits for an exporter. After an error, the batch stays in the queue until the next one arrives.
The queue has the last 10 batches, and a full queue drops the oldest one. Totals are exact for any interval, so a lost
batch costs only detail.

The rows come from memory and not from the database, so an exporter also works while the pool is full.

## Totals that start again

An exporter leaves out the totals of an entity one time in these cases:

- after a start of the daemon, and thus also after a failover
- after a reset of this entity, for example a disk that was connected again

The other system then has a gap. With the totals of the new controller in this place, it would draw their difference to
the ones of the old controller as a rate. Gauges have no rate and are always sent.

An exporter finds the resets itself, because the recorder forgets its state when the database fails.

## Contract

The module of an exporter has an `ExporterSpec` with:

- the name of the type in the configuration file
- the class of its settings, which is a subclass of `ExporterConfig`
- a class with `send()`, which raises an error when the rows did not arrive

`send()` must have a time limit. It gets a failed batch again, so the other system must accept the same row two times.
The names, kinds and units come from the field lists of the collectors, so a new collector needs no change here.

To add an exporter, write the module and add its `ExporterSpec` to `EXPORTERS` in `exporters/__init__.py`.

## Graphite

The exporter uses the plaintext protocol over TCP. The path of a value is
`<prefix>.<namespace>.<collector>.<entity>.<field>`, for example `truenas.nas1.net.eno1.rx_bytes`.

- The entity is the key and not the name, because `sda` can be another disk after a reboot. Only a pool has its name
  there, because its key is a GUID that no user knows. A vdev has its GUID, because its name can have the name of a
  disk. `metrics.list` of middleware gives the name for each key.
- Each character of a part that is not a letter, a digit, `-` or `_` is replaced with `_`. A dot separates the parts,
  and the prefix and the namespace can have more than one part.
- A null value is not sent, because the protocol has no form for it.
- Each batch has its own connection, which ends when the server closes it. This is the only sign that the server has
  read everything. Rows in the buffer of the kernel are lost when the server stops, and a firewall can drop an idle
  connection without an error.
- A forwarder or a load balancer whose server is down closes the connection before the rows arrive. The exporter thus
  also waits until the kernel knows if the rows were accepted.

The storage interval of Graphite must be the same as the interval of the exporter. With a shorter one, `perSecond` has
no result, because there are empty slots between the values. With a longer one, the gap after a failover is lost. An
exporter with less than 60 seconds needs a separate storage rule of 60 seconds for the paths of the collectors with this
interval, for example `arc` and `pool_io`.

Graphite calculates the rates from the totals:

| Value | Expression |
|-------|------------|
| Reads of a disk in MB/s | `scale(perSecond(truenas.nas1.disk.<key>.rd_bytes), 0.000001)` |
| Received traffic in bit/s | `scale(perSecond(truenas.nas1.net.eno1.rx_bytes), 8)` |
| CPU use in percent | `asPercent(sumSeries(perSecond(truenas.nas1.cpu.cpu.{user,nice,system,irq,softirq,steal})), sumSeries(perSecond(truenas.nas1.cpu.cpu.{user,nice,system,irq,softirq,steal,idle,iowait})))` |

Graphite cannot delete values. When the clock steps back, the first new value follows an old one, and the rate between
them is wrong.
