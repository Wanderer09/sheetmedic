# Dot-source in the terminal used for this project.
$sheetMedicStorage = Join-Path $PSScriptRoot '.scratch'
$sheetMedicTemp = Join-Path $sheetMedicStorage 'temp'
[void][IO.Directory]::CreateDirectory($sheetMedicTemp)
$env:TEMP = $sheetMedicTemp
$env:TMP = $sheetMedicTemp
$env:TMPDIR = $sheetMedicTemp
$env:SHEETMEDIC_SCRATCH_PATH = $sheetMedicStorage
$env:SHEETMEDIC_MODEL = 'gpt-6.1-sol'
$env:PIP_CACHE_DIR = Join-Path $sheetMedicStorage 'cache/pip'
$env:npm_config_cache = Join-Path $sheetMedicStorage 'cache/npm'
$env:PLAYWRIGHT_BROWSERS_PATH = Join-Path $sheetMedicStorage 'cache/playwright'
