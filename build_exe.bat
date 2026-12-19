@echo off
setlocal
cd /d "%~dp0"
chcp 65001 >nul
set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8

rem Builds dist\NoteSpaceLLM.exe, which runs without a local Python.
rem   --folder      build dist\NoteSpaceLLM\ instead of one file. It starts faster,
rem                 because nothing is unpacked; the Store package uses it.
rem   --no-pause    do not wait for a key after an error
rem   NSLLM_PYTHON  optional: interpreter to build with, best from a clean
rem                 virtual environment with requirements.txt and pyinstaller

set "MODE=--onefile"
set "APP_DIR=dist"
set "NO_PAUSE="
for %%A in (%*) do (
    if /i "%%~A"=="--folder" set "MODE=--onedir"
    if /i "%%~A"=="--folder" set "APP_DIR=dist\NoteSpaceLLM"
    if /i "%%~A"=="--no-pause" set "NO_PAUSE=1"
)

if defined NSLLM_PYTHON (
    set PYTHON_CMD="%NSLLM_PYTHON%"
    goto :python_found
)
set "PYTHON_CMD=python"
python --version >nul 2>&1
if not errorlevel 1 goto :python_found
set "PYTHON_CMD=py -3"
py -3 --version >nul 2>&1
if not errorlevel 1 goto :python_found
echo [FEHLER] Python wurde nicht gefunden. Bitte Python 3.10+ installieren.
goto :failed

:python_found
%PYTHON_CMD% -c "import PyInstaller" >nul 2>&1
if errorlevel 1 (
    echo [FEHLER] PyInstaller ist nicht installiert.
    echo Bitte ausführen: %PYTHON_CMD% -m pip install pyinstaller
    goto :failed
)

echo [INFO] Prüfe die Abhängigkeiten...
%PYTHON_CMD% main.py --check
if errorlevel 1 (
    echo [FEHLER] Abhängigkeiten fehlen: %PYTHON_CMD% -m pip install -r requirements.txt
    goto :failed
)

echo [INFO] Bereinige alte Build-Artefakte...
powershell -NoProfile -Command "Get-ChildItem -LiteralPath 'build','dist' -ErrorAction SilentlyContinue | Remove-Item -Recurse -Force"

echo [INFO] Sammle Lizenztexte...
%PYTHON_CMD% scripts\collect_licenses.py build\THIRD_PARTY_LICENSES_FULL.txt
if errorlevel 1 goto :failed

rem chromadb and keyring load parts of themselves by name; PyInstaller cannot see those imports.
rem PyMuPDF is optional and not covered by THIRD_PARTY_LICENSES, so it never goes into the build.
echo [INFO] Baue %APP_DIR%\NoteSpaceLLM.exe...
%PYTHON_CMD% -m PyInstaller ^
  --noconfirm ^
  --clean ^
  %MODE% ^
  --windowed ^
  --name NoteSpaceLLM ^
  --specpath build ^
  --icon "%cd%\NoteSpaceLLM.ico" ^
  --add-data "%cd%\NoteSpaceLLM.ico;." ^
  --add-data "%cd%\LICENSE;." ^
  --add-data "%cd%\NOTICE;." ^
  --add-data "%cd%\THIRD_PARTY_LICENSES.txt;." ^
  --add-data "%cd%\build\THIRD_PARTY_LICENSES_FULL.txt;." ^
  --collect-submodules chromadb ^
  --collect-data chromadb ^
  --hidden-import chromadb_rust_bindings ^
  --hidden-import keyring.backends.Windows ^
  --exclude-module pymupdf ^
  --exclude-module fitz ^
  --exclude-module onnxruntime ^
  --exclude-module pytest ^
  --exclude-module tkinter ^
  main.py
if errorlevel 1 (
    echo [FEHLER] PyInstaller-Build fehlgeschlagen.
    goto :failed
)

echo [INFO] Prüfe die fertige EXE...
start "" /wait "%APP_DIR%\NoteSpaceLLM.exe" --check
if errorlevel 1 (
    echo [FEHLER] Die EXE ist unvollständig: %APP_DIR%\NoteSpaceLLM.exe --check meldet einen Fehler.
    goto :failed
)

copy /Y "build\THIRD_PARTY_LICENSES_FULL.txt" "%APP_DIR%\" >nul
if "%MODE%"=="--onefile" copy /Y "dist\NoteSpaceLLM.exe" "NoteSpaceLLM.exe" >nul

echo.
echo [OK] Build fertig und geprüft: %APP_DIR%\NoteSpaceLLM.exe
echo [HINWEIS] Die EXE braucht kein installiertes Python. Ollama bleibt ein eigenes Programm.
exit /b 0

:failed
if not defined NO_PAUSE pause
exit /b 1
