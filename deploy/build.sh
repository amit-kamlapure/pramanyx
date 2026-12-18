#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
: "${PUBLIC_HOST:?set the private DNS name}" "${RDS_CA:?set the path to the trusted RDS bundle}" "${RELEASE:?set an image tag}"
[[ $PUBLIC_HOST =~ ^[a-z0-9.-]+$ && -s $RDS_CA ]]
# BuildKit excludes secret contents from cache keys. Force a new layer after a CA rotation.
ca_sha=$(shasum -a 256 <"$RDS_CA" | cut -d' ' -f1)
for target in api web gateway; do
  docker buildx build --platform linux/amd64 --load --target "$target" \
    --secret "id=rds_ca,src=$RDS_CA" --build-arg "RDS_CA_SHA256=$ca_sha" --build-arg "PUBLIC_HOST=$PUBLIC_HOST" \
    -t "pramanyx-$target:$RELEASE" .
done
