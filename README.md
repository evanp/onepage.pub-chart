# onepage.pub-chart
Helm chart for onepage.pub

## Database backups

Enable scheduled SQLite backups with the `databaseBackup` values. Backups are
disabled by default and require Kubernetes 1.27+ and persistent storage. The
database path comes from `onepagePub.database` and must be a file beneath `/data`.

Create a Secret in the release's namespace containing `AWS_ACCESS_KEY_ID` and
`AWS_SECRET_ACCESS_KEY`. Use a key with read/write access to the backup bucket.
The chart references this existing Secret; credentials do not go in Helm values.

For example, add the following to your private values file:

```yaml
databaseBackup:
  enabled: true
  schedule: "0 3 * * *"
  timeZone: "Etc/UTC"
  s3:
    endpoint: "https://tor1.digitaloceanspaces.com"
    region: "us-east-1"
    bucket: "database-backups-example"
    prefix: "opp/database"
    existingSecret: "opp-database-backup"
```

Replace the bucket and Secret names with your own. For DigitalOcean Spaces, the
endpoint selects the datacenter; `us-east-1` is the client region setting.
The bucket must already exist and should be private. Set retention through the
bucket's lifecycle rules; the backup job does not delete previous backups.

Each run uses the `sqlite3` CLI's `.backup` command to create a consistent
snapshot while the application runs, including committed data in its write-ahead
log. The snapshot is checked with `PRAGMA integrity_check` before the uploader
starts.
Files have UTC timestamps and the backup pod's unique ID, for example
`opp/database/20261202T030000Z-01234567-89ab-cdef-0123-456789abcdef.sqlite3`.
Failed snapshots are not uploaded. Temporary files are discarded when the pod
is removed.

The CronJob prevents overlapping scheduled runs. Each Job has a 30-minute
deadline and one retry. It retains one successful and three failed Jobs.
Its pod is scheduled on the application's node so both can access the
`ReadWriteOnce` volume. The source directory is mounted only into the snapshot
container. The uploader receives only the snapshot directory and S3 credentials.
The job does not back up uploaded files.

The snapshot uses the Alpine-based `keinos/sqlite3` image; the uploader uses the
official AWS CLI image.
Override `databaseBackup.snapshotImage` and `databaseBackup.uploadImage` to select
other compatible versions or registries. `databaseBackup.resources` applies to
both containers. The uploader calculates request checksums only when required,
for compatibility with S3-compatible endpoints.

Before deploying changes to an existing installation, take a manual database
backup. After enabling backups, run a job manually and confirm that its snapshot
can be downloaded and restored:

```sh
kubectl create job --from=cronjob/opp-one-page-pub-db-backup opp-backup-check
```

Use your release's namespace and generated CronJob name. A custom release name,
`nameOverride`, or `fullnameOverride` changes that name.

### Restore

1. Download the selected `.sqlite3` snapshot from the bucket and check it with
   `PRAGMA integrity_check`; the result must be `ok`.
2. Disable scheduled backups and stop the application completely. Keep a manual
   copy of the existing database and any `-wal` and `-shm` files before replacing
   them.
3. With no database connections open, replace the file at `onepagePub.database`
   with the snapshot. Remove the old database's `-wal` and `-shm` files so they
   cannot be applied to the restored snapshot. Preserve the file's ownership and
   access permissions for the application.
4. Start the application and verify its data before re-enabling scheduled
   backups. Uploaded files require a separate backup and restore process.

## Development

With Helm installed, run:

```sh
helm lint .
helm template backup-check . \
  --set databaseBackup.enabled=true \
  --set databaseBackup.s3.endpoint=https://objectstorage.example \
  --set databaseBackup.s3.bucket=database-backups-example \
  --set databaseBackup.s3.existingSecret=backup-credentials \
  > /dev/null
```

CI runs these same checks. They do not contact Kubernetes or S3.
