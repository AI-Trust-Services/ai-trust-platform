# Mirror of the upstream SeaweedFS image, pinned and re-published to our own GHCR.
#
# Why a mirror and not a from-source build: MinIO taught us (twice) that upstream
# registries and binary downloads can disappear. Pulling+retagging a single pinned
# tag insulates us from that for a one-line Dockerfile. Bump the tag deliberately.
FROM chrislusf/seaweedfs:4.59
