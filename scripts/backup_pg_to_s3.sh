#!/usr/bin/env bash
# ==============================================================================
# Encrypted Daily PostgreSQL Backup to Private AWS S3 Bucket
# Runs via cron on the server without exposing credentials in logs.
# ==============================================================================
set -euo pipefail
umask 077

APP_DIR="${APP_DIR:-/opt/algorithm}"
ENV_FILE="${APP_DIR}/.env"
COMPOSE_FILE="${APP_DIR}/docker-compose.prod.yml"

if [[ ! -f "${ENV_FILE}" ]]; then
  echo "[BACKUP ERROR] No se encontró ${ENV_FILE}" >&2
  exit 1
fi

# Load only non-sensitive operational vars safely (never echo them)
S3_BACKUP_BUCKET="$(grep -E '^S3_BACKUP_BUCKET=' "${ENV_FILE}" | head -n1 | cut -d'=' -f2- | tr -d '\r"'"'" )"
AWS_DEFAULT_REGION="$(grep -E '^AWS_DEFAULT_REGION=' "${ENV_FILE}" | head -n1 | cut -d'=' -f2- | tr -d '\r"'"'" )"
POSTGRES_USER="$(grep -E '^POSTGRES_USER=' "${ENV_FILE}" | head -n1 | cut -d'=' -f2- | tr -d '\r"'"'" )"

POSTGRES_USER="${POSTGRES_USER:-agent_user}"
AWS_DEFAULT_REGION="${AWS_DEFAULT_REGION:-eu-south-2}"
export AWS_DEFAULT_REGION

if [[ -z "${S3_BACKUP_BUCKET}" || "${S3_BACKUP_BUCKET}" == REPLACE_* ]]; then
  echo "[BACKUP ERROR] S3_BACKUP_BUCKET no configurado en ${ENV_FILE}" >&2
  exit 1
fi

TIMESTAMP="$(date -u +%Y%m%dT%H%M%SZ)"
TMP_DIR="$(mktemp -d /tmp/pgbackup.XXXXXX)"
BACKUP_FILE="${TMP_DIR}/agent_memory_${TIMESTAMP}.sql.gz"

cleanup() {
  rm -rf "${TMP_DIR}"
}
trap cleanup EXIT

cd "${APP_DIR}"

docker compose -f "${COMPOSE_FILE}" exec -T db \
  pg_dump -U "${POSTGRES_USER}" -d agent_memory --no-owner --no-privileges \
  | gzip -9 > "${BACKUP_FILE}"

if [[ ! -s "${BACKUP_FILE}" ]]; then
  echo "[BACKUP ERROR] El archivo de respaldo está vacío." >&2
  exit 1
fi

S3_URI="s3://${S3_BACKUP_BUCKET}/postgres/agent_memory_${TIMESTAMP}.sql.gz"
aws s3 cp "${BACKUP_FILE}" "${S3_URI}" \
  --sse AES256 \
  --only-show-errors

echo "[BACKUP OK] Respaldo PostgreSQL cifrado subido a ${S3_URI} ($(du -h "${BACKUP_FILE}" | cut -f1))"
