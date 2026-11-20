#!/usr/bin/env bash
set -euo pipefail

# Use a disposable database. The destructive downgrade flag must never target user data.
db_file="$(mktemp /tmp/sparkle-migrations-XXXXXX.db)"
trap 'rm -f "$db_file"' EXIT
db_url="sqlite:///$db_file"

SPARKLE_DATABASE_URL="$db_url" alembic upgrade head
SPARKLE_DATABASE_URL="$db_url" SPARKLE_ALLOW_DESTRUCTIVE_DOWNGRADE=1 alembic downgrade base
SPARKLE_DATABASE_URL="$db_url" alembic upgrade head
SPARKLE_DATABASE_URL="$db_url" alembic current
