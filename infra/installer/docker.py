"""Thin docker/docker-compose wrapper used by every installer step.

Two platform quirks live here so no caller has to know about them:

1. Windows/Docker Desktop: `docker compose up -d` can HANG (agent hooks on
   the up subcommand never return, containers stuck in Created). Every
   launcher therefore splits it into `compose create` + `docker start`.
   We always do the same - it is harmless on Linux.

2. Container names: compose v2 names them <project>-<service>-1. The
   project name comes from .env (COMPOSE_PROJECT_NAME) so clones can run
   next to an existing stack; nothing is hard-coded to comp_demo.

All commands go through Compose.run(), which honours the dry-run flag and
logs what it does.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Dict, List, Optional, Sequence

CORE_SERVICES = ("db", "redis-cache", "redis-queue")


class ComposeError(Exception):
    pass


class Compose:
    def __init__(
        self,
        root: Path,
        project: str,
        compose_file: str = "compose/stack.local.yml",
        env_files: Sequence[str] = (".env", "versions.env"),
        dry_run: bool = False,
        log=print,
    ) -> None:
        self.root = Path(root)
        self.project = project
        self.compose_file = compose_file
        self.env_files = [str((self.root / f)) for f in env_files]
        self.dry_run = dry_run
        self._log = log

    # -- plumbing -----------------------------------------------------------

    def base_cmd(self) -> List[str]:
        cmd = ["docker", "compose", "-p", self.project]
        for env_file in self.env_files:
            cmd += ["--env-file", env_file]
        cmd += ["-f", self.compose_file]
        return cmd

    def container_name(self, service: str, index: int = 1) -> str:
        return f"{self.project}-{service}-{index}"

    def _run_raw(
        self,
        argv: List[str],
        check: bool = True,
        capture: bool = False,
        env: Optional[Dict[str, str]] = None,
    ) -> subprocess.CompletedProcess:
        if self.dry_run:
            self._log("[dry-run] " + " ".join(argv))
            return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")
        self._log("$ " + " ".join(argv))
        run_env = None
        if env:
            import os

            run_env = dict(os.environ)
            run_env.update(env)
        result = subprocess.run(
            argv,
            cwd=str(self.root),
            env=run_env,
            text=True,
            capture_output=capture,
        )
        if check and result.returncode != 0:
            raise ComposeError(
                f"command failed (exit {result.returncode}): {' '.join(argv)}"
            )
        return result

    def run(
        self,
        *args: str,
        check: bool = True,
        capture: bool = False,
        env: Optional[Dict[str, str]] = None,
    ) -> subprocess.CompletedProcess:
        return self._run_raw(self.base_cmd() + list(args), check=check, capture=capture, env=env)

    # -- lifecycle ----------------------------------------------------------

    def build(self, service: str = "bench", no_cache: bool = False) -> None:
        args = ["build"]
        if no_cache:
            args.append("--no-cache")
        args.append(service)
        self.run(*args)

    def create(self) -> None:
        self.run("create")

    def start(self, *services: str) -> None:
        """Start specific containers (create does not start anything).

        Failures are NOT swallowed: `docker start` can fail on port
        conflicts or a broken image, and a silent failure leaves the
        container in "Created" - the install would then die much later at
        an unrelated wait step with a misleading message.
        """
        if not services:
            return
        names = [self.container_name(s) for s in services]
        result = self._run_raw(["docker", "start", *names], check=False)
        if result.returncode != 0:
            # docker's own stderr was already streamed by _run_raw; add the
            # per-container states so the failure has a name and place.
            details = ", ".join(
                f"{s}: {self.container_state(s) or 'missing'}" for s in services
            )
            raise ComposeError(
                f"docker start failed (exit {result.returncode}) - states: {details}"
            )

    def stop(self, *services: str) -> None:
        if not services:
            return
        names = [self.container_name(s) for s in services]
        self._run_raw(["docker", "stop", *names], check=False)

    def restart(self, *services: str) -> None:
        if services:
            self.run("restart", *services)
        else:
            self.run("restart")

    def ps(self, *args: str) -> subprocess.CompletedProcess:
        return self.run("ps", *args, capture=True)

    def logs(self, service: str, tail: int = 100) -> subprocess.CompletedProcess:
        return self._run_raw(
            ["docker", "logs", "--tail", str(tail), self.container_name(service)],
            check=False,
        )

    def exec(
        self,
        service: str,
        *cmd: str,
        user: Optional[str] = None,
        envs: Optional[Dict[str, str]] = None,
        check: bool = True,
        capture: bool = False,
    ) -> subprocess.CompletedProcess:
        args = ["exec"]
        if user:
            args += ["-u", user]
        for key, value in (envs or {}).items():
            args += ["-e", f"{key}={value}"]
        args += ["-T", service, *cmd]
        return self.run(*args, check=check, capture=capture)

    def cp(self, host_path: str, container: str, container_path: str) -> None:
        self._run_raw(["docker", "cp", host_path, f"{container}:{container_path}"])

    # -- inspection -----------------------------------------------------------

    def container_state(self, service: str) -> str:
        """'<status> <exitcode>' e.g. 'exited 0', or '' when absent."""
        name = self.container_name(service)
        if self.dry_run:
            return ""
        result = subprocess.run(
            [
                "docker", "inspect",
                "-f", "{{.State.Status}} {{.State.ExitCode}}",
                name,
            ],
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            return ""
        return result.stdout.strip()

    def container_health(self, service: str) -> str:
        name = self.container_name(service)
        if self.dry_run:
            return ""
        result = subprocess.run(
            [
                "docker", "inspect",
                "-f", "{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}",
                name,
            ],
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            return ""
        return result.stdout.strip()

    # -- waits ------------------------------------------------------------------

    def wait_healthy(self, service: str, timeout_s: int = 600, interval_s: int = 3) -> bool:
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            if self.dry_run:
                return True
            if self.container_health(service) == "healthy":
                return True
            time.sleep(interval_s)
        return False

    def wait_exit(self, service: str, timeout_s: int, interval_s: int = 5):
        """Wait until a one-shot container leaves running/created/restarting.
        Returns the final '<status> <exitcode>' ('' when the container is absent)."""
        deadline = time.monotonic() + timeout_s
        state = self.container_state(service)
        while time.monotonic() < deadline:
            if state.startswith(("running", "created", "restarting")):
                time.sleep(interval_s)
                state = self.container_state(service)
                continue
            return state
        return state

    def wait_exec_ok(self, service: str, timeout_s: int = 120, interval_s: int = 2) -> bool:
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            if self.dry_run:
                return True
            result = self.exec(service, "true", check=False)
            if result.returncode == 0:
                return True
            time.sleep(interval_s)
        return False


def docker_available(log=print) -> bool:
    if shutil.which("docker") is None:
        log("ERROR: docker is not installed or not on PATH.")
        return False
    try:
        subprocess.run(
            ["docker", "compose", "version"], capture_output=True, text=True, check=True
        )
    except (subprocess.CalledProcessError, OSError):
        log("ERROR: 'docker compose' (v2 plugin) is required.")
        return False
    try:
        subprocess.run(["docker", "info"], capture_output=True, text=True, check=True)
    except (subprocess.CalledProcessError, OSError):
        log("ERROR: the Docker daemon is not running (docker info failed).")
        return False
    return True