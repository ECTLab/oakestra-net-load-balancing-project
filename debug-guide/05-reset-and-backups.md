# Clean source baseline and private backups

On 2026-11-29 the user explicitly requested a clean Oakestra application state after
backup. The seven Oakestra hosts were quiesced, backed up, verified and reset.
SSH/root passwords, host networking/IP configuration and source checkouts were retained.

Every host has its private backup under:

```text
/root/oakestra-backups/20261129-source-debug/
```

A checksum-verified second copy is on the laptop, **outside both Git repositories**:

```text
C:\Users\USER\AppData\Local\Oakestra\Backups\20261129-source-debug\
```

Controller backups contain MongoDB archives, collection counts, Redis RDB data,
container specifications and service configuration. Cluster backups also contain
the persisted MQTT database copied and checked before it was cleared. Each MongoDB
archive was restored in a separate, network-isolated temporary MongoDB container;
application collection counts matched, including successful index restoration.
The temporary verification containers were then removed.

Worker backups contain configuration, systemd settings and the Oakestra containerd
container specifications/snapshot keys. Reset removed only the backed-up Oakestra
tasks/container registrations. Cached images, snapshots and their filesystem data
were retained on each worker; they are not copied into the laptop backup. The old
experimental ingress override and helper containers were disabled. Other OS data
and unrelated Docker/containerd namespaces were retained.

The reset cleared Oakestra application databases, Redis queues and MQTT persisted
sessions. The source services then recreated bootstrap state and registered the
two clusters/four workers. Existing applications are no longer deployed. The stock
bootstrap's web/API account is `Admin` / `Admin` in organization `root`; this is
separate from SSH authentication.

## Repeating a reset later

This is **not** part of F5 or Release. Use [reset-host.py](scripts/reset-host.py) only
for an intentional lab reset. For a new, unique run ID, execute `backup` and `verify`
on every Oakestra host and check all results before executing `reset` anywhere:

```bash
python3 debug-guide/scripts/reset-host.py backup --run-id NEW_RUN_ID
python3 debug-guide/scripts/reset-host.py verify --run-id NEW_RUN_ID
python3 debug-guide/scripts/reset-host.py reset --run-id NEW_RUN_ID --confirm-reset
```

The script stops the relevant Oakestra processes for a consistent backup. Verification
failure prevents reset. An already-completed reset for that run ID is skipped, so
re-running its command cannot clear newly created state again.

## Recovering data

Keep backups private: they include database data and inherited runtime configuration.
To restore an earlier application state, stop publishers/controllers/workers, back up
the current state under a new run ID and clear the current application state first.
Restore each Mongo archive to its matching container/port, never to a different layer:

| Host | Container | Mongo port |
|---|---|---|
| Root | `mongo` | 10007 |
| Root | `mongo_net` | 10008 |
| Cluster | `cluster_mongo` | 10107 |
| Cluster | `cluster_mongo_net` | 10108 |

For example, on the root host after the current state is backed up and quiesced:

```bash
docker exec -i mongo mongorestore --port 10007 --archive --gzip --drop < /root/oakestra-backups/20261129-source-debug/mongo.archive.gz
```

Restore the other matching archives likewise. Redis RDB and MQTT persistence files
must be restored to their recorded data locations while those processes are stopped;
`containers.json` records their mounts. Restart the brokers/databases, then the source
root, clusters and workers in that order. Recover deployed applications using their
backed-up descriptions and retained worker data. Restoring Mongo alone does not start
an application container or reconstruct a running process.

`configuration.tar.gz` and stopped `<name>.before-oak-source` containers retain the
previous lab configuration/runtime for a deliberate full rollback. Source worker
drop-ins are `90-oakestra-source.conf`; remove only those owned drop-ins when reverting
to the installed worker binaries. Inspect archive contents before restoring settings.
Do not run an old installer over the source baseline as a routine launch operation.
