#!/bin/bash
# Build "Trainer Master.app". Run this on a Mac, in the folder with launch_trainer_master.py,
# trainer_master_fr.py and the .lua files (and the games/ folder if you have one).
set -e
cd "$(dirname "$0")"
python3 -m pip install --upgrade pyinstaller pillow
DATA=()
[ -f trainer_master_fr.lua ] && DATA+=(--add-data "trainer_master_fr.lua:.")
[ -f puppet.lua ] && DATA+=(--add-data "puppet.lua:.")
if [ -f games/list.lua ]; then
  DATA+=(--add-data "games:games")
  echo "Building in these games:"; grep "0x" games/list.lua
else
  echo "WARNING: games/list.lua not found, so no game fingerprints will be built in. Run add_game.py first."
fi
python3 -m PyInstaller --noconfirm --windowed --name "Trainer Master" \
  --osx-bundle-identifier com.trainermaster.hub "${DATA[@]}" launch_trainer_master.py
[ -d "dist/Trainer Master.app" ] || { echo "BUILD FAILED: no app was created"; exit 1; }
echo "Built dist/Trainer Master.app"
echo "Keep the .app in the folder with your games folder and sprite packs: it uses the folder it sits in."
