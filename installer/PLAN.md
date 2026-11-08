# NerdCraft Installer: plan and shared spec

The installer is a Windows exe built from Python with PyInstaller, using tkinter. A player picks **Full** or **Potato**. Potato lets them choose which feature groups to keep. The installer downloads the pack from GitHub Releases, installs NeoForge 21.1.250, and sets up their launcher(s).

`layout.html` is the approved visual and wording reference: very dark navy, gold accent, casual wording in the owner's voice. Do not add account or cracked-login warnings.

## Files

| File | Owner | Purpose |
|---|---|---|
| `features.json` | build | Hand-written: feature groups, jar prefixes, packs, config patches, potato options |
| `build_pack.py` | build | Runs on the owner's PC. Reads `.minecraft`, writes `dist/pack.zip` + `dist/manifest.json` |
| `launchers.py` | launchers | Launcher detection, Java lookup/download, NeoForge install, profile/instance writers |
| `core.py` | app | Install logic: fetch manifest, download+verify pack, extract selected files, patches, options, state file |
| `installer.py` | app | tkinter GUI (matches layout.html) + `--cli` mode for testing |
| `build_exe.py` | app | Creates `.venv`, pip installs pyinstaller, builds `dist/NerdCraftInstaller.exe` |

Python 3.11, stdlib only at runtime (pyinstaller is a build-only dependency).

## manifest.json, format 2: modular (written by build_pack.py, read by core.py)

There is no single pack.zip. Everything lives in ONE GitHub release with the fixed tag `pack` on BruBread/NerdCraftSMP:
- **Assets:** every `mods/*.jar` and `resourcepacks/*.zip` is its own asset, named `<sha256[:10]>-<filename with every char outside [A-Za-z0-9._-] replaced by _>`.
- **Bundle:** all other files (config, defaultconfigs, scripts, moonlight-global-datapacks, options.txt) go in one bundle asset `configs-<12 hex>.zip`. The hex is the sha256 of the sorted `path:sha256` lines of its members. Members are stored at their game-dir path.
- **Manifest:** `manifest.json` is overwritten on every publish. The installer reads `https://github.com/BruBread/NerdCraftSMP/releases/download/pack/manifest.json`.
- **Local build** (no `--publish`): writes `dist/objects/<asset>` and `dist/manifest.json` with `"base_url": "objects/"`. A relative base_url resolves against the manifest's own location (URL or folder).

```json
{
  "format": 2,
  "pack_version": "2026.11.08-2",
  "minecraft": "1.21.1",
  "neoforge": "21.1.250",
  "base_url": "https://github.com/BruBread/NerdCraftSMP/releases/download/pack/",
  "bundles": [{"asset": "configs-0123456789ab.zip", "sha256": "<hex>", "size": 4000000}],
  "files": [
    {"path": "mods/particular-1.21.1-NeoForge-1.5.7.jar", "sha256": "<hex>", "size": 1, "feature": "particles",
     "asset": "a1b2c3d4e5-particular-1.21.1-NeoForge-1.5.7.jar", "in": null},
    {"path": "config/foo.toml", "sha256": "<hex>", "size": 1, "feature": null, "asset": null, "in": "configs-0123456789ab.zip"}
  ],
  "features": [
    {"id": "particles", "name": "Particles", "desc": "Extra leaves, dust and effect particles.",
     "contents": "Particular, Subtle Effects", "recommended": false}
  ],
  "patches_when_off": {
    "ocean": [{"file": "config/aeronauticswinds-client.toml", "format": "toml", "set": {"shipWakes": false}}]
  },
  "potato_options": {"renderDistance": "6", "particles": "2"},
  "keep_on_update": ["options.txt", "servers.dat"]
}
```

- `path` is relative to the game directory, using forward slashes.
- `feature: null` means the file is always installed. A file with a feature id is only installed when that feature is kept, or when the mode is Full.
- Exactly one of `asset` / `in` is set.
- `--manifest <url-or-path>` overrides the default manifest URL.
- **Installer download rules:**
  - For each selected file, skip it if the file in the game dir already has the right sha256.
  - Otherwise fetch its asset (or its bundle, once) into the cache (`cache/objects/<asset>`), verify the sha256, then copy or extract it.
  - Reuse cached objects whose hash matches.
  - Download up to 6 at a time, with progress counted in bytes.
- **Manifest format check:** `format` > 2 means "this installer is too old, grab the new one".

## Publishing (build_pack.py --publish)

1. Run all safety checks and build `dist/objects` + `dist/manifest.json`, with `base_url` set to the release URL.
2. If the `pack` release doesn't exist, create it (`gh release create pack --repo BruBread/NerdCraftSMP --title "NerdCraft pack" --notes "Files for the NerdCraft installer. Don't download these by hand."`). The repo needs at least one commit.
3. List the existing assets (`gh release view pack --json assets`) and upload only the missing ones (`gh release upload pack <files...>`, in batches).
4. Upload `manifest.json` last with `--clobber`.
5. `--prune` deletes assets that the new manifest doesn't reference (never `manifest.json`).
6. If `--version` isn't given, it's `YYYY.MM.DD-N`, where N is one more than the published manifest's N for today, or 1.

## nerdanimations cosmetics (0.9.2)

- New key `cosmetics` in `config/nerdanimations.properties` (default `true`).
- When it's false, the client skips the third-person arm pose, recoil kick, reload hand reach, inspect and emotes (no key registered, incoming inspect payloads ignored), the hang legs, and the vanilla model hook.
- Aiming (common side) and the first-person aim offset stay.
- In `features.json`, the `anim` feature gets the patch-when-off `{"file": "config/nerdanimations.properties", "format": "properties", "set": {"cosmetics": "false"}}`.
- The properties patcher appends the key if it's missing.

### Patch formats (applied by core.py, only in Potato, for each feature left out)

- `toml`: `set` keys are `key` or `section.key`. Edit lines in place: find a line matching `^\s*key\s*=`, inside the `[section]` block if a section is given, and replace only the value. Keep comments and indentation. Values are written as TOML literals (`true`, `false`, numbers, `"strings"`). A key that isn't found is logged as a warning, never an error.
- `json`: dotted key paths. Load, set, dump with indent 2.
- `properties`: `key=value` lines.
- `potato_options` goes into options.txt as `key:value` lines (replace the line if present, else append).

## Install behaviour (core.py)

- **Mode Full:** every file. **Mode Potato:** files with `feature null` plus the kept features, then the patches for every feature left out, then `potato_options`.
- **`options.txt`:** written only on first install (no state file yet), and never overwritten on update (`keep_on_update`). Afterwards, filter `resourcePacks` and `incompatibleResourcePacks` so `file/X` entries only remain if `resourcepacks/X` exists.
- **`mods/` is managed:** any jar in `mods/` that isn't in the selected set is moved to `nerdcraft-backup-<YYYY-MM-DD>/mods/`, never deleted. The same goes for `resourcepacks/*.zip` files the installer had installed earlier but that are no longer selected.
- **Configs:** pack files overwrite existing files on every install and update, except `keep_on_update`.
- **Skipping unchanged files:** a file whose sha256 already matches is not rewritten.
- **State file:** `nerdcraft-install.json` in the game dir: `{"mode", "keep": [...], "pack_version", "launchers": [...], "installed": [paths], "date"}`. The GUI reads it from the default folder to show the update banner and pre-fill choices.
- **Default folder:** `%APPDATA%\.nerdcraft`.

### Targets

- **Official / SKlauncher / Prism / no launcher:** the pack goes into the chosen folder.
- **TLauncher:** the pack goes into TLauncher's game dir, read from `%APPDATA%\.tlauncher\tlauncher-2.0.properties` key `minecraft.gamedir` (default `%APPDATA%\.minecraft`). It does not support a separate game folder per version. Before installing, `mods/`, `config/`, `options.txt` and `resourcepacks/` are moved to `<gamedir>\nerdcraft-backup-<date>\`.
- **Prism:** the instance's `minecraft` folder is a directory junction (`mklink /J`, no admin needed) pointing at the chosen folder. If the junction fails, it falls back to a copy.

## launchers.py API (used by core.py / installer.py)

```python
@dataclass
class Launcher:
    id: str          # "official" | "sk" | "tl" | "prism"
    name: str
    found: bool
    mc_dir: Path | None   # .minecraft for official/sk/tl; Prism instances dir for prism

def detect() -> list[Launcher]                       # always returns all 4, found flag set
def launcher_running() -> list[str]                  # names of running launcher processes (tasklist)
def find_java(min_major: int = 21) -> Path | None    # official runtime (.minecraft/runtime/java-runtime-delta), TLauncher jvms, Prism java, JAVA_HOME, PATH
def download_java(dest: Path, progress=None) -> Path # Adoptium API portable JRE 21 zip -> returns java.exe
def install_neoforge(java: Path, mc_dir: Path, version: str, log) -> str   # returns version id "neoforge-21.1.250"; skips if versions/<id>/<id>.json exists
def add_profile(mc_dir: Path, game_dir: Path, version_id: str, name: str = "NerdCraft") -> None  # backs up launcher_profiles.json (+ _microsoft_store variant if present)
def tlauncher_gamedir() -> Path
def backup_for_tlauncher(game_dir: Path, log) -> Path
def create_prism_instance(instances_dir: Path, game_dir: Path, mc: str, neoforge: str, name: str = "NerdCraft") -> Path
```

- `progress(done_bytes, total_bytes)` and `log(str)` are plain callables. All functions raise `LauncherError(message)` with a player-readable message on failure.
- NeoForge installer URL: `https://maven.neoforged.net/releases/net/neoforged/neoforge/{v}/neoforge-{v}-installer.jar`. Verify it against the `.sha1` next to it. Run `java -jar <jar> --install-client <mc_dir>` (it needs `launcher_profiles.json` to exist in `mc_dir`; create a minimal one if missing).

## Feature groups

| id | Jars (filename prefixes) | Packs | Patches when off |
|---|---|---|---|
| anim | punchy-3, punchy-moves, punchy_puppies, notenoughanimations, entity_model_features, entity_texture_features, emf_compat_, touch_n_motion, skinlayers3d | FA+All_Extensions, FreshAnimations, Fluid & Foolish | none |
| particles | particular, SubtleEffects | | none (`potato_options` sets particles Minimal) |
| ocean | | | aeronauticswinds-client.toml: waterWaveQuality 1, seaFoam, shorelineSwash, oceanSpray, deckWash, shipWakes, hullSpray, greenWater all false |
| weather | better-clouds | | aeronauticswinds-client.toml: enableWeatherEventVisuals, riverParticles, enableGliderTrailParticles false |
| cinematic | | | cinematic-client.toml: every `scenes.*` key false |
| camera | CameraOverhaul, blurperfected, Perception, Kerria | | |
| sound | sound-physics-remastered, sounds-, rolling-tones | | |
| lights | sodiumdynamiclights | | |
| hud | visualhealth, immersivedamageindicators, tooltipoverhaul, seamless-loading-screen | | |
| textures | | TZP_ (Tissou's Zombie Pack) | |

- **Recommended for 8 GB** keeps cinematic, camera and hud.
- **Always kept:** HudCompass, justzoom, dynamiccrosshair, roxy.
- **potato_options:** renderDistance 6, simulationDistance 6, mipmapLevels 0, graphicsMode 0, renderClouds "false", entityShadows false, particles 2, biomeBlendRadius 0, entityDistanceScaling 0.5.

## build_pack.py safety checks (build fails on any)

- Every jar prefix in `features.json` must match at least one jar in `mods/`.
- No feature jar may share a modId with a jar in `C:\Users\user\Desktop\mcserver\mods`, because a mod the server has must stay on clients.
- No kept jar may have a `required` dependency (client or both side) on a modId removed by any single feature.
- The packed `options.txt` drops `lastServer` and `soundDevice`, removes duplicate `key_` lines (a duplicate Punchy keybind line once stopped the game from launching), and keeps the owner's keybinds.
- Every server address from `servers.dat` must not appear in any packed text file (`.txt`, `.json`, `.toml`, `.properties`, `.cfg`, `.zs`), and `servers.dat` itself is never packed.

What gets packed from `.minecraft`:
- `mods/*.jar`, `config/**` (skipping `*.bak`, `*.old`, `*.log`), `defaultconfigs/**`, `scripts/**`, `moonlight-global-datapacks/**`
- the resource packs enabled in `options.txt` (`file/` entries)
- the scrubbed `options.txt`

Publishing is manual: the script prints the `gh release create pack-<ver> dist/pack.zip dist/manifest.json` command.

## Not doing (yet)

Self-update of the exe, a mod update checker, CurseForge/Modrinth App/ATLauncher setup, Mac/Linux.
