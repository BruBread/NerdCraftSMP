"""Build dist/objects/ + dist/manifest.json (format 2) from the owner's .minecraft (see PLAN.md).

python build_pack.py --mc "C:\\Users\\user\\AppData\\Roaming\\.minecraft" \
    --server-mods "C:\\Users\\user\\Desktop\\mcserver\\mods" [--version 2026.11.08-1] [--out dist]
    [--dry-run] [--publish [--prune]]
"""
import argparse, datetime, hashlib, json, re, shutil, subprocess, sys, tomllib, urllib.request, zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO, TAG = "BruBread/NerdCraftSMP", "pack"
RELEASE_URL = f"https://github.com/{REPO}/releases/download/{TAG}/"
NOTES = "Files for the NerdCraft installer. Don't download these by hand."
TREES = ["config", "defaultconfigs", "scripts", "moonlight-global-datapacks"]
SKIP_EXT = {".bak", ".old", ".log"}
# Per-player state our mods write into config/ (deaths, waypoints). Never ship the owner's copy.
SKIP_FILES = {"config/nerdcompass-deaths.txt", "config/nerdcompass-waypoints.txt", "config/deathbeam-state.txt"}
TEXT_EXT = {".txt", ".json", ".toml", ".properties", ".cfg", ".zs"}
errors = []


def fail(msg):
    errors.append(msg)
    print("ERROR:", msg)


def sha256_file(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def read_mods_toml(jar):
    """-> (modIds, deps) where deps = [(modId, type, side)]. Empty on unreadable toml."""
    try:
        with zipfile.ZipFile(jar) as z:
            raw = z.read("META-INF/neoforge.mods.toml").decode("utf-8", "replace")
    except (KeyError, zipfile.BadZipFile):
        return [], []
    try:
        t = tomllib.loads(raw)
    except tomllib.TOMLDecodeError:
        # ponytail: regex fallback ignores deps for broken tomls; fine for a safety net
        return re.findall(r'modId\s*=\s*"([^"]+)"', raw)[:1], []
    ids = [m.get("modId") for m in t.get("mods", []) if m.get("modId")]
    deps = []
    for lst in t.get("dependencies", {}).values():
        for d in lst if isinstance(lst, list) else []:
            typ = d.get("type", "required" if d.get("mandatory", True) else "optional").lower()
            deps.append((d.get("modId"), typ, d.get("side", "BOTH").upper()))
    return ids, deps


def server_addresses(mc):
    dat = mc / "servers.dat"
    if not dat.exists():
        return set()
    data = dat.read_bytes()
    out = set()
    # NBT string tag named "ip": 0x08, u16 name len 2, "ip", u16 len, utf-8
    for m in re.finditer(rb"\x08\x00\x02ip(..)", data, re.S):
        n = int.from_bytes(m.group(1), "big")
        ip = data[m.end():m.end() + n].decode("utf-8", "replace").strip().lower()
        if ip:
            out.add(ip)
            out.add(ip.rsplit(":", 1)[0])
    return {a for a in out if len(a) >= 4}


def scrub_options(raw):
    seen, lines = set(), []
    for line in raw.splitlines():
        key = line.split(":", 1)[0]
        if key in ("lastServer", "soundDevice"):
            continue
        if key.startswith("key_"):
            if key in seen:
                continue
            seen.add(key)
        lines.append(line)
    # Potato has no Punchy, so nerdanimations registers its own inspect key: give it the same binding.
    punchy = next((l.split(":", 1)[1] for l in lines if l.startswith("key_key.punchy.inspect:")), None)
    if punchy and "key_key.nerdanimations.inspect" not in seen:
        lines.append(f"key_key.nerdanimations.inspect:{punchy}")
    return "\n".join(lines) + "\n"


def asset_name(sha, filename):
    return f"{sha[:10]}-" + re.sub(r"[^A-Za-z0-9._-]", "_", filename)


def write_bundle(path, members):
    """Deterministic zip (sorted, fixed timestamps) so the same members always give the same bytes."""
    with zipfile.ZipFile(path, "w") as z:
        for arc, src in sorted(members):
            info = zipfile.ZipInfo(arc, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(info, src if isinstance(src, bytes) else src.read_bytes())


def gh(*args, check=True):
    r = subprocess.run(["gh", *args, "--repo", REPO], capture_output=True, text=True)
    if check and r.returncode:
        raise SystemExit(f"gh {' '.join(args[:2])} failed:\n{r.stderr.strip()}")
    return r


def auto_version(publish, out):
    prev = None
    if publish:
        r = gh("release", "download", TAG, "-p", "manifest.json", "-O", "-", check=False)
        if r.returncode == 0:
            prev = json.loads(r.stdout).get("pack_version")
    elif (out / "manifest.json").exists():
        prev = json.loads((out / "manifest.json").read_text(encoding="utf-8")).get("pack_version")
    today = datetime.date.today().strftime("%Y.%m.%d")
    n = int(prev.rsplit("-", 1)[1]) + 1 if prev and prev.startswith(today + "-") else 1
    return f"{today}-{n}"


EXE = "NerdCraftInstaller.exe"  # attached to the same release so the site can link releases/download/pack/<EXE>


def publish(out, names, prune):
    r = gh("release", "view", TAG, "--json", "assets", check=False)
    if r.returncode:
        print(f"Creating release '{TAG}'...")
        gh("release", "create", TAG, "--title", "NerdCraft pack", "--notes", NOTES)
        existing = set()
    else:
        existing = {x["name"] for x in json.loads(r.stdout)["assets"]}
    missing = sorted(names - existing)
    print(f"{len(names) - len(missing)} assets already uploaded, uploading {len(missing)}...")
    for i in range(0, len(missing), 20):
        gh("release", "upload", TAG, *[str(out / "objects" / n) for n in missing[i:i + 20]])
        print(f"  {min(i + 20, len(missing))}/{len(missing)}")
    gh("release", "upload", TAG, str(out / "manifest.json"), "--clobber")
    print("Uploaded manifest.json")
    exe = out / EXE
    if exe.is_file():
        gh("release", "upload", TAG, str(exe), "--clobber")
        print(f"Uploaded {EXE}")
    if prune:
        stale = existing - names - {"manifest.json", EXE}
        for n in sorted(stale):
            gh("release", "delete-asset", TAG, n, "-y")
        print(f"Pruned {len(stale)} unused asset(s)")


WEBHOOK_FILE = Path(__file__).resolve().parent / "discord_webhook.txt"  # git-ignored; made by discord/post.py --webhook


def live_manifest():
    """The manifest players currently get, or {} if there is none yet."""
    r = gh("release", "download", TAG, "-p", "manifest.json", "-O", "-", check=False)
    return json.loads(r.stdout) if r.returncode == 0 else {}


def mod_changes(old, new):
    """(added, updated, removed) mod jar names. Same name with a new version number counts as updated."""
    def jars(m):
        return {Path(f["path"]).name for f in m.get("files", []) if f["path"].startswith("mods/")}

    def stem(name):
        return re.sub(r"[-_+ ]v?\d+\.\d.*$", "", re.sub(r"\.jar$", "", name)).lower()

    gone, fresh = jars(old) - jars(new), jars(new) - jars(old)
    gone_stems = {stem(n) for n in gone}
    updated = sorted(n for n in fresh if stem(n) in gone_stems)
    upd_stems = {stem(n) for n in updated}
    return (sorted(n for n in fresh if stem(n) not in gone_stems), updated,
            sorted(n for n in gone if stem(n) not in upd_stems))


def announce(old, new):
    """Posts the update to Discord #updates. Never fails the publish."""
    if not WEBHOOK_FILE.is_file():
        print("No discord_webhook.txt, skipping the Discord post")
        return
    added, updated, removed = mod_changes(old, new)
    names = lambda xs: ", ".join(re.sub(r"\.jar$", "", x) for x in xs)
    lines = [f"{icon} **{label}:** {names(xs)}" for icon, label, xs in
             (("➕", "Added", added), ("🔄", "Updated", updated), ("➖", "Removed", removed)) if xs]
    desc = "\n".join(lines) or "Config and resource tweaks, no mod changes."
    if len(desc) > 3500:
        desc = desc[:3500] + "…"
    desc += f"\n\nRun the installer again to update. It only downloads what changed.\n[Download installer]({RELEASE_URL}{EXE})"
    body = {"username": "NerdCraft Updates",
            "embeds": [{"title": f"📦 Pack {new['pack_version']}", "description": desc, "color": 0xE8B64C}]}
    try:  # ping the Update Pings role made by discord/post.py
        role = json.loads((HERE.parent / "discord" / "messages.json").read_text())["ping_role"]
        body |= {"content": f"<@&{role}>", "allowed_mentions": {"roles": [role]}}
    except (OSError, ValueError, KeyError):
        pass
    try:
        req = urllib.request.Request(WEBHOOK_FILE.read_text().strip(), data=json.dumps(body).encode(), method="POST",
                                     headers={"Content-Type": "application/json", "User-Agent": "nerdcraft-publish"})
        urllib.request.urlopen(req, timeout=20).close()
        print("Posted the update to Discord #updates")
    except Exception as e:
        print(f"Discord post failed ({e}); the pack itself was published fine")


def enabled_packs(options_raw):
    m = re.search(r"^resourcePacks:(.*)$", options_raw, re.M)
    packs = json.loads(m.group(1)) if m else []
    return [p[5:] for p in packs if p.startswith("file/")]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mc", required=True, type=Path)
    ap.add_argument("--server-mods", required=True, type=Path)
    ap.add_argument("--version", help="default: YYYY.MM.DD-N, N counting up per day")
    ap.add_argument("--out", default="dist", type=Path)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--publish", action="store_true", help=f"upload new assets + manifest to the '{TAG}' release")
    ap.add_argument("--prune", action="store_true", help="with --publish: delete assets the manifest no longer uses")
    a = ap.parse_args()
    mc, out = a.mc, a.out if a.out.is_absolute() else HERE / a.out
    spec = json.loads((HERE / "features.json").read_text(encoding="utf-8"))
    features = spec["features"]

    # --- jars and their feature ---
    jars = sorted(p for p in (mc / "mods").glob("*.jar"))
    jar_feature = {}
    for f in features:
        for prefix in f.get("jars", []):
            hits = [j for j in jars if j.name.startswith(prefix)]
            if not hits:
                fail(f"feature {f['id']}: jar prefix '{prefix}' matches nothing in mods/")
            for j in hits:
                if j.name in jar_feature and jar_feature[j.name] != f["id"]:
                    fail(f"{j.name} matched by both {jar_feature[j.name]} and {f['id']}")
                jar_feature[j.name] = f["id"]

    # --- mod metadata ---
    meta = {j.name: read_mods_toml(j) for j in jars}
    server_ids = set()
    for sj in a.server_mods.glob("*.jar"):
        server_ids.update(read_mods_toml(sj)[0])
    for name, fid in jar_feature.items():
        on_server = set(meta[name][0]) & server_ids - set(spec.get("client_optional", []))
        if on_server:
            fail(f"feature {fid}: {name} ({', '.join(on_server)}) is on the server; it must stay on clients")
    for f in features:
        removed = {mid for n, fid in jar_feature.items() if fid == f["id"] for mid in meta[n][0]}
        for n, (_, deps) in meta.items():
            if jar_feature.get(n) == f["id"]:
                continue
            for mid, typ, side in deps:
                if mid in removed and typ == "required" and side in ("BOTH", "CLIENT"):
                    fail(f"feature {f['id']}: kept {n} requires removed mod '{mid}'")

    # --- options.txt + packs ---
    options_raw = (mc / "options.txt").read_text(encoding="utf-8")
    options = scrub_options(options_raw)
    pack_feature = {}
    pack_files = []
    for name in enabled_packs(options_raw):
        p = mc / "resourcepacks" / name
        if not p.exists():
            print(f"WARN: enabled pack {name} not found, skipped")
            continue
        pack_files.append(p)
    for f in features:
        for prefix in f.get("packs", []):
            hits = [p for p in pack_files if p.name.startswith(prefix)]
            if not hits:
                fail(f"feature {f['id']}: pack prefix '{prefix}' matches no enabled pack")
            for p in hits:
                pack_feature[p.name] = f["id"]

    # --- patch targets exist ---
    for f in features:
        for patch in f.get("patches", []):
            target = mc / patch["file"]
            if not target.exists():
                fail(f"feature {f['id']}: patch target {patch['file']} missing")
                continue
            if patch["format"] != "toml":  # properties/json keys may be appended by the installer
                continue
            txt = target.read_text(encoding="utf-8")
            for key in patch["set"]:
                if not re.search(rf"^\s*{re.escape(key.rsplit('.', 1)[-1])}\s*=", txt, re.M):
                    print(f"WARN: {patch['file']}: key {key} not found")

    # --- collect files: (arcname, source Path or bytes, feature) ---
    entries = [(f"mods/{j.name}", j, jar_feature.get(j.name)) for j in jars]
    for tree in TREES:
        root = mc / tree
        for p in sorted(root.rglob("*")) if root.exists() else []:
            arc = p.relative_to(mc).as_posix()
            if p.is_file() and p.suffix.lower() not in SKIP_EXT and arc not in SKIP_FILES:
                entries.append((arc, p, None))
    entries += [(f"resourcepacks/{p.name}", p, pack_feature.get(p.name)) for p in pack_files]
    entries.append(("options.txt", options.encode("utf-8"), None))

    # --- server address leak check ---
    addrs = server_addresses(mc)
    for arc, src, _ in entries:
        if Path(arc).suffix.lower() not in TEXT_EXT:
            continue
        text = (src if isinstance(src, bytes) else src.read_bytes()).decode("utf-8", "ignore").lower()
        for addr in addrs:
            if addr in text:
                fail(f"server address found in {arc}")

    # --- summary ---
    counts = {}
    total = 0
    for arc, src, fid in entries:
        counts[fid or "always"] = counts.get(fid or "always", 0) + 1
        total += len(src) if isinstance(src, bytes) else src.stat().st_size
    print(f"\n{len(entries)} files, {total / 1e6:.0f} MB uncompressed; {len(addrs)} server address(es) checked")
    for k, v in sorted(counts.items()):
        print(f"  {k:10} {v}")
    if errors:
        print(f"\nFAILED: {len(errors)} error(s)")
        return 1
    if a.dry_run:
        print("\nDry run OK, nothing written.")
        return 0

    # --- write objects + manifest ---
    objs = out / "objects"
    objs.mkdir(parents=True, exist_ok=True)
    version = a.version or auto_version(a.publish, out)
    files, members = [], []
    for arc, src, fid in entries:
        if isinstance(src, bytes):
            digest, size = hashlib.sha256(src).hexdigest(), len(src)
        else:
            digest, size = sha256_file(src), src.stat().st_size
        entry = {"path": arc, "sha256": digest, "size": size, "feature": fid, "asset": None, "in": None}
        if arc.startswith(("mods/", "resourcepacks/")) and not isinstance(src, bytes):
            entry["asset"] = asset_name(digest, src.name)
            dest = objs / entry["asset"]
            if not (dest.exists() and dest.stat().st_size == size):  # sha is in the name
                shutil.copy2(src, dest)
        else:
            members.append((arc, src, digest))
        files.append(entry)
    bhex = hashlib.sha256("\n".join(sorted(f"{arc}:{d}" for arc, _, d in members)).encode()).hexdigest()[:12]
    bname = f"configs-{bhex}.zip"
    if not (objs / bname).exists():
        write_bundle(objs / bname, [(arc, src) for arc, src, _ in members])
    for e in files:
        if e["asset"] is None:
            e["in"] = bname
    bundle = {"asset": bname, "sha256": sha256_file(objs / bname), "size": (objs / bname).stat().st_size}
    names = {e["asset"] for e in files if e["asset"]} | {bname}
    for p in objs.iterdir():  # stale objects from earlier builds
        if p.name not in names:
            p.unlink()
    (out / "pack.zip").unlink(missing_ok=True)  # format 1 leftover
    manifest = {
        "format": 2,
        "pack_version": version,
        "minecraft": spec["minecraft"],
        "neoforge": spec["neoforge"],
        "base_url": RELEASE_URL if a.publish else "objects/",
        "bundles": [bundle],
        "files": files,
        "features": [{k: f[k] for k in ("id", "name", "desc", "contents", "recommended")} for f in features],
        "patches_when_off": {f["id"]: f["patches"] for f in features if f.get("patches")},
        "potato_options": spec["potato_options"],
        "keep_on_update": spec["keep_on_update"],
        # The nerdupdate mod runs this exe after the game closes; it refuses to without a matching hash.
        "installer_sha256": sha256_file(out / EXE) if (out / EXE).exists() else None,
    }
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    size = sum((objs / n).stat().st_size for n in names)
    print(f"\nWrote {version}: {len(names)} objects ({size / 1e6:.0f} MB, bundle {bundle['size'] / 1e6:.1f} MB) "
          f"in {objs} + manifest.json")
    if a.publish:
        old = live_manifest()  # before publish() replaces it
        publish(out, names, a.prune)
        announce(old, manifest)
    else:
        print("Local build (base_url objects/). Publish with --publish.")
    return 0


if __name__ == "__main__":
    assert scrub_options("lastServer:x\nkey_a:1\nkey_a:2\nfov:0") == "key_a:1\nfov:0\n"
    assert scrub_options("key_key.punchy.inspect:key.mouse.middle\n").endswith("key_key.nerdanimations.inspect:key.mouse.middle\n")
    assert asset_name("abcdef0123456789", "Fluid & Foolish 1.0+x.zip") == "abcdef0123-Fluid___Foolish_1.0_x.zip"
    _m = lambda *ns: {"files": [{"path": "mods/" + n} for n in ns]}
    assert mod_changes(_m("create-6.0.9.jar", "old-1.0.jar", "Enhanced-Celestials-2-Core-NeoForge-1.21.1-2.0.3.3.jar"),
                       _m("create-6.0.10.jar", "new-2.0.jar", "Enhanced-Celestials-2-Core-NeoForge-1.21.1-2.0.3.3.jar")) \
        == (["new-2.0.jar"], ["create-6.0.10.jar"], ["old-1.0.jar"])
    sys.exit(main())
