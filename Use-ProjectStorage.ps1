# Dot-source in the terminal used for this project.
$sheetMedicStorage = Join-Path $PSScriptRoot '.scratch'
$env:SHEETMEDIC_SCRATCH_PATH = $sheetMedicStorage
$env:PIP_CACHE_DIR = Join-Path $sheetMedicStorage 'cache/pip'
$env:npm_config_cache = Join-Path $sheetMedicStorage 'cache/npm'
$env:PLAYWRIGHT_BROWSERS_PATH = Join-Path $sheetMedicStorage 'cache/playwright'
