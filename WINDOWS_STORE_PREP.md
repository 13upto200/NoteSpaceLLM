# Windows Store Preparation — NoteSpaceLLM

Stand: 2026-12-19

## Dateien

| Datei | Zweck |
|---|---|
| `store_package.json` | Führende Angaben: Name, Herausgeber, Version, Kurzbeschreibung und Suchbegriffe in sechs Sprachen |
| `store_package/NoteSpaceLLM/` | `AppxManifest.xml` und Kacheln für das MSIX-Paket |
| `releases/windowsstore/store_settings.json` | Paketname, Paketfamilie und Zielplattform |
| `releases/windowsstore/screenshots/` | Vier Bildschirmfotos der App (1920x1080) |
| `releases/windowsstore/BUILD.md` | Anleitung: EXE, MSIX und WACK |
| `STORE_LISTING.md` | Beschreibungstexte in sechs Sprachen |
| `PRIVACY_POLICY.md`, `SUPPORT.md` | Datenschutzerklärung und Support |
| `THIRD_PARTY_LICENSES.txt` | Direkte Abhängigkeiten; die Lizenztexte aller mitgelieferten Pakete sammelt der Bau |
| `scripts/check_store_readiness.py` | Vergleicht alle Angaben miteinander |
| `scripts/build_msix.py` | Baut das unsignierte MSIX-Paket |

## Belegt

- EXE gebaut und ohne installiertes Python in einem leeren Benutzerprofil gestartet (2026-12-19, Windows 11).
- MSIX mit `makeappx` 10.0.28000 gepackt; das Werkzeug prüft dabei Manifest und Bilddateien.
- Herausgebername `Geiger` und Paketfamilie `…_9jp3kxz2tnb3w` stimmen mit den bereits im Store
  veröffentlichten Apps desselben Kontos überein.

## Offen vor einer Einreichung

- **WACK:** Es gab noch keinen Lauf des Windows App Certification Kit. Er braucht Administratorrechte.
- **Installation:** Das MSIX-Paket wurde gepackt, aber noch nicht installiert.
- **Version:** `pyproject.toml` und die App melden `1.0.0`, das Store-Paket `1.1.0.0`. Vor der
  Einreichung angleichen.
- **Screenshots:** Sie zeigen die App ohne angeschlossenes Modell, also ohne Chatantwort und Bericht.
- **Sprachen:** Die Oberfläche ist überwiegend deutsch, deshalb nennt das Manifest nur `de-DE`. Kommen
  weitere Oberflächensprachen dazu, gehören sie in `Resources` und in `store_settings.json`.
- **Texte:** Spanisch, Chinesisch, Japanisch und Russisch hat noch niemand mit dieser Muttersprache gelesen.

Es wurde nichts beim Store eingereicht oder veröffentlicht.

## Store-Konto

- **Publisher ID:** `CN=52596601-BAB4-4F3F-B182-E8F3F273B202`
- **Publisher Display Name:** `Geiger`
- **Identity Name:** `Geiger.NoteSpaceLLM`
- **Package Family Name:** `Geiger.NoteSpaceLLM_9jp3kxz2tnb3w`

## Capabilities

- `runFullTrust` — die App ist ein klassisches Desktopprogramm (PySide6) und braucht Zugriff auf
  Dateien des Benutzers, den lokalen ChromaDB-Index und das Netzwerk.

## Prüfung

```bash
python scripts/check_store_readiness.py
```
