#!/usr/bin/env bash
# ==============================================================================
# Double-Encrypted Daily PostgreSQL Backup to Private AWS S3 Bucket (us-east-2)
# 1) Client-side AES-256-CBC + PBKDF2 (600,000 iterations) using BACKUP_ENCRYPTION_KEY
# 2) Server-side SSE-S3 (AES256) over mandatory HTTPS
# Runs via cron on the server without exposing credentials in logs or ps output.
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

read_env_var() {
  local key="$1"
  grep -E "^${key}=" "${ENV_FILE}" | head -n1 | cut -d'=' -f2- | tr -d '\r"'"'" || true
}

# Load operational & backup vars safely (never echo them)
S3_BACKUP_BUCKET="$(read_env_var S3_BACKUP_BUCKET)"
AWS_DEFAULT_REGION="$(read_env_var AWS_DEFAULT_REGION)"
POSTGRES_USER="$(read_env_var POSTGRES_USER)"
BACKUP_ENCRYPTION_KEY="$(read_env_var BACKUP_ENCRYPTION_KEY)"
S3_BACKUP_ACCESS_KEY_ID="$(read_env_var S3_BACKUP_ACCESS_KEY_ID)"
S3_BACKUP_SECRET_ACCESS_KEY="$(read_env_var S3_BACKUP_SECRET_ACCESS_KEY)"

POSTGRES_USER="${POSTGRES_USER:-agent_user}"
AWS_DEFAULT_REGION="${AWS_DEFAULT_REGION:-us-east-2}"
export AWS_DEFAULT_REGION

if [[ -n "${S3_BACKUP_ACCESS_KEY_ID}" && "${S3_BACKUP_ACCESS_KEY_ID}" != REPLACE_* && -n "${S3_BACKUP_SECRET_ACCESS_KEY}" && "${S3_BACKUP_SECRET_ACCESS_KEY}" != REPLACE_* ]]; then
  export AWS_ACCESS_KEY_ID="${S3_BACKUP_ACCESS_KEY_ID}"
  export AWS_SECRET_ACCESS_KEY="${S3_BACKUP_SECRET_ACCESS_KEY}"
fi

if [[ -z "${S3_BACKUP_BUCKET}" || "${S3_BACKUP_BUCKET}" == REPLACE_* ]]; then
  echo "[BACKUP ERROR] S3_BACKUP_BUCKET no configurado en ${ENV_FILE}" >&2
  exit 1
fi

if [[ -z "${BACKUP_ENCRYPTION_KEY}" || "${BACKUP_ENCRYPTION_KEY}" == REPLACE_* || ${#BACKUP_ENCRYPTION_KEY} -lt 32 ]]; then
  echo "[BACKUP ERROR] BACKUP_ENCRYPTION_KEY inválida o menor a 32 caracteres en ${ENV_FILE}" >&2
  exit 1
fi

TIMESTAMP="$(date -u +%Y%m%dT%H%M%SZ)"
TMP_DIR="$(mktemp -d /tmp/pgbackup.XXXXXX)"
BACKUP_FILE="${TMP_DIR}/agent_memory_${TIMESTAMP}.sql.gz.enc"

cleanup() {
  unset BACKUP_PASS AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY BACKUP_ENCRYPTION_KEY S3_BACKUP_ACCESS_KEY_ID S3_BACKUP_SECRET_ACCESS_KEY || true
  rm -rf "${TMP_DIR}"
}
trap cleanup EXIT

cd "${APP_DIR}"

export BACKUP_PASS="${BACKUP_ENCRYPTION_KEY}"
docker compose -f "${COMPOSE_FILE}" exec -T db \
  pg_dump -U "${POSTGRES_USER}" -d agent_memory --no-owner --no-privileges \
  | gzip -9 \
  | openssl enc -aes-256-cbc -salt -pbkdf2 -iter 600000 -pass env:BACKUP_PASS -out "${BACKUP_FILE}"
unset BACKUP_PASS

if [[ ! -s "${BACKUP_FILE}" ]]; then
  echo "[BACKUP ERROR] El archivo de respaldo cifrado está vacío." >&2
  exit 1
fi

if ! head -c 8 "${BACKUP_FILE}" | grep -q "^Salted__"; then
  echo "[BACKUP ERROR] Verificación de encabezado cifrado OpenSSL (Salted__) falló." >&2
  exit 1
fi

S3_URI="s3://${S3_BACKUP_BUCKET}/postgres/agent_memory_${TIMESTAMP}.sql.gz.enc"
aws s3 cp "${BACKUP_FILE}" "${S3_URI}" \
  --sse AES256 \
  --only-show-errors

echo "[BACKUP OK] Respaldo PostgreSQL doblemente cifrado (AES-256-CBC+PBKDF2 + SSE-S3) subido a ${S3_URI} ($(du -h "${BACKUP_FILE}" | cut -f1))"
