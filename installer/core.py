"""Install logic for the NerdCraft installer. Stdlib only. See PLAN.md.

Run `python core.py --selftest` to check the patchers and the install flow.
"""
import datetime
import hashlib
import json
import os
import re
import shutil
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

MANIFEST_URL = "https://github.com/BruBread/NerdCraftSMP/releases/download/pack/manifest.json"
STATE_FILE = "nerdcraft-install.json"
DEFAULT_DIR = Path(os.environ.get("APPDATA", str(Path.home()))) / ".nerdcraft"
CACHE_DIR = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "NerdCraftInstaller"
UA = {"User-Agent": "NerdCraftInstaller"}

# Launcher ids that use the chosen folder (TLauncher uses its own game dir).
FOLDER_LAUNCHERS = ("official", "sk", "prism")
FORGE_LAUNCHERS = ("official", "sk", "tl")


class InstallError(Exception):
    pass


def _noop(*a, **k):
    pass


def _is_url(s):
    return str(s).startswith(("http://", "https://"))


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _fetch(url, dest, progress=_noop):
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60) as r, open(part, "wb") as f:
            total = int(r.headers.get("Content-Length") or 0)
            done = 0
            for chunk in iter(lambda: r.read(1 << 20), b""):
                f.write(chunk)
                done += len(chunk)
                progress(done, total)
    except OSError as e:
        part.unlink(missing_ok=True)
        if not _ssl_error(e):
            raise InstallError(f"Download failed: {url}\n{e}") from e
        _curl_fallback(url, part)
    part.replace(dest)
    return dest


def _ssl_error(e):
    import ssl
    return isinstance(getattr(e, "reason", e), ssl.SSLError)


def _curl_fallback(url, dest):
    # Python's OpenSSL can pick an expired chain from the Windows cert store; Windows' curl.exe works.
    import launchers
    try:
        launchers._curl(url, Path(dest))
    except launchers.LauncherError as e:
        raise InstallError(f"Download failed: {url}\n{e}") from e


# ---------------------------------------------------------------- manifest

def load_manifest(src=MANIFEST_URL):
    try:
        if _is_url(src):
            try:
                with urllib.request.urlopen(urllib.request.Request(src, headers=UA), timeout=30) as r:
                    raw = r.read()
            except OSError as e:
                if not _ssl_error(e):
                    raise
                import tempfile
                tmp = Path(tempfile.gettempdir()) / "nerdcraft-manifest.json"
                _curl_fallback(src, tmp)
                raw = tmp.read_bytes()
            m = json.loads(raw.decode("utf-8"))
            m["_base"] = src
        else:
            p = Path(src).resolve()
            m = json.loads(p.read_text(encoding="utf-8"))
            m["_base"] = str(p.parent)
    except (OSError, ValueError) as e:
        raise InstallError(f"Couldn't load the pack info from {src}\n{e}") from e
    if not isinstance(m.get("format"), int) or m["format"] > 2:
        raise InstallError("This installer is too old for the current pack. Grab the new one.")
    if m["format"] < 2:
        raise InstallError("The pack info is in an old format this installer can't read.")
    return m


def _object_src(m, name):
    """Where an asset/bundle lives: base_url may be absolute or relative to the manifest."""
    base = m.get("base_url", "")
    if _is_url(base):
        return urllib.parse.urljoin(base, name)
    if _is_url(m["_base"]):
        return urllib.parse.urljoin(m["_base"], base + name)
    return str(Path(m["_base"]) / base / name)


def _wanted_objects(m, files):
    """{object name: (sha256, size)} for the assets/bundles that hold these files."""
    bundles = {b["asset"]: b for b in m.get("bundles", [])}
    want = {}
    for f in files:
        if f.get("asset"):
            want[f["asset"]] = (f["sha256"], f["size"])
        else:
            b = bundles[f["in"]]
            want[b["asset"]] = (b["sha256"], b["size"])
    return want


def _valid(path, sha, size):
    p = Path(path)
    return p.is_file() and p.stat().st_size == size and sha256(p) == sha


def fetch_objects(m, files, cache_dir=CACHE_DIR, progress=_noop, step=_noop):
    """Make every object these files need available locally. Returns {name: local path}."""
    step("Download pack")
    want = _wanted_objects(m, files)
    objdir = Path(cache_dir) / "objects"
    have, todo = {}, {}
    for name, (sha, size) in want.items():
        src = _object_src(m, name)
        if not _is_url(src):  # local test build: verify in place
            if not _valid(src, sha, size):
                raise InstallError(f"Pack file is missing or damaged: {src}")
            have[name] = Path(src)
        elif _valid(objdir / name, sha, size):
            have[name] = objdir / name
        else:
            todo[name] = (src, sha, size)

    total = sum(size for _, _, size in todo.values())
    done, lock = {}, threading.Lock()

    def get(name):
        src, sha, size = todo[name]

        def prog(d, _t):
            with lock:
                done[name] = d
                progress(sum(done.values()), total)
        dest = _fetch(src, objdir / name, prog)
        if not _valid(dest, sha, size):
            dest.unlink(missing_ok=True)
            raise InstallError(f"{name} got corrupted while downloading. Run the installer again.")
        return name, dest

    with ThreadPoolExecutor(6) as ex:
        for name, dest in ex.map(get, todo):
            have[name] = dest
    step("Verify files")
    return have


def plan_install(m, mode, keep):
    keep = set(keep)
    return [f for f in m["files"] if f["feature"] is None or mode == "full" or f["feature"] in keep]


def needed_files(m, mode, keep, game_dir, fresh=False):
    """Selected files that still have to be written into game_dir (missing or changed).
    fresh=True: treat the folder as empty (it is about to be backed up)."""
    game_dir = Path(game_dir)
    first = read_state(game_dir) is None
    keep_upd = set(m.get("keep_on_update", []))
    out = []
    for f in plan_install(m, mode, keep):
        dest = game_dir / f["path"]
        if not fresh:
            if f["path"] in keep_upd and not first and dest.exists():
                continue
            if _valid(dest, f["sha256"], f["size"]):
                continue
        out.append(f)
    return out


def download_size(m, mode, keep, game_dir=None):
    """Bytes that still have to be downloaded (ignores the local object cache)."""
    files = needed_files(m, mode, keep, game_dir) if game_dir else plan_install(m, mode, keep)
    return sum(size for _, size in _wanted_objects(m, files).values())


# ---------------------------------------------------------------- patchers

def _toml_value(v):
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return str(v)
    return json.dumps(v)


_HEADER = re.compile(r"^\s*\[([^\[\]]+)\]\s*$")


def toml_set(text, dotted, value):
    """Set `key` or `section.key` (section may itself be dotted, key may be `*`).
    Returns (new_text, found)."""
    section, _, key = dotted.rpartition(".")
    lines = text.splitlines(keepends=True)
    cur, found = "", False
    pat = re.compile(r"^(\s*)(" + (r"[A-Za-z0-9_\-]+" if key == "*" else re.escape(key)) + r")(\s*=\s*)([^\r\n]*)")
    for i, line in enumerate(lines):
        h = _HEADER.match(line)
        if h:
            cur = h.group(1).strip()
            continue
        if section and cur != section:
            continue
        mt = pat.match(line)
        if mt:
            nl = line[len(line.rstrip("\r\n")):]
            lines[i] = mt.group(1) + mt.group(2) + mt.group(3) + _toml_value(value) + nl
            found = True
            if key != "*" and not section:
                break
    return "".join(lines), found


def _kv_set(text, key, value, sep):
    """key<sep>value lines (options.txt uses ':', properties use '='). Replace or append."""
    lines = text.splitlines()
    pat = re.compile(r"^\s*" + re.escape(key) + r"\s*" + re.escape(sep))
    for i, line in enumerate(lines):
        if pat.match(line):
            lines[i] = f"{key}{sep}{value}"
            break
    else:
        lines.append(f"{key}{sep}{value}")
    return "\n".join(lines) + "\n"


def _opt_value(v):
    if isinstance(v, bool):
        return "true" if v else "false"
    return str(v)


def apply_patch(game_dir, patch, log=print):
    path = Path(game_dir) / patch["file"]
    if not path.is_file():
        log(f"  warning: {patch['file']} not found, skipped")
        return
    text = path.read_text(encoding="utf-8")
    fmt = patch["format"]
    for key, val in patch["set"].items():
        if fmt == "toml":
            text, ok = toml_set(text, key, val)
            if not ok:
                log(f"  warning: {key} not found in {patch['file']}")
        elif fmt == "json":
            data = json.loads(text)
            node, parts = data, key.split(".")
            for p in parts[:-1]:
                node = node.setdefault(p, {})
            node[parts[-1]] = val
            text = json.dumps(data, indent=2) + "\n"
        elif fmt == "properties":
            text = _kv_set(text, key, _opt_value(val), "=")
        elif fmt == "options":
            text = _kv_set(text, key, _opt_value(val), ":")
        else:
            raise InstallError(f"Unknown patch format {fmt}")
    path.write_text(text, encoding="utf-8")


def keep_own_controls(pack_text, own_text):
    """The pack's options.txt, but every key_ bind the player already had keeps the player's value.
    Pack binds only fill keys the player never had (a fresh folder, or mods new to them)."""
    own = {}
    for line in own_text.splitlines():
        key, sep, val = line.partition(":")
        if sep and key.startswith("key_"):
            own[key] = val
    lines = []
    for line in pack_text.splitlines():
        key = line.partition(":")[0]
        lines.append(f"{key}:{own.pop(key)}" if key in own else line)
    lines += [f"{k}:{v}" for k, v in own.items()]  # the player's binds for mods the pack lacks
    return "\n".join(lines) + "\n"


def filter_resource_packs(game_dir):
    """Drop file/X entries from options.txt whose resourcepacks/X is missing."""
    opts = Path(game_dir) / "options.txt"
    if not opts.is_file():
        return
    lines = opts.read_text(encoding="utf-8").splitlines()
    for i, line in enumerate(lines):
        key, sep, val = line.partition(":")
        if sep and key in ("resourcePacks", "incompatibleResourcePacks"):
            try:
                packs = json.loads(val)
            except ValueError:
                continue
            packs = [p for p in packs if not p.startswith("file/") or (Path(game_dir) / "resourcepacks" / p[5:]).exists()]
            lines[i] = key + ":" + json.dumps(packs, separators=(",", ":"))
    opts.write_text("\n".join(lines) + "\n", encoding="utf-8")


# ---------------------------------------------------------------- state

def read_state(game_dir):
    try:
        return json.loads((Path(game_dir) / STATE_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _write_state(game_dir, state):
    (Path(game_dir) / STATE_FILE).write_text(json.dumps(state, indent=2), encoding="utf-8")


def _backup_move(src, backup_dir, rel):
    dest = Path(backup_dir) / rel
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        dest.unlink()
    shutil.move(str(src), str(dest))


# ---------------------------------------------------------------- install

def install_files(m, mode, keep, game_dir, todo, objects, launcher_ids=(), log=print, progress=_noop, step=_noop,
                  own_options=None):
    """Put the selected pack files into one game dir. Returns the backup dir used (may not exist).
    own_options: the player's options.txt text from before the install (None = read it from game_dir)."""
    game_dir = Path(game_dir)
    game_dir.mkdir(parents=True, exist_ok=True)
    if own_options is None and (game_dir / "options.txt").is_file():
        own_options = (game_dir / "options.txt").read_text(encoding="utf-8", errors="replace")
    root = game_dir.resolve()
    old = read_state(game_dir)
    files = plan_install(m, mode, keep)
    wanted = {f["path"] for f in files}
    backup = game_dir / f"nerdcraft-backup-{datetime.date.today().isoformat()}"

    step("Install mods")
    # mods/ is managed: anything not selected goes to the backup folder.
    mods = game_dir / "mods"
    if mods.is_dir():
        for jar in mods.glob("*.jar"):
            if f"mods/{jar.name}" not in wanted:
                log(f"Moving {jar.name} to {backup.name}")
                _backup_move(jar, backup, f"mods/{jar.name}")
    for rel in (old or {}).get("installed", []):
        if rel.startswith("resourcepacks/") and rel not in wanted and (game_dir / rel).exists():
            log(f"Moving {rel} to {backup.name}")
            _backup_move(game_dir / rel, backup, rel)

    wrote_options = False
    zips = {}
    try:
        for i, f in enumerate(todo):
            progress(i + 1, len(todo))
            rel = f["path"]
            dest = (game_dir / rel).resolve()
            if root not in dest.parents:
                raise InstallError(f"Bad path in pack: {rel}")
            dest.parent.mkdir(parents=True, exist_ok=True)
            if f.get("asset"):
                shutil.copyfile(objects[f["asset"]], dest)
            else:
                if f["in"] not in zips:
                    zips[f["in"]] = zipfile.ZipFile(objects[f["in"]])
                with zips[f["in"]].open(rel) as zs, open(dest, "wb") as out:
                    shutil.copyfileobj(zs, out, 1 << 20)
            if rel == "options.txt":
                wrote_options = True
    finally:
        for z in zips.values():
            z.close()
    log(f"Installed {len(todo)} new or changed files ({len(files)} in the pack)")
    if wrote_options and own_options:
        opts = game_dir / "options.txt"
        opts.write_text(keep_own_controls(opts.read_text(encoding="utf-8"), own_options), encoding="utf-8")
        log("Kept your own controls")

    step("Apply configs")
    if mode == "potato":
        for fid, patches in m.get("patches_when_off", {}).items():
            if fid not in keep:
                for p in patches:
                    apply_patch(game_dir, p, log)
        if wrote_options:
            apply_patch(game_dir, {"file": "options.txt", "format": "options", "set": m.get("potato_options", {})}, log)
            log("Applied Potato graphics settings")
    filter_resource_packs(game_dir)

    _write_state(game_dir, {
        "mode": mode, "keep": sorted(keep), "pack_version": m["pack_version"],
        "launchers": list(launcher_ids), "installed": sorted(wanted),
        "date": datetime.datetime.now().isoformat(timespec="seconds"),
    })
    return backup


def install(m, mode, keep, game_dir, launcher_ids, log=print, progress=_noop, step=_noop, cache_dir=CACHE_DIR):
    """Full install: pack download, NeoForge, files, launcher setup.
    Returns {"targets": [dirs], "tl_backup": dir|None, "version_id": str|None}."""
    ids = list(launcher_ids)
    keep = set(keep) if mode == "potato" else {f["id"] for f in m["features"]}
    game_dir = Path(game_dir)
    result = {"targets": [], "tl_backup": None, "version_id": None}

    det = {}
    if ids:
        import launchers
        det = {l.id: l for l in launchers.detect()}
        missing = [i for i in ids if not det.get(i) or not det[i].found]
        if missing:
            raise InstallError(f"Launcher not found: {', '.join(missing)}")

    targets, tl_backup = [], False
    if not ids or any(i in FOLDER_LAUNCHERS for i in ids):
        targets.append(game_dir)
    if "tl" in ids:
        tl_dir = launchers.tlauncher_gamedir()
        if tl_dir.resolve() != game_dir.resolve():
            tl_backup = read_state(tl_dir) is None
            targets.append(tl_dir)
    # Work out what each folder is missing before anything is moved, then download it all once.
    # A TLauncher folder that is about to be backed up counts as empty.
    todo = {t: needed_files(m, mode, keep, t, fresh=(tl_backup and t == targets[-1])) for t in targets}
    objects = fetch_objects(m, [f for fs in todo.values() for f in fs], cache_dir, progress, step)

    if any(i in FORGE_LAUNCHERS for i in ids):
        java = launchers.find_java()
        if java is None:
            step("Get Java")
            log("No Java 21 found, downloading a portable one...")
            java = launchers.download_java(Path(cache_dir) / "java", progress)
        step("Install NeoForge")
        log("Installing NeoForge. This takes a few minutes and can look stuck, it isn't.")
        for mc_dir in dict.fromkeys(det[i].mc_dir for i in ids if i in FORGE_LAUNCHERS):
            result["version_id"] = launchers.install_neoforge(java, mc_dir, m["neoforge"], log)

    # Read the player's controls first: the TLauncher backup moves options.txt away.
    own = {t: (t / "options.txt").read_text(encoding="utf-8", errors="replace") if (t / "options.txt").is_file() else ""
           for t in targets}
    if tl_backup:
        result["tl_backup"] = launchers.backup_for_tlauncher(targets[-1], log)
    for t in targets:
        log(f"Installing into {t}")
        install_files(m, mode, keep, t, todo[t], objects, ids, log, progress, step, own_options=own[t])
    result["targets"] = [str(t) for t in targets]

    step("Set up launchers")
    profile_dirs = dict.fromkeys(det[i].mc_dir for i in ids if i in ("official", "sk"))
    for mc_dir in profile_dirs:
        launchers.add_profile(mc_dir, game_dir, result["version_id"])
        log(f"Added the NerdCraft profile in {mc_dir}")
    if "prism" in ids:
        inst = launchers.create_prism_instance(det["prism"].mc_dir, game_dir, m["minecraft"], m["neoforge"])
        log(f"Created Prism instance {inst}")
    step("Done")
    log("All done!")
    return result


# ---------------------------------------------------------------- selftest

def _selftest():
    import tempfile

    # toml: plain section, nested section, wildcard, missing key
    t = "[ocean]\n\tshipWakes = true\n\twaterWaveQuality = 3\n[scenes]\n\theightLogic = false\n\t[scenes.toggles]\n\t\ttable = true\n\t\tanvil = true\n"
    t2, ok = toml_set(t, "ocean.shipWakes", False)
    assert ok and "\tshipWakes = false\n" in t2, t2
    t2, ok = toml_set(t2, "ocean.waterWaveQuality", 1)
    assert ok and "waterWaveQuality = 1" in t2
    t3, ok = toml_set(t2, "scenes.toggles.table", False)
    assert ok and "\t\ttable = false" in t3 and "anvil = true" in t3
    t4, ok = toml_set(t2, "scenes.toggles.*", False)
    assert ok and "table = false" in t4 and "anvil = false" in t4 and "heightLogic = false" in t4
    _, ok = toml_set(t, "ocean.nope", False)
    assert not ok
    _, ok = toml_set(t, "nope.shipWakes", False)
    assert not ok

    # properties: replace and append a missing key
    t5 = _kv_set("enabled=true\naimSpread=0.7\n", "cosmetics", "false", "=")
    assert t5 == "enabled=true\naimSpread=0.7\ncosmetics=false\n", t5
    assert _kv_set(t5, "cosmetics", "true", "=").count("cosmetics") == 1

    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        objdir = tmp / "src" / "objects"
        objdir.mkdir(parents=True)

        def asset_name(path, data):
            return hashlib.sha256(data).hexdigest()[:10] + "-" + path.rsplit("/", 1)[-1]

        def build(assets, bundled, feat):
            """Write objects + manifest (format 2). assets/bundled: {path: bytes}."""
            files = []
            for k, v in assets.items():
                a = asset_name(k, v)
                (objdir / a).write_bytes(v)
                files.append({"path": k, "sha256": hashlib.sha256(v).hexdigest(), "size": len(v),
                              "feature": feat.get(k), "asset": a, "in": None})
            key = "\n".join(sorted(f"{k}:{hashlib.sha256(v).hexdigest()}" for k, v in bundled.items()))
            bname = f"configs-{hashlib.sha256(key.encode()).hexdigest()[:12]}.zip"
            with zipfile.ZipFile(objdir / bname, "w") as z:
                for k, v in bundled.items():
                    z.writestr(k, v)
            for k, v in bundled.items():
                files.append({"path": k, "sha256": hashlib.sha256(v).hexdigest(), "size": len(v),
                              "feature": feat.get(k), "asset": None, "in": bname})
            m = {
                "format": 2, "pack_version": "test", "minecraft": "1.21.1", "neoforge": "21.1.258",
                "base_url": "objects/",
                "bundles": [{"asset": bname, "sha256": sha256(objdir / bname), "size": (objdir / bname).stat().st_size}],
                "files": files,
                "features": [{"id": "particles"}, {"id": "textures"}, {"id": "ocean"}, {"id": "anim"}],
                "patches_when_off": {
                    "ocean": [{"file": "config/aw.toml", "format": "toml", "set": {"ocean.shipWakes": False}}],
                    "anim": [{"file": "config/nerd.properties", "format": "properties", "set": {"cosmetics": "false"}}],
                },
                "potato_options": {"renderDistance": "6", "particles": "2"},
                "keep_on_update": ["options.txt", "servers.dat"],
            }
            (tmp / "src" / "manifest.json").write_text(json.dumps(m))
            return load_manifest(str(tmp / "src" / "manifest.json"))

        assets = {"mods/keep.jar": b"keep", "mods/part.jar": b"part", "resourcepacks/TZP.zip": b"zip"}
        bundled = {
            "config/aw.toml": t.encode(),
            "config/nerd.properties": b"enabled=true\naimSpread=0.7\n",
            "options.txt": b'key_key.jump:key.keyboard.space\nrenderDistance:12\nresourcePacks:["vanilla","file/TZP.zip","file/gone.zip"]\n',
        }
        feat = {"mods/part.jar": "particles", "resourcepacks/TZP.zip": "textures"}
        m = build(assets, bundled, feat)

        # Format checks.
        bad = tmp / "bad.json"
        for fmt in (3, 1):
            bad.write_text(json.dumps({"format": fmt}))
            try:
                load_manifest(str(bad))
                raise AssertionError(f"format {fmt} accepted")
            except InstallError:
                pass

        full = {f["path"] for f in plan_install(m, "full", [])}
        pot = {f["path"] for f in plan_install(m, "potato", [])}
        assert full == set(assets) | set(bundled) and pot == full - set(feat), pot
        assert download_size(m, "full", []) == sum(len(v) for v in assets.values()) + m["bundles"][0]["size"]
        assert download_size(m, "potato", []) == 4 + m["bundles"][0]["size"]

        # Local manifest: objects are used in place, no download.
        game0 = tmp / "game0"
        install(m, "potato", [], game0, [], log=_noop, cache_dir=tmp / "cache0")
        assert (game0 / "mods" / "keep.jar").read_bytes() == b"keep"

        # First install into a folder that already has options.txt: the player's own binds win.
        gameo = tmp / "gameo"
        gameo.mkdir()
        (gameo / "options.txt").write_text("key_key.jump:key.keyboard.j\nkey_key.other.mod:key.keyboard.k\nfov:0.5\n")
        install(m, "full", [], gameo, [], log=_noop, cache_dir=tmp / "cache0")
        opts = (gameo / "options.txt").read_text()
        assert "key_key.jump:key.keyboard.j" in opts and "key.keyboard.space" not in opts, opts
        assert "key_key.other.mod:key.keyboard.k" in opts and "renderDistance:12" in opts, opts
        assert keep_own_controls("key_a:1\nkey_b:2\n", "") == "key_a:1\nkey_b:2\n"

        # Pretend the objects live on a server: count real fetches.
        m["base_url"] = "https://example.invalid/pack/"
        fetched = []

        def fake_fetch(url, dest, progress=_noop):
            name = url.rsplit("/", 1)[-1]
            fetched.append(name)
            Path(dest).parent.mkdir(parents=True, exist_ok=True)
            data = (objdir / name).read_bytes()
            progress(len(data), len(data))
            Path(dest).write_bytes(data)
            return Path(dest)

        real_fetch = globals()["_fetch"]
        globals()["_fetch"] = fake_fetch
        try:
            cache = tmp / "cache"
            game = tmp / "game"
            (game / "mods").mkdir(parents=True)
            (game / "mods" / "old.jar").write_bytes(b"old")
            res = install(m, "potato", [], game, [], log=_noop, cache_dir=cache)
            assert res["targets"] == [str(game)]
            assert sorted(fetched) == sorted([asset_name("mods/keep.jar", b"keep"), m["bundles"][0]["asset"]]), fetched
            backup = game / f"nerdcraft-backup-{datetime.date.today().isoformat()}"
            assert (backup / "mods" / "old.jar").is_file() and not (game / "mods" / "old.jar").exists()
            assert (game / "mods" / "keep.jar").is_file() and not (game / "mods" / "part.jar").exists()
            assert "shipWakes = false" in (game / "config" / "aw.toml").read_text()
            assert "cosmetics=false" in (game / "config" / "nerd.properties").read_text()
            opts = (game / "options.txt").read_text()
            assert "renderDistance:6" in opts and "particles:2" in opts and "key_key.jump:key.keyboard.space" in opts, opts
            assert 'resourcePacks:["vanilla"]' in opts, opts
            assert read_state(game)["mode"] == "potato"

            # Second run: nothing new to download (patched configs come from the cached bundle).
            fetched.clear()
            install(m, "potato", [], game, [], log=_noop, cache_dir=cache)
            assert fetched == [], fetched
            assert download_size(m, "potato", [], game) == m["bundles"][0]["size"]  # only the re-patched configs

            # Cache reuse: a brand-new folder downloads nothing either.
            install(m, "potato", [], tmp / "game2", [], log=_noop, cache_dir=cache)
            assert fetched == [], fetched

            # A changed jar: only that asset is fetched.
            assets["mods/keep.jar"] = b"keep v2"
            m = build(assets, bundled, feat)
            m["base_url"] = "https://example.invalid/pack/"
            install(m, "potato", [], game, [], log=_noop, cache_dir=cache)
            assert fetched == [asset_name("mods/keep.jar", b"keep v2")], fetched
            assert (game / "mods" / "keep.jar").read_bytes() == b"keep v2"

            # Update to Full: options.txt untouched, particles + texture pack come back, configs unpatched.
            fetched.clear()
            (game / "options.txt").write_text((game / "options.txt").read_text().replace("renderDistance:6", "renderDistance:9"))
            install(m, "full", [], game, [], log=_noop, cache_dir=cache)
            assert sorted(fetched) == sorted([asset_name("mods/part.jar", b"part"), asset_name("resourcepacks/TZP.zip", b"zip")]), fetched
            assert "renderDistance:9" in (game / "options.txt").read_text()
            assert (game / "mods" / "part.jar").is_file() and (game / "resourcepacks" / "TZP.zip").is_file()
            assert "shipWakes = true" in (game / "config" / "aw.toml").read_text()
            assert "cosmetics" not in (game / "config" / "nerd.properties").read_text()

            # Back to Potato without textures: the pack we installed earlier gets backed up.
            install(m, "potato", ["particles"], game, [], log=_noop, cache_dir=cache)
            assert (backup / "resourcepacks" / "TZP.zip").is_file() and (game / "mods" / "part.jar").is_file()

            # A corrupted download is rejected.
            fetched.clear()
            shutil.rmtree(cache)
            globals()["_fetch"] = lambda url, dest, progress=_noop: (Path(dest).parent.mkdir(parents=True, exist_ok=True), Path(dest).write_bytes(b"junk"), Path(dest))[2]
            try:
                install(m, "potato", [], tmp / "game3", [], log=_noop, cache_dir=cache)
                raise AssertionError("corrupt download accepted")
            except InstallError:
                pass
        finally:
            globals()["_fetch"] = real_fetch
    print("core selftest OK")


if __name__ == "__main__" and "--selftest" in sys.argv:
    _selftest()
