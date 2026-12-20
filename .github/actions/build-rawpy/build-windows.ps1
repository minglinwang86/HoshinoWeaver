$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true

$vswhere = Join-Path ${env:ProgramFiles(x86)} 'Microsoft Visual Studio/Installer/vswhere.exe'
$vs = & $vswhere -latest -products '*' -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath
if (-not $vs) { throw 'MSVC x64 build tools are required' }
$vcvars = Join-Path $vs 'VC/Auxiliary/Build/vcvars64.bat'
cmd.exe /d /c ('call "{0}" >nul && set' -f $vcvars) | ForEach-Object {
    if ($_ -match '^([^=]+)=(.*)$') {
        [Environment]::SetEnvironmentVariable($Matches[1], $Matches[2], 'Process')
    }
}

$vcpkg = Join-Path $env:RUNNER_TEMP 'hnw-rawpy-vcpkg'
git clone --depth 1 --branch 2026.07.29 https://github.com/microsoft/vcpkg.git $vcpkg
if ((git -C $vcpkg rev-parse HEAD) -ne 'c76c06644034521fb761a39f8f52d8e87d1103d5') {
    throw 'Unexpected vcpkg revision'
}
& (Join-Path $vcpkg 'bootstrap-vcpkg.bat') -disableMetrics
$env:VCPKG_ROOT = $vcpkg
$env:VCPKG_TARGET_TRIPLET = 'x64-windows-static'
& (Join-Path $vcpkg 'vcpkg.exe') install zlib 'libjpeg-turbo[jpeg8]' lcms "--triplet=$env:VCPKG_TARGET_TRIPLET"
$env:CMAKE_PREFIX_PATH = Join-Path $vcpkg "installed/$env:VCPKG_TARGET_TRIPLET"
$env:CMAKE_TOOLCHAIN_FILE = Join-Path $vcpkg 'scripts/buildsystems/vcpkg.cmake'
$env:HNW_RAWPY_LICENSE_DIR = (New-Item -ItemType Directory (Join-Path $vcpkg 'licenses')).FullName
foreach ($port in 'zlib', 'libjpeg-turbo', 'lcms') {
    Copy-Item -LiteralPath (Join-Path $env:CMAKE_PREFIX_PATH "share/$port/copyright") `
        -Destination (Join-Path $env:HNW_RAWPY_LICENSE_DIR "LICENSE.$port")
}
python (Join-Path $env:GITHUB_ACTION_PATH 'build.py')
