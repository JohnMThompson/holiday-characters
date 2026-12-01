import json
import os
import subprocess
from pathlib import Path

SCRIPT = Path(__file__).parents[1] / "deployment" / "deploy-release.sh"


def run_deployer(
    tmp_path,
    *,
    releases,
    deployed="",
    failure="",
    dirty=False,
    lock=False,
    git_dir=True,
    container="running",
    recover_health=False,
    failed_recovery="",
    checkout_failure="",
    same_commit=False,
    rollback_start_failure=False,
    show_failure=False,
    real_git=False,
):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    app = tmp_path / "app"
    if git_dir and not real_git:
        (app / ".git").mkdir(parents=True, exist_ok=True)
    if not (app / ".env.pileated").exists():
        (app / ".env.pileated").write_text("OLLAMA_MODEL=gemma3:4b\n")
    state = tmp_path / "state"
    state.mkdir(exist_ok=True)
    state_file = state / "deployed-release"
    if deployed:
        state_file.write_text(deployed + "\n")
    if failed_recovery:
        (state / "failed-recovery").write_text(failed_recovery + "\n")
    log_file = tmp_path / "commands.log"
    response_file = tmp_path / "releases.json"
    response_file.write_text(json.dumps(releases))

    scripts = {
        "curl": f'''#!/bin/bash
if [[ "$*" == *"api.github.com"* ]]; then
  [[ "{failure}" != api ]] || exit 22
  cat "{response_file}"
else
  echo "health" >> "{log_file}"
  if [[ "{failure}" == health || "{failure}" == extraction-health ]]; then exit 22; fi
  if [[ "{failure}" == rollback-health ]] && grep -q 'APP_VERSION=2.0.0 docker compose.*up -d --no-build --force-recreate app' "{log_file}"; then exit 22; fi
fi
''',
        "jq": """#!/bin/bash
if [[ -x /usr/bin/jq ]]; then exec /usr/bin/jq "$@"; fi
if [[ "$1" == -er ]]; then
  python -c 'import json,re,sys; r=json.load(sys.stdin); r=[x for x in r if x.get("draft") is False and x.get("prerelease") is False and x.get("published_at") and re.fullmatch(r"v?(0|[1-9]\\d*)\\.(0|[1-9]\\d*)\\.(0|[1-9]\\d*)",x.get("tag_name",""))]; r.sort(key=lambda x:tuple(map(int,x["tag_name"].lstrip("v").split(".")))); print(json.dumps(r[-1]) if r else "")'
elif [[ "$2" == ".tag_name" ]]; then python -c 'import json,sys; print(json.load(sys.stdin)["tag_name"])'
fi
""",
        "git": f'''#!/bin/bash
if [[ "{real_git}" == True ]]; then exec /usr/bin/git "$@"; fi
echo "git $*" >> "{log_file}"
case "$*" in
  *"diff --quiet"*) [[ "{str(dirty).lower()}" != true ]] ;;
  *"ls-files --others"*) echo -n ;;
  *"rev-parse"*) if [[ "$*" == *"HEAD"* ]]; then echo oldcommit; elif [[ "$*" == *"v2.0.0"* && "{same_commit}" == true ]]; then echo oldcommit; else echo commit123; fi ;;
  *"show"*) echo "show-failure={show_failure}" >> "{log_file}"; if [[ "{show_failure}" == true ]]; then printf ''; exit 0; fi; echo 'services: {{}}'; exit 0 ;;
  *"fetch"*) exit 0 ;;
  *"checkout"*) echo "checkout $*" >> "{log_file}"; [[ "{checkout_failure}" != true || "$*" != *oldcommit* || "$*" == *HEAD* ]] ;;
  *) exit 0 ;;
esac
''',
        "docker": f'''#!/bin/bash
echo "APP_VERSION=$APP_VERSION docker $*" >> "{log_file}"
case "$*" in
  *"ps --status running"*) [[ "{container}" == running ]] && echo app ;;
  *"image inspect"*) exit 0 ;;
  *"build"*) [[ "{failure}" != build ]] ;;
  *"up"*) if [[ "{rollback_start_failure}" == true && "$APP_VERSION" == "1.0.0" && "$*" == *"up"* ]]; then exit 1; fi; [[ "{failure}" != start && "{failure}" != build ]] ;;
  *) exit 0 ;;
esac
''',
    }
    for name, content in scripts.items():
        path = bin_dir / name
        path.write_text(content)
        path.chmod(0o755)
    lock_path = tmp_path / "deploy.lock"
    if lock:
        locker = subprocess.Popen(["flock", str(lock_path), "sleep", "10"])
    env = os.environ | {
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "APP_DIR": str(app),
        "DATA_DIR": str(tmp_path / "data"),
        "STATE_DIR": str(state),
        "LOCK_FILE": str(lock_path),
        "GITHUB_REPOSITORY": "test/holiday-characters",
        "HEALTH_URL": "http://localhost/health",
        "HEALTH_ATTEMPTS": "2",
        "HEALTH_INTERVAL": "0",
        "RECOVERY_ATTEMPTS": "1",
    }
    try:
        result = subprocess.run(
            ["bash", str(SCRIPT)],
            check=False,
            env=env,
            text=True,
            capture_output=True,
            timeout=6,
        )
    finally:
        if lock:
            locker.terminate()
            locker.wait()
    return result, state_file, log_file


def releases(*items):
    return [
        {
            "tag_name": tag,
            "draft": draft,
            "prerelease": prerelease,
            "published_at": published,
        }
        for tag, draft, prerelease, published in items
    ]


def stable(tag, date="2026-11-30T00:00:00Z"):
    return (tag, False, False, date)


def test_initial_deployment(tmp_path):
    result, state, log = run_deployer(tmp_path, releases=releases(stable("v1.0.0")))
    assert result.returncode == 0, result.stderr
    assert state.read_text().startswith("1.0.0 commit123")
    assert " build --pull app" in log.read_text()
    assert " up -d --no-build --force-recreate app" in log.read_text()
    assert (tmp_path / "app" / ".env.pileated").exists()


def test_new_release_deploys(tmp_path):
    result, state, _ = run_deployer(
        tmp_path, releases=releases(stable("v1.2.0")), deployed="1.1.0 oldcommit"
    )
    assert result.returncode == 0, result.stderr
    assert state.read_text().startswith("1.2.0 commit123")


def test_unchanged_release_skips_build(tmp_path):
    result, _, log = run_deployer(
        tmp_path, releases=releases(stable("v1.0.0")), deployed="1.0.0 commit123"
    )
    assert result.returncode == 0
    assert "ps --status running" in log.read_text()
    assert "build --pull app" not in log.read_text()
    assert "--force-recreate" not in log.read_text()


def test_prerelease_excluded(tmp_path):
    result, _, log = run_deployer(
        tmp_path,
        releases=releases(
            stable("v1.0.0"), ("v2.0.0-rc.1", False, True, "2026-11-30T01:00:00Z")
        ),
        deployed="1.0.0 commit123",
    )
    assert result.returncode == 0
    assert "Release 1.0.0 already deployed" in result.stdout
    assert "ps --status running" in log.read_text()
    assert "build --pull app" not in log.read_text()
    assert "--force-recreate" not in log.read_text()


def test_downgrade_is_refused(tmp_path):
    result, _, log = run_deployer(
        tmp_path, releases=releases(stable("v1.0.0")), deployed="2.0.0 oldcommit"
    )
    assert result.returncode == 0
    assert "refusing downgrade" in result.stdout
    assert "ps --status running" in log.read_text()
    assert "build --pull app" not in log.read_text()


def test_api_failure_preserves_state(tmp_path):
    result, state, _ = run_deployer(
        tmp_path, releases=[], deployed="1.0.0 old", failure="api"
    )
    assert result.returncode != 0
    assert state.read_text() == "1.0.0 old\n"
    assert "ps --status running" in Path(tmp_path / "commands.log").read_text()


def test_dirty_tree_is_refused(tmp_path):
    result, _, log = run_deployer(
        tmp_path, releases=releases(stable("v2.0.0")), dirty=True
    )
    assert result.returncode != 0
    assert "local modifications" in result.stderr
    assert "docker" not in log.read_text()


def test_build_failure_does_not_record_candidate(tmp_path):
    result, state, log = run_deployer(
        tmp_path,
        releases=releases(stable("v2.0.0")),
        deployed="1.0.0 old",
        failure="build",
    )
    assert result.returncode != 0
    assert state.read_text() == "1.0.0 old\n"
    assert "running application was left untouched" in result.stdout
    assert "up -d --no-build --force-recreate app" not in log.read_text()
    assert "APP_VERSION=1.0.0 docker compose.*build" not in log.read_text()


def test_health_failure_rolls_back(tmp_path):
    result, state, log = run_deployer(
        tmp_path,
        releases=releases(stable("v2.0.0")),
        deployed="1.0.0 old",
        failure="health",
    )
    assert result.returncode != 0
    assert state.read_text() == "1.0.0 old\n"
    assert "up -d --no-build --force-recreate app" in log.read_text()


def test_initial_failure_stops_candidate_without_state(tmp_path):
    result, state, log = run_deployer(
        tmp_path, releases=releases(stable("v1.0.0")), failure="build"
    )
    assert result.returncode != 0
    assert not state.exists()
    assert " down" not in log.read_text()


def test_failed_release_is_not_retried_each_poll(tmp_path):
    args = {
        "releases": releases(stable("v2.0.0")),
        "deployed": "1.0.0 old",
        "failure": "build",
    }
    first, state, log = run_deployer(tmp_path, **args)
    assert first.returncode != 0
    failed_marker = state.parent / "failed-release"
    assert failed_marker.read_text() == "2.0.0 commit123\n"
    command_count = len(log.read_text().splitlines())

    second, _, _ = run_deployer(tmp_path, **{**args, "failure": ""})
    assert second.returncode == 0
    assert "previously failed deployment" in second.stdout
    assert len(log.read_text().splitlines()) > command_count
    assert (
        "up -d --no-build --force-recreate app"
        not in log.read_text()[log.read_text().find("git -C", command_count) :]
    )
    assert "Recorded release 1.0.0 is healthy" in second.stdout


def test_failed_rollback_is_reported_and_release_remains_unrecorded(tmp_path):
    result, state, _ = run_deployer(
        tmp_path,
        releases=releases(stable("v2.0.0")),
        deployed="1.0.0 old",
        failure="health",
    )
    assert result.returncode != 0
    assert (
        "manual recovery is required" in result.stdout
        or "rollback was incomplete" in result.stdout
    )
    assert state.read_text() == "1.0.0 old\n"
    assert (state.parent / "failed-release").exists()


def test_multi_digit_semver_and_out_of_order_publication(tmp_path):
    result, state, log = run_deployer(
        tmp_path,
        releases=releases(
            stable("v1.12.0", "2026-11-01T00:00:00Z"),
            stable("v1.9.99", "2026-11-30T00:00:00Z"),
            stable("v10.0.2", "2026-10-01T00:00:00Z"),
        ),
        deployed="9.9.9 old",
    )
    assert result.returncode == 0, result.stderr
    assert state.read_text().startswith("10.0.2 ")
    assert "APP_VERSION=10.0.2 docker compose" in log.read_text()


def test_missing_container_recovers_from_existing_image(tmp_path):
    result, _, log = run_deployer(
        tmp_path,
        releases=releases(stable("v1.0.0")),
        deployed="1.0.0 commit123",
        container="missing",
        recover_health=True,
    )
    assert result.returncode == 0, result.stderr
    commands = log.read_text()
    assert "image inspect holiday-characters:1.0.0" in commands
    assert "up -d --no-build --force-recreate app" in commands
    assert "build --pull app" not in commands


def test_stopped_container_recovers_and_healthy_unchanged_is_not_restarted(tmp_path):
    result, _, log = run_deployer(
        tmp_path,
        releases=releases(stable("v1.0.0")),
        deployed="1.0.0 commit123",
        container="stopped",
        recover_health=True,
    )
    assert result.returncode == 0, result.stderr
    assert log.read_text().count("up -d --no-build --force-recreate app") == 1


def test_unhealthy_container_recovery_is_bounded(tmp_path):
    result, _, log = run_deployer(
        tmp_path,
        releases=releases(stable("v1.0.0")),
        deployed="1.0.0 commit123",
        failure="health",
    )
    assert result.returncode == 0
    commands = log.read_text().splitlines()
    assert sum("up -d --no-build --force-recreate app" in x for x in commands) == 1


def test_failed_recovery_marker_prevents_second_recreation(tmp_path):
    args = {
        "releases": releases(stable("v1.0.0")),
        "deployed": "1.0.0 commit123",
        "failure": "health",
    }
    first, state, log = run_deployer(tmp_path, **args)
    assert first.returncode == 0, first.stderr
    marker = state.parent / "failed-recovery"
    assert marker.read_text() == "1.0.0 commit123\n"
    first_count = log.read_text().count("up -d --no-build --force-recreate app")
    second, _, _ = run_deployer(tmp_path, **args)
    assert second.returncode == 0, second.stderr
    assert (
        log.read_text().count("up -d --no-build --force-recreate app")
        == first_count
        == 1
    )


def test_recovery_runs_when_newer_candidate_is_quarantined(tmp_path):
    result, _, log = run_deployer(
        tmp_path,
        releases=releases(stable("v2.0.0")),
        deployed="1.0.0 oldcommit",
        failure="build",
    )
    assert result.returncode != 0
    commands = log.read_text()
    assert "APP_VERSION=1.0.0 docker compose" in commands
    assert "APP_VERSION=2.0.0 docker compose" in commands
    assert "build --pull app" in commands


def test_rollback_checkout_failure_does_not_claim_success(tmp_path):
    result, _, _ = run_deployer(
        tmp_path,
        releases=releases(stable("v2.0.0")),
        deployed="1.0.0 oldcommit",
        failure="health",
        checkout_failure=True,
    )
    assert (
        "Previous release 1.0.0 (oldcommit) restored and healthy" not in result.stdout
    )
    assert (
        "manual recovery is required" in result.stdout
        or "rollback was incomplete" in result.stdout
    )


def test_rollback_start_failure_does_not_claim_success(tmp_path):
    result, _, log = run_deployer(
        tmp_path,
        releases=releases(stable("v2.0.0")),
        deployed="1.0.0 oldcommit",
        failure="health",
        rollback_start_failure=True,
    )
    assert (
        "Previous release 1.0.0 (oldcommit) restored and healthy" not in result.stdout
    )
    assert (
        "manual recovery is required" in result.stdout
        or "rollback was incomplete" in result.stdout
    )
    assert "APP_VERSION=1.0.0 docker compose" in log.read_text()


def test_same_commit_different_version_reconciles_versioned_image(tmp_path):
    result, state, log = run_deployer(
        tmp_path,
        releases=releases(stable("v2.0.0")),
        deployed="1.0.0 oldcommit",
        same_commit=True,
    )
    assert result.returncode == 0, result.stderr
    assert state.read_text() == "2.0.0 commit123\n"
    assert "Preparing release 2.0.0" in result.stdout
    assert "build --pull app" in log.read_text()


def test_recovery_compose_extraction_failure_fails_closed(tmp_path):
    app = tmp_path / "app"
    app.mkdir()
    subprocess.run(["git", "init", "--quiet", str(app)], check=True)
    subprocess.run(
        ["git", "-C", str(app), "config", "user.email", "test@example.com"], check=True
    )
    subprocess.run(["git", "-C", str(app), "config", "user.name", "Test"], check=True)
    (app / "tracked.txt").write_text("no compose file\n")
    (app / ".env.pileated").write_text("OLLAMA_MODEL=test\n")
    subprocess.run(
        ["git", "-C", str(app), "add", "tracked.txt", ".env.pileated"], check=True
    )
    subprocess.run(
        ["git", "-C", str(app), "commit", "--quiet", "-m", "missing compose"],
        check=True,
    )
    commit = subprocess.check_output(
        ["git", "-C", str(app), "rev-parse", "HEAD"], text=True
    ).strip()
    result, _, log = run_deployer(
        tmp_path,
        releases=releases(stable("v2.0.0")),
        deployed=f"1.0.0 {commit}",
        real_git=True,
        git_dir=False,
    )
    assert result.returncode != 0
    assert "Could not extract nonempty" in result.stderr
    assert not log.exists() or "docker" not in log.read_text()
    assert not list((tmp_path / "state").glob("recovery-compose.*"))


def test_successive_real_git_polls_leave_checkout_clean(tmp_path):
    app = tmp_path / "app"
    app.mkdir()
    subprocess.run(["git", "init", "--quiet", str(app)], check=True)
    subprocess.run(
        ["git", "-C", str(app), "config", "user.email", "test@example.com"], check=True
    )
    subprocess.run(["git", "-C", str(app), "config", "user.name", "Test"], check=True)
    (app / "compose.pileated.yaml").write_text("services: {}\n")
    (app / "tracked.txt").write_text("tracked\n")
    (app / ".env.pileated").write_text("OLLAMA_MODEL=test\n")
    subprocess.run(
        [
            "git",
            "-C",
            str(app),
            "add",
            "compose.pileated.yaml",
            "tracked.txt",
            ".env.pileated",
        ],
        check=True,
    )
    subprocess.run(
        ["git", "-C", str(app), "commit", "--quiet", "-m", "fixture"], check=True
    )
    commit = subprocess.check_output(
        ["git", "-C", str(app), "rev-parse", "HEAD"], text=True
    ).strip()
    # Existing release tag lets the poller prepare its candidate without network access.
    subprocess.run(["git", "-C", str(app), "tag", "v1.0.0"], check=True)
    args = {
        "releases": releases(stable("v1.0.0")),
        "deployed": f"1.0.0 {commit}",
        "real_git": True,
        "git_dir": False,
    }
    first, _, _ = run_deployer(tmp_path, **args)
    assert first.returncode == 0, first.stderr
    assert (
        subprocess.check_output(
            ["git", "-C", str(app), "status", "--porcelain"], text=True
        )
        == ""
    )
    second, _, _ = run_deployer(tmp_path, **args)
    assert second.returncode == 0, second.stderr
    assert (
        subprocess.check_output(
            ["git", "-C", str(app), "status", "--porcelain"], text=True
        )
        == ""
    )
    assert not list((tmp_path / "state").glob("recovery-compose.*"))


@__import__("pytest").mark.parametrize("command", ["/quit", "/exit"])
def test_console_quit_and_exit(tmp_path, monkeypatch, capsys, command):
    from holiday_characters import console

    class Character:
        name = "Santa"

    class Session:
        def __init__(self, *_):
            pass

    monkeypatch.setattr(console, "load_character", lambda _: Character())
    monkeypatch.setattr(console, "OllamaClient", lambda *args: object())
    monkeypatch.setattr(console, "Conversation", Session)
    monkeypatch.setattr("builtins.input", lambda _: command)
    import sys

    monkeypatch.setattr(sys, "argv", ["console", "characters/santa"])
    console.main()
    assert "/quit or /exit" in capsys.readouterr().out


def test_initial_deployment_preserves_existing_production_env(tmp_path):
    app = tmp_path / "app"
    app.mkdir()
    (app / ".env.pileated").write_text("OLLAMA_MODEL=private-model\n")
    result, _, _ = run_deployer(
        tmp_path, releases=releases(stable("v1.0.0")), git_dir=False
    )
    assert result.returncode == 0, result.stderr
    assert (app / ".env.pileated").read_text() == "OLLAMA_MODEL=private-model\n"


def test_concurrent_execution_exits_without_deploying(tmp_path):
    result, _, log = run_deployer(
        tmp_path, releases=releases(stable("v1.0.0")), lock=True
    )
    assert result.returncode == 0
    assert "Another Holiday Characters deployment" in result.stdout
    assert not log.exists()
