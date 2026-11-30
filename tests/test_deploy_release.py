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
):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    app = tmp_path / "app"
    if git_dir:
        (app / ".git").mkdir(parents=True, exist_ok=True)
    if not (app / ".env.pileated").exists():
        (app / ".env.pileated").write_text("OLLAMA_MODEL=gemma3:4b\n")
    state = tmp_path / "state"
    state.mkdir(exist_ok=True)
    state_file = state / "deployed-release"
    if deployed:
        state_file.write_text(deployed + "\n")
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
  if [[ "{failure}" == health ]]; then
    if [[ "{recover_health}" != true ]] || ! grep -q 'up -d --no-build --force-recreate app' "{log_file}"; then exit 22; fi
  fi
fi
''',
        "jq": """#!/bin/bash
if [[ "$1" == -er ]]; then
  python -c 'import json,re,sys; r=json.load(sys.stdin); r=[x for x in r if x.get("draft") is False and x.get("prerelease") is False and x.get("published_at") and re.fullmatch(r"v?(0|[1-9]\\d*)\\.(0|[1-9]\\d*)\\.(0|[1-9]\\d*)",x.get("tag_name",""))]; r.sort(key=lambda x:tuple(map(int,x["tag_name"].lstrip("v").split(".")))); print(json.dumps(r[-1]) if r else "")'
elif [[ "$2" == ".tag_name" ]]; then python -c 'import json,sys; print(json.load(sys.stdin)["tag_name"])'
fi
""",
        "git": f'''#!/bin/bash
echo "git $*" >> "{log_file}"
case "$*" in
  *"diff --quiet"*) [[ "{str(dirty).lower()}" != true ]] ;;
  *"ls-files --others"*) echo -n ;;
  *"rev-parse"*) [[ "$*" == *"HEAD"* ]] && echo oldcommit || echo commit123 ;;
  *"fetch"*) exit 0 ;;
  *"checkout"*) echo "checkout $*" >> "{log_file}"; exit 0 ;;
  *) exit 0 ;;
esac
''',
        "docker": f'''#!/bin/bash
echo "APP_VERSION=$APP_VERSION docker $*" >> "{log_file}"
case "$*" in
  *"ps --status running"*) [[ "{container}" == running ]] && echo app ;;
  *"image inspect"*) exit 0 ;;
  *"build"*) [[ "{failure}" != build ]] ;;
  *"up"*) [[ "{failure}" != start && "{failure}" != build ]] ;;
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
    assert not log.exists()


def test_api_failure_preserves_state(tmp_path):
    result, state, _ = run_deployer(
        tmp_path, releases=[], deployed="1.0.0 old", failure="api"
    )
    assert result.returncode != 0
    assert state.read_text() == "1.0.0 old\n"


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
    assert "running application was left untouched" in result.stderr
    assert "up -d --no-build --force-recreate app" not in log.read_text()
    assert "APP_VERSION=1.0.0 docker compose" not in log.read_text()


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
    assert len(log.read_text().splitlines()) == command_count


def test_failed_rollback_is_reported_and_release_remains_unrecorded(tmp_path):
    result, state, _ = run_deployer(
        tmp_path,
        releases=releases(stable("v2.0.0")),
        deployed="1.0.0 old",
        failure="health",
    )
    assert result.returncode != 0
    assert "manual recovery is required" in result.stdout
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
    assert result.returncode != 0
    commands = log.read_text().splitlines()
    assert sum("up -d --no-build --force-recreate app" in x for x in commands) == 1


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
