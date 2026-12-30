# Daybreak | Spotify Alarm for Windows

Wake up to a different playlist each day. Daybreak combines Windows Task
Scheduler, a local Python agent and an optional mobile-friendly Firebase
dashboard. Spotify credentials stay on the laptop.

- Plan a week of alarms, change playlists, and turn the schedule on or off.
- Use Spotify Connect to move playback between devices, seek, skip, pause,
  resume and adjust volume. Alarms always target the Windows laptop.
- Check laptop health and recent alarms. Get a local backup sound if Spotify
  fails while an alarm is enabled and verified.

This is a personal project, not affiliated with Spotify. Requires Windows,
Spotify Premium, Spotify desktop, a Spotify developer app and network access.
Firebase is optional for local alarms. Scheduled and manual devotional
playback requests **100% Spotify volume**. Check speakers before testing.

## Getting started

Clone the repository and open PowerShell in its folder. Examples below use
`C:\Python program\spotify`; substitute your own checkout path. Complete
steps 1-4 below, then **configure your playlists before starting playback**:

```powershell
Copy-Item .\playlists.json.example .\playlists.json
notepad .\playlists.json
```

Replace all seven placeholders with your own `spotify:playlist:<22-character-id>`
URIs. Use playlists your Spotify app is allowed to read. The example schedule
is 7:00 AM daily; change `TIMES` in `scheduler.py` before installing the
task or use the authenticated dashboard after setting up Firebase. Keep all
real account data and playlist identifiers in ignored local files.

The script:

- Opens Spotify only if needed, using the executable or the `spotify:` URI.
- Uses Spotify Authorization Code Flow with a reusable local token cache.
- Chooses the playlist by the current day whenever the same batch file runs.
- For alarms, requires exactly one available Computer matching the Windows
  computer name. Manual script runs prefer the active device or first available.
- Starts up to 100 playable tracks in order from position 0, requests 100%
  Spotify volume, disables shuffle and repeat, and checks the track and queue.
- Writes detailed logs to `C:\Python program\spotify\spotify_alarm.log`.
- The batch launcher writes stdout and stderr to
  `C:\Python program\spotify\run.log`.
- When Firebase control is configured, checks the private cloud switch before
  opening Spotify. If the cloud cannot be reached, the run fails closed.

## Files

- `play_friday_devotional.py`: Spotify Web API automation.
- `run_spotify_alarm.bat`: Task Scheduler launcher.
- `.env.example`: Safe credential template.
- `.env`: Your local credentials. You create this file and never commit it.
- `.spotify_cache`: Created after the first successful browser authorization.
- `requirements.txt`: Python dependencies.
- `alarm.py`, `scheduler.py`, `sync_alarm_task.ps1`: alarm timing and Windows task sync.
- `health_monitor.py`, `remote_sync.py`: Windows status, alarm history and notifications.
- `dashboard.html` and `firebase-control.js`: original local diagnostics and controls.
- `dashboard/`: new web app sources. Only `dashboard_build/` is for Hosting.
- `firebase.json`, `firestore.rules`: Hosting and verified owner access rules.
- `spotify_remote_agent.py`: Local bridge for authenticated dashboard playback
  commands; it reuses the existing `.env` and `.spotify_cache`.
- `setup_spotify_remote_agent.ps1`: Creates a separate at-logon task for that
  bridge without changing the devotional alarm task.
- `deploy_firebase.ps1`: Validates the public bundle and deploys Hosting/rules.
- `firebase-control.json.example`, `firebase-config.json.example`: Templates;
  copy these to local config files after creating a Firebase project.
- `firebase-service-account.json`: Local-only Firebase server credential; never
  upload or share it.

## 1. Install Python If Missing

Steps 1-5 are for a new installation. On this configured laptop, keep the
existing interpreter, virtual environment, credentials and OAuth cache. Changing
your editor interpreter does not change the Python used by Task Scheduler.

Open PowerShell and check:

```powershell
py --version
```

If `py` is not recognized, install Python with Windows Package Manager:

```powershell
winget install -e --id Python.Python.3.13
```

Close and reopen PowerShell after installation, then run `py --version` again.
During a manual installer setup, enable the option to add Python to `PATH`.

## 2. Confirm Spotify Developer App Settings

In the Spotify Developer Dashboard, confirm:

- API/SDK: `Web API`
- Redirect URI: `http://127.0.0.1:8888/callback`

The redirect URI in Spotify and `.env` must match exactly.

## 3. Create the Virtual Environment and Install Dependencies

Open PowerShell and run:

```powershell
Set-Location -LiteralPath "C:\Python program\spotify"
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r .\requirements.txt
```

The batch file uses
`C:\Python program\spotify\.venv\Scripts\python.exe` directly, so you do
not need to activate the virtual environment for scheduled runs.

## 4. Create and Fill In `.env`

Run:

```powershell
Set-Location -LiteralPath "C:\Python program\spotify"
if (!(Test-Path .\.env)) { Copy-Item .\.env.example .\.env }
notepad .\.env
```

Paste the Client ID and Client Secret from your Spotify Developer app:

```dotenv
SPOTIPY_CLIENT_ID=your_real_client_id
SPOTIPY_CLIENT_SECRET=your_real_client_secret
SPOTIPY_REDIRECT_URI=http://127.0.0.1:8888/callback
```

Save and close Notepad. Do not add quotes unless the actual value contains
spaces.

## 5. Run Manually the First Time

Spotify authorization must be completed interactively once before Task
Scheduler can run unattended.

Make sure Spotify desktop is installed and logged in, then run:

```powershell
Set-Location -LiteralPath "C:\Python program\spotify"
.\.venv\Scripts\python.exe .\play_friday_devotional.py
```

A browser window opens. Log in to the same Spotify Premium account used by the
desktop app, review the permissions, and select **Agree**. Spotify redirects
the browser to `http://127.0.0.1:8888/callback`, and Spotipy stores a reusable
authorization token in `C:\Python program\spotify\.spotify_cache`.

Do not delete `.spotify_cache` unless you need to authorize again. If the
browser reports that the site cannot be reached after authorization, first
check the PowerShell window because Spotipy may already have received the
callback.

## 6. Test the Batch File

Manual mode starts audio immediately if the cloud switch is on. It is not a
silent test. For checks without changing playback see section 7.

```powershell
Set-Location -LiteralPath "C:\Python program\spotify"
.\run_spotify_alarm.bat
Get-Content -LiteralPath "C:\Python program\spotify\run.log" -Tail 100
Get-Content -LiteralPath "C:\Python program\spotify\spotify_alarm.log" -Tail 100
```

The batch file runs the Python script. The Python script launches Spotify only
when `Spotify.exe` is not already running, preventing duplicate launches.

## 7. Windows Alarms

One interactive task, **Daily Devotional Spotify**, uses seven weekly triggers.
Do not create seven scripts or extra tasks. The action is
`C:\Python program\spotify\run_spotify_alarm.bat` with **Add arguments**
`--scheduled` and **Start in** `C:\Python program\spotify`. Never remove that
argument from an early trigger: no arguments means immediate manual playback.

For the sample 7:00 AM schedule, Windows starts preparation at 6:58 AM each
day. The time shown under Next Run in Task Scheduler is the preparation time.

Use **Run only when user is logged on**, **Wake the computer to run this task**,
and **Do not start a new instance**. Leave missed-start catch-up off. Enable
wake timers, keep the laptop plugged in, leave Windows signed in and check
your output device before sleeping. Hardware, sleep mode, mute, Bluetooth and
network conditions can still prevent an audible alarm.

During preparation, the script checks the switch, opens Spotify if needed,
checks sign-in and prepares tracks and the laptop device. At playback time it
rechecks the switch, time and playlist. The default late limit is five minutes,
not an instruction to start five minutes late. Zero allows only the scheduled
minute. A changed, disabled or unverifiable alarm is skipped without sound.
An attempt marker prevents Windows retries from starting playback twice.

When Spotify fails and the alarm is still authorized, the default backup plays
Windows Alarm01.wav three times. It does not unmute Windows. If Spotify reports
playing, Windows checks the default output meter and warns if it detects no
signal. The meter cannot prove what you hear or which app made the sound.
Recent outcomes are in `.alarm-state\alarm-*.json` and `spotify_alarm.log`.

### Silent checks

```powershell
Set-Location -LiteralPath "C:\Python program\spotify"
.\.venv\Scripts\python.exe -B scheduler.py
Get-ScheduledTaskInfo -TaskName 'Daily Devotional Spotify'
.\restart_agent.ps1 -CheckOnly
Get-Content .\spotify_remote_agent.log -Tail 15
.\.venv\Scripts\python.exe -B -m unittest discover -s tests
```

The preview uses Windows weekday masks (Sunday 1, Monday 2, Tuesday 4,
Wednesday 8, Thursday 16, Friday 32, Saturday 64). Tests use simulated Spotify
and sound. Running the actual scheduled task outside its window skips playback.

### Setup or recovery

For a first installation after manual authorization, run `.\setup_task_scheduler.ps1`.
On an existing task, `.\.venv\Scripts\python.exe -B scheduler.py --apply` syncs the
action and timers, preserves existing task settings and verifies the result.
The first change backs up the task in `.alarm-state\original-task.xml`.
Do not run setup again merely to check the schedule.

To restore the previous task only, first stop the remote agent if it is syncing
the new dashboard, then run the following with the same Windows account.
This restores the old action and its matching times together. Re-enabling
the new sync will reapply preparation times.

```powershell
Register-ScheduledTask -TaskName 'Daily Devotional Spotify' -TaskPath '\' -Xml (Get-Content '.\.alarm-state\original-task.xml' -Raw) -Force
```

## Firebase Hosting and Remote Spotify Controls

The agent supports the original website as well as the Daybreak dashboard.
The site uses per-command receipts, health and player status,
and private schedule and history data. Those new paths are enabled only
after publishing the matching rules and dashboard. No Spotify credential,
Firestore service key or token cache belongs in web files.

The original laptop diagnostics are separate. Run
`.\.venv\Scripts\python.exe .\dashboard_server.py` and visit
`http://127.0.0.1:8050/` locally. Never serve the project root.

### 1. Firebase Project Setup

Create a dedicated project and Web app in the [Firebase Console](https://console.firebase.google.com/).
Create the default Firestore database, enable Google and Email/Password
in Authentication, and authorize your Hosting domain. Use a dedicated project
because deployment replaces the project's Firestore rules.

```powershell
Copy-Item .\firebase-config.json.example .\firebase-config.json
Copy-Item .\firebase-control.json.example .\firebase-control.json
Copy-Item .\firestore.rules .\firestore.owner.rules
```

- Put the Web app's public Firebase configuration in `firebase-config.json`.
- Set `project_id` in `firebase-control.json`. Save the service account key
  privately as `firebase-service-account.json` next to the agent, never inside
  the dashboard. Restrict access to the Windows account running the agent.
- Replace `REPLACE_WITH_YOUR_GOOGLE_EMAIL` in `firestore.owner.rules` with
  your verified Google email. This file is ignored by Git. Merge subsequent
  template updates into your local copy before deploying again.

Google and Email/Password sign-in share the same verified owner account.
To set up email, sign in with Google first, open **Set password** below the
account name, choose a separate Daybreak password (12 or more characters)
and confirm the same Google account. Sign out and choose **Sign in with email**.
For recovery, enter your email and choose **Forgot password?**. There is no
public registration form. Passwords belong in Firebase Authentication only,
not in the project, Firestore, or Spotify configuration.

The local `firebase-config.json` was generated from this project's Web app.
Do not overwrite it with the placeholder `firebase-config.json.example`.

### 2. Existing installation

Keep `firebase-control.json`, `firebase-service-account.json` and the Web app
config in place. The first two are private laptop files. The agent runs at
logon under **Spotify Dashboard Remote Agent**. For a first installation only,
use `.\setup_spotify_remote_agent.ps1`. To restart the existing agent, run
`.\restart_agent.ps1`. This checks its task path and imports and prevents
starting a second copy if a worker survives. It uses the existing sign-in.

### 3. Stage without publishing

```powershell
Set-Location -LiteralPath "C:\Python program\spotify"
.\deploy_firebase.ps1 -ProjectId "your-project-id" -StageOnly
```

This builds `dashboard_build` from approved assets and public Firebase web
fields. It does not run the Firebase CLI, change deployed rules, or activate
new cloud paths. Do not point this new UI at the old live rules for testing.
For isolated tests with Node, Java, Chrome and the Firebase CLI installed:

```powershell
npm install --prefix .\.alarm-state\qa --ignore-scripts --no-audit --no-fund @firebase/rules-unit-testing@6 firebase@13.4.0 playwright
firebase setup:emulators:firestore
.\tests\test_emulator.ps1
```

The tests use local Firestore and Auth emulators on ports 18791 and 9099,
simulated Spotify, and the browser source modules. No cloud project is needed.

### 4. Publish later, only when ready

This separate command changes Firebase Hosting and Firestore rules. Confirm
the CLI account and project first. Use the script so it also activates v2
on the laptop after a successful deployment.

```powershell
.\deploy_firebase.ps1 -ProjectId "your-project-id"
```

After publishing, the script creates `.alarm-state\dashboard-v2` and restarts
the agent. Open the Hosting site, sign in with the allowlisted Google account
and select **Health > Check connection**. This asks Spotify for devices
without starting audio. Use Install app or your browser's Add to Home Screen.

- **Schedule on/off** gates scheduled runs; it does not pause current music
  or prevent Windows waking. Changes to times need an awake, connected
  laptop to sync. Wait for **Wake timers: Synced** before putting it to sleep.
- **Alarms / Playlists**: set time, enabled days, late window, fallback and
  Spotify playlist links or URIs. **Save week** saves both panels together.
  This does not edit Spotify playlists. Times use the laptop's clock.
- **Player**: play/pause, previous, next, seek and volume target Spotify
  Connect. **Play today's playlist** is a separate immediate command, even
  when scheduled alarms are off. It targets the laptop at 100% Spotify volume.
- **Volume**: drag or use the arrow keys. The first change goes to Spotify
  immediately. While waiting for confirmation, only the newest adjustment is
  kept. The control targets the active device and does not change alarm volume.
- **Player > Lyrics**: timed lines follow playback inside Daybreak. Tap a
  line to seek. The view respects reduced motion. Spotify's playback API
  does not supply lyrics; Daybreak does not fetch them from other services.
  In **Add or manage lyrics**, paste lyrics you have permission to use and
  select **Sync with song**. For plain text, start playback at the beginning
  and mark each line as it starts. Timed LRC text needs no extra taps.
  Alternatively, import a folder of UTF-8 `.lrc` files (256 KB each) named
  `Artist - Title.lrc` or `SpotifyTrackID.lrc`. A local snapshot is saved for
  this browser and account, not uploaded. Reimport to refresh changed files.
  **Remove** clears a track override; **Forget folder** clears the snapshot.
  Progress is estimated between updates from the laptop.
- **Playlists**: the agent refreshes Spotify playlist names and cover URLs
  every 15 minutes and on Refresh. Click a cover or Liked Songs to browse
  inside Daybreak. Filter by song or artist as pages load, or use Search to
  find a track across Spotify. Choose an available Connect device and tap a
  song to play it immediately at the existing volume. Daybreak sends that
  song followed by up to 49 more playable songs already loaded in list order.
  Unavailable tracks are dimmed. The Player tab controls the active device.
  Spotify handles the audio, not the browser. Only the separate Open in
  Spotify link leaves Daybreak.
  Choose **Use on...** and **Save week** to assign a playlist. Nothing edits
  Spotify. The private Firestore library document only contains metadata.
  For the complete library, including private, followed and collaborative
  playlists and Liked Songs, run the command below in the project folder.
  Approve the three read permissions with the same Spotify account, then
  tap **Refresh**. Repeat once if you previously approved playlists only.
  This separate grant under `.alarm-state` never replaces playback sign-in.
  A live sync replaces any preview. The Liked Songs heart opens the list;
  once connected, you can assign it like a playlist. At alarm time Daybreak
  reads up to 100 playable saved songs in Spotify's returned order. Keep the
  library grant active when using Liked Songs. A playlist appearing in the
  library does not guarantee Spotify will allow reading its tracks.

  ```powershell
  .\.venv\Scripts\python.exe .\spotify_remote_agent.py --connect-playlists
  ```

- **Player > Devices**: open Spotify on each device with the same account,
  select **Refresh**, then **Switch** next to the target. Playback moves to
  one device, keeping its playing or paused state. The agent checks the target
  before transferring and confirms the active device. Restricted or unavailable
  devices are omitted. This does not change which device plays the alarm.
- The new dashboard checks fresh heartbeats, uses separate request IDs and
  shows acknowledgements. The agent claims each request once, rejects stale
  sessions, and checks age (45 seconds) using Firestore time. If no receipt
  arrives, check the current track and agent log before repeating a skip.
- **Health** shows last contact, battery, Spotify availability, wake timer
  status and recent alarm results. An offline computer cannot upload history
  until it reconnects. Do not rely on cloud notifications while offline.

For optional phone alerts, add the **public** Web Push certificate key as
`vapidKey` in `firebase-config.json` before building and publishing. See
[Firebase Web Push setup](https://firebase.google.com/docs/cloud-messaging/web/get-started).
Use HTTPS and choose **Enable failure alerts** under Health. Disable alerts
on that device before handing it to someone else. Windows notifications
do not require a Web Push key.

## Troubleshooting

- `CONFIGURATION ERROR`: Create `.env` and paste the real Client ID and Client
  Secret.
- `AUTH FAILED`: Confirm the app ID, current secret, account and redirect URI.
  Check the log for a revoked grant and reauthorize locally if required.
  Never paste the cache or credentials into the website or logs.
- `NO SPOTIFY DEVICE FOUND`: Open Spotify desktop, log in to the same account,
  and confirm it is online. Some restricted devices cannot be controlled.
- `PREMIUM REQUIRED / PLAYBACK FAILED`: Confirm the account authorized in the
  browser has Spotify Premium and approved both playback permissions.
- `FIREBASE CONTROL ERROR`: Check `firebase-control.json`, the private service
  account file, Firestore access, and internet connectivity.
- Dashboard says `AGENT OFFLINE`: Sign in to Windows, wake the laptop, then run
  `Start-ScheduledTask -TaskName "Spotify Dashboard Remote Agent"` and check
  `spotify_remote_agent.log`.
- Dashboard says `SPOTIFY API ERROR`: Run `play_friday_devotional.py` manually
  and complete Spotify authorization, then restart the remote-agent task.
- Task did not wake the laptop: enable wake timers in Windows Power Options and
  confirm **Wake the computer to run this task** is checked.

## Safety and Reliability Notes

- Never commit, upload, email, or share `.env`.
- Never publish or share `firebase-service-account.json`; it grants trusted
  server-side access to Firebase.
- The remote agent needs an active Windows user session and an awake laptop;
  it cannot control Spotify while Windows is asleep or shut down.
- Treat `.spotify_cache` as private because it contains reusable OAuth tokens.
- The laptop must be sleeping or locked, not fully shut down.
- Spotify desktop must be installed and logged in.
- Internet access must be available at the scheduled playback time.
- Keep the laptop plugged in every night.
- The task uses **Run only when user is logged on** so Spotify desktop can open
  in your Windows session.
