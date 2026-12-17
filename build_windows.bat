@echo off
rem Build "Trainer Master.exe". Run this in the folder with launch_trainer_master.py and trainer_master_fr.py.
cd /d "%~dp0"
if not exist launch_trainer_master.py ( echo launch_trainer_master.py is not in this folder. & pause & exit /b 1 )
if not exist trainer_master_fr.py ( echo trainer_master_fr.py is not in this folder. & pause & exit /b 1 )
py -3 -m pip install --upgrade pyinstaller pillow
if errorlevel 1 ( echo. & echo Could not install pyinstaller/pillow. & pause & exit /b 1 )
set DATA=
if exist trainer_master_fr.lua set DATA=%DATA% --add-data "trainer_master_fr.lua;."
if exist puppet.lua set DATA=%DATA% --add-data "puppet.lua;."
if not exist games\list.lua ( echo. & echo WARNING: games\list.lua not found, so no game fingerprints will be built in. Run add_game.py first. & echo. ) else (
  set DATA=%DATA% --add-data "games;games"
  echo Building in these games:
  findstr /R /C:"0x" games\list.lua
)
py -3 -m PyInstaller --noconfirm --onefile --windowed --name "Trainer Master" %DATA% launch_trainer_master.py
if errorlevel 1 ( echo. & echo BUILD FAILED. Copy the red/ERROR lines above and send them to me. & pause & exit /b 1 )
if not exist "dist\Trainer Master.exe" ( echo. & echo BUILD FAILED: no exe was created. & pause & exit /b 1 )
echo.
echo Built dist\Trainer Master.exe
echo Put your sprite packs and games folder next to the .exe
pause
