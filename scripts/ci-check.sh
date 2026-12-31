#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
cd "${REPO_ROOT}"

bash -n bin/infiniteos-app scripts/*.sh
python3 -m compileall -q infiniteos bin/infiniteosd-helper tests
python3 -m unittest discover -s tests -v
python3 -c "import infiniteos.app; print('GTK4_APP_IMPORT_OK')"
