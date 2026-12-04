# 重新打包 梅花易数.exe（PyInstaller onefile / 无控制台 / 复用原图标）
# 用法：powershell -ExecutionPolicy Bypass -File build.ps1
param(
    [string]$Python = "python",
    [string]$OutDir = "$PSScriptRoot\..\dist"
)

$ErrorActionPreference = "Stop"
Push-Location $PSScriptRoot
try {
    & $Python -m pip install --disable-pip-version-check -q -r requirements.txt
    & $Python -m PyInstaller --noconfirm --clean --onefile --windowed `
        --name 梅花易数 `
        --icon "$PSScriptRoot\app.ico" `
        --distpath $OutDir `
        --workpath "$PSScriptRoot\..\_work\pyi-build" `
        --specpath "$PSScriptRoot\..\_work\pyi-spec" `
        --noupx `
        meihuayishu.py
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller 失败，退出码 $LASTEXITCODE" }
    Write-Host "构建完成：$OutDir\梅花易数.exe"
}
finally {
    Pop-Location
}
