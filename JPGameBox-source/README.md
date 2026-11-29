# JP Game Box

Installs older Japanese Windows games into one folder each, plays them with Locale
Emulator, and removes them by deleting that folder. For Windows 10/11.

## Use it

1. Pick a library folder on first start (English characters only).
2. Drag an `.iso`, `.zip` or game folder onto the window.
3. Pick the file that starts the game, if asked.
4. Double-click to play. **Uninstall** deletes the game's folder.

Each game lives in `Games\<name>`: its files, optional disc copy and settings.

Disc games with an `.msi` installer are unpacked with Windows' administrative
install (`msiexec /a`), which copies the files without registering the program.
ZIPs and folders with a ready-to-run game are copied.

## Limits

- Games are **not sandboxed**. They have the same access as any program you run.
  Only run games you trust, and scan downloads first.
- Other kinds of installers are refused.
- A game that needs registry entries from its normal installer may not run.
- Saves a game writes outside its folder (Documents, AppData, registry) are not
  removed by Uninstall.
- Only `.iso` disc images. Multi-disc and copy-protected games may not work.
- Japanese locale is for 32-bit games only.
- The exe is unsigned, so SmartScreen may warn.

## Building

GitHub Actions builds `JPGameBox.exe` on each push to `main`. Download it from the
run's **Artifacts**.
