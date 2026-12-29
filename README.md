<p align="center">
  <img src="images/orcavault.svg" width="72" height="72" alt="">
</p>
<h1 align="center">OrcaVault</h1>
<p align="center">Share OrcaSlicer profiles between computers through your printer’s Moonraker database.</p>
<p align="center">
  <a href="https://github.com/Lebartodev/OrcaVault/releases/latest/download/orcavault.py"><strong>Download orcavault.py</strong></a>
  · <a href="#install">Install</a>
  · <a href="#add-a-second-computer">Add a second computer</a>
  · <a href="https://github.com/Lebartodev/OrcaVault/releases">Release notes</a>
</p>

Say you’ve just dialled in a spool of ABS on the workshop PC. The next time you slice on your laptop, you want the same temperature and flow settings. OrcaVault keeps a shared copy of the profiles you choose, so you can pick up where you left off.

You can sync a printer, a filament, or a print profile. Everything else stays local. In the example below, both computers share the printer, Black ABS, the Fine print profile and its parent. Matte PLA and Natural PETG stay on this PC.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="images/profiles-dark.png">
  <img src="images/profiles.png" alt="OrcaVault in OrcaSlicer. Four of seven profiles are shared, including a parent profile required by Fine.">
</picture>

## Install

You need OrcaSlicer with **Plugins → Install local plugin** and a Moonraker instance that allows database reads and writes. The plugin runs inside OrcaSlicer. There’s no separate Python setup, printer service or firmware change.

1. Download [**orcavault.py**](https://github.com/Lebartodev/OrcaVault/releases/latest/download/orcavault.py) from the latest release. Keep the filename as it is.
2. In OrcaSlicer, open the menu next to **File** and choose **Plugins**. Click the arrow beside **Install plugin**, choose **Install local plugin**, then click the button and select the file.
3. Enable **Activate** for OrcaVault. Open the **OrcaVault** tab and check the printer name and Moonraker address.
4. Click **Connect**. If Orca asks for network access, verify the host before allowing it. Click **Retry** if prompted. On an empty server, confirm that you want to create a vault.
5. Open **Profiles**, check the profiles to share and click **Sync now**. Review any proposed changes before confirming.

Start with a spare profile while you get familiar with version 0.1. You can install it locally without an Orca Cloud subscription.

## Add a second computer

Install the same file on the second computer and connect to the **same Moonraker server**. Both computers need the relevant system presets installed in OrcaSlicer.

Open **Profiles → Only in storage**, select the profiles you want and click **Sync now**. If a local profile already exists with different settings, compare the two copies before choosing which one to keep. OrcaVault includes any required user-created parent profiles.

![Three profiles waiting to be applied on the second computer, including the parent of the Fine profile](images/second-computer.png)

**Pending restart** means Orca is still using the settings it loaded earlier. Save or discard your edits, click **Check before closing**, wait for the check to finish, then quit and reopen OrcaSlicer. The selected profiles should now read **In sync**.

## What happens when you edit a profile?

You can check and uncheck profiles freely. Your selection takes effect when you click **Sync now**. Once a profile is linked, saving it in OrcaSlicer starts a sync automatically. OrcaVault also checks at startup, on reconnect and about once a minute while Orca is running.

- **Offline** — saved edits stay in a local queue, even across a restart. OrcaVault retries when the connection returns.
- **Two edits to one profile** — if the shared copy changed while you were editing, review the proposed result before sending it. Independent changes can be combined.
- **Two edits to the same setting** — you choose which value to keep. The original, local and shared values appear side by side.

Here, both computers started at 0.18 mm. One saved 0.12 mm while the other saved 0.14 mm. Choosing **Your copy** keeps 0.14 mm. Nothing is sent until you click **Merge and send**.

![Choosing a layer height in the merge dialog](images/conflict.png)

### Review or undo a change

Open **History**, filter by profile and select two versions to compare them. You can restore a previous version from the same view. New vaults keep 25 versions per profile by default.

![The first and sixth versions of a print profile differ in layer height, infill and wall count](images/compare.png)

> [!IMPORTANT]
> Unchecking a linked profile and confirming the change moves the shared copy to **Trash** and stops sync for that profile on all computers. Local copies remain. You have 30 days to restore the shared copy. To pause sync on just one computer, deactivate the plugin there.

## Connection and privacy

OrcaVault uses the active printer’s Moonraker address. You can override it in the tab without editing the printer profile. When connecting by hostname, OrcaVault remembers the verified IP and checks the vault ID before reusing it.

The shared database contains profile settings and revision history. Printer connection details stay on each computer. For API key or JWT authentication, use HTTPS. Credentials stay in memory for the session, so you’ll need to enter them again after restarting OrcaSlicer. Review incoming custom G-code before accepting it.

## Update or remove

Close other OrcaSlicer windows first. To update, install the new `orcavault.py` through **Install local plugin**, confirm replacement and check **Activate**. Restart OrcaSlicer before opening more windows.

To remove the plugin, right-click OrcaVault in **Plugins** and choose the removal option. Your local profiles and Moonraker vault remain. Keep the `.orcavault` folder in the OrcaSlicer data directory if you plan to reinstall. It holds the device identity, settings and pending edits.

If a child profile got stuck in 0.1.0 after a save, update both computers to 0.1.1 or later and reconnect to the same vault. OrcaSlicer sometimes leaves a setting out of the file when it matches the parent. OrcaVault now checks the parent before clearing this error. Restart OrcaSlicer if prompted. If the profile still shows **Error**, compare the local and shared values before replacing either copy.

If OrcaVault asks you to check the parent and the `base` folder, update all computers to 0.1.3 or later. OrcaSlicer can store a custom filament and its parent in the same folder. Leave both files where OrcaSlicer saved them, select the child in **Profiles** and click **Sync now**. OrcaVault includes the parent if needed.

## Compatibility and testing

We tested the 0.1.1 build in two running copies of OrcaSlicer 2.5.5 on Windows 11 and an Ubuntu VM. Both used separate test profiles and shared one simulated Moonraker server. We recovered a child profile that had stopped syncing in 0.1.0, edited it on both computers and resolved a conflict over layer height. All five profiles matched the vault after restart.

The test used prepared plugin folders. We tested the **Install local plugin** workflow separately with earlier builds on Windows 11 and OrcaSlicer 2.5.4.

<details>
<summary>Build and run the test suite</summary>

Use Python 3.12 and Node.js 24 from the repository root. The plugin itself uses the Python standard library.

```sh
python ui/build.py
python tests/check.py
```

The local installation file is `dist/orcavault.py`. The tests use temporary profiles and a local Moonraker simulator. Windows also runs the legacy installer and upgrade checks.

</details>
