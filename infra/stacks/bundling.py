"""Local asset bundling: pinned binary wheels for the target platform plus project sources.

Used by the Lambda asset (``manylinux2014_x86_64``, PyJWT[crypto] for Cognito JWT checks in the
tool Lambdas) and the AgentCore Runtime asset (``manylinux2014_aarch64``). Wheels only
(``--only-binary=:all:``) so nothing is compiled for the build host. Tests skip bundling with
the ``aws:cdk:bundling-stacks`` context.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import jsii
from aws_cdk import BundlingOptions, DockerImage, ILocalBundling

ROOT = Path(__file__).resolve().parents[2]
_IGNORE = shutil.ignore_patterns("__pycache__", "*.pyc", "tests")


@jsii.implements(ILocalBundling)
class LocalPythonBundle:
    def __init__(self, *, requirements: Path, packages: tuple[str, ...], platform: str,
                 extra_files: dict[str, str] | None = None) -> None:
        self.requirements = requirements
        self.packages = packages
        self.platform = platform
        self.extra_files = dict(extra_files or {})

    def try_bundle(self, output_dir: str, *, image=None, **kwargs) -> bool:
        out = Path(output_dir)
        subprocess.run(
            [sys.executable, "-m", "pip", "install", "--quiet", "--no-compile", "--target", str(out),
             "--platform", self.platform, "--implementation", "cp", "--python-version", "3.13",
             "--only-binary=:all:", "-r", str(self.requirements)],
            check=True)
        for pkg in self.packages:
            shutil.copytree(ROOT / pkg, out / pkg, ignore=_IGNORE, dirs_exist_ok=True)
        for name, text in self.extra_files.items():
            (out / name).write_text(text, encoding="utf-8")
        return True


def bundling_options(bundle: LocalPythonBundle) -> BundlingOptions:
    # Docker is never used: the local bundler always succeeds or raises.
    return BundlingOptions(image=DockerImage.from_registry("public.ecr.aws/docker/library/python:3.13"),
                           local=bundle, command=["false"])
