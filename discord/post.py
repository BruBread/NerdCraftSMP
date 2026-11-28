"""Post or update the NERDCRAFT SMP info messages (welcome, rules, how-to-join) as the bot.

    python discord/post.py            # post new / edit existing messages in place
    python discord/post.py --dry      # show what would be posted
    python discord/post.py --webhook  # also create the #updates webhook for build_pack.py

Also makes the "Update Pings" role and the react-to-subscribe post in #updates (role id saved as
"ping_role"). nerdinvite's ReactRole hands the role out; build_pack.py pings it on every publish.

The bot token is read from Downloads\\yes.txt at run time and never written anywhere.
Message ids live in discord/messages.json so a rerun edits instead of reposting.
"""
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

GUILD = "1554107971154477199"
HERE = Path(__file__).resolve().parent
IDS = HERE / "messages.json"
WEBHOOK_FILE = HERE.parent / "installer" / "discord_webhook.txt"
SECRETS = Path.home() / "Downloads" / "yes.txt"
COLOR = 0xE8B64C  # NerdCraft gold
INSTALLER = "https://github.com/BruBread/NerdCraftSMP/releases/download/pack/NerdCraftInstaller.exe"
FIX = "https://github.com/BruBread/NerdCraftSMP/releases/download/pack/Connection-Fix.bat"

# file -> (channel name, link buttons, pin)
POSTS = {
    "welcome.md": ("welcome", [], True),
    "rules.md": ("rules", [], True),
    "how-to-join.md": ("how-to-join", [("Download installer", INSTALLER, "⬇️"),
                                       ("VirusTotal", "https://www.virustotal.com/gui/home/upload", "🛡️"),
                                       ("Connection fix", FIX, "🌐")], True),
    "update-pings.md": ("updates", [], True),
}
PING_ROLE = "Update Pings"
PING_EMOJI = "🔔"


def token():
    m = re.search(r"^\s*token\s*-\s*(\S+)", SECRETS.read_text(encoding="utf-8", errors="replace"), re.I | re.M)
    if not m:
        sys.exit(f"No 'token - ...' line in {SECRETS}")
    return m.group(1)


def api(tok, method, path, body=None):
    req = urllib.request.Request("https://discord.com/api/v10" + path, method=method,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Authorization": "Bot " + tok, "Content-Type": "application/json",
                                          "User-Agent": "DiscordBot (nerdcraft-post, 1.0)"})
    try:
        with urllib.request.urlopen(req) as r:
            raw = r.read()
            return json.loads(raw) if raw else None
    except urllib.error.HTTPError as e:
        if e.code == 429:
            time.sleep(json.loads(e.read())["retry_after"] + 0.5)
            return api(tok, method, path, body)
        if e.code == 404:
            return None
        sys.exit(f"{method} {path} -> {e.code}: {e.read().decode()}")


def embed(md, channels):
    """First '# ' line is the title; '#name' of a real channel becomes a clickable mention."""
    lines = md.strip().splitlines()
    title = lines[0][2:].strip() if lines and lines[0].startswith("# ") else None
    body = "\n".join(lines[1:] if title else lines).strip()
    body = re.sub(r"(?<![\w`])#([a-z0-9][a-z0-9-]*)", lambda m: f"<#{channels[m[1]]}>" if m[1] in channels else m[0], body)
    return {"title": title, "description": body, "color": COLOR}


def buttons(spec):
    if not spec:
        return []
    return [{"type": 1, "components": [{"type": 2, "style": 5, "label": label, "url": url, "emoji": {"name": emo}}
                                       for label, url, emo in spec]}]


def ping_role(tok, ids, chans):
    """Find or make the Update Pings role and put the bot's own bell on the subscribe post."""
    roles = {r["id"]: r for r in api(tok, "GET", f"/guilds/{GUILD}/roles")}
    role = roles.get(ids.get("ping_role")) or next((r for r in roles.values() if r["name"] == PING_ROLE), None)
    if not role:
        role = api(tok, "POST", f"/guilds/{GUILD}/roles",
                   {"name": PING_ROLE, "color": COLOR, "hoist": False, "mentionable": False})
        print(f"created role {PING_ROLE}")
    ids["ping_role"] = role["id"]
    if ids.get("update-pings.md"):
        emo = urllib.parse.quote(PING_EMOJI)
        api(tok, "PUT", f"/channels/{chans['updates']}/messages/{ids['update-pings.md']}/reactions/{emo}/@me")


def main():
    dry = "--dry" in sys.argv
    tok = token()
    chans = {c["name"]: c["id"] for c in api(tok, "GET", f"/guilds/{GUILD}/channels") if c["type"] in (0, 5)}
    ids = json.loads(IDS.read_text()) if IDS.exists() else {}
    for fname, (cname, btns, pin) in POSTS.items():
        if cname not in chans:
            print(f"skip {fname}: no #{cname} channel")
            continue
        body = {"embeds": [embed((HERE / fname).read_text(encoding="utf-8"), chans)], "components": buttons(btns)}
        if dry:
            print(f"--- #{cname}\n{json.dumps(body, ensure_ascii=False, indent=1)[:1500]}")
            continue
        cid, old = chans[cname], ids.get(fname)
        msg = api(tok, "PATCH", f"/channels/{cid}/messages/{old}", body) if old else None
        if msg:
            print(f"edited #{cname}")
        else:
            msg = api(tok, "POST", f"/channels/{cid}/messages", body)
            print(f"posted #{cname}")
            if pin:
                api(tok, "PUT", f"/channels/{cid}/pins/{msg['id']}")
        ids[fname] = msg["id"]
    if not dry:
        ping_role(tok, ids, chans)
        IDS.write_text(json.dumps(ids, indent=2) + "\n")
    if "--webhook" in sys.argv and not dry:
        if WEBHOOK_FILE.exists():
            print(f"webhook already in {WEBHOOK_FILE.name}")
        else:
            hook = api(tok, "POST", f"/channels/{chans['updates']}/webhooks", {"name": "NerdCraft Updates"})
            WEBHOOK_FILE.write_text(f"https://discord.com/api/webhooks/{hook['id']}/{hook['token']}\n")
            print(f"created #updates webhook -> {WEBHOOK_FILE} (git-ignored)")


if __name__ == "__main__":
    assert embed("# T\nsee #rules and `#x`", {"rules": "1"}) == {"title": "T", "description": "see <#1> and `#x`", "color": COLOR}
    main()
