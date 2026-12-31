$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot

if (Test-Path 'build') { Remove-Item -Recurse -Force 'build' }
if (Test-Path 'dist') { Remove-Item -Recurse -Force 'dist' }

pyinstaller --clean --noconfirm Chaoxing-QuizKit.spec

$exePath = Join-Path $PSScriptRoot 'dist\Chaoxing-QuizKit.exe'
if (Test-Path $exePath) {
    $sizeMB = [math]::Round((Get-Item $exePath).Length / 1MB, 2)
    $hash = (Get-FileHash -Path $exePath -Algorithm SHA256).Hash.ToLower()
    $sumsPath = Join-Path $PSScriptRoot 'dist\SHA256SUMS.txt'
    [System.IO.File]::WriteAllText($sumsPath, "$hash  Chaoxing-QuizKit.exe`n", [System.Text.UTF8Encoding]::new($false))
    Write-Host "Build succeeded: $exePath ($sizeMB MB)" -ForegroundColor Green
    Write-Host "SHA256: $hash (saved to $sumsPath)" -ForegroundColor Cyan
} else {
    throw "Build failed: $exePath not found"
}
