#!/usr/bin/env bash
# One-time bench setup, run inside the frappe container:
#   docker compose exec frappe bash /workspace/greendot/dev/setup.sh
# Safe to re-run: each step is skipped if it is already done.
set -euo pipefail

BENCH=/home/frappe/frappe-bench
BRANCH="${FRAPPE_BRANCH:-version-16}"
SITE="${SITE_NAME:-greendot.localhost}"
export PATH="$HOME/.local/bin:$PATH"
# Set SKIP_ASSETS=--skip-assets to skip building the browser UI (backend-only, e.g. CI).
SKIP_ASSETS="${SKIP_ASSETS:-}"

# The bench directory is a Docker volume, which starts out owned by root.
[ -w "$BENCH" ] || sudo chown frappe:frappe "$BENCH"

if [ ! -f "$BENCH/sites/apps.txt" ]; then
  echo ">> bench init (frappe $BRANCH)"
  bench init --ignore-exist --skip-redis-config-generation $SKIP_ASSETS \
    --frappe-branch "$BRANCH" --python python3.14 "$BENCH"
fi
cd "$BENCH"

bench set-config -g db_host "${DB_HOST:-mariadb}"
bench set-config -g redis_cache "${REDIS_CACHE:-redis://redis-cache:6379}"
bench set-config -g redis_queue "${REDIS_QUEUE:-redis://redis-queue:6379}"
bench set-config -g redis_socketio "${REDIS_QUEUE:-redis://redis-queue:6379}"
# Run without a separate redis process; compose provides them.
sed -i '/^redis/d;/^watch/d' Procfile

for app in erpnext hrms education; do
  [ -d "apps/$app" ] || bench get-app $SKIP_ASSETS --branch "$BRANCH" "https://github.com/frappe/$app"
done

if [ ! -e apps/greendot ]; then
  echo ">> linking greendot app from /workspace/greendot"
  ln -s /workspace/greendot apps/greendot
  ./env/bin/pip install -e apps/greendot
  if ! grep -qx greendot sites/apps.txt; then
    [ -z "$(tail -c1 sites/apps.txt)" ] || echo >> sites/apps.txt   # apps.txt may lack a final newline
    echo greendot >> sites/apps.txt
  fi
fi

if [ ! -d "sites/$SITE" ]; then
  echo ">> creating site $SITE"
  bench new-site "$SITE" \
    --db-root-username root \
    --db-root-password "${DB_ROOT_PASSWORD:-123}" \
    --admin-password "${ADMIN_PASSWORD:-admin}" \
    --mariadb-user-host-login-scope='%'
fi
bench use "$SITE"
bench --site "$SITE" set-config developer_mode 1

for app in erpnext hrms education greendot; do
  bench --site "$SITE" list-apps | grep -q "^$app" || bench --site "$SITE" install-app "$app"
done

[ -n "$SKIP_ASSETS" ] || bench build --app greendot
bench --site "$SITE" clear-cache
echo
echo ">> Done. Start the server with:  cd $BENCH && bench start"
echo ">> Then open http://localhost:8000  (Administrator / ${ADMIN_PASSWORD:-admin})"
echo ">> Load the demo class with:     bench --site $SITE execute greendot.demo.setup_demo"
