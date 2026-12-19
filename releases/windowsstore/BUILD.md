# Windows-Paket bauen

Alle Befehle laufen im Projektordner.

## 1. EXE

```bat
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt pyinstaller
set NSLLM_PYTHON=%cd%\.venv\Scripts\python.exe
build_exe.bat
```

Ergebnis ist `dist\NoteSpaceLLM.exe`. Die Datei läuft ohne installiertes Python. Das Skript startet
sie am Ende mit `--check`: Dabei lädt sie jede mitgelieferte Komponente einmal und legt einen
Probeeintrag in einer ChromaDB im Arbeitsspeicher an. Schlägt etwas fehl, endet der Bau mit einem Fehler.

Mit `build_exe.bat --folder` entsteht statt der Einzeldatei der Ordner `dist\NoteSpaceLLM\`. Er startet
schneller, weil nichts entpackt wird (gemessen: 9 bis 17 statt 25 bis 44 Sekunden bis zum Ende von
`--check`). Das MSIX-Paket braucht diesen Ordner.

Neben der EXE liegt `THIRD_PARTY_LICENSES_FULL.txt` mit den Lizenztexten aller Pakete der
Bauumgebung. Deshalb gehört in die virtuelle Umgebung nur, was die App braucht.

PyMuPDF kommt nie in die EXE, auch wenn es installiert ist. Tesseract, LibreOffice und Ollama sind
eigene Programme und gehören nicht zum Paket.

## 2. Store-Angaben prüfen

```bat
python scripts\check_store_readiness.py
```

Das Skript vergleicht Manifest, `store_package.json`, Kacheln, Texte und Screenshots. Es ersetzt
keine Zertifizierung.

## 3. MSIX

```bat
build_exe.bat --folder
python scripts\build_msix.py
```

Dafür wird `makeappx.exe` aus dem Windows SDK gebraucht; ein anderer Ort lässt sich mit `--makeappx`
angeben. Das Paket bleibt unsigniert, weil der Microsoft Store es selbst signiert.

## 4. Windows App Certification Kit (WACK)

In einer Eingabeaufforderung mit Administratorrechten:

```bat
"C:\Program Files (x86)\Windows Kits\10\App Certification Kit\appcert.exe" test -appxpackagepath "%cd%\dist\NoteSpaceLLM-1.1.0-x64.msix" -reportoutputpath "%cd%\build\wack.xml"
```

Ob ein Lauf bestanden wurde, steht in `WINDOWS_STORE_PREP.md`.
