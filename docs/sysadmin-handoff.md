# QA Tool production handoff

This is the deployment checklist. Complete it from top to bottom. Commands are
run on a Docker Swarm **manager** unless a step says otherwise.

## 1. Agree the values

The application owner and platform team fill in this table before running any
commands:

| Name | Example | Agreed value |
| --- | --- | --- |
| Harbor image | `harbor.example.com/qa/qa-tool:0.7.1` | |
| Source Git tag or commit | `v0.7.1` | |
| Swarm data node | `swarm-worker-03` | |
| Host data root | `/srv/qa-tool` | |
| Public URL | `https://qa-tool.example.internal` | |
| Allowed LDAP group DN | `cn=qa-tool-users,ou=groups,dc=example,dc=internal` | |
| LDAP proxy owner/team | `Platform Web Services` | |

Do not continue while any value is blank.

## 2. Application owner: provide the release

The application owner does **not** log in to a production Swarm node.

1. Commit and push the Dockerfile, `swarm-compose.yml`, `deploy/qa-tool.toml`,
   and this document.
2. Create or identify the immutable Git tag/commit for the release.
3. Give the platform team:
   - the repository URL and tag/commit;
   - the agreed Harbor image name;
   - this completed checklist; and
   - the initial `runs.duckdb` plus its matching `store/` directory through the
     approved data-transfer route.
4. Confirm whether the build must use an internal base-image mirror or Python
   package index. Never send registry, index, or LDAP passwords in this file.

Stop here until the platform team confirms that the image was built and pushed.

## 3. Image builder: build and push

Replace the example image name in every command. Run these commands from the
checked-out release directory in the approved build environment:

```bash
docker login harbor.example.com
docker build -t harbor.example.com/qa/qa-tool:0.7.1 .
docker push harbor.example.com/qa/qa-tool:0.7.1
docker image inspect harbor.example.com/qa/qa-tool:0.7.1
```

If public registries are unavailable, supply the approved base-image mirror
with `--build-arg BASE_IMAGE=...`. If an internal Python index is required,
configure it before building; credentials must be supplied as BuildKit secrets,
not committed or passed as ordinary build arguments.

Record the pushed image digest in the change ticket. Do not deploy a mutable
tag such as `latest`.

## 4. Storage administrator: provision the data

Perform this step on the shared filesystem using the organisation's normal ACL
and data-transfer tools. The required result is:

```text
/srv/qa-tool/
├── current -> releases/initial
├── releases/
│   └── initial/
│       ├── runs.duckdb
│       └── store/
└── comparisons/
```

Requirements:

- `runs.duckdb` and everything under `store/` are a matching snapshot.
- Container UID/GID `10001:10001` can traverse and read the data root,
  `current`, `releases`, the database, and the artifact tree.
- UID/GID `10001:10001` cannot write to the database or artifact tree.
- UID/GID `10001:10001` can read, create, and modify content only under
  `comparisons/`.
- Both `/srv/qa-tool` and `/srv/qa-tool/comparisons` exist before deployment.

Use filesystem ACLs when the shared storage is LDAP/NFS managed. Do not make the
database or artifact tree world-writable.

Tell the Swarm administrator the exact host-visible data-root path when this
step is complete.

## 5. LDAP/reverse-proxy administrator: create the protected route

1. Confirm the allowed LDAP group DN from section 1.
2. Configure the public URL to require LDAP authentication over the
   organisation's standard HTTPS ingress or reverse proxy.
3. Authorize only members of that LDAP group. Return `403 Forbidden` to an
   authenticated user outside the group.
4. Configure the upstream as `http://qa-tool_qa-tool:8501` on the external
   Swarm overlay network `qa-tool-private`.
5. Enable HTTP streaming and WebSocket forwarding for the upstream.
6. Use LDAPS or StartTLS for LDAP. Store any read-only LDAP bind credential in
   the platform secret store, not in this repository.
7. Log the authenticated LDAP username at the proxy.
8. Do not expose or forward a separate unauthenticated route to port `8501`.

The proxy must join the `qa-tool-private` overlay network. If the organisation's
proxy runs outside Swarm, stop here and agree a firewall-restricted upstream
with the Swarm administrator instead of publishing the service generally.

## 6. Swarm administrator: edit and deploy

In the checked-out release:

1. Edit `swarm-compose.yml`:
   - replace `harbor.example.com/qa/qa-tool:0.7.1` with the agreed immutable
     Harbor image;
   - replace `/srv/qa-tool` paths if the storage administrator supplied a
     different host-visible root.
2. Edit `deploy/qa-tool.toml` only if the snapshot does not use
   `current/runs.duckdb` and `current/store`.
3. Label the selected data node:

   ```bash
   docker node update --label-add qa_data=true <data-node-name>
   ```

4. Create the private shared network once. `--attachable` permits an approved
   external proxy container or a temporary diagnostic container to join it:

   ```bash
   docker network create --driver overlay --attachable qa-tool-private
   ```

   If Docker says that the network already exists, inspect and reuse it; do not
   create a second network with a similar name.

5. Log in with the approved Harbor deployment credential and deploy:

   ```bash
   docker login harbor.example.com
   docker stack deploy --with-registry-auth -c swarm-compose.yml qa-tool
   ```

6. Check the task:

   ```bash
   docker stack services qa-tool
   docker service ps qa-tool_qa-tool --no-trunc
   docker service logs qa-tool_qa-tool
   ```

Expected result: one replica is running and the logs contain no database,
settings, permission, or artifact-root error.

## 7. Joint acceptance test

The application owner and LDAP/proxy administrator perform all tests:

1. Open the public HTTPS URL while logged out: authentication is required.
2. Log in as a valid LDAP user outside the allowed group: access is denied.
3. Log in as a member of the allowed group: the dashboard opens.
4. Confirm the expected database path and artifact root on the dashboard.
5. Open a run and inspect one known artifact.
6. Preserve a test comparison and confirm that it appears under
   `/srv/qa-tool/comparisons`.
7. Attempt `http://<any-swarm-node>:8501`: the dashboard must not be reachable.
8. Check the proxy log: it records the authenticated LDAP username.
9. Check the application log: it contains no credentials or sensitive artifact
   contents.

Do not declare the deployment complete if any test fails.

## 8. Normal ownership after launch

| Activity | Owner |
| --- | --- |
| Build and push a new application image | Release pipeline or image builder |
| Deploy or roll back the Swarm service | Swarm administrator |
| Add or remove website users | LDAP group owner |
| Maintain HTTPS and LDAP proxy configuration | Proxy administrator |
| Publish a new database/artifact snapshot | Data publisher |
| Promote or roll back `current` | Storage/data administrator |
| Investigate QA Tool behaviour | Application owner |

Adding a person to the LDAP group grants access to all data exposed by this QA
Tool deployment. This stack does not implement per-run or per-artifact groups.
