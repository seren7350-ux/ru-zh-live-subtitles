# Sample the Windows processes for one replay. Pass its isolated user log directory.
param(
    [Parameter(Mandatory)][string]$LogDirectory,
    [Parameter(Mandatory)][string]$GuiOutput,
    [ValidateRange(1, 60)][int]$IntervalSeconds = 30,
    [ValidateRange(1, 180)][int]$TimeoutMinutes = 45
)
$ErrorActionPreference = 'Stop'
$deadline = (Get-Date).AddMinutes($TimeoutMinutes)
$report = Join-Path $GuiOutput 'report.json'
$outputFile = Join-Path $GuiOutput 'process-memory.jsonl'
if (Test-Path -LiteralPath $outputFile) { throw "Memory samples already exist at $outputFile" }
while ((Get-Date) -lt $deadline) {
    if (Test-Path -LiteralPath $report) { return }
    $workerLogs = @(Get-ChildItem -LiteralPath $LogDirectory -Filter 'worker-*.log' -File -ErrorAction SilentlyContinue)
    if ($workerLogs.Count -gt 1) { throw 'Use an isolated log directory for a single replay' }
    if ($workerLogs.Count -eq 1) {
        $header = Get-Content -LiteralPath $workerLogs[0].FullName -TotalCount 2
        $match = [regex]::Match(($header -join "`n"), 'Worker started; pid=(\d+); parent_pid=(\d+)')
        if ($match.Success) {
            $workerId = [int]$match.Groups[1].Value
            $roles = @{gui=[int]$match.Groups[2].Value; worker=$workerId}
            $mt = Get-CimInstance Win32_Process -Filter "Name='llama-server.exe' AND ParentProcessId=$workerId"
            if ($mt) { $roles.mt = $mt.ProcessId }
            $row = [ordered]@{utc=[DateTime]::UtcNow.ToString('o')}
            foreach ($role in $roles.Keys) {
                $process = Get-Process -Id $roles[$role] -ErrorAction SilentlyContinue
                if ($process) {
                    $row[$role + '_private_mib'] = [math]::Round($process.PrivateMemorySize64 / 1MB, 2)
                    $row[$role + '_rss_mib'] = [math]::Round($process.WorkingSet64 / 1MB, 2)
                    $row[$role + '_handles'] = $process.HandleCount
                    $row[$role + '_cpu_seconds'] = [math]::Round($process.TotalProcessorTime.TotalSeconds, 3)
                }
            }
            $row | ConvertTo-Json -Compress | Add-Content -LiteralPath $outputFile -Encoding utf8
            Start-Sleep -Seconds $IntervalSeconds
            continue
        }
    }
    Start-Sleep -Seconds 3
}
throw 'Timed out waiting for the GUI replay report'
