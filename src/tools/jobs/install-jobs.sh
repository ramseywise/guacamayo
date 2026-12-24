#!/usr/bin/env bash
# Install the launchd jobs for this clone.
#
# The plists beside this script are templates: __REPO__ stands for this repo's path and
# __HOME__ for the home directory. This script fills both in, writes the result to
# ~/Library/LaunchAgents and reloads each job.
#
# Usage: src/tools/jobs/install-jobs.sh [--dest DIR] [--no-load]
#   --dest DIR   write the plists to DIR instead of ~/Library/LaunchAgents
#   --no-load    write the files only; do not call launchctl
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
DEST="${HOME}/Library/LaunchAgents"
LOAD=1

while [[ $# -gt 0 ]]; do
    case "$1" in
        --dest) DEST="$2"; shift 2 ;;
        --no-load) LOAD=0; shift ;;
        *) echo "unknown argument: $1" >&2; exit 2 ;;
    esac
done

mkdir -p "${DEST}" "${REPO}/logs"

for template in "${REPO}"/src/tools/jobs/*.plist; do
    name="$(basename "${template}")"
    target="${DEST}/${name}"
    sed -e "s|__REPO__|${REPO}|g" -e "s|__HOME__|${HOME}|g" "${template}" > "${target}"
    if grep -q '__REPO__\|__HOME__' "${target}"; then
        echo "placeholder left in ${target}" >&2
        exit 1
    fi
    if [[ "${LOAD}" -eq 1 ]]; then
        launchctl unload "${target}" 2>/dev/null || true
        launchctl load "${target}"
    fi
    echo "installed ${name}"
done
