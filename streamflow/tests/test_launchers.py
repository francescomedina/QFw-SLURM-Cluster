import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class LauncherTests(unittest.TestCase):
    def launch(self, workflow, fail=""):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            script = root / "streamflow" / workflow / "run-local.sh"
            script.parent.mkdir(parents=True)
            shutil.copyfile(ROOT / workflow / "run-local.sh", script)
            (root / "qfw-install.env").write_text("QFW_CONTAINER_BASE=" + str(root / "shared") + "\n")
            binary = root / "docker"
            binary.write_text(f"#!{sys.executable}\n" + '''
import json,os,sys
args=sys.argv[1:]
with open(os.environ['TEST_DOCKER_LOG'],'a') as stream:
    stream.write(json.dumps(args)+'\\n')
if 'qfw-site-services' in args and args[-1]==os.environ.get('TEST_FAIL_SERVICE'):
    print('QFw service unavailable',file=sys.stderr)
    sys.exit(42)
if 'getent' in args:
    print('user-a:x:1000:1000::/workspace/home/user-a:/bin/bash')
''')
            binary.chmod(0o755)
            log = root / "docker.jsonl"
            env = dict(os.environ, PATH=str(root) + os.pathsep + os.environ["PATH"],
                       QFW_USER="user-a", SQD_RUN_ID="launcher-test", CHEMISTRY_RUN_ID="launcher-test",
                       TEST_DOCKER_LOG=str(log), TEST_FAIL_SERVICE=fail)
            result = subprocess.run(["bash", str(script)], env=env, text=True, capture_output=True)
            calls = [json.loads(line) for line in log.read_text().splitlines()]
            return result, calls

    def test_services_start_before_the_workflow(self):
        for workflow in ("sqd", "chemistry"):
            with self.subTest(workflow=workflow):
                result, calls = self.launch(workflow)
                self.assertEqual(result.returncode, 0, result.stderr)
                starts = [i for i, args in enumerate(calls) if "qfw-site-services" in args]
                self.assertEqual([calls[i][-1] for i in starts], ["directory", "nwqsim", "fake-iqm", "gateway"])
                submission, = [i for i, args in enumerate(calls) if "bash" in args]
                self.assertLess(max(starts), submission)

    def test_service_failure_stops_before_creating_or_submitting_a_run(self):
        for workflow in ("sqd", "chemistry"):
            with self.subTest(workflow=workflow):
                result, calls = self.launch(workflow, "nwqsim")
                self.assertEqual(result.returncode, 42)
                self.assertIn("QFw service unavailable", result.stderr)
                self.assertFalse(any("bash" in args or "mkdir" in args for args in calls))
