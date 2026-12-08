@echo off
REM ===================================================================
REM  Lanceur du bot d'achat seul - appele par la tache planifiee.
REM
REM  Le bot s'arrete de lui-meme le vendredi a l'heure fixee dans
REM  xau_achat_seul.FERMETURE_VENDREDI, apres avoir solde ses
REM  positions. Il n'y a donc rien a couper : une seule tache, le
REM  lundi, suffit pour la semaine.
REM
REM  --garder empeche de solder si le bot est interrompu en semaine :
REM  les positions restent ouvertes et sont reprises au relancement.
REM  La fermeture du vendredi soir l'ignore.
REM ===================================================================

cd /d "%~dp0"

if not exist "%SCALPINGBOT_LOGS%" set SCALPINGBOT_LOGS=%~dp0logs
if not exist "%SCALPINGBOT_LOGS%" mkdir "%SCALPINGBOT_LOGS%"

echo [%date% %time%] Demarrage du bot >> "%SCALPINGBOT_LOGS%\lancements.log"

python xau_achat_seul.py --tp 0.30 --garder
set CODE=%ERRORLEVEL%

echo [%date% %time%] Arret, code %CODE% >> "%SCALPINGBOT_LOGS%\lancements.log"
exit /b %CODE%
