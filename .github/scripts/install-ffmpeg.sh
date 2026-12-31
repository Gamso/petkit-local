#!/usr/bin/env bash
# Install ffmpeg on a runner, without waiting on a slow package mirror.
#
# The runner's own mirror (azure.archive.ubuntu.com) once served these packages
# at 126 kB/s, and a step of 13 s took over 9 minutes. So a download gets two
# minutes, then the mirror is dropped from apt's list, which leaves Ubuntu's own.
# What was already fetched is kept.
set -euo pipefail

fetch() {
  sudo timeout -k 10 120 apt-get -o Acquire::Retries=3 "$@"
}

for attempt in 1 2 3; do
  if fetch update && fetch install -y --no-install-recommends --download-only ffmpeg; then
    # Not under the limit: cutting dpkg short would leave packages half set up.
    sudo apt-get install -y --no-install-recommends ffmpeg
    exit 0
  fi
  echo "::warning::attempt ${attempt} at fetching ffmpeg failed or was too slow; leaving the Azure mirror"
  sudo sed -i '/azure/d' /etc/apt/apt-mirrors.txt || true
done
echo "::error::could not fetch ffmpeg"
exit 1
