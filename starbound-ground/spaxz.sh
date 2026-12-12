#!/usr/bin/env bash
# Run any ground command as SPAXZ (co-36980). Real env vars win over .env, so these override Starbound's.
set -eu
cd "$(dirname "$0")"
set -a; . ./.env.spaxz; set +a
exec python3 "$@"
