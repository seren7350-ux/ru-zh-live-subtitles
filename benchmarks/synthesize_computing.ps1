# Local, explicitly synthetic input only. Windows PowerShell 5.1 with a Russian SAPI voice.
param(
    [Parameter(Mandatory=$true)][string]$OutputDirectory,
    [string]$Voice = "Microsoft Irina Desktop",
    [int]$Rate = 0
)
$ErrorActionPreference = "Stop"
Add-Type -AssemblyName System.Speech
$root = [System.IO.Path]::GetFullPath($OutputDirectory)
[void][System.IO.Directory]::CreateDirectory($root)
$synth = [System.Speech.Synthesis.SpeechSynthesizer]::new()
try {
    $synth.SelectVoice($Voice)
    if ($synth.Voice.Culture.TwoLetterISOLanguageName -ne "ru") {
        throw "A Russian SAPI voice is required."
    }
    $synth.Rate = $Rate
    $format = [System.Speech.AudioFormat.SpeechAudioFormatInfo]::new(16000,
        [System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen,
        [System.Speech.AudioFormat.AudioChannel]::Mono)
    $rows = Import-Csv -LiteralPath (Join-Path $PSScriptRoot "computing/speech.tsv") -Encoding UTF8 -Delimiter "$([char]9)"
    foreach ($row in $rows) {
        if ($row.id -notmatch "^[a-z]+-[0-9]+$") { throw "Invalid recording id." }
        $path = Join-Path $root ($row.id + ".wav")
        if (Test-Path -LiteralPath $path) { throw "Output exists at $path" }
        $synth.SetOutputToWaveFile($path, $format)
        $synth.Speak($row.ru)
        $synth.SetOutputToNull()
    }
    Write-Output ("Synthesized {0} clips with {1} at rate {2}" -f $rows.Count,$synth.Voice.Name,$Rate)
} finally {
    $synth.Dispose()
}
