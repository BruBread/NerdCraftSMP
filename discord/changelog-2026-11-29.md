# Admin changelog, 2026-11-29 (about 01:00 to 13:00)

Everything below is untested in game unless it says otherwise. Most server items need a restart from the panel.

## Server (on the Ultraservers host and the Desktop\mcserver mirror)

- **New mods:** mowziesmobs 1.8.2, MutantMonsters 21.1.1, puzzleslib 21.1.66 (replaces 21.1.60), immersive_pillagers 0.1.5, immersive_gateways 0.0.8, immersive_melodies 0.8.5, hollowvale 0.1.2, playermob 0.135.0, peripheralfig 1.0.1 (He's Watching), aeronauticsdiscovery 2.4.0, createschematicchecker 3.30.63 (bundles TorqueAPI), create_grappling_hooks 1.3.0. Their common/server configs were uploaded too. PuzzlesLib 21.1.60 was moved to the host's /old-jars-2026-11-29.
- **He's Watching:** made ultra rare: spawn_chance_per_tick 5.0E-7, 2 h cooldown, no second appearance, lightning silhouette 0.3 %.
- **nerdportal 1.0.0 (new):** the End is sealed. Nobody can travel there, Eyes of Ender can't go into frames, and anyone in the End gets moved to their respawn point. Nether portals light through a 6 s ritual with a knockback blast. 15 % chance of a mob spilling out. Portals slowly turn the natural ground around them into Nether blocks.
- **Chunk palette crash:** the root cause is AntiXray engineMode 3, which writes to the live palette from a worker thread. AntiXray is off in config/antixray.toml (the original is in the .bak). xrayguard 1.0.0 is staged as the fix; turn AntiXray back on only after a crash-free session. Also set earlier: Lithium `mixin.chunk.no_locking=false` and `-Dmax.bg.threads=1`.
- **Villager trades:** villagerpacks/nerdcoins swaps every More Villagers emerald for numismatics:bevel. It only affects new villagers and new trade levels.
- **nerdinvite 1.0.7 and 1.0.8:** world events are broadcast in game chat, `[i]` item showcase in chat, Update Pings reaction role. #world-events was deleted and event posts go to #minecraft.
- **nanguard 1.1.0:** rope arrows hitting a Sable ship place the whole rope column (at least 10 blocks).
- **Mirror cleanup:** C2ME moved out of the mirror (it was already off the host). skywhales, OPaC, Chunky, chunky-offline and notimeout were copied in from the host. The mirror now matches the host (240 jars), except that the host still runs nerdlock 1.0.0 and the mirror has 1.0.1.

## Pack and client

- nerdcompass 1.1.0 to 1.2.0: coordinates on the compass bar, `/wp` waypoints (3 slots), `/deaths` (last 5).
- nerdupdate 1.0.0 (new): an update card on the title screen. It pre-downloads the pack and runs the installer after the game closes. It needs a pack publish with `installer_sha256` (commit 74ba1ab).
- Installer: keeps the player's own key binds (commit 84c3a3f). The exe is uploaded.
- Pack 2026.11.29-2 published (nerdcompass 1.1.0, nanguard 1.1.0).
- The new mods above are both-sided. **Friends can't join after the restart until the pack is published with them.**

## Local only

- saves\NerdFlat: a white-concrete void test world. Superflat is overridden by Aeroscapes and Still Life.

## Still open

- Restart the server, then publish the pack (publish.bat) right after.
- Test in game: portals, the End seal, villager bevels, world events in chat, `[i]`, rope arrows, the compass, `/deaths` and the update card.
- Re-enable AntiXray with xrayguard after a crash-free session.
- Upload nerdlock 1.0.1 to the host if you want the click sound there.
