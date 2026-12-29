# Kori Release Check

A small, offline, standard-library Python CLI for Godot developers who want a reproducible first-line release gate. It checks a **trusted** Godot 4 project in a temporary working copy, and inspects an Android APK without installing or extracting it.

## Quick start

Requirements: Python 3.10+, and Godot 4 for the scene smoke test. The APK structure check needs no Android SDK. To prove an APK signature, install the Android SDK build tools and give the path to `apksigner`.

```sh
python releasecheck.py project examples/minimal --godot godot --frames 30
python releasecheck.py apk path/to/game.apk --abi arm64-v8a
python releasecheck.py apk path/to/game.apk --abi arm64-v8a --require-signature --apksigner /path/to/apksigner
python -m unittest discover -s tests -v
```

On Windows, specify the Godot console executable and Android SDK `apksigner.bat` or executable available on your system; use quoted absolute paths. Windows smoke execution has not yet been independently tested. The tool accepts repeatable `--abi` flags and resource limits (`--timeout`, `--max-copy-bytes`, `--max-expanded-bytes`).

### What it checks

- Godot: existence of project.godot, bounded temporary copy, headless editor import, startup for a fixed number of frames, Godot error diagnostics even when the process exits zero.
- APK: ZIP readability, safe entry names, duplicates, expanded size limit, CRC integrity, non-empty manifest and DEX, Godot native libraries and required ABIs.
- Optional: Android SDK's independent APK signature verification (a ZIP check alone is not signature verification).

Each run prints a JSON report with a stable schema version, named checks, failed checks and final status. Exit code 0 indicates the chosen checks passed; 1 indicates a validation failure; 2 indicates invalid CLI usage. Retain these reports as CI artifacts. A default APK report explicitly says `signature: not_checked`.

### Limits and safety

- The tool does not install APKs, upload files, require an account, call any AI model, or make network requests.
- **Use with trusted source projects only.** A fresh directory and reduced environment are not OS-level sandboxing: Godot runs project code, which can access resources available to the process. Do not run untrusted projects without an independent sandbox. Subprocess timeouts do not guarantee termination of any detached descendants.
- Before a project test, export settings, common secret files, build packages, Git metadata and engine caches are excluded. Projects requiring excluded files or symlinks may fail the isolated test. The original project directory is not intentionally written by the tool. Project code itself can have side effects.
- The APK check is a structural check, not a binary Android manifest or DEX parser, not malware detection, not an installability claim, not a Google Play policy check. A passing signature does not establish publisher identity. Confirm certificate identity separately.
- Headless startup does not test visuals, touch, frame rate, all features, or retention. Real Android devices remain necessary. Output may include paths and project diagnostics; review before posting publicly.

### Verification

The acceptance suite includes synthetic ZIP fixtures (not installable APKs), a real demo Godot project, a genuine parse error and a genuine runtime error. On Linux, Python 3.12 and Godot 4.8, 14/14 tests passed on 2026-12-29. APK signature verification and Windows/physical Android remain unverified in this draft.

### Contributions

Report reproducible bugs using only non-confidential fixtures. Include the tool and Godot versions, command, expected behavior and redacted JSON. New checks should have a failing fixture before the implementation. Released under the MIT license.
