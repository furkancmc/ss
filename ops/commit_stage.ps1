# Hydrogen (agy) tarafından birebir izinle çalıştırılır. İçerik ops/next_commit.json'dan okunur:
#   {"paths": ["data/step4b_citations", ...], "message_file": "C:\\...\\msg.txt"}
# Mesaj `git commit -F` ile dosyadan okunur (tırnak/özel karakter sorunu olmaz).
Set-Location 'C:\Users\furka\Desktop\ss'
$ErrorActionPreference = 'Continue'
$c = Get-Content 'ops\next_commit.json' -Raw -Encoding UTF8 | ConvertFrom-Json

foreach ($p in $c.paths) { git add -- $p 2>$null }

git diff --cached --quiet
if ($LASTEXITCODE -eq 0) { Write-Output 'NOTHING_TO_COMMIT'; exit 0 }

git commit -q -F $c.message_file 2>$null
if ($LASTEXITCODE -ne 0) { Write-Output 'COMMIT_FAILED'; exit 1 }

git push -q origin main 2>$null
if ($LASTEXITCODE -ne 0) { Write-Output 'PUSH_FAILED'; exit 1 }

git log -1 --format='COMMITTED %h %s'
