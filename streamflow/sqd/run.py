#!/usr/bin/env python3

import json
from pathlib import Path
import subprocess
import sys

import yaml


def configure_services(config, run):
    config.pop("fakeWalkers", None)
    for name, service in config["deployments"]["slurm"]["config"]["services"].items():
        qfw = service.pop("qfw", {})
        if qfw:
            path = run / f"{name}.sh"
            path.write_text("\n".join(["#!/bin/sh", *(f"#SBATCH --{key}={value}" for key, value in qfw.items()), "{{ streamflow_command }}\n"]))
            service["file"] = str(path)


def fake_walkers(config, settings):
    count = config.get("fakeWalkers", 0)
    if type(count) is not int or not 0 <= count <= settings["walkers"]:
        raise ValueError("fakeWalkers must be an integer between zero and walkers")
    return count


def configure(bundle, run, inputs="inputs.yml"):
    inputs = (bundle / inputs).resolve(strict=True)
    job = yaml.safe_load(inputs.read_text())
    for item in job.values():
        item["path"] = str((inputs.parent / item["path"]).resolve(strict=True))
    config = yaml.safe_load((bundle / "streamflow.yml").read_text())
    settings = json.loads(Path(job["config"]["path"]).read_text())
    job["fake_walkers"] = fake_walkers(config, settings)
    iterations = settings["iterations"]
    if type(iterations) is not int or iterations < 1:
        raise ValueError("iterations must be a positive integer")
    job["iterations"] = iterations
    (run / "inputs.yml").write_text(yaml.safe_dump(job))
    deployment = config["deployments"]["slurm"]
    deployment["workdir"] = str(run / "work")
    configure_services(config, run)
    definition = config["workflows"]["sqd"]["config"]
    definition["file"] = str((bundle / definition["file"]).resolve(strict=True))
    definition["settings"] = str(run / "inputs.yml")
    config["database"] = {"type": "sqlite", "config": {"connection": str(run / "streamflow.sqlite")}}
    path = run / "streamflow.yml"
    path.write_text(yaml.safe_dump(config, sort_keys=False))
    return path, iterations


def main():
    from streamflow.config.validator import SfValidator

    bundle, run = (Path(value).resolve(strict=True) for value in sys.argv[1:3])
    inputs = sys.argv[3] if len(sys.argv) > 3 else "inputs.yml"
    config, iterations = configure(bundle, run, inputs)
    SfValidator().validate_file(str(config))
    command = Path(sys.executable).parent / "streamflow"
    subprocess.run([str(command), "run", "--outdir", str(run / "output"), str(config)], cwd=run, check=True)
    state = json.loads((run / "output/state.json").read_text())
    if state["iteration"] != iterations:
        raise RuntimeError("The SQD loop did not complete")
    print(f"Best energy: {state['best_energy']}")


if __name__ == "__main__":
    main()
