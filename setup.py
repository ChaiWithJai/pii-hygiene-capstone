"""Bundle canonical root contracts without maintaining duplicate source copies."""
from pathlib import Path
from shutil import copyfile

from setuptools import setup
from setuptools.command.build_py import build_py


class BuildContracts(build_py):
    def run(self):
        super().run()
        target = Path(self.build_lib) / "pii_workload/governance_plane/contracts"
        target.mkdir(parents=True, exist_ok=True)
        for name in ("prd.md", "rfc.md"):
            copyfile(Path(__file__).parent / name, target / name)


setup(cmdclass={"build_py": BuildContracts})
