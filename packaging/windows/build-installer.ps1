$ErrorActionPreference = "Stop"

$installerRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$repo = Resolve-Path (Join-Path $installerRoot "..\..")
$runtime = Join-Path $installerRoot "python-runtime"
$python = Join-Path $runtime "python.exe"
$script = Join-Path $installerRoot "ALumenans.iss"

if (-not (Test-Path -LiteralPath (Join-Path $runtime "pythonw.exe"))) {
    throw "Bundled Python was not found: $runtime. Run: python packaging\windows\fetch-runtime.py"
}

# Inno Setup lives in different places depending on how it was installed:
# the per-user installer puts it under LOCALAPPDATA, choco (CI) under
# Program Files. $env:ISCC overrides everything.
$candidates = @(
    $env:ISCC,
    (Get-Command ISCC.exe -ErrorAction SilentlyContinue | Select-Object -First 1 -ExpandProperty Source),
    (Join-Path ${env:ProgramFiles(x86)} "Inno Setup 6\ISCC.exe"),
    (Join-Path $env:ProgramFiles "Inno Setup 6\ISCC.exe"),
    (Join-Path $env:LOCALAPPDATA "Programs\Inno Setup 6\ISCC.exe")
)
$compiler = $candidates | Where-Object { $_ -and (Test-Path -LiteralPath $_) } | Select-Object -First 1
if (-not $compiler) {
    throw "Inno Setup 6 was not found (set ISCC to the path of ISCC.exe)"
}
Write-Host "Inno Setup: $compiler"

# The packages ship inside the installer: the program itself no longer
# installs anything. uv.lock names the exact version and hash of every one,
# and they are installed by the pip of the very Python that goes to the user,
# so platform markers are evaluated correctly.
$requirements = Join-Path $installerRoot "output\requirements.txt"
New-Item -ItemType Directory -Force -Path (Split-Path -Parent $requirements) | Out-Null
& uv export --quiet --project $repo --python $python --locked --no-emit-project --output-file $requirements
if ($LASTEXITCODE -ne 0) {
    throw "uv could not read the dependencies from uv.lock. If pyproject.toml has changed, run: uv lock"
}

$constraints = Join-Path $repo "packaging\build-constraints.txt"
& $python -m pip install --disable-pip-version-check --no-warn-script-location --require-hashes -r $requirements --build-constraint $constraints
if ($LASTEXITCODE -ne 0) {
    throw "pip could not install the bundled dependencies (exit code $LASTEXITCODE)"
}

# onnxruntime needs the C++ standard library of Microsoft's Visual C++
# runtime. The bundled Python does not contain it, and neither does a Windows
# on which nobody has installed the Visual C++ Redistributable. So the two
# libraries are copied from this machine to the folder of python.exe, which is
# the first place where Windows looks for them. They stay private to the
# program: nothing is installed into the user's Windows.
if (-not [Environment]::Is64BitProcess) {
    throw "Run this script in a 64-bit PowerShell: a 32-bit one is shown the 32-bit libraries in System32"
}
foreach ($name in "msvcp140.dll", "msvcp140_1.dll") {
    $library = Join-Path $env:SystemRoot "System32\$name"
    if (-not (Test-Path -LiteralPath $library)) {
        throw "$library was not found. Install the Microsoft Visual C++ Redistributable (x64) on this machine."
    }
    $signature = Get-AuthenticodeSignature -LiteralPath $library
    if ($signature.Status -ne "Valid" -or $signature.SignerCertificate.Subject -notmatch "O=Microsoft Corporation") {
        throw "$library does not carry a valid signature of Microsoft"
    }
    Copy-Item -LiteralPath $library -Destination $runtime
}

# Check that every required module is in the build, with a real
# import: a missing DLL in onnxruntime only shows up that way.
$env:PYTHONPATH = Join-Path $repo "src"
& $python -c @"
from alumenans.self_test import required_modules
import importlib
for module in required_modules():
    importlib.import_module(module)
print('Bundled runtime: all required modules import')
"@
$smoke = $LASTEXITCODE
Remove-Item Env:PYTHONPATH
if ($smoke -ne 0) {
    throw "The bundled runtime is incomplete (exit code $smoke)"
}

# The license texts of everything that ships, collected from the runtime
# itself, so the list matches the build exactly. The installer puts them
# into {app}\licenses next to LICENSE and THIRD-PARTY-NOTICES.md.
& $python (Join-Path $repo "packaging\third_party_licenses.py") (Join-Path $installerRoot "output\licenses") (Join-Path $runtime "Lib\site-packages")
if ($LASTEXITCODE -ne 0) {
    throw "Could not collect the third-party licenses (exit code $LASTEXITCODE)"
}

& $compiler $script
if ($LASTEXITCODE -ne 0) {
    throw "Inno Setup exited with code $LASTEXITCODE"
}

# The version is defined only in ALumenans.iss: two places inevitably drift apart.
$version = (Select-String -LiteralPath $script -Pattern '#define AppVersion "([^"]+)"').Matches[0].Groups[1].Value
$result = Join-Path $installerRoot "output\ALumenans-Setup-$version.exe"
if (-not (Test-Path -LiteralPath $result)) {
    throw "Installer was not created: $result"
}

Get-Item -LiteralPath $result
