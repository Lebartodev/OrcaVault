<p align="center">
  <img src="images/orcavault.svg" width="72" height="72" alt="">
</p>
<h1 align="center">OrcaVault</h1>
<p align="center">Sync selected OrcaSlicer profiles between computers through Moonraker.</p>
<p align="center">
  <a href="https://github.com/Lebartodev/OrcaVault/releases/latest/download/orcavault.py"><strong>Download orcavault.py</strong></a>
  · <a href="#install">Install</a>
  · <a href="#limits">Limits</a>
  · <a href="https://github.com/Lebartodev/OrcaVault/releases">Releases</a>
  · <a href="README.ru.md">Русский</a>
</p>

Tune a filament on your workshop PC, save it in OrcaSlicer and use the same settings on your laptop. Pick the printers, filaments and print profiles you want to share. OrcaVault includes required user presets and keeps a revision history in your printer’s Moonraker database.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="images/profiles-dark.png">
  <img src="images/profiles.png" alt="OrcaVault sharing four profiles, including the parent of 0.16 mm Fine">
</picture>

## Install

You need OrcaSlicer with **Install local plugin** and read/write access to the Moonraker database. The plugin runs inside OrcaSlicer. No separate Python installation, Orca Cloud subscription or extra service on the printer is required.

1. Download [**orcavault.py**](https://github.com/Lebartodev/OrcaVault/releases/latest/download/orcavault.py) from **Assets**. Keep the filename. The source archives are for development.
2. In OrcaSlicer, open the menu next to **File** and choose **Plugins**. Use the arrow beside **Install plugin** to select **Install local plugin**, then click the button and choose the file.
3. Enable **Activate** and open the **OrcaVault** tab. Verify the active printer, Moonraker address and [authentication method](#connection). Click **Connect**.
4. If OrcaSlicer requests network access, check the host before allowing it. Click **Retry** if prompted. Create the vault once, from the first computer.
5. In **Profiles**, select a spare profile and click **Sync now**. Review the proposed changes. Check for **In sync** before moving to the second computer.

### Add a second computer

Install the same release and the same system presets. Connect to the same Moonraker server. In **Profiles**, filter by **Only in storage**, select the profile and click **Sync now**. If a local copy differs, compare the values before confirming.

**Pending restart** means OrcaSlicer is still using the previous settings. Save or discard open edits, click **Check before closing** and wait for confirmation. Close OrcaSlicer from the OrcaVault tab and reopen it.

<details>
<summary>See which profiles will be created on the second computer</summary>

![Three incoming profiles, including a required parent](images/second-computer.png)

</details>

## Connection

Open **Settings → Authentication** to change how OrcaVault connects. Use the detected address or enter the server origin, for example `https://printer.local` or `http://printer.local:7125`. Omit paths, query strings and credentials. An address without a scheme defaults to HTTP.

| Method | When to use it |
| --- | --- |
| **No key** | Moonraker already permits this computer to read and write the `orcavault` namespace. |
| **API key** | Enter an existing Moonraker key in **Key or token**. OrcaVault sends it as `X-Api-Key`. |
| **JWT** | Paste an existing access token without the `Bearer` prefix. Replace it manually when it expires. |

> [!IMPORTANT]
> There is **no username/password login or automatic JWT renewal**. Keys and tokens require HTTPS over the network. OrcaVault reads the printer address from OrcaSlicer but does not import the printer’s key. Enter the secret again after a restart or failed connection. Protected connections stay paused until you reconnect.

## Everyday use

| When you… | What happens |
| --- | --- |
| Save a linked profile | OrcaVault checks for changes. Offline edits stay queued across restarts. |
| Edit on two computers | Review the proposed merge. If both edits affect the same setting, choose the value to keep before **Merge and send**. |
| Need an earlier setting | Open **History**, filter by profile and compare two revisions. New vaults keep 25 versions per profile by default. |
| Want to pause one computer | Deactivate OrcaVault on that computer. |

> [!WARNING]
> Unchecking a linked profile, clicking **Sync now** and confirming moves its shared copy to **Trash** and stops sync **on all computers**. Local files remain. Restore the shared copy within 30 days.

<details>
<summary>Resolve a conflict or compare revisions</summary>

Both computers started at 0.18 mm. Choose between the two edits before sending a new revision.

![Choosing a layer height in the merge dialog](images/conflict.png)

In **History**, select two revisions to see what changed before restoring a version.

![Layer height, infill and wall count across two revisions](images/compare.png)

</details>

## Limits

- Only the active printer syncs. You can browse other printers. Each computer needs the relevant system presets installed locally.
- The database holds profile settings and history. Review incoming custom G-code and keep independent backups. Connection fields stay local. Keep secrets and personal details out of names, notes and G-code. Free text can be shared with everyone who has access to the vault.
- Incoming changes can require a restart. Two computers can edit the same profile concurrently, so check the merge before continuing.
- API key and JWT handling were tested with a simulator. Authenticated HTTPS in an installed OrcaSlicer against a real Moonraker server remains unverified. Use a hostname or IPv4 address. IPv6 loopback is unreliable.
- Only user profiles in the 2.0–2.5 JSON format are accepted. On Linux, creating a profile requires a filesystem that supports hard links.
- The 0.1.4 two-way inheritance tests use simulated clients and Moonraker. The last full two-client test used 0.1.1 in OrcaSlicer 2.5.5 on Windows 11 and an Ubuntu VM with simulated Moonraker. The local installation dialog was tested separately on Windows with OrcaSlicer 2.5.4. macOS remains unverified.

## Update or remove

**Update all computers** before syncing inherited profiles. Save your work, close other OrcaSlicer windows and keep the `.orcavault` folder. Repeat the local installation, confirm replacement, check **Activate** and restart OrcaSlicer. The 0.1 series follows internal `1.0.0-rc.*` builds. The version number is lower and replacing those builds through the plugin manager is unverified.

**Remove** the plugin by right-clicking OrcaVault in **Plugins** and selecting the removal option. Your local profiles and Moonraker vault remain. Keep `.orcavault` in the OrcaSlicer data directory for device identity, settings and pending edits if you reinstall.

### Troubleshooting

| Symptom | Next step |
| --- | --- |
| Parent or `base` folder error | Update every client to 0.1.4 or later. Leave both files where OrcaSlicer saved them. Select the child and click **Sync now**. |
| Child stopped syncing after a save on 0.1.0 | Reconnect to the same vault with the new release. If **Error** remains, compare the copies before replacing either. |
| HTTP 401 or 403 | Check server permissions, the authentication method and token expiry. Re-enter the key or token before retrying. |
| Download returns 404 | Sign in to GitHub with an account that can access the repository and open [Releases](https://github.com/Lebartodev/OrcaVault/releases). |

[Build, test and release instructions](releases/README.md) · [GitHub Actions](https://github.com/Lebartodev/OrcaVault/actions/workflows/checks.yml)
