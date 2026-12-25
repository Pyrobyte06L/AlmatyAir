# Проверяет безопасные сценарии ручной выкладки и отката без настоящего сервера.
# Вход: временный репозиторий и имитации команд; выход: результаты unittest.
# Запуск: python -m unittest discover -s tests -p 'test_cd_deploy.py'.
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "ops/cd/deploy.sh"
GATEWAY = SCRIPT.with_name("ssh-gateway.sh")
OLD = "a" * 40
TARGET = "b" * 40
MOCK = r'''#!/usr/bin/env python3
import io, os, pathlib, sys, tarfile
name = pathlib.Path(sys.argv[0]).name
args = sys.argv[1:]
root = pathlib.Path(os.environ["CD_TEST_ROOT"])
with (root / "commands").open("a") as log:
    log.write(name + " " + " ".join(args) + "\n")
if name == "runuser":
    os.execvp(args[3], args[3:])
if name == "id":
    print("1001" if args[0] == "-u" else "1002")
elif name == "git":
    if args[:1] == ["-C"]: args = args[2:]
    if args[:2] == ["branch", "--show-current"]: print("main")
    elif args[:2] == ["status", "--porcelain"]: print(" M file" if os.environ.get("CD_TEST_DIRTY") else "", end="")
    elif args[:2] == ["rev-parse", "HEAD"]: print((root / "head").read_text())
    elif args[:2] == ["rev-parse", "origin/main"]:
        fetches = (root / "fetches").read_text() if (root / "fetches").exists() else "0"
        print("c" * 40 if os.environ.get("CD_TEST_STALE") and int(fetches) > 1 else os.environ["CD_TEST_REMOTE"])
    elif args[:1] == ["fetch"]:
        fetches = root / "fetches"
        fetches.write_text(str(int(fetches.read_text()) + 1 if fetches.exists() else 1))
    elif args[:1] == ["archive"]:
        with tarfile.open(fileobj=sys.stdout.buffer, mode="w|") as tar: pass
    elif args[:1] == ["merge"]: (root / "head").write_text(args[-1])
    elif args[:2] == ["reset", "--hard"]: (root / "head").write_text(args[-1])
elif name == "docker":
    if args[:1] == ["inspect"]: print("true" if ".State.Running" in args[2] else "old-image")
    elif args[:1] == ["build"] and os.environ.get("CD_TEST_BUILD_FAIL"): sys.exit(1)
elif name == "curl":
    if args[-1].endswith("/health"):
        counter = root / "health-count"
        count = int(counter.read_text()) if counter.exists() else 0
        counter.write_text(str(count + 1))
        if os.environ.get("CD_TEST_HEALTH_FAIL") and count < 2: sys.exit(22)
        print('{"status":"ok"}')
'''


class ManualDeployment(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.app = self.root / "app"
        for item in (".git", "data/processed/map_routing", "artifacts"):
            (self.app / item).mkdir(parents=True)
        (self.app / ".env").touch()
        (self.root / "head").write_text(OLD)
        binaries = self.root / "bin"
        binaries.mkdir()
        mock = binaries / "mock"
        mock.write_text(MOCK.replace('#!/usr/bin/env python3', f'#!{sys.executable}', 1))
        mock.chmod(0o755)
        for name in ("runuser", "git", "docker", "curl", "id"):
            (binaries / name).symlink_to(mock)
        original = SCRIPT.read_text()
        self.script = self.root / "deploy.sh"
        self.script.write_text(original.replace('PATH=/usr/sbin:/usr/bin:/sbin:/bin', f'PATH={binaries}:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin')
                               .replace('APP=/home/samrikov_denis/AlmatyAir', f'APP={self.app}')
                               .replace('/run/lock/almatyair-cd.lock', str(self.root / 'deploy.lock'))
                               .replace('{1..15}', '{1..2}').replace('sleep 2', 'sleep 0'))
        self.env = dict(os.environ, CD_TEST_ROOT=str(self.root), CD_TEST_REMOTE=TARGET)

    def run_deploy(self, target=TARGET, **kwargs):
        env = dict(self.env, **kwargs)
        return subprocess.run(["bash", str(self.script), target], env=env, capture_output=True, text=True)

    def commands(self):
        return (self.root / "commands").read_text() if (self.root / "commands").exists() else ""

    def test_rejects_unapproved_commit_before_build(self):
        result = self.run_deploy("c" * 40)
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("docker build", self.commands())
        self.assertEqual((self.root / "head").read_text(), OLD)

    def test_gateway_rejects_arbitrary_commands(self):
        for command in ("", "id", "deploy " + TARGET + "; id", "deploy " + "g" * 40):
            result = subprocess.run(["bash", str(GATEWAY)], env=dict(os.environ, SSH_ORIGINAL_COMMAND=command),
                                    capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("Only deploy", result.stderr)

    def test_rejects_dirty_checkout(self):
        result = self.run_deploy(CD_TEST_DIRTY="1")
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("docker build", self.commands())

    def test_failed_build_keeps_current_release(self):
        result = self.run_deploy(CD_TEST_BUILD_FAIL="1")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual((self.root / "head").read_text(), OLD)
        self.assertNotIn("docker tag", self.commands())

    def test_rejects_main_changed_during_build(self):
        result = self.run_deploy(CD_TEST_STALE="1")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("docker build", self.commands())
        self.assertNotIn("docker tag", self.commands())
        self.assertEqual((self.root / "head").read_text(), OLD)

    def test_successful_deployment(self):
        result = self.run_deploy()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.root / "head").read_text(), TARGET)
        self.assertIn("Deployment successful", result.stdout)

    def test_failed_health_restores_previous_release(self):
        result = self.run_deploy(CD_TEST_HEALTH_FAIL="1")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual((self.root / "head").read_text(), OLD)
        self.assertIn("docker tag old-image almatyair:latest", self.commands())
        self.assertIn("Previous release restored", result.stderr)


if __name__ == "__main__":
    unittest.main()
