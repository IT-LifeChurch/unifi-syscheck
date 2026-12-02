# Running the system check on an old Mac with Linux

An old **Intel** Mac makes a good always-on box for this. The check is light: any
Mac from about 2010 on with 4 GB of RAM is plenty.

## Which Macs work

| Mac | Verdict |
|---|---|
| Intel Mac, 2010 to 2017 (MacBook Pro, Mac mini, iMac) | Best choice. Ubuntu/Debian install normally. |
| Intel Mac with a T2 chip (most 2018 to 2020 models) | Works, but the built-in keyboard, trackpad and Wi-Fi may need extra drivers (t2linux.org). Fine as a headless box on wired Ethernet. |
| Apple Silicon (M1/M2/M3...) | Avoid. Linux support (Asahi) is still limited. If that's all you have, keep macOS and install Docker Desktop instead. |
| 2006 to 2008 Macs (32-bit firmware) | Avoid. Hard to boot modern Linux. |

A **Mac mini** is ideal: small, quiet, and no battery to swell.

## Notes for the Mac mini A1347 (Kris's machine)

A1347 covers the Mac mini mid 2011, late 2012 and late 2014. All three are a great
fit and run Ubuntu Server 24.04 without extra drivers on wired Ethernet.

- **Find which year you have:** in macOS, Apple menu → *About This Mac*, or after
  installing Linux run `sudo dmidecode -s system-product-name` (Macmini5,x = 2011,
  Macmini6,x = 2012, Macmini7,1 = 2014).
- **The 1 TB hard drive is fine.** The check writes only a few small files a week.
  Swapping in a cheap SATA SSD would make boots and updates much faster, but
  isn't required. (The 2011 and 2012 models also take RAM upgrades; the 2014 does not.)
- **Blank screen while installing (mostly 2011 models with AMD graphics):** at the
  USB boot menu press `e`, add `nomodeset` after `quiet splash`, then press F10.
- **Power-on after an outage:** set it in macOS first (step 1). If macOS is already
  gone, this command turns it on for the 2011 and 2012 models; run it at every boot
  by running `sudo crontab -e` and adding this line:
  `@reboot /usr/bin/setpci -s 0:1f.0 0xa4.b=0`
- No battery, so a small UPS is worth it if outages are common.

## Recommended OS

**Ubuntu Server 24.04 LTS** (supported until 2029, no desktop needed). Debian 12 is
an equally good choice.

## Steps

### 1. Before wiping macOS (optional but helpful)
- In *System Settings → Energy* (or *Energy Saver*), turn on **Start up automatically
  after a power failure**. On most Intel Macs this setting is stored in the
  firmware and survives the Linux install, so the box comes back on its own after
  an outage.

### 2. Install Ubuntu Server
1. On another computer, download Ubuntu Server 24.04 LTS and write it to a USB
   stick with balenaEtcher.
2. Plug the Mac into **wired Ethernet** on a switch port in the network (not
   Wi-Fi; Mac Wi-Fi chips often lack Linux drivers).
3. Hold **Option (⌥)** while powering on, pick the orange **EFI Boot** USB.
4. Install with defaults. Choose *Use entire disk*. When asked, tick
   **Install OpenSSH server**. Create a user (e.g. `syscheck`).

### 3. Give it a fixed address
In the UniFi Network app, find the Mac under *Client Devices* and set a
**Fixed IP** for it, so you can always reach it at the same address.

### 4. Stop it from sleeping
```bash
sudo systemctl mask sleep.target suspend.target hibernate.target hybrid-sleep.target
```
For a MacBook, also keep it running with the lid closed:
```bash
sudo sed -i 's/^#\?HandleLidSwitch=.*/HandleLidSwitch=ignore/' /etc/systemd/logind.conf
sudo sed -i 's/^#\?HandleLidSwitchExternalPower=.*/HandleLidSwitchExternalPower=ignore/' /etc/systemd/logind.conf
sudo systemctl restart systemd-logind
```

### 5. Set the clock and time zone
```bash
sudo timedatectl set-timezone America/Los_Angeles
timedatectl   # "System clock synchronized: yes" should show
```

### 6. Install Docker
```bash
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker $USER
sudo systemctl enable docker
# log out and back in
```

### 7. Install and start the system check
```bash
git clone <repository-url> unifi-syscheck   # or unzip unifi-syscheck.zip
cd unifi-syscheck
cp .env.example .env
nano .env        # fill in console addresses, API keys, delivery settings
chmod 600 .env
docker compose up -d --build
```
`restart: unless-stopped` in `docker-compose.yml` brings it back automatically
after a reboot or power failure.

### 8. Verify
```bash
docker compose run --rm syscheck python -m syscheck run --dry   # full check now, printed
curl http://localhost:8080/health                                # shows next Sunday 05:30
docker compose logs -f                                           # live logs
```

### 9. Keep it patched
```bash
sudo apt install unattended-upgrades
sudo dpkg-reconfigure -plow unattended-upgrades
```

## Optional
- **Battery-backed:** a laptop's battery acts as a mini UPS. For a Mac mini,
  plugging into a small UPS keeps it up through short outages.
- **Remote access:** UniFi's Teleport/WireGuard VPN lets you SSH in from home.
