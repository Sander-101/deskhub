# Writes one version's section of CHANGELOG.md (without its heading) to -Out.
# Exits 1 and writes nothing when the version has no section or the section is empty.
#
#   pwsh companion/release/notes.ps1 -Version 0.1.0 -Out notes.md
param(
    [Parameter(Mandatory)][string]$Version,
    [Parameter(Mandatory)][string]$Out,
    [string]$Changelog = (Join-Path (Split-Path (Split-Path $PSScriptRoot -Parent) -Parent) "CHANGELOG.md")
)

if (-not (Test-Path $Changelog)) { Write-Host "No $Changelog"; exit 1 }
$heading = '^##\s+\[?v?' + [regex]::Escape($Version) + '\]?(\s|$)'
$section = @()
$inside = $false
foreach ($line in Get-Content -Encoding utf8 $Changelog) {
    if ($line -match '^##\s') {
        if ($inside) { break }
        $inside = $line -match $heading
        continue
    }
    if ($inside) { $section += $line }
}
$text = ($section -join "`n").Trim()
if (-not $text) { Write-Host "CHANGELOG.md has no notes for $Version"; exit 1 }
Set-Content -Encoding utf8 -Path $Out -Value $text
Write-Host "Notes for $Version from CHANGELOG.md"
exit 0   # a script that just ends leaves $LASTEXITCODE unset, and the Release workflow tests it
