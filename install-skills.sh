#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
AGENTS_SKILLS_DIR="${HOME}/.agents/skills"
ANTIGRAVITY_SKILLS_DIR="${HOME}/.gemini/config/skills"

mkdir -p "${AGENTS_SKILLS_DIR}" "${ANTIGRAVITY_SKILLS_DIR}"

link_safe() {
  local target="$1"
  local link_path="$2"

  if [ -L "${link_path}" ]; then
    local existing
    existing="$(readlink "${link_path}")"
    if [ "${existing}" = "${target}" ]; then
      echo "ok (already linked): ${link_path} -> ${target}"
      return 0
    fi
    ln -sfn "${target}" "${link_path}"
    echo "updated: ${link_path} -> ${target}"
  elif [ -e "${link_path}" ]; then
    echo "skip (non-symlink exists): ${link_path}" >&2
    return 1
  else
    ln -s "${target}" "${link_path}"
    echo "linked: ${link_path} -> ${target}"
  fi
}

found=0
for skill_md in "${REPO_ROOT}"/*/SKILL.md; do
  [ -f "${skill_md}" ] || continue
  found=1
  skill_dir="$(dirname "${skill_md}")"
  skill_name="$(basename "${skill_dir}")"

  link_safe "${skill_dir}" "${AGENTS_SKILLS_DIR}/${skill_name}"
  link_safe "../../../.agents/skills/${skill_name}" "${ANTIGRAVITY_SKILLS_DIR}/${skill_name}"
done

if [ "${found}" -eq 0 ]; then
  echo "No skills (*/SKILL.md) found under ${REPO_ROOT}" >&2
  exit 1
fi
