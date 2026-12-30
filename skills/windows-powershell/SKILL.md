---
name: windows-powershell
description: Reliable Windows PowerShell 5.1 command patterns avoiding bash-only syntax when using run_command.
---

# Windows PowerShell 5.1 Guide

1. Do **not** use bash operators or POSIX utilities (`&&`, `||`, `rm -rf`, `grep`, `head -n`, `tail -n`). Use `;` and check `$LASTEXITCODE` or `$?`.
2. Common equivalents:
   - Search text: `Select-String -Path "file" -Pattern "regex"`
   - Top/tail lines: `Get-Content "file" -TotalCount 30` / `Get-Content "file" -Tail 30`
   - Delete file: `Remove-Item "path" -Force`
   - Check exists: `Test-Path "path"`
   - Process/hardware: `Get-Process`, `Get-CimInstance Win32_VideoController`
3. Quote paths with spaces cleanly and keep command output concise (`Select-Object -First 20` or `Format-Table -AutoSize`).
