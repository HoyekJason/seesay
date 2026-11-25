# Spoken questions for the speech-to-text evaluation, made with the Windows text-to-speech voices
# (synthetic voices: clean speech, so the word error rate is a best case, not a real voice).
#
#   powershell -ExecutionPolicy Bypass -File eval\make_voice_clips.ps1
#
# Writes eval/voice/<lang>/<name>.wav (16 kHz mono) and <name>.txt (the words said).
# English uses every installed en-* voice. French needs a French voice in Windows
# (Settings > Time & language > Speech > Add voices > Français); without one, French is skipped.

$ErrorActionPreference = "Stop"
Add-Type -AssemblyName System.Speech
$root = Join-Path $PSScriptRoot "voice"

$questions = @{
  "en" = @(
    "What is in front of me?",
    "What was written on the wall earlier?",
    "Is there a door in front of me?",
    "What did the sign say before?",
    "What does the screen say right now?",
    "What was on the door I passed?"
  )
  "fr" = @(
    "Qu'est-ce qu'il y a devant moi ?",
    "Qu'est-ce qui était écrit sur le mur tout à l'heure ?",
    "Est-ce qu'il y a une porte devant moi ?",
    "Que disait le panneau avant ?",
    "Qu'est-ce qui est écrit sur l'écran ?",
    "Qu'y avait-il sur la porte que j'ai passée ?"
  )
}

$synth = New-Object System.Speech.Synthesis.SpeechSynthesizer
$format = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(16000,
  [System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen, [System.Speech.AudioFormat.AudioChannel]::Mono)

foreach ($lang in $questions.Keys) {
  $voices = $synth.GetInstalledVoices() | Where-Object { $_.Enabled -and $_.VoiceInfo.Culture.Name -like "$lang-*" }
  if (-not $voices) { Write-Host "no $lang voice installed: $lang clips skipped"; continue }
  $dir = Join-Path $root $lang
  New-Item -ItemType Directory -Force $dir | Out-Null
  foreach ($voice in $voices) {
    $tag = ($voice.VoiceInfo.Name -split " ")[1].ToLower()
    $synth.SelectVoice($voice.VoiceInfo.Name)
    $i = 0
    foreach ($text in $questions[$lang]) {
      $i++
      $name = "{0}_{1:D2}" -f $tag, $i
      $synth.SetOutputToWaveFile((Join-Path $dir "$name.wav"), $format)
      $synth.Speak($text)
      $synth.SetOutputToNull()
      [System.IO.File]::WriteAllText((Join-Path $dir "$name.txt"), $text, (New-Object System.Text.UTF8Encoding $false))
    }
    Write-Host "$lang : $($questions[$lang].Count) clips with $($voice.VoiceInfo.Name)"
  }
}
