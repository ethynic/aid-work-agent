# The sender runs in a fresh script scope. Only process-wide native types and DPI survive.
$ErrorActionPreference = 'Stop'
[Console]::InputEncoding = [Text.UTF8Encoding]::new($false)
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
$driver = Join-Path $PSScriptRoot 'message-send.ps1'

function Invoke-SendRequest([string]$Line, [int]$Id) {
    $request = ConvertFrom-Json -InputObject $Line
    if ($request.id -ne $Id) { throw 'Invalid request sequence' }
    $named = @{}
    foreach ($param in $request.params.PSObject.Properties) {
        $named[$param.Name] = $param.Value
    }
    # Capture output until Invoke-DriverMain has released the per-request mutex.
    $reply = & $driver @named
    if ($reply -isnot [string] -or -not $reply.StartsWith('DRIVER_JSON:')) { throw 'Invalid driver response' }
    [Console]::Out.WriteLine("$Id $reply")
}

$id = 0
while ($null -ne ($line = [Console]::In.ReadLine())) {
    try {
        $id++
        Invoke-SendRequest $line $id
    } catch {
        # Never print a parameter binding error, which can include private input.
        exit 1
    } finally {
        $line = $null
        $Error.Clear()
    }
}
