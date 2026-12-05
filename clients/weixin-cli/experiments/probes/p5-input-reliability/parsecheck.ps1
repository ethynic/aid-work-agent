# Parse-check every .ps1 next to this file without executing it (PowerShell rule section 5).
param([string[]]$Names)
$ErrorActionPreference = 'Stop'
$dir = Split-Path -Parent $MyInvocation.MyCommand.Path
$bad = 0
foreach ($file in @(Get-ChildItem -LiteralPath $dir -Filter *.ps1 | Where-Object { -not $Names -or $Names -contains $_.Name })) {
    $errs = $null
    $null = [System.Management.Automation.Language.Parser]::ParseFile($file.FullName, [ref]$null, [ref]$errs)
    if ($errs -and $errs.Count -gt 0) {
        $bad++
        foreach ($e in @($errs | Select-Object -First 5)) { Write-Output ('{0} L{1}: {2}' -f $file.Name, $e.Extent.StartLineNumber, $e.Message) }
    } else { Write-Output ('PARSE_OK {0}' -f $file.Name) }
}
if ($bad -gt 0) { exit 1 }
