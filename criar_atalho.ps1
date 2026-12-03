# Cria o atalho "Dublador" na Area de Trabalho (abre a interface sem janela preta).
$pasta = Split-Path -Parent $MyInvocation.MyCommand.Path
$ws = New-Object -ComObject WScript.Shell
$lnk = $ws.CreateShortcut([IO.Path]::Combine([Environment]::GetFolderPath("Desktop"), "Dublador.lnk"))
$lnk.TargetPath = Join-Path $pasta "venv\Scripts\pythonw.exe"
$lnk.Arguments = '"' + (Join-Path $pasta "dublador_gui.pyw") + '"'
$lnk.WorkingDirectory = $pasta
$lnk.Description = "Dublar videos para portugues do Brasil"
$lnk.Save()
Write-Host "Atalho criado na Area de Trabalho."
