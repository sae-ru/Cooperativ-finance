#!/usr/bin/env bash
set -euo pipefail

# Only grant access to newly generated secrets on a disposable Actions runner.
if [[ "${GITHUB_ACTIONS:-}" != true || -e secrets || -L secrets ]]; then
  echo "CI bootstrap requires a clean Actions checkout" >&2
  exit 1
fi
sh ./scripts/bootstrap-node.sh

# Compose mounts file secrets with their host permissions. Keep the directory
# private and grant read access to the non-root UIDs used by the containers.
if ! command -v setfacl >/dev/null; then
  sudo apt-get update -qq
  sudo apt-get install -y --no-install-recommends acl
fi
postgres_image="$(docker compose config --images postgres)"
postgres_uid="$(docker run --rm --network none --entrypoint id "$postgres_image" -u postgres)"
setfacl -m u:10001:r-- secrets/*  # backend/Dockerfile, including migrations
setfacl -m "u:$postgres_uid:r--" secrets/postgres_app_password secrets/postgres_migrator_password
