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
  Many older rips come as `.bin`/`.cue`, `.mdf`/`.mds`, `.img`, `.ccd` or `.nrg`
  instead -- those are refused outright rather than half-working, so convert
  the disc image to `.iso` first (free tools such as ImgBurn can do this,
  pick "Write image file to disc image" and choose ISO as the output) and
  add the result here.
- Japanese locale is for 32-bit games only.
- The exe is unsigned, so SmartScreen may warn.

## Building

GitHub Actions builds a `JPGameBox.zip` on each push to `main`. Download it from the
run's **Artifacts**, unzip it, and run `JPGameBox.exe` from inside that folder --
it needs the `_internal` folder next to it, so don't move the exe out on its own.
A `.sha256` file is built alongside it; see below for what it's for.

## Antivirus or Windows deleting files

Two different files in this project can get flagged, for two different honest
reasons:

**Locale Emulator** (`LEProc.exe`, `LoaderDll.dll`, `LocaleEmulator.dll` in a
game library's `Tools` folder) works by injecting a loader DLL into the game's
process to change what locale it sees. That is a real, well-known false
positive: it's the same mechanism a lot of actual malware uses, so antivirus
heuristics key on the behavior, not on what it's actually for. If a game won't
start and `Tools\LocaleEmulator` is missing files, check your antivirus's
quarantine/history first -- they were very likely removed right after being
downloaded and extracted, not before.

**`JPGameBox.exe` itself** can also get flagged, mainly because it's an
unsigned executable built by PyInstaller, and unsigned PyInstaller output in
general gets caught by generic heuristics more than most software (malware
authors use the same tool). This build already does what's actually within
reach to reduce that:
- It's built with PyInstaller's `--onedir` mode, not `--onefile`. A onefile
  exe re-extracts itself into a temp folder on every launch, which looks a
  lot like a dropper; a plain folder with the exe and its libraries doesn't.
- It carries a version resource (publisher, description, product name) so
  it isn't just an anonymous blob.
- Each build ships a `.sha256` checksum so you can confirm exactly which
  file you have, which is also what you'd attach to a false-positive report.

None of that makes an unsigned third-party exe "trusted" -- there isn't a
trick that does. If an antivirus you use keeps removing it:
- Add the library folder (or wherever you keep `JPGameBox.exe`) as an
  exclusion in your antivirus settings, the same way you would for any
  other trusted but unsigned tool.
- Report it as a false positive to the vendor. For Windows Defender/
  Microsoft Security, use https://www.microsoft.com/en-us/wdsi/filesubmission
  and attach the file plus its SHA256 from the `.sha256` file -- this is
  also how actual legitimate small open-source tools get themselves
  recognized over time.
- The permanent fix is code-signing the exe with a real certificate (or a
  free signing service some projects use for open source, such as
  SignPath.io). That isn't set up here yet; it's the only thing that
  reliably stops SmartScreen/AV friction for an unsigned binary, everything
  above just reduces how often it happens.
