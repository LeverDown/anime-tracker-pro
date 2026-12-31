#!/bin/sh
set -eu

CERT_DIR="/etc/nginx/certs"
CERT_FILE="${CERT_DIR}/tls.crt"
KEY_FILE="${CERT_DIR}/tls.key"
TLS_DOMAIN="${TLS_DOMAIN:-localhost}"

mkdir -p "${CERT_DIR}"

if [ ! -s "${CERT_FILE}" ] || [ ! -s "${KEY_FILE}" ]; then
  echo "[proxy] Generating fallback self-signed TLS certificate for CN=${TLS_DOMAIN}"
  openssl req -x509 -nodes -newkey rsa:2048 -days 365 \
    -keyout "${KEY_FILE}" \
    -out "${CERT_FILE}" \
    -subj "/CN=${TLS_DOMAIN}" \
    -addext "subjectAltName=DNS:${TLS_DOMAIN},DNS:localhost,IP:127.0.0.1"
fi
