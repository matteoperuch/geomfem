@echo off
rem Avvia l'interfaccia grafica con un doppio clic (Windows).
rem La prima volta crea l'ambiente .venv e installa i pacchetti: servono alcuni
rem minuti e circa 1 GB di spazio. Si puo' trascinare un file STEP sull'icona.
rem Un .bat funziona anche dove PowerShell blocca gli script .ps1.

rem %~dp0 e' la cartella di questo file: cosi' funziona da qualunque posizione.
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo Creo l'ambiente Python...
    py -3.13 -m venv .venv || goto errore
)

rem Installa solo se manca qualcosa, per avviarsi subito le volte successive.
".venv\Scripts\python.exe" -c "import PySide6, OCP" >nul 2>&1
if errorlevel 1 (
    echo Installo i pacchetti, attendi...
    ".venv\Scripts\python.exe" -m pip install -e ".[gui]" || goto errore
)

rem pythonw non apre la finestra del terminale; %* passa l'eventuale file.
start "" ".venv\Scripts\pythonw.exe" -m femsimp.gui %*
exit /b 0

:errore
echo.
echo Avvio non riuscito: leggi il messaggio qui sopra. Serve Python 3.13 (python.org).
pause
exit /b 1
