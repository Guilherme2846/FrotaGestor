# Nodek Fleet | inicializador autoinstalavel para Windows 10/11
# Instala Python apenas se necessario; a dependencia cryptography fica isolada nesta pasta.
# Nao altera nem remove a pasta dados/ nem o arquivo github_backup.local.json.
param(
    [ValidateSet('iniciar','demonstracao','instalar')]
    [string]$Modo = 'iniciar',
    [switch]$SemAtalho
)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$Pasta = Split-Path -Parent $MyInvocation.MyCommand.Path
$Venv = Join-Path $Pasta '.gsys_venv'
if (-not (Test-Path -LiteralPath $Venv) -and (Test-Path -LiteralPath (Join-Path $Pasta '.frotagestor_venv\Scripts\python.exe'))) {
    $Venv = Join-Path $Pasta '.frotagestor_venv'
}
$VenvPython = Join-Path $Venv 'Scripts\python.exe'
$MarcaPython = 'FG_PYTHON_OK_8011'
$Dependencias = Join-Path $Pasta 'requirements-backup.txt'
$LinhaCrypto = (Get-Content -Raw -LiteralPath $Dependencias).Trim()
if ($LinhaCrypto -notmatch '^cryptography==([0-9]+\.[0-9]+\.[0-9]+)$') { throw 'Arquivo de dependencias invalido.' }
$VersaoCrypto = $Matches[1]
$MarcaDependencia = 'FG_CRYPTO_OK_8011'
$VersaoGerenciada = '3.13.17'
$PastaPythonGerenciado = Join-Path $env:LOCALAPPDATA 'Programs\Gsys\Python313'
$Anterior = Join-Path $env:LOCALAPPDATA 'Programs\FrotaGestor\Python313'
if (Test-Path -LiteralPath (Join-Path $Anterior 'python.exe')) { $PastaPythonGerenciado = $Anterior }
$ExePythonGerenciado = Join-Path $PastaPythonGerenciado 'python.exe'

function Mensagem([string]$Texto) {
    Write-Host ("[Nodek Fleet] " + $Texto) -ForegroundColor Cyan
}
function Testar-Python([string]$Executavel, [string[]]$Prefixo = @()) {
    if ([string]::IsNullOrWhiteSpace($Executavel)) { return $false }
    try {
        $Codigo = "import sys, platform; assert sys.version_info >= (3,10) and sys.version_info < (3,15) and platform.python_implementation() == 'CPython'; print('$MarcaPython')"
        $Resposta = & $Executavel @Prefixo '-c' $Codigo 2>$null
        return ($LASTEXITCODE -eq 0 -and $Resposta -contains $MarcaPython)
    } catch { return $false }
}
function Testar-Dependencia([string]$Executavel, [string[]]$Prefixo = @()) {
    try {
        $Codigo = "import sqlite3, cryptography; from cryptography.hazmat.primitives.ciphers.aead import AESGCM; assert cryptography.__version__ == '$VersaoCrypto'; print('$MarcaDependencia')"
        $Resposta = & $Executavel @Prefixo '-c' $Codigo 2>$null
        return ($LASTEXITCODE -eq 0 -and $Resposta -contains $MarcaDependencia)
    } catch { return $false }
}
function Adicionar-Candidato([System.Collections.ArrayList]$Lista, [string]$Executavel, [string[]]$Prefixo = @()) {
    if (Testar-Python $Executavel $Prefixo) {
        [void]$Lista.Add(@{ Exe = $Executavel; Args = $Prefixo })
    }
}
function Encontrar-Python {
    $Lista = New-Object System.Collections.ArrayList
    if (Test-Path -LiteralPath $ExePythonGerenciado) {
        Adicionar-Candidato $Lista $ExePythonGerenciado
    }
    # Prioriza o Python instalado no PC para nao instalar outra copia sem necessidade.
    Adicionar-Candidato $Lista 'py' @('-3')
    Adicionar-Candidato $Lista 'python'
    Adicionar-Candidato $Lista 'python3'
    foreach ($Base in @((Join-Path $env:LOCALAPPDATA 'Programs\Python'),$env:ProgramFiles)) {
        if (-not (Test-Path -LiteralPath $Base)) { continue }
        $Pastas = Get-ChildItem -LiteralPath $Base -Directory -ErrorAction SilentlyContinue |
            Where-Object { $_.Name -match '^Python3(1[0-4]|0)$' }
        foreach ($Diretorio in $Pastas) {
            $Possivel = Join-Path $Diretorio.FullName 'python.exe'
            if (Test-Path -LiteralPath $Possivel) { Adicionar-Candidato $Lista $Possivel }
        }
    }
    if ($Lista.Count -gt 0) { return $Lista[0] }
    return $null
}
function Instalar-PythonOficial {
    Mensagem 'Python compatível não encontrado. Preparando instalacao oficial...'
    $Url = "https://www.python.org/ftp/python/$VersaoGerenciada/python-$VersaoGerenciada-amd64.exe"
    # SHA-256 publicado na pagina oficial da versao 3.13.17 (arquivo Windows x64).
    $HashEsperado = '5da012101ba2e17113a9a1cd901e9ce1441086f2b7ecb5de06ec94163899a190'
    if (-not [Environment]::Is64BitOperatingSystem) {
        throw 'Este instalador automatico requer Windows 64 bits (x64).'
    }
    $ArquivoInstalador = Join-Path ([IO.Path]::GetTempPath()) "Nodek Fleet-Python-$VersaoGerenciada-amd64.exe"
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    if (Test-Path -LiteralPath $ArquivoInstalador) {
        $HashAtual = (Get-FileHash -LiteralPath $ArquivoInstalador -Algorithm SHA256).Hash
        if ($HashAtual -ine $HashEsperado) { Remove-Item -LiteralPath $ArquivoInstalador -Force }
    }
    if (-not (Test-Path -LiteralPath $ArquivoInstalador)) {
        Mensagem 'Baixando Python diretamente de python.org (requer internet)...'
        Invoke-WebRequest -Uri $Url -OutFile $ArquivoInstalador -UseBasicParsing -TimeoutSec 180
    }
    $HashAtual = (Get-FileHash -LiteralPath $ArquivoInstalador -Algorithm SHA256).Hash
    if ($HashAtual -ine $HashEsperado) {
        Remove-Item -LiteralPath $ArquivoInstalador -Force -ErrorAction SilentlyContinue
        throw 'O arquivo baixado nao corresponde ao SHA-256 oficial. Instalacao cancelada.'
    }
    $Assinatura = Get-AuthenticodeSignature -LiteralPath $ArquivoInstalador
    if ($Assinatura.Status -ne 'Valid' -or -not $Assinatura.SignerCertificate -or
        $Assinatura.SignerCertificate.Subject -notmatch 'Python Software Foundation') {
        throw 'Nao foi possivel validar a assinatura digital da Python Software Foundation.'
    }
    Mensagem 'Instalando Python apenas para este usuario; sem alterar o PATH global...'
    New-Item -ItemType Directory -Path $PastaPythonGerenciado -Force | Out-Null
    $Argumentos = @('/quiet', 'InstallAllUsers=0', 'PrependPath=0', 'Include_launcher=0',
                    'Include_pip=1', 'Include_test=0', 'Include_doc=0', 'Include_tcltk=0',
                    "TargetDir=`"$PastaPythonGerenciado`"")
    $Processo = Start-Process -FilePath $ArquivoInstalador -ArgumentList $Argumentos -PassThru -Wait
    if ($Processo.ExitCode -ne 0 -or -not (Testar-Python $ExePythonGerenciado)) {
        throw "Python nao foi instalado corretamente (codigo $($Processo.ExitCode)). Se o PC for corporativo, consulte o suporte de TI."
    }
    return @{ Exe = $ExePythonGerenciado; Args = @() }
}
function Criar-Ambiente([hashtable]$Interpretador) {
    if (-not (Testar-Python $VenvPython)) {
        Mensagem 'Preparando ambiente exclusivo do Nodek Fleet...'
        $Origem = $Interpretador.Exe
        $Prefixo = [string[]]$Interpretador.Args
        & $Origem @Prefixo '-m' 'venv' $Venv
        if ($LASTEXITCODE -ne 0 -or -not (Testar-Python $VenvPython)) {
            throw 'Falha ao preparar o ambiente Python. Confira as permissoes da pasta.'
        }
    }
    if (-not (Testar-Dependencia $VenvPython)) {
        Mensagem 'Instalando biblioteca de criptografia (somente dentro da pasta Nodek Fleet)...'
        & $VenvPython '-m' 'pip' 'install' '--disable-pip-version-check' '--no-input' '--only-binary=:all:' '--retries' '2' '--timeout' '35' '--requirement' $Dependencias
        if ($LASTEXITCODE -ne 0) {
            throw 'Nao foi possivel instalar a criptografia. Confirme a internet e tente novamente.'
        }
    }
    if (-not (Testar-Dependencia $VenvPython)) {
        throw 'A biblioteca de criptografia nao passou na verificacao final.'
    }
}
function Criar-Atalho {
    try {
        $Desktop = [Environment]::GetFolderPath('Desktop')
        if ([string]::IsNullOrWhiteSpace($Desktop) -or -not (Test-Path -LiteralPath $Desktop)) { return }
        $Atalho = Join-Path $Desktop 'Nodek Fleet.lnk'
        if (Test-Path -LiteralPath $Atalho) { return }
        $Shell = New-Object -ComObject WScript.Shell
        $Link = $Shell.CreateShortcut($Atalho)
        $Link.TargetPath = Join-Path $Pasta 'Abrir_Nodek_Fleet.cmd'
        $Link.WorkingDirectory = $Pasta
        $Link.Description = 'Abrir Nodek Fleet local'
        $Link.Save()
        Mensagem 'Atalho Nodek Fleet criado na Area de Trabalho.'
    } catch {
        Write-Host 'Nao foi possivel criar o atalho. Voce pode usar Abrir_Nodek_Fleet.cmd normalmente.'
    }
}
try {
    if (-not (Test-Path -LiteralPath (Join-Path $Pasta 'app.py')) -or
        -not (Test-Path -LiteralPath (Join-Path $Pasta 'github_sync.py'))) {
        throw 'Arquivos do Nodek Fleet ausentes. Extraia o ZIP inteiro na mesma pasta.'
    }
    Write-Host ''
    Mensagem 'Verificando requisitos...'
    if ((Test-Path -LiteralPath $VenvPython) -and
        (Testar-Python $VenvPython) -and (Testar-Dependencia $VenvPython)) {
        Mensagem 'Python e criptografia ja estao prontos. Nada a instalar.'
    } else {
        $Interpretador = Encontrar-Python
        if ($null -eq $Interpretador) {
            $Interpretador = Instalar-PythonOficial
        } else {
            Mensagem 'Python ja encontrado no computador. Reutilizando a instalacao existente.'
        }
        Criar-Ambiente $Interpretador
        Mensagem 'Dependencias configuradas e verificadas.'
    }
    if (-not $SemAtalho) { Criar-Atalho }
    if ($Modo -eq 'instalar') {
        Write-Host ''
        Write-Host 'Instalacao concluida. Abra Abrir_Nodek_Fleet.cmd quando quiser.' -ForegroundColor Green
        exit 0
    }
    Write-Host ''
    Mensagem 'Abrindo Nodek Fleet em http://127.0.0.1:8011 ...'
    Push-Location $Pasta
    try {
        if ($Modo -eq 'demonstracao') {
            & $VenvPython '-u' (Join-Path $Pasta 'app.py') '--demonstracao'
        } else {
            & $VenvPython '-u' (Join-Path $Pasta 'app.py')
        }
        $CodigoSaida = $LASTEXITCODE
    } finally {
        Pop-Location
    }
    if ($CodigoSaida -ne 0) { throw "Nodek Fleet encerrou com codigo $CodigoSaida." }
    exit 0
} catch {
    Write-Host ''
    Write-Host ('ERRO: ' + $_.Exception.Message) -ForegroundColor Red
    Write-Host ''
    Write-Host 'O instalador nao apagou seus dados (pasta dados/).' -ForegroundColor Yellow
    Write-Host 'Confira a internet, a permissao para instalar aplicativos e o guia COMECE_AQUI.txt.'
    exit 1
}
