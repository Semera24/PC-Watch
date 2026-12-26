# PC Watch

See, clean and control your Windows PC from one colorful window.

## Download

Get **PC.Watch.exe** from the [latest release](https://github.com/Semera24/PC-Watch/releases/latest) and double-click it. There is nothing to install. It needs 64-bit Windows 10 or 11.

The app is not signed, so Windows may show "Windows protected your PC". Select **More info**, then **Run anyway**. If Smart App Control is on, Windows may block it completely.

## What it does

| Tool | What you can do |
|---|---|
| Health | See a score out of 100, what lowers it, and the temperature, battery and disk condition |
| Clean up | Remove temporary files, browser caches, developer caches, old project builds and Android virtual phones |
| Boost | Close the background apps you choose, and open them again afterwards |
| Disk map | See which folders fill the disk |
| Uninstall apps | Open an app's uninstaller, then find folders it left behind |
| Apps and memory | See what uses RAM; pause, stop, restart or run apps |
| Auto-start | Choose what starts with Windows |
| Large and duplicate files | Find big files and exact copies |
| Small window and limits | Keep RAM and processor use in view, and warn about or close an app that uses too much RAM |
| Security | Look for common signs of malware, and check the antivirus and firewall |
| Internet connections, Open ports | See which programs use the network |

## Good to know

- **Ctrl+Alt+W** shows and hides the small window. The shield icon near the clock opens PC Watch; right-click it for quick actions.
- **Clean up deletes for good.** It shows a list and sizes, and asks before it deletes anything. Other tools move files to the Recycle Bin.
- PC Watch works alongside your antivirus and does not replace it.
- It has no account, no ads and no tracking, and it does not send your data anywhere. "Search the web" opens Bing with the program's name, only when you select it.
- The window talks to the app only inside your PC (`127.0.0.1:8765`), with a new secret key each time it starts.
- Settings and the activity log are kept in `%LOCALAPPDATA%\PC Watch`.

To remove PC Watch, untick **Start with Windows**, select **Stop monitoring**, then delete the .exe and the folder above.

## Run or build from source

It needs Python 3.12 or later, and no other packages.

```powershell
python server.py                # run it
python test_rules.py            # tests
python test_tools.py
pip install pyinstaller
.\build.ps1                     # makes release\PC Watch.exe
```
