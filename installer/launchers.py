"""Launcher detection and setup for the NerdCraft installer (see PLAN.md)."""
import hashlib
import json
import os
import re
import shutil
import ssl
import subprocess
import tempfile
import urllib.request
import zipfile
from collections import deque
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
APPDATA = Path(os.environ.get("APPDATA", Path.home()))
LOCALAPPDATA = Path(os.environ.get("LOCALAPPDATA", Path.home()))
DOT_MC = APPDATA / ".minecraft"
STORE_PKG = LOCALAPPDATA / "Packages" / "Microsoft.4297127D64EC6_8wekyb3d8bbwe"
TL_DIR = APPDATA / ".tlauncher"
PRISM_DIR = APPDATA / "PrismLauncher"
UA = {"User-Agent": "NerdCraftInstaller"}
JAVA_URL = "https://api.adoptium.net/v3/binary/latest/21/ga/windows/x64/jre/hotspot/normal/eclipse"
NEOFORGE_URL = "https://maven.neoforged.net/releases/net/neoforged/neoforge/{v}/neoforge-{v}-installer.jar"


class LauncherError(Exception):
    pass


# Same G1 tuning SKlauncher uses; G1NewSizePercent needs the experimental unlock.
G1_ARGS = ("-XX:+UseG1GC -XX:+UnlockExperimentalVMOptions -XX:G1NewSizePercent=20 "
           "-XX:G1ReservePercent=20 -XX:MaxGCPauseMillis=50 -XX:G1HeapRegionSize=16M")


def system_ram_gb() -> float:
    import ctypes

    class MEMORYSTATUSEX(ctypes.Structure):
        _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
    s = MEMORYSTATUSEX(dwLength=ctypes.sizeof(MEMORYSTATUSEX))
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(s))
    return s.ullTotalPhys / 2**30


def heap_gb(ram_gb: float | None = None) -> int:
    """Max Java heap for this pack: 8 GB PC -> 4, 12 GB -> 5, 16 GB+ -> 6.
    Windows reports a bit under the sticker size (an 8 GB laptop shows ~7.4), hence the cut-offs."""
    ram = system_ram_gb() if ram_gb is None else ram_gb
    return 4 if ram < 11 else 5 if ram < 15 else 6


def java_args(ram_gb: float | None = None) -> str:
    return f"-Xmx{heap_gb(ram_gb)}G {G1_ARGS}"


@dataclass
class Launcher:
    id: str
    name: str
    found: bool
    mc_dir: Path | None


def _ini_value(path: Path, key: str) -> str | None:
    try:
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            k, sep, v = line.partition("=")
            if sep and k.strip() == key:
                return v.strip()
    except OSError:
        pass
    return None


def tlauncher_gamedir() -> Path:
    v = _ini_value(TL_DIR / "tlauncher-2.0.properties", "minecraft.gamedir")
    # .properties escapes ':' and '\' with a backslash
    return Path(re.sub(r"\\(.)", r"\1", v)) if v else DOT_MC


def _prism_instances() -> Path:
    v = _ini_value(PRISM_DIR / "prismlauncher.cfg", "InstanceDir") or "instances"
    p = Path(v)
    return p if p.is_absolute() else PRISM_DIR / p


def detect() -> list[Launcher]:
    official = (DOT_MC / "launcher_profiles.json").exists() or STORE_PKG.exists()
    return [
        Launcher("official", "Official Minecraft Launcher", official, DOT_MC),
        Launcher("sk", "SKlauncher", (DOT_MC / "sklauncher").is_dir(), DOT_MC),
        Launcher("tl", "TLauncher", TL_DIR.is_dir(), tlauncher_gamedir()),
        Launcher("prism", "Prism Launcher", PRISM_DIR.is_dir(), _prism_instances()),
    ]


def launcher_running() -> list[str]:
    try:
        out = subprocess.run(["tasklist", "/fo", "csv", "/nh"], capture_output=True, text=True,
                             creationflags=NO_WINDOW).stdout.lower()
    except OSError:
        return []
    names = {"minecraftlauncher.exe": "Minecraft Launcher", "minecraft.exe": "Minecraft Launcher",
             "tlauncher.exe": "TLauncher", "sklauncher.exe": "SKlauncher", "prismlauncher.exe": "Prism Launcher"}
    return sorted({label for exe, label in names.items() if f'"{exe}"' in out})


def _java_major(java: Path) -> int | None:
    try:
        r = subprocess.run([str(java), "-version"], capture_output=True, text=True, timeout=20,
                           creationflags=NO_WINDOW)
    except (OSError, subprocess.SubprocessError):
        return None
    m = re.search(r'version "(\d+)(?:\.(\d+))?', r.stderr + r.stdout)
    if not m:
        return None
    major = int(m.group(1))
    return int(m.group(2) or 0) if major == 1 else major  # "1.8.0" -> 8


def _java_candidates() -> list[Path]:
    globs = [
        (DOT_MC / "runtime", "*/windows-x64/*/bin/java.exe"),
        (STORE_PKG / "LocalCache" / "Local" / "runtime", "*/windows-x64/*/bin/java.exe"),
        (TL_DIR / "jvms", "*/bin/java.exe"),
        (PRISM_DIR / "java", "*/bin/java.exe"),
        (PRISM_DIR / "java", "*/*/bin/java.exe"),
    ]
    out = [p for base, g in globs if base.is_dir() for p in sorted(base.glob(g))]
    if os.environ.get("JAVA_HOME"):
        out.append(Path(os.environ["JAVA_HOME"]) / "bin" / "java.exe")
    if shutil.which("java"):
        out.append(Path(shutil.which("java")))
    return [p for p in out if p.exists()]


def find_java(min_major: int = 21) -> Path | None:
    for p in _java_candidates():
        major = _java_major(p)
        if major and major >= min_major:
            return p
    return None


def _curl(url: str, dest: Path) -> None:
    # Python's OpenSSL can pick an expired cert from the Windows store (seen with Let's Encrypt YE1 on
    # maven.neoforged.net); Windows' own curl.exe builds the chain with schannel and works.
    curl = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "curl.exe"
    r = subprocess.run([str(curl), "-fsSL", "-A", UA["User-Agent"], "-o", str(dest), url],
                       capture_output=True, text=True, creationflags=NO_WINDOW)
    if r.returncode != 0:
        raise LauncherError(f"Couldn't download {url.rsplit('/', 1)[-1]}: {r.stderr.strip()}")


def _download(url: str, dest: Path, progress=None) -> Path:
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60) as r, open(dest, "wb") as f:
            total, done = int(r.headers.get("Content-Length") or 0), 0
            while chunk := r.read(1 << 16):
                f.write(chunk)
                done += len(chunk)
                if progress:
                    progress(done, total)
    except OSError as e:
        if isinstance(getattr(e, "reason", None), ssl.SSLCertVerificationError):
            _curl(url, dest)
            return dest
        raise LauncherError(f"Couldn't download {url.rsplit('/', 1)[-1]}: {e}") from e
    return dest


def download_java(dest: Path, progress=None) -> Path:
    dest.mkdir(parents=True, exist_ok=True)
    z = _download(JAVA_URL, dest / "jre21.zip", progress)
    try:
        with zipfile.ZipFile(z) as zf:
            zf.extractall(dest)
    except zipfile.BadZipFile as e:
        raise LauncherError("The Java download was broken. Try again.") from e
    z.unlink()
    java = next(dest.rglob("bin/java.exe"), None)
    if not java:
        raise LauncherError("Downloaded Java, but couldn't find java.exe in it.")
    return java


def install_neoforge(java: Path, mc_dir: Path, version: str, log) -> str:
    vid = f"neoforge-{version}"
    if (mc_dir / "versions" / vid / f"{vid}.json").exists():
        log(f"NeoForge {version} is already installed")
        return vid
    mc_dir.mkdir(parents=True, exist_ok=True)
    prof = mc_dir / "launcher_profiles.json"
    if not prof.exists():
        prof.write_text('{"profiles": {}}', encoding="utf-8")
    with tempfile.TemporaryDirectory() as tmp:
        url = NEOFORGE_URL.format(v=version)
        jar = _download(url, Path(tmp) / f"{vid}-installer.jar")
        sha1 = _download(url + ".sha1", Path(tmp) / "jar.sha1").read_text().split()[0].strip().lower()
        if hashlib.sha1(jar.read_bytes()).hexdigest() != sha1:
            raise LauncherError("The NeoForge installer download didn't match its checksum. Try again.")
        log(f"Running NeoForge {version} installer...")
        p = subprocess.Popen([str(java), "-jar", str(jar), "--install-client", str(mc_dir)], cwd=tmp,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                             errors="replace", creationflags=NO_WINDOW)
        tail = deque(maxlen=15)
        for line in p.stdout:
            if line.strip():
                log(line.rstrip())
                tail.append(line.rstrip())
        if p.wait() != 0:
            raise LauncherError(f"The NeoForge installer failed (exit code {p.returncode}):\n" + "\n".join(tail))
    if not (mc_dir / "versions" / vid / f"{vid}.json").exists():
        raise LauncherError("The NeoForge installer finished but NeoForge isn't there.")
    return vid


def add_profile(mc_dir: Path, game_dir: Path, version_id: str, name: str = "NerdCraft") -> None:
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    files = [mc_dir / "launcher_profiles.json", mc_dir / "launcher_profiles_microsoft_store.json"]
    if not any(f.exists() for f in files):
        files[0].write_text('{"profiles": {}}', encoding="utf-8")
    for f in files:
        if not f.exists():
            continue
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            raise LauncherError(f"Couldn't read {f.name}. Is the launcher open?") from e
        shutil.copy2(f, f.with_name(f.name + ".nerdcraft-bak"))
        old = data.setdefault("profiles", {}).get("nerdcraft", {})
        data["profiles"]["nerdcraft"] = {**old, "name": name, "type": "custom", "lastVersionId": version_id,
                                         "gameDir": str(game_dir), "icon": "Furnace", "javaArgs": java_args(),
                                         "created": old.get("created", now), "lastUsed": now}
        f.write_text(json.dumps(data, indent=2), encoding="utf-8")


def backup_for_tlauncher(game_dir: Path, log) -> Path:
    backup = game_dir / f"nerdcraft-backup-{date.today().isoformat()}"
    for item in ("mods", "config", "options.txt", "resourcepacks"):
        src = game_dir / item
        if not src.exists():
            continue
        dst = backup / item
        n = 1
        while dst.exists():  # second run on the same day
            dst, n = backup / f"{item}.{n}", n + 1
        backup.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(dst))
        log(f"Moved {item} to {dst}")
    return backup


def create_prism_instance(instances_dir: Path, game_dir: Path, mc: str, neoforge: str,
                          name: str = "NerdCraft") -> Path:
    inst = instances_dir / name
    inst.mkdir(parents=True, exist_ok=True)
    cfg = inst / "instance.cfg"
    if not cfg.exists():
        cfg.write_text(f"InstanceType=OneSix\nname={name}\niconKey=default\n", encoding="utf-8")
    mem = {"OverrideMemory": "true", "MaxMemAlloc": str(heap_gb() * 1024),
           "OverrideJavaArgs": "true", "JvmArgs": G1_ARGS}
    lines = [l for l in cfg.read_text(encoding="utf-8").splitlines() if l.partition("=")[0] not in mem]
    cfg.write_text("\n".join(lines + [f"{k}={v}" for k, v in mem.items()]) + "\n", encoding="utf-8")
    pack = {"formatVersion": 1, "components": [
        {"uid": "net.minecraft", "version": mc, "important": True},
        {"uid": "net.neoforged", "version": neoforge}]}
    (inst / "mmc-pack.json").write_text(json.dumps(pack, indent=4), encoding="utf-8")
    link = inst / "minecraft"
    if link.exists() and Path(os.path.realpath(link)) == Path(os.path.realpath(game_dir)):
        return inst
    if link.exists():
        raise LauncherError(f"Prism instance folder {link} already exists. Delete it and try again.")
    r = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(game_dir)], capture_output=True,
                       creationflags=NO_WINDOW)
    if r.returncode != 0 or not link.exists():
        shutil.copytree(game_dir, link)  # ponytail: copy goes stale on update; installer re-copies each run
    return inst


if __name__ == "__main__":
    for l in detect():
        print(l)
    print("running:", launcher_running())
    java = find_java()
    print("java:", java, _java_major(java) if java else None)
    assert java and _java_major(java) >= 21
    assert [heap_gb(r) for r in (7.4, 7.9, 11.8, 15.4, 31.9)] == [4, 4, 5, 6, 6]
    print("ram:", round(system_ram_gb(), 1), "GB ->", java_args())

    with tempfile.TemporaryDirectory() as t:
        t = Path(t)
        mc, game = t / "mc", t / "game"
        mc.mkdir(), game.mkdir()
        (game / "marker.txt").write_text("x")
        (mc / "launcher_profiles.json").write_text(json.dumps(
            {"profiles": {"keep": {"name": "Other"}}, "settings": {"x": 1}}))
        add_profile(mc, game, "neoforge-21.1.258")
        add_profile(mc, game, "neoforge-21.1.258")  # idempotent
        d = json.loads((mc / "launcher_profiles.json").read_text())
        assert d["settings"] == {"x": 1} and d["profiles"]["keep"] == {"name": "Other"}
        assert d["profiles"]["nerdcraft"]["gameDir"] == str(game)
        assert d["profiles"]["nerdcraft"]["javaArgs"].startswith("-Xmx")
        assert (mc / "launcher_profiles.json.nerdcraft-bak").exists()

        (mc / "mods").mkdir(); (mc / "options.txt").write_text("a:b")
        b = backup_for_tlauncher(mc, print)
        assert (b / "mods").is_dir() and (b / "options.txt").exists() and not (mc / "mods").exists()

        inst = create_prism_instance(t / "instances", game, "1.21.1", "21.1.258")
        assert (inst / "minecraft" / "marker.txt").exists()
        assert json.loads((inst / "mmc-pack.json").read_text())["components"][1]["version"] == "21.1.258"
        create_prism_instance(t / "instances", game, "1.21.1", "21.1.258")  # re-run keeps junction
        cfg = (inst / "instance.cfg").read_text()
        assert cfg.count("MaxMemAlloc=") == 1 and "OverrideMemory=true" in cfg and "name=NerdCraft" in cfg
        os.rmdir(inst / "minecraft")  # remove junction only, never the target

        vid = install_neoforge(java, t / "nf", "21.1.258", lambda s: None)
        assert (t / "nf" / "versions" / vid / f"{vid}.json").exists()
        print("NeoForge temp install ok:", vid)
    print("self-check ok")
