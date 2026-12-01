#!/usr/bin/env bash
set -Eeuo pipefail

# Install this file outside APP_DIR so source checkouts cannot replace the poller.
APP_DIR="${APP_DIR:-/srv/apps/holiday-characters}"
DATA_DIR="${DATA_DIR:-/srv/data/holiday-characters}"
STATE_DIR="${STATE_DIR:-/var/lib/holiday-characters-deploy}"
LOCK_FILE="${LOCK_FILE:-/run/lock/holiday-characters-deploy.lock}"
REPOSITORY="${GITHUB_REPOSITORY:-JohnMThompson/holiday-characters}"
API_URL="https://api.github.com/repos/${REPOSITORY}/releases?per_page=100"
HEALTH_URL="${HEALTH_URL:-http://127.0.0.1:8085/health}"
COMPOSE_FILE="compose.pileated.yaml"
recovery_compose=""
mkdir -p "$STATE_DIR" "$(dirname "$LOCK_FILE")"
exec 9>"$LOCK_FILE"
if ! flock -n 9; then
  echo "Another Holiday Characters deployment is running; exiting successfully."
  exit 0
fi

log() { printf '%s %s\n' "$(date -Is)" "$*"; }
die() { log "ERROR: $*" >&2; exit 1; }
cleanup() { [[ -z "$recovery_compose" ]] || rm -f "$recovery_compose"; }
trap cleanup EXIT
version_file="$STATE_DIR/deployed-release"
failed_file="$STATE_DIR/failed-release"
failed_recovery_file="$STATE_DIR/failed-recovery"
previous_version=""
previous_commit=""
if [[ -f "$version_file" ]]; then read -r previous_version previous_commit < "$version_file"; fi

for executable in curl jq git docker; do command -v "$executable" >/dev/null || die "$executable is required"; done
semver_re='^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$'
if [[ -n "$previous_version" ]]; then
  [[ "$previous_version" =~ $semver_re ]] || die "Invalid recorded release version: $previous_version"
  [[ -n "$previous_commit" ]] || die "Recorded release is missing its commit"
fi
if [[ -d "$APP_DIR/.git" ]]; then
  git -C "$APP_DIR" diff --quiet && git -C "$APP_DIR" diff --cached --quiet || die "Working tree has local modifications"
  [[ -z "$(git -C "$APP_DIR" ls-files --others --exclude-standard)" ]] || die "Working tree has untracked files"
else
  mkdir -p "$APP_DIR"
  unexpected_file=$(find "$APP_DIR" -mindepth 1 -maxdepth 1 ! -name .env.pileated -print -quit)
  [[ -z "$unexpected_file" ]] || die "Application directory contains unexpected files: $unexpected_file"
  git -C "$APP_DIR" init --quiet || die "Unable to initialize source checkout"
  git -C "$APP_DIR" remote add origin "https://github.com/${REPOSITORY}.git" || die "Unable to configure source repository"
fi
compose=(docker compose --project-directory "$APP_DIR" -p holiday-characters -f "$APP_DIR/$COMPOSE_FILE" --env-file "$APP_DIR/.env.pileated")

healthcheck() {
  local attempts="${1:-${HEALTH_ATTEMPTS:-30}}" i
  for i in $(seq 1 "$attempts"); do
    if curl --fail --silent --show-error --max-time 3 "$HEALTH_URL" >/dev/null 2>&1; then return 0; fi
    sleep "${HEALTH_INTERVAL:-2}"
  done
  return 1
}
container_running() {
  local status
  status=$("${compose[@]}" ps --status running --services 2>/dev/null) || return 1
  [[ "$status" == *app* ]]
}

# Recover the deployed version before selecting or quarantining a candidate.
if [[ -n "$previous_version" ]]; then
  export APP_VERSION="$previous_version"
  recovery_key="$previous_version $previous_commit"
  recovery_compose=$(mktemp "$STATE_DIR/recovery-compose.XXXXXX") || die "Could not create temporary recovery Compose file"
  if ! git -C "$APP_DIR" show "${previous_commit}:${COMPOSE_FILE}" > "$recovery_compose" 2>/dev/null || [[ ! -s "$recovery_compose" ]]; then
    die "Could not extract nonempty $COMPOSE_FILE from recorded commit $previous_commit; refusing recovery"
  fi
  compose=(docker compose --project-directory "$APP_DIR" -p holiday-characters -f "$recovery_compose" --env-file "$APP_DIR/.env.pileated")
  export APP_VERSION="$previous_version"
  if [[ -f "$failed_recovery_file" ]] && [[ "$(cat "$failed_recovery_file")" != "$recovery_key" ]]; then
    rm -f "$failed_recovery_file" || die "Could not clear stale failed-recovery marker"
  fi
  if container_running && healthcheck 1; then
    if [[ -f "$failed_recovery_file" ]]; then
      rm -f "$failed_recovery_file" || die "Could not clear recovered failed-recovery marker"
      log "Recorded application is healthy again; cleared failed-recovery marker."
    fi
    log "Recorded release $previous_version is healthy."
  elif [[ -f "$failed_recovery_file" ]]; then
    log "Recovery for recorded release $previous_version is quarantined after a failed attempt; skipping recreation. Remove $failed_recovery_file to retry manually."
  else
    log "Recorded release $previous_version is missing or unhealthy; attempting recovery from its existing image."
    if ! docker image inspect "holiday-characters:$previous_version" >/dev/null 2>&1; then
      printf '%s\n' "$recovery_key" > "$failed_recovery_file"
      die "Recorded image holiday-characters:$previous_version is missing; recovery quarantined"
    fi
    mkdir -p "$DATA_DIR"
    if APP_VERSION="$previous_version" "${compose[@]}" up -d --no-build --force-recreate app && healthcheck; then
      rm -f "$failed_recovery_file" || die "Could not clear failed-recovery marker"
      log "Recorded release $previous_version recovered and healthy."
    else
      printf '%s\n' "$recovery_key" > "$failed_recovery_file"
      log "Recorded release recovery failed; manual recovery is required or remove $failed_recovery_file to retry."
    fi
  fi
fi

# Candidate commands use the checked out candidate's own Compose configuration.
compose=(docker compose --project-directory "$APP_DIR" -p holiday-characters -f "$APP_DIR/$COMPOSE_FILE" --env-file "$APP_DIR/.env.pileated")
response=$(curl --fail --silent --show-error --location --max-time 20 \
  -H 'Accept: application/vnd.github+json' -H 'X-GitHub-Api-Version: 2022-11-28' "$API_URL") || die "GitHub Releases API request failed"
release=$(jq -er '[.[] | select(.draft == false and .prerelease == false and (.published_at | type == "string") and (.tag_name | test("^v?(0|[1-9][0-9]*)\\.(0|[1-9][0-9]*)\\.(0|[1-9][0-9]*)$")))] | sort_by(.tag_name | ltrimstr("v") | split(".") | map(tonumber)) | last // empty' <<<"$response") || true
if [[ -z "$release" ]]; then log "No published stable semantic-version release found."; exit 0; fi
tag=$(jq -r '.tag_name' <<<"$release")
version="${tag#v}"
[[ "$version" =~ $semver_re ]] || die "Invalid candidate version: $version"
if [[ "$version" == "$previous_version" ]]; then log "Release $version already deployed; no candidate work is needed."; exit 0; fi
if [[ -n "$previous_version" ]] && ! awk -v new="$version" -v old="$previous_version" 'BEGIN {split(new,n,"."); split(old,o,"."); for(i=1;i<=3;i++){if(n[i]+0>o[i]+0)exit 0;if(n[i]+0<o[i]+0)exit 1} exit 1}'; then
  log "Selected release $version is not newer than deployed $previous_version; refusing downgrade."
  exit 0
fi
original_commit="$(git -C "$APP_DIR" rev-parse HEAD 2>/dev/null || true)"
git -C "$APP_DIR" fetch --quiet --no-tags origin "refs/tags/${tag}:refs/tags/${tag}" || die "Unable to fetch release tag $tag"
commit=$(git -C "$APP_DIR" rev-parse "${tag}^{commit}") || die "Unable to resolve release tag"
if [[ -f "$failed_file" ]]; then
  read -r failed_version failed_commit < "$failed_file"
  if [[ "$version" == "$failed_version" && "$commit" == "$failed_commit" ]]; then log "Release $version ($failed_commit) previously failed deployment; skipping automatic retry."; exit 0; fi
fi
log "Preparing release $version at $commit."
if ! git -C "$APP_DIR" checkout --quiet --detach "$commit"; then
  if [[ -n "$original_commit" ]]; then git -C "$APP_DIR" checkout --quiet --detach "$original_commit" || log "Original source checkout could not be restored."; fi
  die "Unable to check out release commit"
fi
export APP_VERSION="$version"
compose=(docker compose --project-directory "$APP_DIR" -p holiday-characters -f "$APP_DIR/$COMPOSE_FILE" --env-file "$APP_DIR/.env.pileated")
mkdir -p "$DATA_DIR"
old_image=""
if [[ -n "$previous_version" ]]; then
  old_image="holiday-characters:$previous_version"
  if ! docker image inspect "$old_image" >/dev/null 2>&1; then
    if [[ -n "$original_commit" ]]; then git -C "$APP_DIR" checkout --quiet --detach "$original_commit" || log "Original source checkout could not be restored."; fi
    die "Recorded previous image $old_image is missing; refusing to replace the working release"
  fi
fi
if ! APP_VERSION="$version" "${compose[@]}" build --pull app; then
  if [[ -n "$original_commit" ]]; then git -C "$APP_DIR" checkout --quiet --detach "$original_commit" || log "Original source checkout could not be restored."; fi
  failed_tmp="$failed_file.tmp.$$"
  if printf '%s %s\n' "$version" "$commit" > "$failed_tmp" && chmod 0644 "$failed_tmp" && mv -f "$failed_tmp" "$failed_file"; then :; else log "Could not record failed release; a later timer run may retry it."; fi
  log "Candidate image build failed; running application was left untouched"
  exit 1
fi

replacement_started=false
rollback() {
  status=$?
  trap - ERR
  log "Deployment failed with status $status; attempting recovery."
  candidate_tmp="$failed_file.tmp.$$"
  if printf '%s %s\n' "$version" "$commit" > "$candidate_tmp" && chmod 0644 "$candidate_tmp" && mv -f "$candidate_tmp" "$failed_file"; then :; else log "Could not record failed release; a later timer run may retry it."; fi
  if [[ "$replacement_started" == true && -n "$old_image" ]]; then
    rollback_ok=true
    git -C "$APP_DIR" checkout --quiet --detach "$previous_commit" || rollback_ok=false
    APP_VERSION="$previous_version" "${compose[@]}" up -d --no-build --force-recreate app || rollback_ok=false
    healthcheck || rollback_ok=false
    if [[ "$rollback_ok" == true ]]; then log "Previous release $previous_version ($previous_commit) restored and healthy."; else log "Previous release rollback was incomplete; manual recovery is required."; fi
  elif [[ "$replacement_started" == true ]]; then
    "${compose[@]}" down || true
    log "Initial deployment failed; no previous release was recorded."
  else
    if [[ -n "$original_commit" ]]; then git -C "$APP_DIR" checkout --quiet --detach "$original_commit" || log "Original source checkout could not be restored."; fi
  fi
  exit "$status"
}
trap rollback ERR
replacement_started=true
APP_VERSION="$version" "${compose[@]}" up -d --no-build --force-recreate app
healthcheck || { log "Candidate release failed HTTP health check."; false; }
tmp_file="$version_file.tmp.$$"
printf '%s %s\n' "$version" "$commit" > "$tmp_file"
chmod 0644 "$tmp_file"
mv -f "$tmp_file" "$version_file"
trap - ERR
rm -f "$failed_file" "$failed_recovery_file" || log "Could not remove deployment failure markers after successful deployment."
log "Successfully deployed release $version ($commit)."
