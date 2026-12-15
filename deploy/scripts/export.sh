#!/usr/bin/env bash
# Writes a human-readable archive of the whole server (projects, runs, metrics, plots, files, models, datasets) as one
# .tar.gz that needs no CairnML to read. It runs on the live stack, in the apiserver container, and only reads.
#
#   export.sh [--with-audit] [--company ID] FILE.tar.gz   write the archive (refuses an existing FILE and too little space)
#   export.sh --plan [--with-audit] [--company ID] [FILE] print the counts and the size; write nothing
#
# The archive is not a restore path: the backup of CAIRNML_HOME is (see docs/operations/operate.md).
set -euo pipefail
cd "$(dirname "$0")/.."

usage() {
  sed -n '2,8p' "$0" | sed 's/^# \{0,1\}//' >&2
  exit "${1:-1}"
}

PLAN=0
TARGET=""
EXTRA=()
while [ $# -gt 0 ]; do
  case "$1" in
    --plan) PLAN=1 ;;
    --with-audit) EXTRA+=(--with-audit) ;;
    --company)
      [ $# -ge 2 ] || usage
      EXTRA+=(--company "$2")
      shift
      ;;
    -h | --help) usage 0 ;;
    -*)
      echo "unknown option: $1" >&2
      usage
      ;;
    *)
      [ -z "$TARGET" ] || usage
      TARGET="$1"
      ;;
  esac
  shift
done
[ "$PLAN" = 1 ] || [ -n "$TARGET" ] || usage

command -v docker >/dev/null || { echo "docker is required" >&2; exit 1; }
docker compose version >/dev/null || { echo "docker compose v2.20+ is required" >&2; exit 1; }

export_cmd() { docker compose exec -T apiserver python3 -m apiserver.export "$@"; }

# The folder that will hold the archive (the current folder when there is no target, for --plan).
target_dir=$(dirname -- "${TARGET:-./x}")
[ -d "$target_dir" ] || { echo "the folder $target_dir does not exist" >&2; exit 1; }
free=$(df -B1 --output=avail "$target_dir" | tail -n 1 | tr -d ' ')

if [ "$PLAN" = 1 ]; then
  export_cmd --plan --free-bytes "$free" ${EXTRA[@]+"${EXTRA[@]}"}
  exit $?
fi

[ -w "$target_dir" ] || { echo "the folder $target_dir is not writable" >&2; exit 1; }
[ ! -e "$TARGET" ] || { echo "$TARGET exists; the export never overwrites a file" >&2; exit 1; }
partial="$TARGET.partial"
[ ! -e "$partial" ] || { echo "$partial exists from an earlier run; remove it first" >&2; exit 1; }

# The plan first: it refuses (exit 2) when the free space is below the size plus 10%.
echo "planning the export..." >&2
export_cmd --plan --free-bytes "$free" ${EXTRA[@]+"${EXTRA[@]}"} >&2 || { echo "the export was not started" >&2; exit 1; }

echo "writing $TARGET ..." >&2
trap 'rm -f -- "$partial"' EXIT
if ! export_cmd --out - ${EXTRA[@]+"${EXTRA[@]}"} >"$partial"; then
  echo "the export failed; nothing was kept" >&2
  exit 1
fi

# The archive must be a complete tar.gz whose last member is the checksum list.
last=$(tar -tzf "$partial" | tail -n 1) || { echo "the archive cannot be read back; nothing was kept" >&2; exit 1; }
case "$last" in
  */SHA256SUMS) ;;
  *) echo "the archive is incomplete (last member: $last); nothing was kept" >&2; exit 1 ;;
esac
mv -n -- "$partial" "$TARGET"
[ ! -e "$partial" ] || { echo "$TARGET appeared while the export ran; nothing was overwritten" >&2; exit 1; }
trap - EXIT
echo "done: $TARGET ($(du -h -- "$TARGET" | cut -f1))" >&2
