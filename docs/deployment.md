# Docker Swarm deployment and data refresh

This workflow deploys the dashboard as a single read-only Docker Swarm service
while new runs are added every few minutes. It assumes the authoritative data
is kept in object storage and that each new run creates one new row in the
DuckDB database and an associated artifact directory.

## What gets deployed

The Docker image contains the QA Tool application, Python, and its locked
runtime dependencies. Harbor stores that image. It does **not** contain the
runs database or run artifacts.

Docker Swarm downloads the image from Harbor, starts `qa-tool serve` in a
container, mounts the shared filesystem into that container, and makes the
Streamlit port available only to the authenticated reverse proxy:

```text
source repository --docker build--> application image --push--> Harbor
                                                               |
                                                               v
browser --HTTPS--> LDAP proxy --private network--> Swarm service
                                                 |--read-only mount--> database + artifacts
                                                 `--write mount------> comparison archive
```

The container is disposable: Swarm can replace it without losing data. The
database, artifacts, and persistent comparison snapshots live outside the
container on shared storage.

## Before the first deployment

The platform team needs to choose:

- the Harbor repository and immutable image tag;
- the shared-filesystem path visible on a Swarm node;
- the node label used to place the service near that storage;
- the published port or existing HTTPS ingress route; and
- an ACL or ownership rule that lets UID/GID `10001` write only to the
  comparison archive.

The checked-in example uses `/srv/qa-tool`, port `8501`, and the node label
`qa_data=true`. A minimal host layout is:

```text
/srv/qa-tool/
├── current -> releases/initial
├── releases/
│   └── initial/
│       ├── runs.duckdb
│       └── store/
└── comparisons/
```

Create the directories and `current` link using the organisation's normal
shared-storage provisioning process. Both bind-mount source paths must exist
before Swarm starts the service. On NFS or another centrally managed
filesystem, prefer its ACL mechanism over changing ownership from a Swarm
node.

## Roles

| Role | Responsibility | Write access |
| --- | --- | --- |
| Ingestion job | Adds the new run to DuckDB and publishes a complete snapshot. | Database and object store |
| Synchronizer | Downloads and validates the published snapshot on the Swarm data node. | Local staging area |
| Dashboard service | Serves the currently promoted snapshot and saves user-created comparisons. | Comparison archive only |
| Dashboard user | Reads run data, performs comparisons, and may save shared comparison snapshots through the app. | No direct filesystem or database access |

Only the ingestion job writes DuckDB. The dashboard mounts the database and
artifacts read-only. Its service account may separately write to the configured
comparison archive so trusted users can preserve their results.

## Storage layout

Publish immutable snapshots rather than overwriting a database object that the
dashboard might be reading:

```text
object store
└── qa-tool/
    ├── snapshots/
    │   ├── 2026-07-15T12-00-00Z/
    │   │   ├── runs.duckdb
    │   │   └── store/
    │   └── 2026-07-15T12-03-00Z/
    │       ├── runs.duckdb
    │       └── store/
    └── latest.json
```

`latest.json` is a small manifest identifying the newest complete snapshot,
for example:

```json
{
  "snapshot": "2026-07-15T12-03-00Z",
  "database_sha256": "..."
}
```

Upload the database, newly created artifacts, and checksums first. Upload or
replace `latest.json` last. That makes the manifest the publish point: a
synchronizer never sees an incomplete snapshot.

## Per-run workflow

1. A run finishes and its artifact files are uploaded or otherwise made
   available to the ingestion job.
2. A scheduled ingestion job runs as the only DuckDB writer. It adds the run's
   metadata as one new row and rebuilds any required summary data.
3. The job produces a new immutable snapshot containing the resulting
   `runs.duckdb` and all artifacts needed by that database version.
4. The job verifies the upload, then updates `latest.json` to point to the new
   snapshot.
5. A synchronizer on the labelled Swarm data node polls `latest.json` every
   minute (or is triggered by the ingestion job). If the snapshot is new, it
   downloads it to a local staging directory such as
   `/srv/qa-tool/releases/<snapshot>/`.
6. The synchronizer verifies the checksum and opens the staged database in
   read-only mode for a basic validation query. It must not modify the current
   release in place.
7. The synchronizer atomically changes
   `/srv/qa-tool/current` to point at the new release. The dashboard receives
   only complete database/artifact pairs.
8. The next dashboard interaction resolves the promoted `current` pointer and
   uses the new file identity as its cache key. A configurable cache TTL
   (60 seconds by default) provides a bounded-staleness fallback, and the
   **Refresh database** control forces an immediate scoped reload. No service
   restart is required.

## Swarm mount arrangement

Mount the parent directory, not an individual `runs.duckdb` file. This allows
the `current` pointer to change without replacing a bind-mounted file:

```yaml
volumes:
  - type: bind
    source: /srv/qa-tool
    target: /data
    read_only: true
```

Configure the dashboard to use these paths:

```toml
[database]
path = "/data/current/runs.duckdb"
artifact_root = "/data/current/store"
```

If the shared directory is not yet using immutable releases and a `current`
pointer, the simpler `/data/runs.duckdb` and `/data/store` paths also work.
That layout is easier to start with, but the publisher must still avoid
modifying or replacing DuckDB while the dashboard has it open.

Provide that TOML file to the service using a Docker Swarm config and set
`QA_TOOL_SETTINGS` to its in-container path. Keep the service at one replica
unless the data-storage and refresh design has been tested for multiple
readers. The ingestion job is separate and has its own read-write working
area; it must never write through the dashboard's read-only mount.

The repository's `swarm-compose.yml` and `deploy/qa-tool.toml` implement this
arrangement. Before deployment, the platform team must change the Harbor image
name and, if necessary, the bind-mount source paths. On the labelled node,
both `/srv/qa-tool` and `/srv/qa-tool/comparisons` must already exist; the
container runs as UID/GID `10001`, which needs write permission only on the
comparison directory.

## Build and publish the image

Build the application image at a release tag, push it to Harbor, and deploy
that immutable tag from a Swarm manager:

```bash
docker build -t harbor.example.com/qa/qa-tool:0.7.1 .
docker push harbor.example.com/qa/qa-tool:0.7.1
docker stack deploy --with-registry-auth -c swarm-compose.yml qa-tool
```

If the build environment cannot pull from GHCR, pass the organization's mirror
of the Astral `uv` image using `--build-arg BASE_IMAGE=...`. The final QA Tool
image is the only application image that needs to be stored in Harbor.

The checked-in stack does not publish port `8501` on the Swarm routing mesh.
It attaches the service to the external `qa-tool-private` overlay network so
the organization's LDAP-authenticated HTTPS reverse proxy can reach it without
creating a public bypass. QA Tool does not implement LDAP authentication itself.

For a role-by-role checklist with the exact handoff and commands, use the
[production handoff](sysadmin-handoff.md).

## First deployment runbook

1. Replace `harbor.example.com/qa/qa-tool:0.7.1` in `swarm-compose.yml` with the
   real Harbor repository and release tag.
2. Change the bind-mount source paths if the shared filesystem is not mounted
   at `/srv/qa-tool` on the selected node.
3. Change `deploy/qa-tool.toml` if the database and artifact directories do not
   use the `current/runs.duckdb` and `current/store` layout.
4. From a Swarm manager, label the node that can see the storage and create the
   private proxy network:

   ```bash
   docker node update --label-add qa_data=true <node-name>
   docker network create --driver overlay --attachable qa-tool-private
   ```

5. Log in to Harbor, build and push the image, then deploy the stack:

   ```bash
   docker login harbor.example.com
   docker build -t harbor.example.com/qa/qa-tool:0.7.1 .
   docker push harbor.example.com/qa/qa-tool:0.7.1
   docker stack deploy --with-registry-auth -c swarm-compose.yml qa-tool
   ```

6. Check that Swarm created one healthy task:

   ```bash
   docker stack services qa-tool
   docker service ps qa-tool_qa-tool --no-trunc
   docker service logs qa-tool_qa-tool
   ```

   Open the HTTPS address configured by the platform team through its LDAP
   proxy. Direct access to `http://<swarm-node>:8501` must fail.

## Using the deployed dashboard

The web dashboard is read-only with respect to DuckDB and the run artifacts.
Users can filter runs, inspect supported artifact files, generate plots,
compare runs or collections, and download results. If the comparison mount is
enabled, **Preserve this comparison** writes an immutable snapshot under
`/srv/qa-tool/comparisons`; it does not modify the runs database.

After a new data snapshot is promoted, use **Refresh database** in the
dashboard for an immediate reload. Otherwise, a normal interaction sees the
new filesystem identity automatically, with the configured cache TTL acting
as a fallback.

## Updating or removing the service

For an application update, build and push a new immutable tag, change the image
in `swarm-compose.yml`, and run the same `docker stack deploy` command. Swarm
health-checks the replacement task and the stack is configured to roll back a
failed update. An operator can also request a rollback explicitly:

```bash
docker service rollback qa-tool_qa-tool
```

Remove the running service without deleting shared data using:

```bash
docker stack rm qa-tool
```

Removing a stack removes its containers and Swarm networking, not the Harbor
image or the database, artifact, and comparison directories on shared storage.

## Artifact paths written by local ingestion

The database's `artifact` values must resolve beneath the configured
`artifact_root` inside the container. For portable local ingestion, store paths
relative to the artifact root (for example `run-001`) or use the run UID as the
artifact directory name. Avoid recording workstation-only absolute paths such
as `/Users/name/...`, because the Swarm container cannot resolve them.

The CLI can remain a local `uv` workflow. Point it at a writable staging
database, publish a complete database-and-artifact snapshot, and let the
dashboard consume only the read-only promoted snapshot. Do not ingest directly
into the database currently opened by the dashboard.

## Operations

- Retain several prior snapshots so the `current` pointer can be rolled back.
- Record the snapshot identifier in service logs or a health page to make the
  displayed data version observable.
- Alert if the latest manifest is newer than the promoted local snapshot by
  more than the expected refresh interval.
- Run the synchronizer from an external scheduler or CI system. Docker Swarm
  does not provide a built-in cron scheduler.
