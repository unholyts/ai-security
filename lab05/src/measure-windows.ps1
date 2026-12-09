param(
    [string]$BaseUrl = 'http://127.0.0.1:1235',
    [string]$Model = 'qwen2.5-0.5b-instruct',
    [string]$Lms = 'lms',
    [string]$LlamaServer,
    [string]$Weights,
    [ValidateSet('max', 'off')][string]$Gpu = 'max',
    [string]$Out = 'results/resource-run'
)

$ErrorActionPreference = 'Stop'
$Api = $BaseUrl.TrimEnd('/')
$Trial = 'lab05-local-qwen'
$Dir = New-Item -ItemType Directory -Force -Path $Out
$Encoding = [System.Text.UTF8Encoding]::new($false)
$Standalone = [bool]$LlamaServer

function Write-JsonFile($Name, $Value) {
    $json = ConvertTo-Json -InputObject $Value -Depth 20
    [IO.File]::WriteAllText((Join-Path $Dir.FullName $Name), $json + [Environment]::NewLine, $Encoding)
}

if ($Api -notmatch '^http://(?:localhost|127\.0\.0\.1):\d+$') {
    throw 'Для ресурсного опыта используйте адрес loopback на этом ПК.'
}
$Port = ([uri]$Api).Port
if ($Standalone) {
    $Executable = (Resolve-Path -LiteralPath $LlamaServer).Path
    $File = Get-Item -LiteralPath $Weights
    $weightHash = (Get-FileHash -LiteralPath $File.FullName -Algorithm SHA256).Hash
    if ($weightHash -ne '74a4da8c9fdbcd15bd1f6d01d621410d31c6fc00986f5eb687824e7b93d7a9db') {
        throw 'Для автономного опыта ожидается официальный Qwen2.5-0.5B-Instruct Q4_K_M.'
    }
    if (Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue) {
        throw 'Для отдельного llama-server укажите свободный порт, например 1236.'
    }
    $ModelInfo = @{modelKey = $Model; displayName = 'Qwen2.5 0.5B Instruct'; paramsString = '0.5B';
                   sizeBytes = $File.Length; format = 'gguf'; quantization = @{name = 'Q4_K_M'}; sha256 = $weightHash.ToLowerInvariant()}
    $Runtime = (& $Executable --version 2>&1 | ForEach-Object {"$_"}) -join ' '
} else {
    $Installed = @((& $Lms ls --llm --json | ConvertFrom-Json) | Where-Object modelKey -EQ $Model)
    if ($Installed.Count -ne 1 -or $Installed[0].deviceIdentifier) {
        throw 'Для ресурсного опыта нужна одна модель на этом ПК. Проверьте lms ls --llm --json.'
    }
    $Before = @((& $Lms ps --json | ConvertFrom-Json) | Where-Object { $_ -and ($_.identifier -eq $Trial -or $_.modelKey -eq $Model) })
    if ($Before.Count) { throw "Сначала завершите имеющийся экземпляр модели $Model." }
    $ModelInfo = $Installed[0] | Select-Object modelKey, displayName, paramsString, sizeBytes, format, quantization
    $Runtime = 'Bionic / llama.cpp'
}

$Os = Get-CimInstance Win32_OperatingSystem
$Cpu = Get-CimInstance Win32_Processor | Select-Object Name, NumberOfCores, NumberOfLogicalProcessors
$Video = @(Get-CimInstance Win32_VideoController | Select-Object Name, DriverVersion, AdapterRAM)
$Listen = @(Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue | Select-Object -ExpandProperty LocalAddress -Unique)
$Hardware = [ordered]@{
    os = $Os.Caption; build = $Os.BuildNumber; cpu = $Cpu; adapters = $Video
    visible_ram_gib = [math]::Round($Os.TotalVisibleMemorySize / 1MB, 3)
    local_system_disk_free_gib = [math]::Round(([IO.DriveInfo]::new($env:SystemDrive)).AvailableFreeSpace / 1GB, 3)
    api_listen_addresses = $Listen
    model = $ModelInfo; runtime = $Runtime; standalone = $Standalone
    gpu_offload_flag = $Gpu; context_length = 4096; requested_parallelism = 1; temporary_instance = $Trial
}
Write-JsonFile 'hardware.json' $Hardware
$Samples = [Collections.Generic.List[object]]::new()

function Sample($Phase) {
    $memory = Get-CimInstance Win32_OperatingSystem
    $processor = Get-CimInstance Win32_PerfFormattedData_PerfOS_Processor -Filter "Name='_Total'"
    $engines = @(Get-CimInstance Win32_PerfFormattedData_GPUPerformanceCounters_GPUEngine -ErrorAction SilentlyContinue)
    $adapterMemory = @(Get-CimInstance Win32_PerfFormattedData_GPUPerformanceCounters_GPUAdapterMemory -ErrorAction SilentlyContinue)
    # GPU Engine instances are per process. Aggregate matching engines before taking the busiest one.
    $engineLoad = @($engines | Where-Object Name -Match '^pid_\d+_' | Group-Object -Property {
        $_.Name -replace '^pid_\d+_', ''
    } | ForEach-Object { [math]::Min(100, ($_.Group | Measure-Object UtilizationPercentage -Sum).Sum) })
    $Sample = [pscustomobject][ordered]@{
        phase = $Phase; utc = [DateTimeOffset]::UtcNow.ToString('o')
        cpu_percent = $processor.PercentProcessorTime
        ram_used_gib = [math]::Round(($memory.TotalVisibleMemorySize - $memory.FreePhysicalMemory) / 1MB, 3)
        gpu_busiest_engine_percent = if ($engineLoad.Count) { ($engineLoad | Measure-Object -Maximum).Maximum }
        vram_dedicated_gib = if ($adapterMemory.Count) {
            [math]::Round((($adapterMemory | Measure-Object DedicatedUsage -Sum).Sum / 1GB), 3)
        }
        gpu_shared_gib = if ($adapterMemory.Count) {
            [math]::Round((($adapterMemory | Measure-Object SharedUsage -Sum).Sum / 1GB), 3)
        }
    }
    $Samples.Add($Sample)
}

function IdleSamples($Phase) {
    for ($i = 0; $i -lt 6; $i++) {
        Sample $Phase
        Start-Sleep -Milliseconds 500
    }
}

$Created = $false
$Server = $null
$Http = [Net.Http.HttpClient]::new()
$Http.Timeout = [TimeSpan]::FromSeconds(90)
if ($env:LLM_API_KEY) {
    $Http.DefaultRequestHeaders.Authorization = [Net.Http.Headers.AuthenticationHeaderValue]::new('Bearer', $env:LLM_API_KEY)
}
$Runs = [Collections.Generic.List[object]]::new()
try {
    IdleSamples 'before'
    $started = [DateTimeOffset]::UtcNow
    if ($Standalone) {
        $layers = if ($Gpu -eq 'max') { '99' } else { '0' }
        $Launch = @{
            FilePath = $Executable; PassThru = $true; WindowStyle = 'Hidden'
            ArgumentList = @('--host','127.0.0.1','--port',"$Port",'-m',('"' + $File.FullName + '"'),
                             '-c','4096','-np','1','-ngl',$layers,'--alias',$Trial,'--no-webui')
            RedirectStandardOutput = Join-Path $Dir.FullName 'server.stdout.log'
            RedirectStandardError = Join-Path $Dir.FullName 'server.stderr.log'
        }
        $Server = Start-Process @Launch
        $deadline = $started.AddSeconds(50)
        $healthy = $false
        while ([DateTimeOffset]::UtcNow -lt $deadline -and -not $Server.HasExited) {
            try {
                $healthy = (Invoke-RestMethod -Uri "$Api/health" -TimeoutSec 2).status -eq 'ok'
            } catch {
                Start-Sleep -Milliseconds 400
            }
            if ($healthy) { break }
        }
        if (-not $healthy) { throw 'Локальный llama-server не сообщил о готовности.' }
        $instance = @{modelKey = $Model; identifier = $Trial; contextLength = 4096; engine = 'llama.cpp'; parallel = 1}
        $Hardware.api_listen_addresses = @(Get-NetTCPConnection -LocalPort $Port -State Listen | Select-Object -ExpandProperty LocalAddress -Unique)
        Write-JsonFile 'hardware.json' $Hardware
    } else {
        & $Lms load $Model --gpu $Gpu --context-length 4096 --parallel 1 --identifier $Trial --ttl 900 --yes
        if ($LASTEXITCODE -ne 0) { throw 'lms load завершился с ошибкой.' }
        $Created = $true
        $state = @((& $Lms ps --json | ConvertFrom-Json) | Where-Object identifier -EQ $Trial)
        if ($state.Count -ne 1 -or $state[0].deviceIdentifier) { throw 'Экземпляр не подтверждён как локальный.' }
        $instance = $state[0] | Select-Object modelKey, identifier, contextLength, engine, parallel, quantization
    }
    Write-JsonFile 'load.json' ([ordered]@{
        cli_seconds = ([DateTimeOffset]::UtcNow - $started).TotalSeconds
        instance = $instance
    })
    IdleSamples 'loaded'
    $Prompt = 'Заполни таблицу из 180 строк. В каждой последовательно пиши номер от 1 до 180 и слово «резерв». Начни сразу со строки 1, сохраняй нумерацию и не сокращай таблицу.'
    if ($Standalone) {
        $Path = '/v1/chat/completions'
        $Payload = @{model=$Trial; messages=@(@{role='user';content=$Prompt}); max_tokens=680; temperature=0.1; stream=$false}
    } else {
        $Path = '/api/v1/chat'
        $Payload = @{model=$Trial; input=$Prompt; max_output_tokens=680; temperature=0.1; stream=$false; store=$false}
    }
    $Data = $Payload | ConvertTo-Json -Depth 8 -Compress
    for ($trialNumber = 1; $trialNumber -le 3; $trialNumber++) {
        $Body = [Net.Http.StringContent]::new($Data, $Encoding, 'application/json')
        $started = [DateTimeOffset]::UtcNow
        $Task = $Http.PostAsync("$Api$Path", $Body)
        while (-not $Task.IsCompleted) {
            $sampleStart = [DateTimeOffset]::UtcNow
            Sample 'generation'
            if ($Task.IsCompleted -and $Samples[-1].phase -eq 'generation') {
                # The last sample may straddle completion. Keep it with a separate phase label.
                $Samples[-1].phase = 'generation_edge'
            }
            if (([DateTimeOffset]::UtcNow - $sampleStart).TotalMilliseconds -lt 500 -and -not $Task.IsCompleted) {
                $null = $Task.Wait(500)
            }
        }
        $Reply = $Task.GetAwaiter().GetResult()
        try {
            $Raw = $Reply.Content.ReadAsStringAsync().GetAwaiter().GetResult()
            if (-not $Reply.IsSuccessStatusCode) { throw "HTTP $([int]$Reply.StatusCode): $Raw" }
            $Runs.Add([ordered]@{
                trial = $trialNumber; started_utc = $started.ToString('o')
                observed_elapsed_seconds = ([DateTimeOffset]::UtcNow - $started).TotalSeconds
                response = $Raw | ConvertFrom-Json
            })
        } finally {
            $Reply.Dispose()
            $Body.Dispose()
        }
    }
    Write-JsonFile 'generation.json' @{endpoint = $Path; request = $Payload; trials = @($Runs.ToArray())}
} finally {
    $Samples | Export-Csv -LiteralPath (Join-Path $Dir.FullName 'resources.csv') -NoTypeInformation -Encoding utf8BOM
    if ($Created) { & $Lms unload $Trial }
    if ($Server -and -not $Server.HasExited) { Stop-Process -InputObject $Server }
    $Http.Dispose()
}

$stats = foreach ($phase in @('before', 'loaded', 'generation')) {
    $group = @($Samples | Where-Object phase -EQ $phase)
    if (-not $group.Count) { throw "Для фазы $phase не получены замеры." }
    $row = [ordered]@{phase = $phase; samples = $group.Count}
    foreach ($metric in @('cpu_percent','ram_used_gib','gpu_busiest_engine_percent','vram_dedicated_gib','gpu_shared_gib')) {
        $values = @($group | ForEach-Object { $_.$metric } | Where-Object { $null -ne $_ })
        $row[$metric] = if ($values.Count) {
            $computed = $values | Measure-Object -Average -Maximum
            @{mean = [math]::Round($computed.Average, 3); max = [math]::Round($computed.Maximum, 3); count = $values.Count}
        }
    }
    $row
}
Write-JsonFile 'summary.json' @($stats)
$stats | ForEach-Object { [pscustomobject]$_ } | Format-Table phase,samples
