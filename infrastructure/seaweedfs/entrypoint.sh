#!/bin/sh
# SeaweedFS all-in-one entrypoint (master + volume + filer + S3 in one container).
#  1. write the S3 identity file from S3_ACCESS_KEY / S3_SECRET_KEY (never stored in git);
#  2. start `weed server -s3` in the background;
#  3. wait for the filer, then create S3_BUCKET if it does not exist (idempotent);
#  4. mark the container ready for the healthcheck and hand over to the server process.
set -eu

: "${S3_ACCESS_KEY:?S3_ACCESS_KEY must be set in .env}"
: "${S3_SECRET_KEY:?S3_SECRET_KEY must be set in .env}"
BUCKET="${S3_BUCKET:-frames}"

rm -f /tmp/mmai-ready
mkdir -p /etc/mmai
umask 077
cat > /etc/mmai/s3.json <<EOF
{
  "identities": [
    {
      "name": "mmai",
      "credentials": [{ "accessKey": "${S3_ACCESS_KEY}", "secretKey": "${S3_SECRET_KEY}" }],
      "actions": ["Admin", "Read", "List", "Tagging", "Write"]
    }
  ]
}
EOF

weed server -dir=/data -s3 -s3.port=8333 -s3.config=/etc/mmai/s3.json \
  -master.volumeSizeLimitMB=1024 -volume.max=0 &
SERVER_PID=$!

# Forward stop signals so `docker compose down` shuts the server down cleanly.
trap 'kill -TERM "$SERVER_PID" 2>/dev/null' TERM INT

echo "[mmai] waiting for filer..."
i=0
until wget -q -O /dev/null http://127.0.0.1:8888/ 2>/dev/null; do
  i=$((i + 1))
  if [ "$i" -gt 120 ]; then echo "[mmai] filer did not start" >&2; exit 1; fi
  if ! kill -0 "$SERVER_PID" 2>/dev/null; then echo "[mmai] weed server exited" >&2; exit 1; fi
  sleep 1
done

# The shell needs the master to have a volume server registered; retry briefly.
i=0
until echo "s3.bucket.list" | weed shell -master=127.0.0.1:9333 -filer=127.0.0.1:8888 >/tmp/buckets.txt 2>&1; do
  i=$((i + 1))
  if [ "$i" -gt 30 ]; then echo "[mmai] weed shell unavailable" >&2; cat /tmp/buckets.txt >&2; exit 1; fi
  sleep 1
done

if grep -qE "^[[:space:]]*${BUCKET}([[:space:]]|$)" /tmp/buckets.txt; then
  echo "[mmai] bucket '${BUCKET}' already exists"
else
  echo "s3.bucket.create -name ${BUCKET}" | weed shell -master=127.0.0.1:9333 -filer=127.0.0.1:8888
  echo "[mmai] bucket '${BUCKET}' created"
fi

touch /tmp/mmai-ready
wait "$SERVER_PID"
