# Build dist\hallflame\hallflame.exe (folder build: fast startup) and dist\hallflame-windows.zip
$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)
uv run python scripts/make_icon.py
uv run pyinstaller --noconfirm --clean --windowed --name hallflame `
  --icon assets/hallflame.ico `
  --add-data "assets;assets" `
  --paths src `
  --collect-data uiautomation `
  --collect-submodules comtypes `
  --collect-data _sounddevice_data `
  --hidden-import hallflame.overlay.setup `
  packaging/launcher.py
Compress-Archive -Force -Path dist/hallflame -DestinationPath dist/hallflame-windows.zip
Write-Host "Built dist/hallflame/hallflame.exe and dist/hallflame-windows.zip"
