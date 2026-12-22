# SeaweedFS

[SeaweedFS](https://github.com/seaweedfs/seaweedfs) is a distributed object storage system used as the platform's S3-compatible object store for evidence files, registration documents, document-indexing originals, and ClickHouse cold-tier storage.

**License:** [Apache License 2.0](https://github.com/seaweedfs/seaweedfs/blob/master/LICENSE)

## Mirror

`Dockerfile` mirrors the upstream image to our own GHCR registry, pinned to a specific tag. This insulates deployments from upstream registry availability issues.

To bump the version, update the tag in `Dockerfile` and push — CI rebuilds and republishes the mirror automatically:

```dockerfile
FROM chrislusf/seaweedfs:<new-version>
```

Check the [SeaweedFS releases page](https://github.com/seaweedfs/seaweedfs/releases) for available versions.

## Deployment

The platform runs SeaweedFS via the [seaweedfs-operator](https://github.com/seaweedfs/seaweedfs-operator) (chart `oci://ghcr.io/seaweedfs/charts/seaweedfs-operator`, version pinned in `Makefile` / `shoot-cluster-init.sh`). The operator is installed once per cluster; each namespace gets its own isolated `Seaweed` CR with four components:

| Service | Port | Purpose |
|---|---|---|
| `seaweedfs-master` | 9333 | Volume assignment and cluster coordination |
| `seaweedfs-filer` | 8888 | File metadata (backed by this namespace's Postgres `seaweedfs_filer` DB) |
| `seaweedfs-s3` | 8333 | S3-compatible gateway (used by all application backends) |
| volume server | — | Actual data storage (PVC `mount0-seaweedfs-volume-0`) |

## Scaling

See [k8s/README.md — Scaling → Storage infrastructure → SeaweedFS](../../k8s/README.md) for replica and volume sizing guidance.

## Checking the license

```bash
# Inspect the upstream image directly
docker run --rm chrislusf/seaweedfs:4.59 cat /licenses/github.com/seaweedfs/seaweedfs/LICENSE
# or fetch from the upstream repo
curl https://raw.githubusercontent.com/seaweedfs/seaweedfs/master/LICENSE
```
