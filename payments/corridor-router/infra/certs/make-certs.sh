#!/bin/sh
# Author: Animesh Kumar Dubey
# Makes throwaway certificates for the local platform: a private CA, a server certificate for the
# partner simulator, a client certificate for the payout API and its key for signing messages.
# A real deployment gets these from the partner, a private CA or an HSM.
set -eu
OUT="${1:-/certs}"
[ -f "$OUT/done" ] && exit 0
cd "$OUT"
issue() { # name, extended key usage, alternative names
  openssl req -newkey rsa:2048 -nodes -keyout "$1.key" -out "$1.csr" -subj "/O=Corridor local/CN=$1"
  printf 'extendedKeyUsage=%s\nsubjectAltName=%s\nbasicConstraints=critical,CA:false\n' "$2" "$3" > "$1.ext"
  openssl x509 -req -in "$1.csr" -CA ca.pem -CAkey ca.key -CAcreateserial -days 365 -sha256 \
    -extfile "$1.ext" -out "$1.pem"
  rm "$1.csr" "$1.ext"
}
openssl req -x509 -newkey rsa:3072 -nodes -days 365 -keyout ca.key -out ca.pem -subj "/CN=Corridor local CA" \
  -addext "basicConstraints=critical,CA:true" -addext "keyUsage=critical,keyCertSign,cRLSign"
issue partners serverAuth DNS:partner-simulator,DNS:toxiproxy,DNS:localhost
issue payout-api clientAuth DNS:payout-api
issue signing emailProtection DNS:payout-api
openssl pkcs12 -export -name corridor-signing -in signing.pem -inkey signing.key -passout pass:local-signing \
  -out signing.p12
rm ca.key signing.key
# Local only: the services run as another user than this script.
chmod 0644 ./*
touch done
