param(
    [string]$Symbol = "ETHUSDC",
    [string]$Interval = "15m",
    [string]$Profile = "config\profiles\ethusdc_state_v2_selected.json",
    [string]$Root = "C:\Users\66673\Documents\CRYPTO\Darwin2",
    [string]$Python = "C:\Users\66673\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe",
    [string]$State = "",
    [string]$Events = "",
    [string]$Report = "",
    [string]$LogPath = "",
    [int]$MaxClosedBars = 0,
    [int]$MaxSeconds = 0
)

$ErrorActionPreference = "Stop"

function Write-Log {
    param([string]$Message)
    $ts = [DateTimeOffset]::UtcNow.ToString("o")
    $line = "$ts $Message"
    Add-Content -LiteralPath $script:LogPath -Value $line -Encoding UTF8
    Write-Output $line
}

function Load-SeenOpenTimes {
    param([string]$Path)
    $seen = [System.Collections.Generic.HashSet[Int64]]::new()
    if (Test-Path -LiteralPath $Path) {
        Get-Content -LiteralPath $Path | ForEach-Object {
            if ($_ -and $_.Trim()) {
                try {
                    $row = $_ | ConvertFrom-Json
                    [void]$seen.Add([Int64]$row.open_time)
                } catch {
                }
            }
        }
    }
    return ,$seen
}

function Receive-WebSocketText {
    param([System.Net.WebSockets.ClientWebSocket]$Socket)
    $buffer = New-Object byte[] 65536
    $stream = [System.IO.MemoryStream]::new()
    do {
        $segment = [System.ArraySegment[byte]]::new($buffer)
        $result = $Socket.ReceiveAsync($segment, [Threading.CancellationToken]::None).GetAwaiter().GetResult()
        if ($result.MessageType -eq [System.Net.WebSockets.WebSocketMessageType]::Close) {
            throw "websocket closed by remote"
        }
        if ($result.Count -gt 0) {
            $stream.Write($buffer, 0, $result.Count)
        }
    } while (-not $result.EndOfMessage)
    return [Text.Encoding]::UTF8.GetString($stream.ToArray())
}

function Get-JsonStringField {
    param([string]$Text, [string]$Name)
    $pattern = '"' + [Regex]::Escape($Name) + '"\s*:\s*"([^"]*)"'
    $match = [Regex]::Match($Text, $pattern)
    if (-not $match.Success) {
        throw "missing json string field: $Name"
    }
    return $match.Groups[1].Value
}

function Get-JsonNumberField {
    param([string]$Text, [string]$Name)
    $pattern = '"' + [Regex]::Escape($Name) + '"\s*:\s*([0-9]+(?:\.[0-9]+)?)'
    $match = [Regex]::Match($Text, $pattern)
    if (-not $match.Success) {
        throw "missing json number field: $Name"
    }
    return $match.Groups[1].Value
}

function Get-ClosedKlineBar {
    param([string]$Text)
    $closed = [Regex]::Match($Text, '"x"\s*:\s*(true|false)')
    if (-not $closed.Success -or $closed.Groups[1].Value -ne "true") {
        return $null
    }
    return [ordered]@{
        open_time = [Int64](Get-JsonNumberField -Text $Text -Name "t")
        open = [double](Get-JsonStringField -Text $Text -Name "o")
        high = [double](Get-JsonStringField -Text $Text -Name "h")
        low = [double](Get-JsonStringField -Text $Text -Name "l")
        close = [double](Get-JsonStringField -Text $Text -Name "c")
        volume = [double](Get-JsonStringField -Text $Text -Name "v")
        close_time = [Int64](Get-JsonNumberField -Text $Text -Name "T")
    }
}

$Symbol = $Symbol.ToUpperInvariant()
$streamName = "$($Symbol.ToLowerInvariant())@kline_$Interval"
$uri = [Uri]"wss://stream.binance.com:9443/ws/$streamName"
$paperDir = Join-Path $Root "data\paper\$Symbol"
$cacheDir = Join-Path $Root "data\cache\$Symbol"
if (-not $LogPath) {
    $LogPath = Join-Path $paperDir "paper_ws.log"
}
$script:LogPath = $LogPath
$barsPath = Join-Path $cacheDir "$Interval.jsonl"
$tickScript = Join-Path $Root "scripts\paper_trade_tick.py"
if (-not $State) {
    $State = Join-Path $paperDir "paper_state.json"
}
if (-not $Events) {
    $Events = Join-Path $paperDir "paper_events.jsonl"
}
if (-not $Report) {
    $Report = Join-Path $paperDir "latest_paper_tick.json"
}

New-Item -ItemType Directory -Force -Path $paperDir | Out-Null
New-Item -ItemType Directory -Force -Path $cacheDir | Out-Null

$seen = Load-SeenOpenTimes -Path $barsPath
$started = [DateTimeOffset]::UtcNow
$closedSeen = 0
Write-Log "starting ws paper trader symbol=$Symbol interval=$Interval stream=$streamName seen_bars=$($seen.Count)"

while ($true) {
    if ($MaxSeconds -gt 0 -and ([DateTimeOffset]::UtcNow - $started).TotalSeconds -ge $MaxSeconds) {
        Write-Log "max seconds reached; exiting"
        exit 0
    }
    $socket = [System.Net.WebSockets.ClientWebSocket]::new()
    try {
        Write-Log "connecting $uri"
        $socket.ConnectAsync($uri, [Threading.CancellationToken]::None).GetAwaiter().GetResult()
        Write-Log "connected"
        while ($socket.State -eq [System.Net.WebSockets.WebSocketState]::Open) {
            if ($MaxSeconds -gt 0 -and ([DateTimeOffset]::UtcNow - $started).TotalSeconds -ge $MaxSeconds) {
                Write-Log "max seconds reached; exiting"
                exit 0
            }
            $text = Receive-WebSocketText -Socket $socket
            $bar = Get-ClosedKlineBar -Text $text
            if ($null -eq $bar) {
                continue
            }
            $openTime = [Int64]$bar.open_time
            if (-not $seen.Add($openTime)) {
                Write-Log "duplicate closed kline ignored open_time=$openTime"
                continue
            }
            Add-Content -LiteralPath $barsPath -Value ($bar | ConvertTo-Json -Compress) -Encoding UTF8
            Write-Log "closed kline appended open_time=$openTime close=$($bar.close)"
            $tickOutput = & $Python $tickScript --profile $Profile --bars-file $barsPath --skip-fetch --state $State --events $Events --report $Report 2>&1
            $tickExit = $LASTEXITCODE
            Write-Log "paper tick exit=$tickExit output=$($tickOutput -join ' ')"
            $closedSeen += 1
            if ($MaxClosedBars -gt 0 -and $closedSeen -ge $MaxClosedBars) {
                Write-Log "max closed bars reached; exiting"
                exit 0
            }
        }
    } catch {
        Write-Log "ws error: $($_.Exception.Message)"
        Start-Sleep -Seconds 10
    } finally {
        $socket.Dispose()
    }
}
