# SeaweedFS

[SeaweedFS](https://github.com/seaweedfs/seaweedfs) is a distributed object storage system used as the platform's S3-compatible object store for evidence files, registration documents, document-indexing originals, and ClickHouse cold-tier storage.

**License:** [Apache License 2.0](https://github.com/seaweedfs/seaweedfs/blob/master/LICENSE)

## Why object storage

Postgres and K8s PVCs cannot replace a dedicated S3-compatible store for this platform:

- **Presigned URLs** — browsers download files directly from storage without touching FastAPI; app servers don't carry file-transfer load.
- **Stateless app tier** — all backend replicas share the same buckets; no pod holds exclusive volume ownership; rolling updates are non-blocking.
- **ClickHouse cold-tier S3 disk** — ClickHouse's MergeTree tiered storage uses an S3 HTTP endpoint internally; this cannot be redirected to Postgres or a filesystem.
- **Multi-tenant bucket isolation** — per-tenant buckets (`tenant-<org>`) enforce data isolation at the storage layer, independent of application code.

Full analysis: [issue #510](https://github.com/AI-Trust-Services/ai-trust-platform/issues/510).

## Why SeaweedFS

MinIO CE was replaced because it reached end-of-life and carries an AGPL-3.0 licence — a legal risk for a SaaS platform. SeaweedFS was chosen as the standalone replacement:

- Apache 2.0, actively maintained, 10-year production history.
- S3-compatible (all 7 operations the platform uses verified in source), PVC-based (no raw block disks required).
- **Future path:** when the platform moves to IronCore infrastructure, SeaweedFS is replaced by Rook-Ceph via `ObjectBucketClaim` CRDs — zero application code change, only Helm values and endpoint env vars.

Full alternatives comparison: [issue #510](https://github.com/AI-Trust-Services/ai-trust-platform/issues/510).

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

## Accessing the UI on Gardener

The master and filer ship built-in web UIs. On Gardener all SeaweedFS ports are ClusterIP-only — port-forward to reach them:

```bash
# Master — cluster/volume status
kubectl port-forward svc/seaweedfs-master 9333:9333 -n <namespace>
# open http://localhost:9333

# Filer — browse /buckets and stored files
kubectl port-forward svc/seaweedfs-filer 8888:8888 -n <namespace>
# open http://localhost:8888
```

Both can run simultaneously (open two terminals). The filer's `/buckets` view is the most useful for verifying that files are stored correctly.

## Scaling

See [k8s/README.md — Scaling → Storage infrastructure → SeaweedFS](../../k8s/README.md) for replica and volume sizing guidance.

## Checking the license

```bash
# Inspect the upstream image directly
docker run --rm chrislusf/seaweedfs:4.59 cat /licenses/github.com/seaweedfs/seaweedfs/LICENSE
# or fetch from the upstream repo
curl https://raw.githubusercontent.com/seaweedfs/seaweedfs/master/LICENSE
```
