# TX Denon Tools

Web mixer for a Denon receiver. A small Flask app talks to the receiver's own HTTPS API and serves the fader UI on port 80, so the browser needs no port in the address.

The Decoder page shows the live input signal, sound mode, video path, and a speaker map that lights the channels currently being driven.

![Decoder page](docs/screenshots/mixer-decoder.png)

The mixer has pages for graphic EQ, speaker levels, Abstände/Distances, Decoder, and Settings. Master volume and mute sit in the header on every page. EQ covers nine bands from 63 Hz through 16 kHz, -20 dB to +6 dB. Speaker levels cover the configured channels from -12 dB to +12 dB.

On the level page, L/R lock copies each left channel onto its matching right channel: FL with FR, SL with SR, and SBL with SBR.

The Abstände/Distances page shows the speaker distances for the configured channels and writes changed values back to the receiver.

Named presets are stored on the server in `/var/lib/tx-denon-tools/presets.json`, so every browser sees the same list. EQ and levels keep separate preset lists. Quick select buttons under the preset list load a saved preset in one click.

The Settings page shows the current receiver address and stores a change in `/var/lib/tx-denon-tools/settings.json`. The same file keeps Master volume als Fader darstellen, which adds a left-hand volume fader on the EQ and level pages, and the UI language, German or English.

![Optional master volume fader](docs/screenshots/mixer-master-fader.png)

The pages render even when the receiver is off. The fader banks and the decoder layout appear first. When the receiver is unreachable the page keeps retrying, and it reloads the values when the receiver comes back.

`POST /set_eq` turns the nine bands (63 Hz through 16 kHz, -20 dB to +6 dB) into Denon raw values (dB times 10) and calls `/ajax/audio/set_config?type=10`. The receiver certificate is not verified.

## Configure

`/etc/denon-eq.env`:

```
DENON_HOST=
DENON_PORT=10443
LISTEN_HOST=0.0.0.0
LISTEN_PORT=80
```

After an edit: `systemctl restart denon-eq`.

## Proxmox LXC

Run on the Proxmox VE node, as root, from a checkout of this repo. The script creates an unprivileged Debian LXC (1 core, 512 MB, 4 GB), installs the app, and prints the root password and the UI address.

```bash
bash ct/tx-denon-tools.sh
```

Useful overrides, all optional:

| Variable | Default | Meaning |
| --- | --- | --- |
| `CTID` | next free id | Container id |
| `var_hostname` | `tx-denon-tools` | Hostname |
| `var_bridge` | `vmbr0` | Bridge |
| `var_net` | `dhcp` | `dhcp` or a CIDR address |
| `var_gw` | empty | Gateway, required for a static address |
| `var_container_storage` | `local-lvm`, else first rootdir storage | Disk pool |
| `var_template_storage` | `local` | Storage that holds appliance templates |
| `DENON_HOST` | empty, must be entered | Receiver address |
| `DENON_PORT` | `10443` | Receiver HTTPS port |
| `NONINTERACTIVE` | `0` | Set to `1` to skip prompts |

Update an existing container from this checkout:

```bash
bash ct/tx-denon-tools.sh update 120
```

Once the repo is on GitHub, the same script can be piped from raw content. Set `GITHUB_REPO` to the clone URL so the container can `git clone` it:

```bash
export GITHUB_REPO=https://github.com/Tarox521/tx-denon-tools.git
bash -c "$(curl -fsSL https://raw.githubusercontent.com/Tarox521/tx-denon-tools/main/ct/tx-denon-tools.sh)"
```

## Debian or Ubuntu without Proxmox

```bash
git clone https://github.com/Tarox521/tx-denon-tools.git
cd tx-denon-tools
DENON_HOST=192.0.2.10 bash deploy/install.sh
```

The service runs as the system user `denon` and is allowed to bind port 80. UI: `http://<host>/`. Health check: `http://<host>/health`.

```bash
journalctl -u denon-eq -f
```

## Docker

Build the image from a checkout of this repo:

```bash
docker build -t tx-denon-tools .
```

Create a volume for presets and settings, then start the container. Replace the receiver address with the Denon IP on your LAN:

```bash
docker volume create tx-denon-tools-data
docker run -d --name tx-denon-tools --restart unless-stopped \
  -e DENON_HOST=192.0.2.10 \
  -p 8080:8080 \
  -v tx-denon-tools-data:/var/lib/tx-denon-tools \
  tx-denon-tools
```

The process inside the container listens on port 8080. UI: `http://<host>:8080/`. Health check: `http://<host>:8080/health`. To publish the UI on host port 80, use `-p 80:8080`.

Optional environment variables:

| Variable | Default | Meaning |
| --- | --- | --- |
| `DENON_HOST` | empty, must be set | Receiver address |
| `DENON_PORT` | `10443` | Receiver HTTPS port |
| `LISTEN_HOST` | `0.0.0.0` | Bind address inside the container |
| `LISTEN_PORT` | `8080` | Bind port inside the container |

Presets are stored in `/var/lib/tx-denon-tools/presets.json` and settings in `/var/lib/tx-denon-tools/settings.json`. Mount a volume on `/var/lib/tx-denon-tools` so those files survive container replacement.

The container must reach the receiver on the LAN: HTTPS port 10443 and telnet port 23. Use the receiver IP. The UI has no login, so keep it on the local network.
