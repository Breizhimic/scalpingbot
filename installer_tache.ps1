# =====================================================================
#  Installe la tache planifiee qui demarre le bot chaque lundi.
#
#      powershell -ExecutionPolicy Bypass -File installer_tache.ps1
#
#  Une seule tache suffit pour la semaine : le bot se solde et s'arrete
#  de lui-meme le vendredi soir (xau_achat_seul.FERMETURE_VENDREDI).
#
#  La tache est enregistree pour l'utilisateur courant et ne demande pas
#  de droits administrateur. Elle ne se declenche que si la session est
#  ouverte - MetaTrader a besoin d'un bureau pour tourner.
#
#  Pour la retirer :
#      Unregister-ScheduledTask -TaskName "ScalpingBot XAUUSD" -Confirm:$false
# =====================================================================

$ErrorActionPreference = "Stop"

$nom     = "ScalpingBot XAUUSD"
$dossier = Split-Path -Parent $MyInvocation.MyCommand.Path
$lanceur = Join-Path $dossier "lancer_bot.bat"
$heure   = "00:05"          # lundi, heure locale

if (-not (Test-Path $lanceur)) {
    throw "lancer_bot.bat introuvable dans $dossier"
}

Write-Host "  Dossier du projet : $dossier"
Write-Host "  Lanceur           : $lanceur"
Write-Host "  Declenchement     : chaque lundi a $heure"
Write-Host ""

$action = New-ScheduledTaskAction -Execute $lanceur -WorkingDirectory $dossier

$declencheur = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Monday -At $heure

# La machine doit rester eveillee : une mise en veille couperait le bot
# au milieu de la semaine, en laissant le carnet ouvert sans surveillance.
# ExecutionTimeLimit a zero = illimite, le bot decide lui-meme de sa fin.
$reglages = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -StartWhenAvailable `
    -RestartCount 3 `
    -RestartInterval (New-TimeSpan -Minutes 5) `
    -ExecutionTimeLimit (New-TimeSpan -Seconds 0) `
    -MultipleInstances IgnoreNew

# Sous le compte courant, uniquement session ouverte : MetaTrader ne
# fonctionne pas dans une session detachee.
$principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive

if (Get-ScheduledTask -TaskName $nom -ErrorAction SilentlyContinue) {
    Write-Host "  Tache existante, remplacement..."
    Unregister-ScheduledTask -TaskName $nom -Confirm:$false
}

Register-ScheduledTask -TaskName $nom `
    -Action $action `
    -Trigger $declencheur `
    -Settings $reglages `
    -Principal $principal `
    -Description "Bot XAUUSD achat seul. Demarre le lundi, se solde et s'arrete le vendredi soir." | Out-Null

Write-Host "  Tache '$nom' installee."
Write-Host ""
Write-Host "  Verifier      : Get-ScheduledTask -TaskName '$nom'"
Write-Host "  Lancer a la main : Start-ScheduledTask -TaskName '$nom'"
Write-Host "  Retirer       : Unregister-ScheduledTask -TaskName '$nom' -Confirm:`$false"
Write-Host ""
Write-Host "  ATTENTION - trois conditions pour que ca marche sans toi :"
Write-Host "    1. La session Windows doit rester ouverte (MetaTrader a"
Write-Host "       besoin d'un bureau)."
Write-Host "    2. La mise en veille doit etre desactivee, sinon le bot"
Write-Host "       est coupe en pleine semaine avec le carnet ouvert."
Write-Host "    3. Le mot de passe du compte doit etre enregistre dans"
Write-Host "       MetaTrader, sinon il s'ouvre sur l'ecran de connexion."
