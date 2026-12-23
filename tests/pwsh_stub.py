"""Run a PowerShell script against stub modules only; never contacts a tenant or domain."""
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

PWSH = shutil.which("pwsh")
REPO_ROOT = Path(__file__).resolve().parent.parent

# pwsh puts the user's module folder ahead of an inherited PSModulePath, so real
# service modules would win. Replace the path inside the session, then refuse to
# continue unless every stub is the only candidate.
LAUNCHER = """
$ErrorActionPreference = 'Stop'
$env:PSModulePath = $env:STUB_MODULES + [IO.Path]::PathSeparator + (Join-Path $PSHOME 'Modules')
foreach ($name in ($env:STUB_NAMES -split ',')) {
    $found = @(Get-Module -ListAvailable $name)
    if ($found.Count -ne 1 -or -not $found[0].Path.StartsWith($env:STUB_MODULES)) {
        throw "The stub $name module is not the only candidate."
    }
}
$ErrorActionPreference = 'Continue'
"""


def run_script(script, modules, call, cwd, extra_env=None, prelude=""):
    """`call` is PowerShell text that invokes `& $env:SCRIPT ...`."""
    with tempfile.TemporaryDirectory() as temp:
        for name, body in modules.items():
            folder = Path(temp) / name
            folder.mkdir()
            (folder / f"{name}.psm1").write_text(body, encoding="utf-8")
        return subprocess.run(
            [PWSH, "-NoProfile", "-NonInteractive", "-Command", LAUNCHER + prelude + "\n" + call],
            cwd=cwd,
            env={
                **os.environ,
                "STUB_MODULES": temp,
                "STUB_NAMES": ",".join(modules),
                "SCRIPT": str(script),
                "CALL_LOG": str(Path(cwd) / "calls.log"),
                **(extra_env or {}),
            },
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=120,
        )


def calls(cwd):
    log = Path(cwd) / "calls.log"
    return log.read_text(encoding="utf-8").splitlines() if log.exists() else []
