# JP Game Box

Runs older Japanese Windows games inside a Sandboxie-Plus sandbox, with Locale
Emulator providing the Japanese locale. For Windows 10/11.

## Get the exe from GitHub Actions

1. Create a new repository on github.com.
2. Unzip this project and upload **its contents** to the repository, including the
   `.github` folder. The file must end up at `.github/workflows/build.yml`, and
   the branch must be `main` or `master`.
3. Open the **Actions** tab and wait for "Build Windows exe" to show a green check.
   If it didn't start, select it and click **Run workflow**.
4. Open the finished run and download the **JPGameBox** artifact (a ZIP holding
   `JPGameBox.exe`).

Optional: push a tag such as `v1.0` to publish the exe on the Releases page.

## Use it

1. **1. Set up**: creates the library, installs Sandboxie-Plus if needed,
   downloads Locale Emulator and creates the `JPGameBox` sandbox. Restart if asked.
2. Add a game:
   - **Add ZIP**: extracts with Shift-JIS file names.
   - **Add folder**: copies an already extracted game (also for RAR/7z/disc files
     you unpacked yourself).
   - **Run installer**, then **Add installed game** once it finishes.
3. Double-click a game to play.
4. **Back up saves** now and then.

## Limits

- 64-bit games run sandboxed but **without** Japanese locale (Locale Emulator is
  32-bit only; Locale Remulator is not automated).
- Only `.exe` installers are supported, not `.msi` or disc images.
- AES-encrypted ZIPs, RAR and 7z must be extracted with another tool.
- Some games and old disc protection will not run in a sandbox or on modern
  Windows at all.
- The sandbox keeps changes contained. With these settings it does **not** stop a
  program from reading your files or using the network. Only run games you trust.
- Saves live in the library's `Sandbox` folder. Don't delete the sandbox contents
  without a backup.
- Removing a game from the list keeps its files.
- The exe is unsigned, so SmartScreen may warn and Smart App Control may block it.

## Restoring a backup

Close all games, then extract the backup ZIP from `SaveBackups` into the
library's `Sandbox` folder, overwriting files.
