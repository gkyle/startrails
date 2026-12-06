"""Exercise prerequisite failure and exit through the compiled Windows installer."""

import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parents[1]
INSTALLER_TIMEOUT_SECONDS = 30
PREREQUISITE_FAILURE_EXIT_CODE = 7
COMPILER = shutil.which("ISCC.exe") or str(
    Path(os.environ.get("ProgramFiles(x86)", "C:/Program Files (x86)")) / "Inno Setup 6/ISCC.exe"
)


@unittest.skipUnless(sys.platform == "win32" and Path(COMPILER).is_file(), "Windows with Inno Setup installed")
class WindowsInstallerTests(unittest.TestCase):
    def test_prerequisite_can_traverse_user_junction_and_cancel_after_failure(self):
        with TemporaryDirectory(prefix="startrails_installer_") as directory:
            stage = Path(directory)
            target = stage / "target"
            target.mkdir()
            (target / "marker.txt").write_text("junction accessible", encoding="utf-8")
            junction = stage / "junction"
            result = subprocess.run(
                [
                    "powershell.exe",
                    "-NoProfile",
                    "-Command",
                    "New-Item -ItemType Junction -Path '"
                    + str(junction).replace("'", "''")
                    + "' -Target '"
                    + str(target).replace("'", "''")
                    + "' -ErrorAction Stop | Out-Null",
                ],
                capture_output=True,
                text=True,
                timeout=INSTALLER_TIMEOUT_SECONDS,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

            (stage / "app/resources").mkdir(parents=True)
            shutil.copyfile(ROOT / "LICENSE", stage / "app/LICENSE")
            shutil.copyfile(
                ROOT / "src/startrails/ui/icons/startrails_windows.ico", stage / "app/resources/startrails.ico"
            )
            # Reading through a user-created junction exercises the same inherited
            # Windows mitigation that blocks uv's managed Python environments.
            marker = str(junction / "marker.txt").replace("'", "''")
            setup = (
                "$ErrorActionPreference = 'Stop'\n"
                "New-Item -ItemType Directory -Path runtime -Force | Out-Null\n"
                f"Get-Content -LiteralPath '{marker}' | Set-Content runtime/junction-result.txt\n"
                "Write-Host 'Deliberate prerequisite failure'\n"
                "exit 1\n"
            )
            with ZipFile(stage / "application.zip", "w") as archive:
                archive.writestr("src/setup/setup.ps1", setup)
            with ZipFile(stage / "models.zip", "w") as archive:
                archive.writestr("models/stub", "test")
            definitions = {
                "AppVersion": "0.0.0",
                "AppUserModelId": "StarTrails.InstallerTest",
                "ReleaseId": "test",
                "ApplicationName": "application.zip",
                "ModelsName": "models.zip",
                "ModelsUrl": "https://example.invalid/models.zip",
                "ModelsHash": hashlib.sha256((stage / "models.zip").read_bytes()).hexdigest(),
            }
            (stage / "build_config.iss").write_text(
                "".join(f'#define {key} "{value}"\n' for key, value in definitions.items())
                + "#define ModelsSize 1\n#define ApplicationSize 1\n",
                encoding="utf-8",
            )
            source = (ROOT / "build/windows/installer.iss").read_text(encoding="utf-8")
            source = source.replace("AppId=StarTrailsAI", "AppId=StarTrailsInstallerTest")
            # Isolate model caching; the rest of PrepareToInstall runs unchanged.
            source = source.replace(
                "ExpandConstant('{localappdata}\\StarTrails\\cache\\models.zip')",
                "'" + str(stage / "models.zip").replace("'", "''") + "'",
            )
            source += r"""
const
  BM_CLICK = $00F5;

procedure CurPageChanged(CurPageID: Integer);
begin
  if CurPageID = wpLicense then
    WizardForm.LicenseAcceptedRadio.Checked := True;
  if CurPageID < wpPreparing then
    PostMessage(WizardForm.NextButton.Handle, BM_CLICK, 0, 0);
  if (CurPageID = wpPreparing) and
    FileExists(ExpandConstant('{#ReleaseDir}\src\setup\setup.ps1')) then
    PostMessage(WizardForm.CancelButton.Handle, BM_CLICK, 0, 0);
end;
"""
            script = stage / "test.iss"
            script.write_text(source, encoding="utf-8")
            result = subprocess.run(
                [COMPILER, "/Q", f"/DStageDir={stage}", f"/O{stage}", str(script)],
                capture_output=True,
                text=True,
                timeout=INSTALLER_TIMEOUT_SECONDS,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            log = stage / "installer.log"
            with subprocess.Popen(
                [
                    str(stage / "StarTrailsAI-0.0.0-windows-x64-setup.exe"),
                    "/SP-",
                    "/SUPPRESSMSGBOXES",
                    "/NORESTART",
                    f"/DIR={stage / 'install'}",
                    f"/LOG={log}",
                ],
                startupinfo=subprocess.STARTUPINFO(dwFlags=subprocess.STARTF_USESHOWWINDOW, wShowWindow=0),
            ) as process:
                try:
                    exit_code = process.wait(timeout=INSTALLER_TIMEOUT_SECONDS)
                except subprocess.TimeoutExpired:
                    # Stop only this fixture and its loader child before cleanup.
                    subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"], capture_output=True, check=True)
                    self.fail("Installer did not exit after Cancel on its prerequisite failure page")
            installer_log = log.read_text(encoding="utf-8-sig")
            self.assertEqual(exit_code, PREREQUISITE_FAILURE_EXIT_CODE, installer_log)
            self.assertIn("PrepareToInstall failed: Python setup failed", installer_log)
            marker_result = stage / "install/releases/test/runtime/junction-result.txt"
            self.assertTrue(marker_result.is_file(), installer_log)
            self.assertEqual(
                marker_result.read_text().strip(),
                "junction accessible",
            )
