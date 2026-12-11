#!/usr/bin/env bash
set -euo pipefail

# Allow ~/.bashrc exports to apply in non-interactive shells.
sed -i '/case \$- in/,/esac/d' ~/.bashrc 2>/dev/null || true

# Ensure Python tooling (uv, ruff, pytest) is installed.
if ! command -v uv >/dev/null 2>&1; then
  pip3 install --user --no-input uv
  grep -qxF 'export PATH="$HOME/.local/bin:$PATH"' ~/.bashrc || echo 'export PATH="$HOME/.local/bin:$PATH"' >> ~/.bashrc
  export PATH="$HOME/.local/bin:$PATH"
fi

for py_tool in ruff pytest; do
  if ! command -v "$py_tool" >/dev/null 2>&1; then
    uv tool install "$py_tool"
    grep -qxF 'export PATH="$HOME/.local/bin:$PATH"' ~/.bashrc || echo 'export PATH="$HOME/.local/bin:$PATH"' >> ~/.bashrc
    export PATH="$HOME/.local/bin:$PATH"
  fi
done

# Ensure Node.js / TypeScript global tooling (pnpm, eslint, typescript, tsx) is installed.
missing_npm_pkgs=()
command -v pnpm >/dev/null 2>&1 || missing_npm_pkgs+=(pnpm)
command -v eslint >/dev/null 2>&1 || missing_npm_pkgs+=(eslint)
command -v tsc >/dev/null 2>&1 || missing_npm_pkgs+=(typescript)
command -v tsx >/dev/null 2>&1 || missing_npm_pkgs+=(tsx)

if [ "${#missing_npm_pkgs[@]}" -gt 0 ]; then
  npm install -g --no-audit --no-fund "${missing_npm_pkgs[@]}"
fi

# Install repository dependencies automatically once project manifests exist.
if [ -f pyproject.toml ]; then
  uv sync --frozen 2>/dev/null || uv sync
elif [ -f requirements.txt ]; then
  pip3 install --no-input -r requirements.txt
fi

if [ -f package.json ]; then
  if [ -f pnpm-lock.yaml ]; then
    pnpm install --frozen-lockfile
  else
    npm install --no-audit --no-fund
  fi
fi

# Verify toolchain versions.
python3 --version
uv --version
ruff --version
pytest --version
node --version
pnpm --version
tsc --version
tsx --version
eslint --version
