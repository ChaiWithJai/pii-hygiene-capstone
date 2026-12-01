"""Run seed and model materialization with one shared dbt command contract."""

import subprocess
import sys


def main():
    command = sys.argv[1:]
    marker = command.index("--dbt-flags")
    executable, flags = command[:marker], command[marker + 1:]
    for operation in ("seed", "run"):
        subprocess.run([*executable, operation, *flags], check=True)


if __name__ == "__main__":
    main()
