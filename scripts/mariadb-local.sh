#!/usr/bin/env bash
# Yerel (kullanıcı yetkili) MariaDB örneği: db/ klasöründeki MyISAM tablolarını
# sistem servisine dokunmadan, 3307 portunda açar.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DATADIR="${MARIADB_DATADIR:-$HOME/mariadb-data}"
PORT="${MARIADB_PORT:-3307}"
SOCK="$DATADIR/mariadb.sock"
PIDFILE="$DATADIR/mariadb.pid"
LOG="$DATADIR/server.log"

case "${1:-start}" in
  start)
    if mariadb-admin --socket="$SOCK" -uroot ping >/dev/null 2>&1; then
      echo "zaten çalışıyor (port $PORT)"
      exit 0
    fi
    # İlk çalıştırma: sistem tablolarını kullanıcı yetkisiyle oluştur
    if [ ! -d "$DATADIR/mysql" ]; then
      mariadb-install-db --datadir="$DATADIR" \
        --auth-root-authentication-method=normal --user="$(id -un)"
    fi
    # Varsa repo altındaki db/ dizinlerini datadir'e bağla (kopyalamadan).
    # Veritabanı dizinleri zaten $DATADIR içindeyse symlink atılmaz.
    if [ -d "$ROOT/db" ]; then
      shopt -s nullglob
      for d in "$ROOT"/db/*/; do
        name="$(basename "$d")"
        [ -e "$DATADIR/$name" ] || [ -L "$DATADIR/$name" ] || ln -sfn "${d%/}" "$DATADIR/$name"
      done
      shopt -u nullglob
    fi
    nohup mariadbd --datadir="$DATADIR" --port="$PORT" --socket="$SOCK" \
      --bind-address=127.0.0.1 --pid-file="$PIDFILE" >>"$LOG" 2>&1 &
    for _ in $(seq 1 60); do
      mariadb-admin --socket="$SOCK" -uroot ping >/dev/null 2>&1 && break
      sleep 0.5
    done
    mariadb --socket="$SOCK" -uroot -e "SHOW DATABASES;"
    ;;
  stop)
    mariadb-admin --socket="$SOCK" -uroot shutdown
    ;;
  status)
    mariadb --socket="$SOCK" -uroot -e "SHOW DATABASES;"
    ;;
  shell)
    exec mariadb --socket="$SOCK" -uroot
    ;;
  *)
    echo "kullanım: $0 {start|stop|status|shell}" >&2
    exit 2
    ;;
esac
