#!/usr/bin/env bash
# Выкладывает проверенный main с сохранением данных и откатом при ошибке запуска.
# Вход: полный SHA коммита main; выход: состояние сайта и код результата.
# Запускается от root только через ограниченный SSH-gateway на сервере.
set -Eeuo pipefail
PATH=/usr/sbin:/usr/bin:/sbin:/bin
APP=/home/samrikov_denis/AlmatyAir
OWNER=samrikov_denis
TARGET=${1:-}
[[ $# == 1 && "$TARGET" =~ ^[0-9a-f]{40}$ ]] || { echo 'Invalid commit SHA.' >&2; exit 1; }
as_owner() { runuser -u "$OWNER" -- "$@"; }
git_app() { as_owner git -C "$APP" "$@"; }
compose() { HOST_UID=$(id -u "$OWNER") HOST_GID=$(id -g "$OWNER") docker compose -f "$APP/docker-compose.yml" "$@"; }
check_health() {
  local attempt
  for attempt in {1..15}; do
    if curl --fail --silent --show-error --max-time 5 http://127.0.0.1:8088/health | \
       python3 -c 'import json,sys; sys.exit(json.load(sys.stdin).get("status") != "ok")' && \
       curl --fail --silent --show-error --max-time 5 https://almatyair.duckdns.org/ > /dev/null && \
       [[ $(docker inspect -f '{{.State.Running}}' almatyair-updater-1) == true ]]; then
      return 0
    fi
    sleep 2
  done
  return 1
}

exec 9>/run/lock/almatyair-cd.lock
flock -n 9 || { echo 'Another deployment is running.' >&2; exit 1; }
[[ -d "$APP/.git" && -f "$APP/.env" && -d "$APP/data" && -d "$APP/artifacts" ]] || { echo 'Runtime files missing.' >&2; exit 1; }
[[ $(git_app branch --show-current) == main && -z $(git_app status --porcelain) ]] || { echo 'Server checkout is not clean on main.' >&2; exit 1; }
OLD=$(git_app rev-parse HEAD)
git_app fetch origin main
[[ $(git_app rev-parse origin/main) == "$TARGET" ]] || { echo 'Requested commit is not the current main.' >&2; exit 1; }
git_app merge-base --is-ancestor "$OLD" "$TARGET" || { echo 'Deployment would not fast-forward.' >&2; exit 1; }
OLD_IMAGE=$(docker inspect -f '{{.Image}}' almatyair-web-1)
[[ $(docker inspect -f '{{.Image}}' almatyair-updater-1) == "$OLD_IMAGE" ]] || { echo 'Web and updater images differ.' >&2; exit 1; }
TEMP=$(mktemp -d /tmp/almatyair-cd.XXXXXXXX)
cleanup() { rm -rf -- "$TEMP"; }
trap cleanup EXIT
git_app archive "$TARGET" | tar -x -C "$TEMP"
docker build -t almatyair:cd-candidate "$TEMP"

# Не прерываем текущий цикл updater; его блокировка хранится рядом с данными.
exec 8>"$APP/data/processed/map_routing/update.lock"
flock -w 600 8 || { echo 'Updater is busy; deployment cancelled.' >&2; exit 1; }
[[ -z $(git_app status --porcelain) && $(git_app rev-parse HEAD) == "$OLD" ]] || { echo 'Server checkout changed during build.' >&2; exit 1; }
git_app fetch origin main
[[ $(git_app rev-parse origin/main) == "$TARGET" ]] || { echo 'Main changed during build; run deployment again.' >&2; exit 1; }

rollback() {
  echo 'Deployment failed; restoring the previous image and commit.' >&2
  flock -u 8 || true
  if [[ -n $(git_app status --porcelain) ]]; then
    echo 'Checkout changed; automatic rollback was stopped.' >&2
    return 1
  fi
  git_app reset --hard "$OLD" || return 1
  docker tag "$OLD_IMAGE" almatyair:latest || return 1
  compose up -d --no-build --force-recreate || return 1
  check_health || return 1
  echo 'Previous release restored.' >&2
}
trap 'status=$?; trap - ERR HUP INT TERM; rollback || echo "Rollback failed; manual intervention required." >&2; exit "$status"' ERR
trap 'trap - ERR HUP INT TERM; rollback || echo "Rollback failed; manual intervention required." >&2; exit 1' HUP INT TERM
git_app merge --ff-only "$TARGET"
docker tag "$OLD_IMAGE" almatyair:rollback
docker tag almatyair:cd-candidate almatyair:latest
compose stop updater
flock -u 8
compose up -d --no-build --force-recreate
check_health
trap - ERR HUP INT TERM
echo "Deployment successful: $TARGET"
