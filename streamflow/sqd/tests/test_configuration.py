import importlib.util
import json
from pathlib import Path
import shutil
import tempfile
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("sqd_runner", ROOT / "run.py")
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)


class ConfigurationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.bundle = self.root / "bundle"
        self.bundle.mkdir()
        shutil.copytree(ROOT / "cwl", self.bundle / "cwl")
        for name in ("settings.json", "streamflow.yml"):
            shutil.copyfile(ROOT / name, self.bundle / name)
        for name in ("sampler.py", "solver"):
            (self.bundle / name).touch()
        inputs = {key: {"class": "File", "path": path} for key, path in
                  (("fcidump", "cwl/data/h2.FCIDUMP"), ("config", "settings.json"),
                   ("sampler", "sampler.py"), ("solver", "solver"))}
        (self.bundle / "inputs.yml").write_text(yaml.safe_dump(inputs))
        self.run = self.root / "run"
        self.run.mkdir()

    def test_configuration_uses_the_static_cwl_loop(self):
        path, count = runner.configure(self.bundle, self.run)
        config = yaml.safe_load(path.read_text())
        workflow_path = Path(config["workflows"]["sqd"]["config"]["file"])
        self.assertEqual(workflow_path, self.bundle / "cwl/main.cwl")
        self.assertEqual(list(self.run.glob("*.cwl")), [])
        workflow = yaml.safe_load(workflow_path.read_text())
        self.assertEqual(workflow["cwlVersion"], "v1.2")
        self.assertEqual(set(workflow["steps"]), {"prepare", "iteration"})
        self.assertEqual(workflow["steps"]["prepare"]["run"], "prepare.cwl")
        iteration = workflow["steps"]["iteration"]
        self.assertEqual(iteration["in"]["state"], "prepare/state")
        self.assertEqual(iteration["in"]["completed_iterations"], {"default": 0})
        self.assertEqual(iteration["requirements"]["cwltool:Loop"], {
            "loopWhen": "$(inputs.completed_iterations < inputs.iterations)",
            "loop": {"state": "next_state", "completed_iterations": "iteration_number"},
            "outputMethod": "last",
        })
        self.assertEqual(workflow["outputs"]["result"]["outputSource"], "iteration/next_state")
        self.assertEqual(yaml.safe_load((self.run / "inputs.yml").read_text())["iterations"], count)
        environment = workflow["requirements"]["EnvVarRequirement"]["envDef"]
        self.assertEqual(environment["QFW_SHARED_ROOT"], "/workspace/qfw-container-base")
        self.assertEqual(environment["OMP_NUM_THREADS"], "1")

    def test_native_slurm_bindings_are_shared_by_all_iterations(self):
        fake_walkers = yaml.safe_load((self.bundle / "streamflow.yml").read_text()).get("fakeWalkers", 0)
        path, count = runner.configure(self.bundle, self.run)
        config = yaml.safe_load(path.read_text())
        self.assertEqual(count, 2)
        self.assertNotIn("fakeWalkers", config)
        self.assertEqual(yaml.safe_load((self.run / "inputs.yml").read_text())["fake_walkers"], fake_walkers)
        bindings = {item["step"]: item["target"]["service"] for item in config["workflows"]["sqd"]["bindings"]}
        self.assertEqual(bindings, {
            "/prepare": "classical",
            "/iteration": "classical",
            "/iteration/evaluate/sample": "nqwsim",
            "/iteration/evaluate_fake/sample": "iqm",
            "/iteration/evaluate/solve": "sbd",
            "/iteration/evaluate_fake/solve": "sbd",
        })
        self.assertEqual(config["deployments"]["slurm"]["config"]["maxConcurrentJobs"], 4)
        self.assertNotIn("wraps", config["deployments"]["slurm"])
        services = config["deployments"]["slurm"]["config"]["services"]
        self.assertTrue(all("nodelist" not in service for service in services.values()))
        self.assertEqual((services["sbd"]["nodes"], services["sbd"]["ntasksPerNode"]), ("2", 1))
        script = Path(services["nqwsim"]["file"]).read_text()
        self.assertIn("#SBATCH --qpu=nwqsim", script)
        self.assertIn("#SBATCH --max-shots=4096", script)
        self.assertIn("#SBATCH --qpu=fake-iqm-20q", Path(services["iqm"]["file"]).read_text())
        self.assertEqual({name: services[name]["jobName"] for name in ("nqwsim", "iqm", "sbd")},
                         {name: "sqd-" + name for name in ("nqwsim", "iqm", "sbd")})
        self.assertTrue(all("script" not in value and "qfw" not in value for value in services.values()))

    def test_scatter_evaluates_each_walker_before_gathering_results(self):
        cwl = self.bundle / "cwl"
        iteration = yaml.safe_load((cwl / "iteration.cwl").read_text())["steps"]
        for step, output in (("evaluate", "requests"), ("evaluate_fake", "fake_requests")):
            with self.subTest(step=step):
                self.assertEqual(iteration[step]["scatter"], "request")
                self.assertEqual(iteration[step]["in"]["request"], f"propose/{output}")
                walker = yaml.safe_load((cwl / iteration[step]["run"]).read_text())
                self.assertEqual(walker["steps"]["solve"]["in"]["samples"], "sample/samples")
                self.assertEqual(walker["outputs"]["results"]["outputSource"], "solve/results")
        self.assertEqual(iteration["select"]["in"]["results"], {
            "source": ["evaluate/results", "evaluate_fake/results"],
            "linkMerge": "merge_flattened",
        })

    def test_fake_walker_count_accepts_zero_and_rejects_invalid_values(self):
        path = self.bundle / "streamflow.yml"
        config = yaml.safe_load(path.read_text())
        for count in (0, 4):
            config["fakeWalkers"] = count
            path.write_text(yaml.safe_dump(config))
            runner.configure(self.bundle, self.run)
            self.assertEqual(yaml.safe_load((self.run / "inputs.yml").read_text())["fake_walkers"], count)
        for count in (-1, 5, True, "2"):
            config["fakeWalkers"] = count
            path.write_text(yaml.safe_dump(config))
            with self.subTest(count=count), self.assertRaisesRegex(ValueError, "fakeWalkers"):
                runner.configure(self.bundle, self.run)

    def test_invalid_iteration_count_fails_before_submission(self):
        path = self.bundle / "settings.json"
        config = json.loads(path.read_text())
        config["iterations"] = 0
        path.write_text(json.dumps(config))
        with self.assertRaisesRegex(ValueError, "iterations"):
            runner.configure(self.bundle, self.run)

    def test_missing_input_fails_before_submission(self):
        (self.bundle / "solver").unlink()
        with self.assertRaises(FileNotFoundError):
            runner.configure(self.bundle, self.run)

    def test_alternative_input_paths_are_relative_to_the_input_file(self):
        directory = self.bundle / "cases"
        directory.mkdir()
        (directory / "settings.json").write_text(json.dumps(dict(walkers=8, iterations=2)))
        inputs = yaml.safe_load((self.bundle / "inputs.yml").read_text())
        for item in inputs.values():
            item["path"] = "../" + item["path"]
        inputs["fcidump"]["path"] = "../cwl/data/h4.FCIDUMP"
        inputs["config"]["path"] = "settings.json"
        (directory / "inputs.yml").write_text(yaml.safe_dump(inputs))
        runner.configure(self.bundle, self.run, "cases/inputs.yml")
        result = yaml.safe_load((self.run / "inputs.yml").read_text())
        self.assertEqual(result["fcidump"]["path"], str(self.bundle / "cwl/data/h4.FCIDUMP"))
        self.assertEqual(result["config"]["path"], str(directory / "settings.json"))
        self.assertEqual(json.loads((self.bundle / "settings.json").read_text())["walkers"], 4)
