# Extracting the Tuya P2P password (live map)

The **live map** of the `tuya_vacuum` integration (map, cleaning path and robot
position refreshed every ~3 s while the robot cleans) talks to the robot over
Tuya's P2P protocol, entirely on your LAN. To open that session the robot wants a
per-device **P2P password**: 8 hexadecimal characters such as `1a2b3c4d`.

Tuya does not expose this password through any public API. Only the official app
receives it, from a private mobile API, every time you open the robot's page.
The script in this folder sets up an Android emulator with root, lets **you** log
in to the Tuya Smart / Smart Life app inside it, and reads the password while the
app uses it.

You only need to do this **once per robot**. The password does not depend on the
local key: the integration combines the two at runtime, so re-pairing the robot
(which changes the local key) does not require extracting the password again.

> **The live map is optional.** Without the password the integration works as
> before: local control plus the cloud map after each run.

---

## Contents

1. [What the script does](#1-what-the-script-does)
2. [Requirements](#2-requirements)
3. [Getting the app into the emulator](#3-getting-the-app-into-the-emulator)
4. [Step-by-step](#4-step-by-step)
5. [Entering the password in Home Assistant](#5-entering-the-password-in-home-assistant)
6. [Using a rooted phone instead of the emulator](#6-using-a-rooted-phone-instead-of-the-emulator)
7. [Command reference](#7-command-reference)
8. [Troubleshooting](#8-troubleshooting)
9. [Security and privacy](#9-security-and-privacy)
10. [FAQ](#10-faq)
11. [How it works / manual method](#11-how-it-works--manual-method)

---

## 1. What the script does

`extract_p2p_password.py` runs these steps in order. Each one can also be run on
its own (see [section 7](#7-command-reference)):

| Step      | What happens                                                                                       |
|-----------|----------------------------------------------------------------------------------------------------|
| `check`   | Verifies Python, Frida, adb, the Android SDK, KVM and free disk space.                             |
| `avd`     | Downloads an Android 14 **Google APIs** system image (~1.5 GB) and creates the emulator `TuyaP2P`. |
| `start`   | Boots the emulator and switches adb to root.                                                       |
| `frida`   | Downloads the matching `frida-server`, copies it to the emulator and starts it.                    |
| `app`     | Installs the Tuya Smart (or Smart Life) app in the emulator.                                       |
| `capture` | Restarts the app, attaches Frida, waits for you to open the robot's page and prints the password.  |
| `cleanup` | Stops the emulator and, if you agree, deletes it and the download cache.                           |

The result is **verified**: the script checks that
`md5(password + "||" + local_key)` matches the value the app actually sends to the
robot. It also tells you which device id the password belongs to.

Time needed: about 15–30 minutes the first time, mostly downloads and the first
emulator boot. Later runs take a couple of minutes.

---

## 2. Requirements

### Computer

| | Linux (x86_64) | macOS (Intel / Apple Silicon) | Windows |
|---|---|---|---|
| Status | **tested** | expected to work | untested; use WSL2 only for Python, run the emulator natively |
| Virtualisation | KVM (`/dev/kvm`) | Hypervisor.framework (built in) | WHPX / Android Emulator hypervisor driver |
| RAM | 8 GB+ (the emulator uses 4 GB) | 8 GB+ | 8 GB+ |
| Disk | ~8 GB free | ~8 GB free | ~8 GB free |

On Apple Silicon and other ARM hosts the script automatically uses an `arm64-v8a`
image.

### Software

1. **Python 3.9+**.
2. **Frida tools**. Install them in a virtualenv or with `pipx`:
   ```bash
   pip install frida-tools
   frida --version        # e.g. 17.x
   ```
3. **Android SDK** with *Command-line Tools*, *Platform-Tools* and the
   *Android Emulator*. The easiest way is to install
   [Android Studio](https://developer.android.com/studio): on first start it
   downloads them to `~/Android/Sdk` (Linux), `~/Library/Android/sdk` (macOS) or
   `%LOCALAPPDATA%\Android\Sdk` (Windows). Without Android Studio:
   - download *Command line tools only* from the same page;
   - unpack it as `<sdk>/cmdline-tools/latest/`;
   - run `<sdk>/cmdline-tools/latest/bin/sdkmanager "platform-tools" "emulator"`.

   If the SDK is elsewhere, set `ANDROID_HOME` or pass `--sdk /path/to/sdk`.
4. **Linux only**: your user must be able to use KVM:
   ```bash
   ls -l /dev/kvm                 # must exist
   sudo usermod -aG kvm $USER     # then log out and back in
   ```

### Account

- The **Tuya Smart** or **Smart Life** account that owns the robot (the same one
  you use on your phone). You log in yourself inside the emulator; the script
  never sees your password.
- Logging in on the emulator works like logging in on a new phone: Tuya may send
  you a notification or an e-mail. Your phone stays logged in.

---

## 3. Getting the app into the emulator

The emulator image used here has **no Play Store**. That is on purpose: Play Store
images cannot be rooted. You need the app's APK files. Choose one option:

### a) Copy it from your phone (recommended)

This needs no root on the phone, only USB debugging:

1. On the phone, enable *Developer options* (tap *Build number* 7 times in
   *Settings → About phone*), then enable *USB debugging*.
2. Connect it via USB and accept the prompt on the phone.
3. Find its serial with `adb devices`, for example `R58M123ABC`.
4. Pass it to the script: `--pull-from R58M123ABC`.

The script copies `base.apk` and every `split_*.apk` and installs them in the
emulator. ARM-only apps run fine on an x86_64 emulator thanks to the built-in ARM
translation.

### b) Use APK files you already have

```bash
python3 extract_p2p_password.py --apk ~/Downloads/tuya/      # folder with base.apk + split_*.apk
python3 extract_p2p_password.py --apk TuyaSmart.apk          # single universal APK
```

Only use APKs from a source you trust.

### c) Install it yourself

Install the app in the emulator in any other way, then run the `capture` step.

### Which app?

| App | Package | Option |
|---|---|---|
| Tuya Smart | `com.tuya.smart` | default |
| Smart Life | `com.tuya.smartlife` | `--package com.tuya.smartlife` |

Use the app your robot is added to. Brand-specific apps built on the Tuya SDK
should also work with `--package <their.package.name>`, but they are untested.

---

## 4. Step-by-step

From this folder:

```bash
cd tools/p2p_password
python3 extract_p2p_password.py --pull-from <phone-serial>
```

What you will see, and what to do:

1. **Checks.** Every line must show `✔`. If one fails, the message says how to fix it.
2. **System image + AVD.** The first time this downloads ~1.5 GB. The emulator is
   called `TuyaP2P`.
3. **Boot.** An Android window opens. The first boot takes 1–3 minutes.
4. **frida-server.** Downloaded automatically and matched to your Frida version.
5. **App install.** The app is copied from your phone or from your APKs.
6. **Capture.** The script asks you to log in:
   ```text
   ==> Capturing the P2P password
       1. In the emulator window, open the app and LOG IN with your account
          (the same account that owns the robot). Wait until the device list shows it.
       Done logging in?  (press Enter)
   ```
   Open the app in the emulator window (it is in the app drawer: swipe up), log
   in, wait for your devices to appear, then press **Enter** in the terminal.
   The script restarts the app (you stay logged in) and attaches Frida:
   ```text
       ✔ Hooks installed
       2. Now open the robot's page in the app (tap the robot in the device list).
   ```
   Tap your robot. Within a few seconds of the map appearing:
   ```text
       ┌──────────────────────────────────────────────┐
       │  P2P password found                          │
       └──────────────────────────────────────────────┘
         device id    : bf0123456789abcdefxxxx
         P2P password : 1a2b3c4d   (verified)
         local key    : H>************=i   (use --show-local-key)
   ```
7. **Done.** Copy the password, then stop the emulator:
   ```bash
   python3 extract_p2p_password.py cleanup
   ```
   Keep the AVD if you think you will need it again; delete it to free ~6 GB.

Tips:
- Several robots? Add `--all` and open each robot's page; stop with Ctrl+C.
- Want a file? Add `--out p2p.json` (written with mode 600).
- The local key is printed masked. Add `--show-local-key` if you need it, for
  example to configure the integration in the first place.

---

## 5. Entering the password in Home Assistant

1. *Settings → Devices & services → Tuya Vacuum Local → Configure*.
2. Paste the password into **P2P password (live map)** and submit. It must be
   8 hexadecimal characters.
3. The integration reloads. The next time the robot cleans, the map entity's
   `live` attribute becomes `true` and the map refreshes every ~3 s.

Notes:
- The live session runs only while the robot is cleaning, returning or paused,
  and stops when it docks.
- It uses the local connection the integration already holds, so no extra TCP
  session is needed (the robot accepts only two). It also needs UDP between Home
  Assistant and the robot on the same LAN.
- To disable the live map, clear the field.

---

## 6. Using a rooted phone instead of the emulator

If you have a rooted Android phone (e.g. with Magisk) that has the app installed
and logged in, you can skip the emulator entirely:

```bash
python3 extract_p2p_password.py --device <phone-serial>
```

The script checks root (`adb root` or `su`), installs `frida-server` in
`/data/local/tmp` and runs the capture. Grant the *Shell* root request in Magisk
when it appears. Afterwards remove frida-server with:

```bash
python3 extract_p2p_password.py cleanup --device <phone-serial>
```

Do not use a phone you rely on if you are not comfortable with root tools.

---

## 7. Command reference

```text
python3 extract_p2p_password.py [command] [options]
```

| Command | Description |
|---|---|
| `wizard` (default) | Run everything: check → avd → start → frida → app → capture |
| `check` | Prerequisites only |
| `avd` | Download the system image and create the AVD |
| `start` | Boot the emulator (or validate `--device`) with root |
| `frida` | Install/restart frida-server |
| `app` | Install the app (`--pull-from` or `--apk`) |
| `capture` | Hook the app and print the password |
| `cleanup` | Stop the emulator; optionally delete the AVD and cache |

| Option | Meaning |
|---|---|
| `--device SERIAL` | Use an existing rooted device/emulator instead of creating one |
| `--pull-from SERIAL` | Copy the installed app from this phone (USB debugging, no root) |
| `--apk PATH...` | APK file(s) or a folder with `base.apk` + `split_*.apk` |
| `--package NAME` | App package (default `com.tuya.smart`; Smart Life: `com.tuya.smartlife`) |
| `--avd NAME` | Emulator name (default `TuyaP2P`) |
| `--port N` | Emulator port; the adb serial becomes `emulator-N` (default 5584) |
| `--gpu MODE` | Emulator GPU mode (`auto`, `host`, `swiftshader_indirect`, ...) |
| `--headless` | No emulator window (only once you are already logged in) |
| `--sdk PATH` | Android SDK location |
| `--frida PATH` | Path to the `frida` CLI |
| `--timeout S` | Capture timeout in seconds (default 600) |
| `--all` | Keep capturing for several robots; stop with Ctrl+C |
| `--out FILE` | Also save the result as JSON (mode 600) |
| `--show-local-key` | Print the local key in clear text |
| `--no-restart` | Attach to the running app instead of restarting it |
| `-y, --yes` | Do not pause/ask (assumes you are already logged in) |
| `-v, --verbose` | Show Frida's output |

---

## 8. Troubleshooting

**`/dev/kvm not found` / `No permission on /dev/kvm`** (Linux)
Enable VT-x/AMD-V in the BIOS. Make sure the `kvm_intel` or `kvm_amd` module is
loaded, then add yourself to the `kvm` group and log in again.

**`No root on this device`**
You are using a *Google Play* image or an unrooted phone. The script creates a
*Google APIs* image, which allows `adb root`. If you created the AVD by hand, make
sure the image name contains `google_apis`, not `google_apis_playstore`.

**The emulator window stays black / the boot never completes**
Look at `~/.cache/tuya-p2p-password/emulator.log`. Try once with a cold boot:
`<sdk>/emulator/emulator -avd TuyaP2P -no-snapshot-load`. On Linux with NVIDIA
drivers, `--gpu swiftshader_indirect` can help (stop the emulator first with `cleanup`).

**`Frida could not attach: unable to find suitable code pages`**
The app process still contains an older Frida agent, usually from a previous run
or a restarted frida-server. The script restarts the app and retries
automatically. If it still fails, run the `frida` step again, then `capture`.

**`Java is not defined` when using Frida by hand**
Since Frida 17 the Java bridge ships only with the `frida` CLI, not with the
Python API. The script uses the CLI for this reason.

**The app shows "App isn't responding" while hooks are installed**
Do not *spawn* the app under Frida (`frida -f`): on an emulator, the ARM
translation plus instrumentation is too slow at startup. The script attaches to a
running app instead. Press *Wait* if the dialog still appears.

**`Timed out without seeing the password`**
- The robot's page must actually open and load the map. Go back to the device list
  and open the page again; the app fetches the P2P configuration each time.
- The robot must be online in the app.
- Run with `-v` to see Frida's messages. `ThingP2PSDK not found` means the
  verification hook could not be installed (the password can still be found, but
  is marked *unverified*).

**`Candidate password seen … unverified`**
The app computed the hash but did not open the P2P session before the timeout.
The password is very likely right. Open the page again to get it verified.

**Frida version mismatch**
The script always downloads the `frida-server` that matches your `frida --version`.
If you upgrade frida-tools, run the `frida` step again.

**The app asks to update / refuses to run**
Pull a current version from your phone (`--pull-from`).

**Several devices / cameras show up**
Tuya cameras use the same P2P stack and may also appear. Check the device id: it
is the same id you configured in the integration.

---

## 9. Security and privacy

- The **P2P password** and the **local key** let anyone on your LAN control the
  robot and see its map. Treat them like passwords: do not post them in issues,
  logs or screenshots. The script masks the local key by default.
- Nothing is sent anywhere by the script. Network traffic is limited to:
  downloading the system image (Google), `frida-server` (GitHub releases) and the
  app's normal traffic to Tuya after you log in.
- Frida only instruments the app inside the emulator (or your rooted phone); it
  does not modify the app on your phone.
- When you are done, run `cleanup`. Deleting the AVD also deletes the app's login
  session stored in it.
- You are reading data that the official app already receives for **your own**
  device with **your own** account. Check your local laws and the app's terms if
  in doubt.

---

## 10. FAQ

**Does the password ever change?**
It is created by the Tuya cloud for the device. It stayed the same across app
sessions in our tests. If the live map stops connecting after the robot is reset
and paired again, extract it again.

**Why not get it from the Tuya IoT Platform (OpenAPI)?**
We tried. `/v1.0/devices/{id}`, `/v2.0/cloud/thing/{id}`, `webrtc-configs` (IoT
Video Live Stream service) and the Home Assistant "device sharing" QR-login API do
not contain it. Only the mobile API `thing.m.rtc.config.get` does, and it is
signed with secrets embedded in the official app.

**Is the live map local?**
Yes. Signalling goes through the local Tuya connection (command 0x20) and the data
flows over UDP directly between Home Assistant and the robot. Only the password is
originally from the cloud.

**Does it work with other Tuya robots?**
It should work with any robot whose app shows a live map through Tuya P2P
("IPC sweeper"). It was developed on a Philips HomeRun 3000 (product
`wmxapn5hrbtuaw36`).

---

## 11. How it works / manual method

The app authenticates the P2P session with
`md5(p2p_password + "||" + local_key)`, computed with
`java.security.MessageDigest` right after the cloud call
`thing.m.rtc.config.get`. [`p2p_hook.js`](p2p_hook.js) hooks
`MessageDigest.update/digest` and reports MD5 inputs shaped like
`<8 hex>||<16 chars>`. It also hooks
`com.thingclips.smart.p2p.p2psdk.ThingP2PSDK.connect*` (device id) and
`sendAuthorizationInfo` (the hash actually sent), which the wizard uses for
verification.

To do it by hand on any rooted device with frida-server running:

```bash
adb shell pidof com.tuya.smart                       # app must be running and logged in
frida -D <serial> -p <pid> -l p2p_hook.js
# open the robot's page in the app, then look for:
#   P2PPW|{"pw":"1a2b3c4d","key":"..."}
#   P2PDEV|{"dev":"bf..."}
#   P2PAUTH|{"user":"admin","hash":"..."}
```

The protocol itself (signalling, ICE, KCP, encryption, file stream) is documented
in [`docs/P2P_LIVE_TASK.md`](../../docs/P2P_LIVE_TASK.md).
