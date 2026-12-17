# Trainer Master

A two-player mod launcher for Pokémon FireRed on [mGBA](https://mgba.io/). Player 1 plays through the game, and Player 2 builds the teams of the trainers Player 1 battles, using Pokémon from Player 2’s own game.

Play in two windows on one computer, or online with a room code.

## Features

- **Player-built opponents.** When Player 1 enters a trainer battle, Player 2 picks the enemy team from their PC boxes.
- **Themed trainers.** Gym Leaders, the Elite Four and many trainer classes only accept matching types. Brock takes Rock, Misty takes Water, and so on.
- **Permadeath.** Fainted Pokémon are recorded as dead for the rest of the run.
- **Super Rare Candy.** Knocking out one of Player 1’s Pokémon earns Player 2 money and two candies, each of which levels a Pokémon to the level cap.
- **Shared progress.** Badges and key story progress carry over from Player 1 to Player 2.
- **Run manager.** Keep separate local and online runs, each with its own saves and records.
- **Save backups.** The latest `.sav` files are backed up on every launch.

## What you need to play:
- [mGBA](https://mgba.io/downloads.html) 0.10 or newer (Lua scripting is required)
- The pre built Trainer Master.app or Trainer Master.exe 
- Your own legally obtained FireRed ROM

No ROMs are included.

## Requirements

- Windows or macOS
- You can build your own Trainer Master.exe and Trainer Master.app files with the proved build_mac.sh and build_mac.bat files or choose to run the game directly with the source files using the Trainer Master.bat
- You can also download the newest release which comes with the prebuild .exe and .app that you can run without any set up needed

## If you want to build your own .exe or .app your will need:     
- Python 3.8 or newer, with Tkinter
- [Pillow](https://pypi.org/project/pillow/)


## Installation

```bash
git clone https://github.com/YOUR-USERNAME/trainer-master.git
cd trainer-master
pip install pillow
```

Then start the launcher:

- **Windows:** double-click `Trainer Master.bat`
- **macOS:** run `python3 launch_trainer_master.py`

On first launch, select your mGBA application. The choice is saved.

### macOS permissions

The launcher loads the Lua script by controlling mGBA. Under **System Settings > Privacy & Security**, allow the app running the launcher (for example, Terminal) in both **Accessibility** and **Automation**.

## How to play

### Local (one computer)

1. Click **+ New Local Run** and name it.
2. Select a ROM for Player 1, then one for Player 2.
3. Click **Launch Local 2-Window Co-Op**.

Two mGBA windows open with the team picker between them. Don’t touch the mouse or keyboard while the scripts load.

### Online

1. Each player clicks **+ New Online Run** and selects their own ROM.
2. Player 1 clicks **Host Online (P1)**. Player 2 clicks **Join Online (P2)**.
3. Exchange room codes, paste your friend’s code and click **Connect**.

Player 1’s game opens once Player 2 has connected to the hub. Keep the connection window open while you play.

> **Privacy:** a room code contains your public IP address and port, and game traffic is not encrypted. Only share codes with people you trust.

### The team picker

| Action | Result |
| --- | --- |
| Left-click a Pokémon | Add it to or remove it from the team |
| Right-click a Pokémon | View its summary |
| **Send team** | Send your picks to Player 1’s battle |
| **Use original team** | Keep the trainer’s normal team |
| **Use Super Rare Candy** | Toggle candy mode, then click a Pokémon |

Double battles need at least two picks.

## Sprites (optional)

The picker works without images, showing names in place of icons. To add artwork, place these next to the launcher (or next to the built app):

```
icons/          box icons, two animation frames side by side
front/          front sprites
front shiny/    shiny front sprites
item_icons.png  held item sheet
```

Name each sprite after its species, such as `bulbasaur.png`.

## Supporting other game versions

The launcher identifies each ROM by a fingerprint listed in `games/list.lua`, then loads `games/<name>/trainer_master_fr.lua`. Unrecognized ROMs use the default script, which may not work with heavily modified games.

## Building a standalone app

```bash
pip install pyinstaller pillow
pyinstaller "Trainer Master.spec"
```

The result is written to `dist/`. Build on the operating system you want to target.

## Project structure

| File | Purpose |
| --- | --- |
| `launch_trainer_master.py` | Run manager, mGBA automation and online connection |
| `trainer_master_fr.py` | Team picker and summary window |
| `trainer_master_fr.lua` | In-game script loaded by mGBA |
| `games/` | Per-game scripts and the ROM list |
| `Trainer Master.bat` | Windows shortcut |
| `Trainer Master.spec` | PyInstaller build settings |

Runs, saves and backups are stored in `profiles/`. Deleting a run also deletes its saves.

## Troubleshooting

- **The script didn’t load:** in mGBA, open **Tools > Scripting**, then **File > Load script** and choose games > original > `trainer_master_fr.lua`.
- **Online players can’t connect:** some routers and networks block direct connections. Try another network or a VPN that puts both players on the same virtual LAN.
- **The picker doesn’t open:** check that Pillow is installed and that nothing else is using port `8766`.

## Disclaimer

This is an unofficial fan project, not affiliated with or endorsed by Nintendo, Game Freak or The Pokémon Company.
