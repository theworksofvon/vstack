#!/usr/bin/env bash
# Symlink every skill in this repo into each harness's skill directory.
# Safe to re-run: it only ever replaces links that point here.
set -euo pipefail

VSTACK="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SKILLS="$VSTACK/skills"

# Add a harness by adding its user-level skills directory here. opencode is
# absent on purpose: it also reads ~/.claude/skills, so a second link would
# register every skill twice.
TARGETS=(
  "$HOME/.claude/skills"
  "$HOME/.codex/skills"
  "$HOME/.cursor/skills"
)

status=0
for skill in "$SKILLS"/*/; do
  name="$(basename "$skill")"
  for target in "${TARGETS[@]}"; do
    mkdir -p "$target"
    link="$target/$name"
    if [ -e "$link" ] && [ ! -L "$link" ]; then
      echo "SKIP  $link exists and is not a symlink" >&2
      status=1
      continue
    fi
    ln -sfn "${skill%/}" "$link"
  done
done

# A skill's bin/ holds commands that agents and the user run by name, so they
# go on PATH. Skills that ship scripts/ keep them off PATH on purpose.
BIN="$HOME/.local/bin"
mkdir -p "$BIN"
for cmd in "$SKILLS"/*/bin/*; do
  [ -f "$cmd" ] && [ -x "$cmd" ] || continue
  link="$BIN/$(basename "$cmd")"
  if [ -e "$link" ] && [ ! -L "$link" ]; then
    echo "SKIP  $link exists and is not a symlink" >&2
    status=1
    continue
  fi
  ln -sfn "$cmd" "$link"
  echo "bin   $link"
done

for target in "${TARGETS[@]}"; do
  n=$(find "$target" -maxdepth 1 -type l -lname "$SKILLS/*" | wc -l | tr -d ' ')
  printf "%-40s %s skills\n" "$target" "$n"
done
exit $status
