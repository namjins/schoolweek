# Schoolweek

Schoolweek is a dashboard you run on your own computer. It connects to **one Canvas account**: either a student's account or a parent/observer account linked to one or more students. Choose a student to see assignments grouped by class, filter by status, contact teachers, and print a checklist. For household sharing, run it with Docker on your home network. For one person on one computer, the local Python option does not need Docker.

**Which option should I choose?**

- Just want a look? [Try the sample dashboard](#try-the-demo-first).
- Want to use Schoolweek on one laptop or Chromebook? Choose [personal setup](#personal-setup-no-docker). You do not need Docker.
- Want family members to open it on other devices at home? Choose [Docker for household sharing](#first-time-setup-docker-for-household-sharing). The host computer must stay awake and Docker must keep running.

A **terminal** is a window where you enter instructions for your computer. The steps below show what to enter; press Enter after each line. Do not type the boxes around the commands. A **Canvas token** is a private access code that lets Schoolweek read your Canvas account. You will paste it only when the setup asks for it, and it will not appear as you type.

**Release status:** This version is being prepared for release. Student-account support, Windows setup, and Chromebook hosting still need testing on real devices and with real school accounts. The existing Mac observer setup has been used successfully. Each school's Canvas settings and permissions can differ.

## Windows and Mac desktop app

The desktop app guides you through personal, local-only setup. You do not need Git, Python, or Docker. Your school must allow Canvas access tokens; read the Canvas policy and privacy notes below before using or sharing Schoolweek.

1. Open the repository's [Releases page](https://github.com/namjins/schoolweek/releases). On Windows, run **Schoolweek-Windows-Setup.exe**, then open Schoolweek from the Start menu. The installer puts the app in `%LOCALAPPDATA%\Programs\Schoolweek` by default. On an Apple silicon Mac, open **Schoolweek-macos-15.pkg**, then open Schoolweek from Applications. Intel Macs are not supported by the desktop app for now.
2. Follow the window to enter your school's Canvas address, time zone, access token, and a four-character PIN. On a Mac, screen-reader users can choose **Setup → Accessible setup** in the menu bar for native dialogs.
3. Select **Start Schoolweek**. The dashboard opens in your browser. In the Schoolweek window, **Minimize to tray** on Windows or **Minimize to menu bar** on Mac hides the window and keeps the dashboard running. Use the Schoolweek icon to reopen the dashboard, show the window, or quit. Closing the Schoolweek window stops the dashboard.

The builds are currently unsigned and have not yet been tested on clean Windows and Mac computers. Windows SmartScreen or macOS Gatekeeper may block or warn about them. Follow your organization's device policies. The Windows and Mac ZIPs are also available. On Windows, extract the entire ZIP and keep `_internal` next to `Schoolweek.exe`. If either is missing, extract a fresh copy or use the installer. On Mac, extract the ZIP and move `Schoolweek.app` to Applications before opening it.

### Saved setup, reset, and sign-in

Schoolweek keeps your personal data in `%LOCALAPPDATA%\Schoolweek` on Windows or `~/.config/schoolweek-local` on Mac. It reuses that folder whether you open the installed app, the ZIP build, or the personal Python launcher. The folder contains your school address and time zone, Canvas token, verified Canvas account record, encrypted PIN and hidden choices, and encrypted assignment cache. Keep the data folder and its backups private. For token replacement, see the personal recovery instructions below.

To start from scratch, quit Schoolweek, open it again, and select **Reset setup…** before starting the dashboard. Confirm to move your old setup into a backup folder, then select **OK** to open a fresh setup window. Reinstalling the app or replacing its program files keeps your existing setup.

To run in the background automatically, start the dashboard in the packaged app and select **Start minimized when I sign in**. On your next sign-in, Schoolweek starts in the Windows tray or Mac menu bar without opening a browser tab. Clear the checkbox before moving the app. On Windows, expand the hidden icons beside the clock if needed. Right-click the icon for its menu or double-click it to show Schoolweek. On Mac, click the menu bar icon to open its menu.

On Windows, uninstall **Schoolweek** from **Settings → Apps → Installed apps**. On Mac, open **Uninstall Schoolweek** in Applications. The uninstaller quits Schoolweek first, including when it's minimized to the tray or menu bar, then removes the installed app and its sign-in entry. Choose to delete Canvas data if you also want to remove this user's saved setup, assignment cache, and any reset backups. To revoke a Canvas token, remove it separately in Canvas account settings.

Maintainers can run **Build desktop apps** in GitHub Actions or push a `v` tag to produce installers, portable ZIPs, and a matching source archive. After testing both builds on real devices, create a GitHub release separately and attach the tested files and source archive.

## Try the demo first

Download and extract the project, open its **static** folder, and double-click **index.html** to open it in a browser. The dashboard is designed to start with sample students and assignments; no Canvas account, Python, Docker, or internet connection is needed. You can explore the filters, class list, selection, and print checklist. Canvas contact links and hiding are disabled in the demo. Closing the page discards the sample selections. To use real information, follow one of the setup options below. Direct-file demo use still needs testing in representative browsers.

## Before you start

- A Mac, Windows PC, or Linux computer that can stay on while you use the dashboard. A Chromebook can view a household dashboard and may also run the personal setup using its Linux environment; see the Chromebook instructions below. A phone or tablet can view a household dashboard but cannot run it using these instructions.
- For **household sharing**, install and start [Docker Desktop](https://docs.docker.com/get-docker/desktop/). On Linux, Docker Engine with the Compose plugin can also be used. Windows users need Linux containers. For a **personal, local-only dashboard**, install Python instead; Docker is not needed.
- The web address your school uses for Canvas, for example `https://school.instructure.com`. Use the address of your own school, not the example.
- A student Canvas account, or a parent's Canvas **observer account** linked to the students you want to see. An observer account is a parent account that can view a student's Canvas courses. If you cannot see your student in Canvas itself, ask the school how to link the accounts first. The school must allow the account to create a token and access Canvas through other programs. School-issued or managed devices and accounts may have extra restrictions.
- For Docker household sharing, your computer's **local IPv4 address**, for example `192.168.1.10`. On a Mac, look in **System Settings → Network → your connected network**. On Windows, open PowerShell, run `ipconfig`, and look for **IPv4 Address** under the active Wi-Fi or Ethernet adapter. On Linux, check your network settings or run `hostname -I`. Choose a private address beginning with `192.168.`, `10.`, or `172.16.` through `172.31.`; do not use `127.0.0.1`.
- For terminal setup, your time zone in the form `Region/City`, such as `America/New_York`, `America/Chicago`, `America/Denver`, `America/Los_Angeles`, or `Europe/London`. The setup calls this an “IANA time zone.” Use the city that represents your time zone, even if you live in a different city. The desktop app offers a list of U.S. time zones instead. Scheduled refreshes use this setting, including daylight saving changes.

### Privacy and network access

Anyone who can reach the dashboard can view the connected account's student information **without signing in**. The four-character PIN protects hiding and unhiding; it does not protect the dashboard itself. The personal Python option listens only on the same computer; other processes on that computer can still access it. For Docker household sharing, traffic between devices and the dashboard uses unencrypted HTTP. Use a trusted network, do not forward port 8765 through your router, and check for UPnP, VPN, and firewall rules that might allow access from outside your home. Binding the app to a local address alone cannot rule out routed or forwarded access. The Canvas connection itself uses HTTPS.

A Canvas access token is sensitive: it can give access to the Canvas account. Treat it like a password. Never paste it into chat, email, a command line, a Git repository, or `.env`. Both setup options save it in a local file. The Docker option mounts that file into the container; it is not built into the Docker image. Local account administrators and Docker administrators may be able to read it. Use your computer's disk encryption if available.

**Canvas policy:** Instructure's [OAuth documentation](https://developerdocs.instructure.com/services/canvas/oauth2/file.oauth) says applications used by multiple users must use OAuth and should not ask other users to generate personal tokens. This project is intended to be self-hosted separately with one account per installation; the documentation does not clearly explain whether that is an exception. Confirm the applicable policy with Instructure and your school before sharing or relying on the token-based setup. This version does not implement OAuth.

## Get the project

Once the project is published on GitHub, open its repository page, select **Code → Download ZIP**, then open the downloaded ZIP and extract it to a folder you can find. Open the **extracted project folder**, the one containing `compose.yaml` and `setup.sh`. Keep this folder: it contains your local configuration, which is ignored by Git. If you use Git, you can clone the repository instead.

The computer must remain awake while the dashboard is in use. The Docker household option also requires Docker to be running; Docker can restart the dashboard automatically unless you explicitly stopped it.

## Create your Canvas token

1. Sign in to your own Canvas account using a browser. A student uses their own account; a parent uses their observer account.
2. Open **Account → Settings**. Under **Approved Integrations**, select **New Access Token** or **Add New Access Token**, if your school makes it available.
3. Give the token a recognizable purpose, follow the school's expiration rules, and create it. Copy the token when Canvas shows it. Leave the browser open until setup asks you to paste it; input is hidden. See [Instructure's token guide](https://community.instructure.com/en/kb/articles/662901-how-do-i-manage-api-access-tokens-in-my-user-account).

If you cannot create a token or your school blocks API access, contact the school's Canvas administrator. Schoolweek cannot bypass those restrictions. Tokens may expire or be revoked; see **Troubleshooting** below.

## First-time setup: Docker for household sharing

Start Docker Desktop and wait for it to finish starting before continuing. Open a terminal in the extracted project folder. The setup asks for your Canvas address, private local IPv4 address, time zone, token, and a four-character PIN. It gives the installation a private token file and a unique Compose project name so it has its own data volume. On Mac or Linux, if you point setup at an existing token file, it asks before making a private copy for the new installation.

### Mac or Linux

Open Terminal in the project folder. You can type `cd ` (including the space), drag the folder into Terminal, and press Return. Then run:

```sh
sh setup.sh
```

When prompted, paste the Canvas token and press Return. The token will not appear on screen. The last prompt asks for a four-character PIN twice. On a student's own installation, the student can choose the PIN; on a family installation, a parent can choose it.

### Windows

Open the project folder in File Explorer. Click the address bar, type `powershell`, and press Enter. In the PowerShell window, run:

```powershell
powershell -ExecutionPolicy Bypass -File .\setup-windows.ps1
```

This execution-policy setting applies only to the PowerShell process launched by the command. Follow the prompts; the token is hidden as you paste it. The script is designed for the built-in Windows PowerShell and creates the token file with access restricted to your Windows account. Windows setup still needs verification on a clean Windows machine.

### Open the dashboard

After setup finishes, open [http://127.0.0.1:8765](http://127.0.0.1:8765) on the host computer. On another device connected to the same trusted network, open `http://<local-IP>:8765`, replacing `<local-IP>` with the address you entered, for example `http://192.168.1.10:8765`. Do not type the angle brackets.

The first Canvas sync can take a few minutes. Choose a student when the list appears. Select the Schoolweek banner to return to the student chooser. Your Canvas token stays on the host computer; other devices do not need it. The program is designed for any number of students returned by the connected account, subject to Canvas permissions. The dashboard displays one student at a time.

## Personal setup: no Docker

Use this option when you want to open the dashboard only on the same laptop or computer. It does not offer access from other devices. It has its own token and settings, separate from the Docker setup.

1. Install Python 3.10 or newer from [python.org](https://www.python.org/downloads/) if it is not already installed. On Windows, install the Python launcher as well so the `py` command is available. On Linux you may also need the `python3-venv` package. On a Chromebook, first set up the [Linux development environment](https://support.google.com/chromebook/answer/9145439); some school-managed devices do not allow it. In the Debian-based Chromebook Linux terminal, run `sudo apt update` and then `sudo apt install python3 python3-venv` to install the Python tools if your administrator permits it. Enter each line separately and follow any prompts.
2. Open a terminal in the extracted project folder containing `run-local.py` and `requirements.txt`. On Mac or Linux, you can type `cd ` (including the space), drag that folder into the terminal, and press Return. On Windows, open the folder in File Explorer, click the address bar, type `powershell`, and press Enter. On a Chromebook, use the Files app to move the extracted project folder into **Linux files**, rename it `schoolweek`, then open the Linux terminal and enter `cd ~/schoolweek`. Make sure `run-local.py` is directly inside that folder. Create a private Python environment and install the required packages; this installation step needs an internet connection:

   **Mac, Linux, or Chromebook Linux:**

   ```sh
   python3 -m venv .venv
   .venv/bin/python -m pip install -r requirements.txt
   ```

   **Windows PowerShell:**

   ```powershell
   py -3 -m venv .venv
   .\.venv\Scripts\python.exe -m pip install -r requirements.txt
   ```

3. Start the personal dashboard:

   **Mac, Linux, or Chromebook Linux:**

   ```sh
   .venv/bin/python run-local.py
   ```

   **Windows PowerShell:**

   ```powershell
   .\.venv\Scripts\python.exe run-local.py
   ```

   The first run asks for your Canvas address, IANA time zone, Canvas token, and a four-character PIN. Token and PIN entry are hidden. Later runs use the saved configuration. Open [http://127.0.0.1:8765](http://127.0.0.1:8765) in the browser on that computer. Keep the terminal open; press **Ctrl+C** to stop. Run the start command again when needed.

On a Chromebook, ChromeOS normally forwards `localhost` to the Linux environment for access from Chrome, but this has not yet been verified on an actual Chromebook. Do not enable external port forwarding for a personal-only installation. The device must be awake and the Linux environment running for scheduled refreshes. A school administrator can restrict Linux, Python installation, network access, or Canvas tokens.

Personal data is saved in `~/.config/schoolweek-local` on Mac and Linux, including Chromebook Linux, or `%LOCALAPPDATA%\Schoolweek` on Windows. The token is plaintext protected by the operating system's user-account permissions. The snapshot, PIN, and hidden settings are encrypted. Personal mode is bound to `127.0.0.1` and does not provide network sharing. Windows permissions and Chromebook behavior still need verification on real devices. To replace a token or recover this setup, follow the steps below instead of editing files yourself.

## Replace a personal setup token

Use this when a token expires or you need a new one **for the same Canvas account**. This applies to the personal setup without Docker; for Docker, see Troubleshooting. If you want to use a different Canvas account, start a fresh personal setup as described in recovery below.

1. Stop Schoolweek: in its terminal window, press **Ctrl+C**. Leave the window open. If it is already stopped, open a terminal in the project folder as described in personal setup.
2. [Create a new Canvas token](#create-your-canvas-token). Copy it, but do not paste it into the terminal command.
3. Run the appropriate command below. When asked, paste the new token and press Enter. Nothing appears as you paste. Schoolweek checks the old saved data before changing anything.

   **Mac, Linux, or Chromebook Linux:**

   ```sh
   .venv/bin/python run-local.py --replace-token
   ```

   **Windows PowerShell:**

   ```powershell
   .\.venv\Scripts\python.exe run-local.py --replace-token
   ```

4. Schoolweek checks the new token with Canvas before saving it. Start Schoolweek normally and check that it refreshes and that your hidden assignments are still present. Once it works, revoke the old token in Canvas if it is still active and your school permits it.

If the terminal cannot hide your token while you type, Schoolweek stops without accepting it. Open a normal Terminal, PowerShell, or Chromebook Linux terminal window and try again.

Schoolweek keeps a protected local encryption secret so the PIN, hidden choices, and cached assignments remain readable after token replacement. For an existing installation, this secret is a copy of the original token; it can still grant Canvas access until that token is revoked. Keep the personal data folder private and back it up securely. Never share the token or encryption secret.

The first startup after upgrading an older personal installation needs a working token and internet access to record the original Canvas account. If the old token has already stopped working and the account has never been verified, Schoolweek cannot safely attach the saved data to a replacement token. Use `--start-fresh` to keep the old files in a backup while setting up again.

## Recover a personal setup

First stop Schoolweek with **Ctrl+C** and open a terminal in the project folder. Use the same prefix you used to start Schoolweek: `.venv/bin/python run-local.py` on Mac, Linux, or Chromebook Linux, or `.\.venv\Scripts\python.exe run-local.py` in Windows PowerShell. Add one of these options to the end of that command:

| Problem | Option and what to do |
| --- | --- |
| The Canvas address or time-zone configuration is missing or invalid | Add `--recover-config` and enter the verified address and time zone for the same Canvas account. If an older installation has no record of its original address, restore the original configuration from a backup before reusing its token. |
| The saved token is missing | If you have replaced the token using the steps above, add `--replace-token` and enter a new token. Otherwise, add `--restore-token` and enter the **original** token that was used to encrypt the saved data. Then use `--replace-token` to add a working token. |
| Your saved data cannot be opened after the encryption secret was lost or damaged | Add `--restore-key` and enter the original token that was used to encrypt the saved data. The program checks it against the saved data before replacing the encryption secret. Your current Canvas token does not change. |
| The original token is correct, but an unreadable saved assignment snapshot prevents recovery | Add `--set-aside-cache` and type `SET ASIDE` when asked. This moves the old encrypted snapshot to a backup in the same private data folder; it does not change your PIN or hidden choices. Retry recovery or start Schoolweek and refresh to get a new snapshot. Keep the backup private. |
| You no longer have the original token or a usable backup, or you want to switch Canvas accounts | Add `--start-fresh`. The program asks you to type `START FRESH`, then moves your old data into a backup folder and tells you its location. Run the normal start command to set up again. The new setup starts with no hidden choices or old PIN; assignments return after a successful Canvas sync. The backup may contain private information and tokens, so keep it secure. |

For example, on a Chromebook the first option is `.venv/bin/python run-local.py --recover-config`. Schoolweek checks saved data before starting so it does not overwrite it with the wrong encryption secret. If the original encryption secret and its backups are lost, existing encrypted hidden choices cannot be recovered. If both the configuration and token are missing, recover the configuration first, then use the token steps. Back up the entire personal data folder, including `canvas-account.json`. Do not post tokens, encryption secrets, or backup files when asking for help.

## Everyday use

- Select a count to filter by missing/overdue, zero score, low score, late, upcoming, or hidden. Classes without assignments to display are hidden from the list. Search for a class or choose it from **Jump to class** to show it anyway. **Show all** clears the status filter and search.
- Missing, late, zero, and low-score items default to the current grading period. Open **Options** to choose another grading period or **Period unknown** when needed. Upcoming assignments remain visible across periods. Older courses are hidden by default; **Options → Show older courses** includes them.
- Select individual assignments or **Select all shown**. A footer appears with **Print selected** to create a checklist grouped by class and **Hide selected** to hide work. Selections can include items outside the current filter. Switching students or entering or leaving the Hidden filter clears selections.
- Select assignments and choose **Hide selected**, then enter the PIN. Anyone can view the **Hidden** filter; unhiding also requires the PIN. Hiding changes the dashboard, not Canvas. A hidden item remains listed when it no longer needs attention if Canvas still returns it. An unhidden completed item does not appear in the regular list unless it needs attention again.
- Open **Options** and choose **Refresh** for an immediate update. Automatic refreshes run at 6:30 a.m., noon, 3 p.m., and 8 p.m. in the configured time zone. The Options menu shows the last successful refresh. A failed refresh leaves the last successful data visible. If a course temporarily fails to load during an otherwise successful refresh, the dashboard labels any work it retains from an earlier sync. If Canvas denies access to that course's submissions, the dashboard removes those assignments. A scheduled refresh is missed if the computer is asleep or the dashboard is stopped; for the personal setup, keep the terminal running.

For Docker, the encrypted snapshot and hidden settings are stored in a Docker volume. Docker derives the encryption key from the Canvas token, so changing that token makes existing settings and cache unreadable with the new token. Before saving a new snapshot, Schoolweek moves the unreadable one to a `snapshot-backup-*.enc` file in the same volume and shows the filename on the dashboard. For personal setup, use the guided replacement above to preserve access. Deleting the Docker volume permanently deletes saved settings and cache. `docker compose down` stops and removes the container but preserves the volume; do not add `-v` unless you intend to delete the data.

To recover assignment data from a Docker backup, open a private terminal in the project folder. Replace `BACKUP_FILENAME` below with the exact `snapshot-backup-*.enc` filename from the dashboard warning. If the warning is gone, list the volume's files with `docker compose run --rm --no-deps dashboard ls /data`.

```sh
docker compose run --rm --no-deps dashboard python /app/server.py --recover-snapshot BACKUP_FILENAME
```

Enter the original Canvas token when prompted. The command decrypts the archive and prints the recovered assignments as JSON. It leaves the archive, active snapshot, current token, and PIN settings in place. The output contains student information. Keep any copy private.

### Confirm the school address when upgrading Docker

New Docker setups record the school address before Schoolweek reads the token. If an existing installation asks you to confirm its address, check the original school address in Canvas or a trusted configuration backup. Make sure `SCHOOLWEEK_CANVAS_URL` in `.env` matches and the token file contains the original account's token. If `SCHOOLWEEK_SECRET_PATH` is missing, copy the original token file to a private file for this installation, keep access restricted to your user, and put the new file's absolute path in `.env`. Then run these commands from the project folder, substituting that original address.

```sh
docker compose build dashboard
docker compose run --rm --no-deps dashboard python /app/server.py --bind-canvas-origin https://school.example.edu
docker compose up -d
```

The confirmation command contacts the confirmed Canvas site to verify the account. If an older installation has neither encrypted data nor an account record, this host confirmation is required before it can sync again. If you move to a different school, set up a separate installation with its own volume and a token from that school.

The first account verification after this upgrade uses a token that opens the existing encrypted PIN settings, or the saved assignment snapshot if the installation has no PIN settings. Start the upgraded dashboard with that original token before replacing it. If the original token has expired or is missing and the account was never verified, use a separate installation with its own volume and keep the old volume for recovery. Future replacement tokens must belong to the verified account.

### Replace a Docker token and recover the PIN settings

If `SCHOOLWEEK_SECRET_PATH` is missing in `.env` or points to the old shared `.config/schoolweek/canvas_token` file in your home folder, copy the original token into a private file for this installation before rotating it. Choose a new absolute path in a private folder outside this repo and set `SCHOOLWEEK_SECRET_PATH='YOUR_NEW_PATH'` in this installation's `.env`. Leave the old file in place for any other installation that still needs it.

From the project folder, run `docker compose build dashboard` so the replacement helper can use the current image. Run `sh setup-docker-token.sh` on Mac or Linux, or `powershell -ExecutionPolicy Bypass -File .\setup-token-windows.ps1` on Windows. Paste a new access token for the same Canvas account. The helper verifies the account before replacing the token file. After it confirms the new token was saved, run `docker compose up -d --force-recreate` to give the container the new file.

If the PIN or hidden choices are unavailable after rotation, run:

```sh
docker compose exec dashboard python /app/server.py --recover-parent-settings
```

Type **RECOVER** and enter the original token to keep the existing PIN and hidden choices. If that token is unavailable, type **RESET** and choose a new PIN. Reset starts with an empty hidden list and preserves the old encrypted settings in a backup. A first-time installation with no prior settings should use the normal PIN setup command.

The dashboard keeps assignments off screen while it cannot read the hidden assignment settings. After recovering the settings, select **Retry connection** to see assignments again.

To restore a saved backup later, list files with `docker compose exec dashboard ls /data`, then run `docker compose exec dashboard python /app/server.py --recover-parent-settings BACKUP_FILENAME`. Choose **RECOVER** and enter the token that encrypted that backup.

## Troubleshooting

- **Docker is not ready:** Start Docker Desktop and wait for it to finish. On Linux, verify your account can run Docker and that the Compose plugin is installed.
- **Setup says `.env` already exists:** To start an existing installation, open a terminal in the project folder and run `docker compose up -d`. To change the time zone, edit `.env` and run `docker compose up -d`. Keep the existing Compose project name when upgrading so Docker keeps using the same data volume. Never put a token or PIN in `.env`.
- **Docker setup stopped before finishing:** Check the school address in `.env`, then follow [Confirm the school address when upgrading Docker](#confirm-the-school-address-when-upgrading-docker). After the dashboard starts, run `docker compose exec dashboard python /app/server.py --set-parent-password` to choose a PIN.
- **Docker setup started the dashboard but PIN setup failed:** Run `docker compose exec dashboard python /app/server.py --set-parent-password` in the project folder. This command also changes an existing PIN; it preserves hidden choices.
- **Personal setup says PIN setup failed:** Start it again using the personal dashboard start command above. You can retry choosing the PIN without entering the token again.
- **The dashboard cannot start because its address or port is already in use:** Another copy of Schoolweek or another program may already be using port 8765. Stop the other copy and try again. To stop a Docker copy, open a terminal in its project folder and run `docker compose stop`; this preserves its saved data. Then start the copy you want to use.
- **A phone or Chromebook cannot connect to a Docker host:** Check that the host is awake, Docker is running, the two devices are on the same trusted network, and the address in `.env` still matches the host's local IPv4 address. Guest-network isolation and host firewall settings can block the connection. If the IP changes, update `SCHOOLWEEK_LAN_IP` in `.env` and run `docker compose up -d`.
- **Setup reports an environment variable override:** Clear the named `SCHOOLWEEK_...` variable in your terminal, then rerun setup. The setup answers must not be silently overridden by older environment settings.
- **Connection to Canvas fails:** Check the Canvas address, internet connection, token expiry, API permissions, and whether your school permits the connection. The dashboard reports the last successful refresh. See the encryption warning above before replacing or revoking a token.
- **A restart does not show saved assignments after an interrupted refresh:** If Canvas may have answered before the interruption, Schoolweek skips the old copy until it can finish and save a fresh sync. If the first connection failed before Canvas received a request, the previously saved copy remains available. See also the cache warning if the data folder or volume is unwritable.
- **Personal setup says its configuration is invalid or its token is missing:** Follow [Recover a personal setup](#recover-a-personal-setup).
- **A Docker token expired or needs replacement:** Follow [Replace a Docker token and recover the PIN settings](#replace-a-docker-token-and-recover-the-pin-settings).
- **No students or classes appear:** A student account needs active courses; an observer account needs students linked in Canvas. Canvas may restrict what the account can see. Verify the linked students and course access in Canvas, then refresh. Some individual course observer relationships may not be returned by Canvas's linked-student endpoint.
- **Assignments appear under Period unknown:** Canvas did not provide a usable grading-period association. Select **Period unknown** to review them. Verify dates, scores, and statuses in Canvas.
- **A teacher email link is missing:** Canvas did not provide an address. Select **Contact** to open Canvas Inbox, sign in as the student, and select the class and teacher. A mail link opens the device's configured email app or handler.

## Assignment details

Canvas missing flags and past-due unsubmitted work appear under Missing & overdue. Work flagged late appears separately; a submission is labeled submitted late only when there is submission evidence. A numeric score of zero is shown separately and does not itself mean the assignment is missing. Low scores are nonzero numeric scores below 85% of a positive points-possible value. A row can have several statuses, so counts can overlap. A Canvas-marked missing assignment with a zero score appears only as missing and is excluded from the zero-score count. Upcoming due dates are red within 24 hours, yellow after 24 hours through 3 days, and green beyond 3 days; labels describe the same ranges.

The dashboard uses active courses and the submissions Canvas returns for each student. Excused items, completed work, and assignments without a due date are not normally included as upcoming or overdue. A student-specific due date is used when supplied; otherwise the assignment due date is a fallback and may not reflect individual overrides. Teachers can change dates or marks. Verify important information in Canvas.

Courses whose most recent returned assignment due date or grading-period end is more than 180 days old are estimated to be older and hidden by default. This is an estimate, not an official Canvas course status. Missing, late, zero-score, and low-score work is shown for the selected Canvas grading period; the dashboard does not guess a period from a due date. If Canvas does not provide one, the work appears under Period unknown.

## License

Schoolweek is licensed under the [GNU General Public License version 3 only](LICENSE) (`GPL-3.0-only`). See the [copyright and prior license notice](NOTICE).

Schoolweek is an independent project and is not an Instructure product.
