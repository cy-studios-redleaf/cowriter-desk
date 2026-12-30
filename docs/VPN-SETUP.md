# Private access with Tailscale: the whole setup

This is how we run Cowriter Desk for two writers in two different homes. Nothing is open to the internet: no router ports, no public website. The other writer can reach the story computer and nothing else in the house.

It is our real setup with the private details replaced. Swap in your own values wherever you see these:

| Example here | What it stands for |
|---|---|
| `storybox` | the computer that runs Cowriter Desk |
| `helperbox` | a second computer with the local AI model (optional) |
| `example-name.ts.net` | your tailnet name, from the Tailscale DNS page |
| `owner@example.com` | the Tailscale login of the writer who owns the computer |
| `100.64.0.10` | the story computer's Tailscale address (`tailscale ip -4`) |
| `100.64.0.20` | the helper computer's Tailscale address |
| `sam` | the other writer |

```text
 Writer 1 (owner)             Writer 2 (own Tailscale account)
 phone, laptop                phone, laptop
      |                             |
      | tailnet member              | storybox is shared with them
      v                             v
 +---------------- storybox ----------------+
 | Tailscale Serve :443, private HTTPS      |
 |        -> 127.0.0.1:8321, the web app    |
 | SFTP :22, optional, one folder per writer|
 +------------------------------------------+
      ^
      | SSH from helperbox to storybox, never the other way
 helperbox: relay + local model (optional)
```

## Before you start

- A Linux computer that stays on. We use Ubuntu-based Pop!_OS, so commands use `apt` and `ufw`.
- Cowriter Desk installed on it as services, with the web app answering at `http://127.0.0.1:8321`. This repository has no installer; the README lists what an installation must do.
- A Tailscale account for each writer, with two-step sign-in switched on. Don't share one account.
- A keyboard and screen on the story computer, or another way in, for the firewall and SSH steps.

## 1. Join the story computer

Install Tailscale from <https://tailscale.com/download/linux>, then on `storybox`:

```bash
sudo hostnamectl set-hostname storybox
sudo tailscale up
tailscale ip -4
```

Open the link it prints and sign in as the owner. In the [admin console](https://login.tailscale.com/admin):

1. **Settings, Device management:** switch on device approval, so a new device can't join without you.
2. **DNS:** switch on MagicDNS, then HTTPS Certificates.

> The certificate puts `storybox.example-name.ts.net` in a public log. The app stays private, but the name doesn't, so don't use a real name or your book's title.

## 2. Set the access rules

Add these to **Access controls**. A new tailnet lets every device reach every other one, and rules only ever add access. **Remove that allow-all rule, or the rules below limit nobody.** If your other devices depend on it, write rules for them first.

```jsonc
{
  "groups": { "group:admin": ["owner@example.com"] },
  "hosts": {
    "storybox":  "100.64.0.10",
    "helperbox": "100.64.0.20",
  },
  "tagOwners": { "tag:story": ["group:admin"] },

  "acls": [
    // The owner: the app, and SSH for looking after the computer.
    { "action": "accept", "src": ["group:admin"], "proto": "tcp",
      "dst": ["tag:story:22", "tag:story:443"] },

    // The helper computer connects in. Leave this out if you don't use one.
    { "action": "accept", "src": ["helperbox"], "proto": "tcp",
      "dst": ["tag:story:22"] },

    // The other writer: this one computer only.
    // 443 is the app. Remove :22 if they won't use file transfer.
    { "action": "accept", "src": ["autogroup:shared"], "proto": "tcp",
      "dst": ["100.64.0.10:22", "100.64.0.10:443"] },
  ],

  // Tailscale refuses to save the file if one of these fails.
  "tests": [
    { "src": "owner@example.com", "accept": ["tag:story:443"] },
    { "src": "helperbox", "accept": ["tag:story:22"], "deny": ["tag:story:443"] },
    { "src": "tag:story", "deny": ["helperbox:22", "helperbox:11434"] },
  ],
}
```

There is deliberately no rule with `tag:story` as the source. If the story computer were ever broken into, it still couldn't open connections to your other devices.

Two traps:

- `autogroup:shared` means **everyone** you have shared any device with. If you share other machines with other people, use the writer's login instead.
- Give the story computer only the `tag:story` tag. Every extra tag brings that tag's access with it.

Then put the tag on the computer:

```bash
sudo tailscale up --advertise-tags=tag:story
tailscale status
```

Check **Machines** in the admin console: it should show `tag:story`, and key expiry should be off, so it won't drop out months later.

## 3. Publish the app inside the VPN

The app listens on `127.0.0.1` only. Tailscale Serve adds HTTPS in front of it:

```bash
sudo tailscale serve --bg 8321
tailscale serve status
```

You should see:

```text
https://storybox.example-name.ts.net (tailnet only)
|-- / proxy http://127.0.0.1:8321
```

It must say **tailnet only**. Never use `tailscale funnel`, which puts it on the public internet.

Tell the app its own address, because it refuses requests that come from any other. Run `sudo systemctl edit rewind-web` and add:

```ini
[Service]
Environment=REWIND_HOST=storybox.example-name.ts.net
IPAddressDeny=any
IPAddressAllow=localhost
```

```bash
sudo systemctl restart rewind-web
curl -I https://storybox.example-name.ts.net/
```

The two `IPAddress` lines mean the web app can talk only to its own computer, even if someone finds a hole in it.

## 4. Close everything else

Do this at the computer's own keyboard. A mistake here can lock you out.

```bash
sudo ufw default deny incoming
sudo ufw default allow outgoing
sudo ufw allow in on tailscale0 to any port 443 proto tcp
sudo ufw allow in on tailscale0 to any port 22 proto tcp

# Let it look up names and get an address, but not explore your home.
sudo ufw allow out 53
sudo ufw allow out 67/udp
sudo ufw allow out 547/udp
sudo ufw allow out 41641/udp
for net in 10.0.0.0/8 172.16.0.0/12 192.168.0.0/16 169.254.0.0/16 100.64.0.0/10; do
  sudo ufw deny out proto tcp to "$net"
  sudo ufw deny out proto udp to "$net"
done
for net in fc00::/7 fe80::/10; do
  sudo ufw deny out proto tcp to "$net"
  sudo ufw deny out proto udp to "$net"
done
sudo ufw enable
sudo ufw status verbose
```

Order matters: the `allow out` lines must come before the `deny out` lines. If your home devices have public IPv6 addresses, block your home's own IPv6 range the same way.

> **`ufw` doesn't limit people who come in through Tailscale.** Tailscale adds its own firewall rules ahead of `ufw`. The access rules in step 2 and the SSH settings in step 5 are what limit the other writer. `ufw` covers your home network and the outgoing side.

## 5. SSH and file transfer

Put your own key on the computer and test it first: `ssh-copy-id you@storybox`. Then create `/etc/ssh/sshd_config.d/10-story.conf`:

```text
PermitRootLogin no
PasswordAuthentication no
KbdInteractiveAuthentication no
PubkeyAuthentication yes
MaxAuthTries 4
X11Forwarding no
```

The app handles uploads, so most people can stop here. If the other writer wants a file-transfer app such as WinSCP or Cyberduck, give them an account that can move files and do nothing else, in `/etc/ssh/sshd_config.d/20-writer.conf`:

```text
# Only over Tailscale, only file transfer, only inside /srv/rewind.
Match User sam Address 100.64.0.0/10,fd7a:115c:a1e0::/48
    PasswordAuthentication yes
    PubkeyAuthentication no
    KbdInteractiveAuthentication no
    AuthenticationMethods password
    MaxAuthTries 3
    ChrootDirectory /srv/rewind
    ForceCommand internal-sftp -d /sam
    DisableForwarding yes
    PermitTTY no
# From anywhere else, every way of signing in is refused.
Match User sam
    PasswordAuthentication no
    PubkeyAuthentication no
    KbdInteractiveAuthentication no
    ChrootDirectory /srv/rewind
    ForceCommand internal-sftp -d /sam
    DisableForwarding yes
    PermitTTY no
Match all
```

`/srv/rewind` must belong to root and be writable by nobody else, or SSH refuses the login. Check before you reload, and keep a second session open while you do:

```bash
sudo sshd -t && sudo systemctl reload ssh
```

We leave Tailscale SSH off, so these files are the only place that decides who gets in.

## 6. Invite the other writer

Share the one computer. Don't add them to your tailnet.

1. In **Machines**, open the menu beside `storybox` and choose **Share**. Send them the link.
2. They create their own Tailscale account, install it on each device, and accept the link.
3. Give them the full address, `https://storybox.example-name.ts.net`. The short name `storybox` won't work for them.
4. Give them their starter password another way, such as a phone call. Don't send it beside the link.
5. On a phone: open the address in the browser, then **Add to Home Screen**.

They need Tailscale switched on whenever they use the app.

## 7. Connect the local AI helper (optional)

`helperbox` opens the line, so the story computer never needs a way out. On `helperbox`, make a key for this one job:

```bash
ssh-keygen -t ed25519 -f ~/.ssh/story-relay -N ''
cat ~/.ssh/story-relay.pub
```

On `storybox`, add that key to your account's `~/.ssh/authorized_keys` on one line, so it can run the helper and nothing else:

```text
restrict,command="sudo -n -u rewind-web /usr/bin/python3 -I -B /opt/rewind/app/helper.py" ssh-ed25519 AAAA...your-public-key... story-relay
```

Allow that one command without a password, using `sudo visudo -f /etc/sudoers.d/story-relay` (replace `you` with your account):

```text
you ALL=(rewind-web) NOPASSWD: /usr/bin/python3 -I -B /opt/rewind/app/helper.py
```

On `helperbox`, connect once by hand to accept the computer's key, then start the relay:

```bash
ssh -i ~/.ssh/story-relay you@storybox    # accept the key, then press Ctrl+C
export OLLAMA_MODEL=qwen2.5:7b
export RELAY_LINE='["ssh","-i","/home/you/.ssh/story-relay","-o","BatchMode=yes","-o","ServerAliveInterval=20","you@storybox"]'
python3 assistant/relay.py
```

The Write page shows **the local model is active** within about half a minute. Run the relay as a service to keep it going.

**Find story facts** reads up to 12,000 characters of a scene, chapter or transcript (about 2,000 words), a few paragraphs at a time. The relay gives the model 8,192 tokens of room, which is enough for that. If your model needs a different size, set it before starting the relay:

```bash
export OLLAMA_CTX=16384
```

More room uses more memory, and how much depends on the model. After the first answer, `ollama ps` shows how much the model is using and whether it all fits on the graphics card. If answers stop part way or the computer slows down, go back to the default.

## 8. Test it like an outsider

Don't trust the settings until you have watched them refuse something.

| From | Try | You want |
|---|---|---|
| The other writer's device | the app's address | sign-in page |
| The other writer's device | any other computer of yours | no answer |
| The other writer's device, if they have file transfer | `ssh sam@storybox.example-name.ts.net` | no command line |
| A phone with Tailscale off | the app's address | no answer |
| `storybox` | `nc -zvw3 100.64.0.20 22` | no answer |
| `storybox` | `tailscale serve status` | "tailnet only" |
| `storybox` | `sudo ss -ltnp` | the app on `127.0.0.1:8321` only |

Then restart the computer and check that the app comes back by itself.

## 9. Take access away

If a device is lost or someone leaves:

1. In **Machines**, open `storybox`, then **Share**, and remove the person. New connections stop straight away.
2. Change their app password and end their signed-in devices.
3. If they had file transfer: `sudo usermod --lock --expiredate 1 sam`
4. If your own device is lost, remove it in **Machines** and change your Tailscale login's password.

## When it doesn't work

| What you see | Likely cause |
|---|---|
| Address not found | Tailscale is off, or they used the short name |
| "Refused" when signing in | `REWIND_HOST` isn't exactly the address in the browser |
| Certificate error | HTTPS Certificates is off in the DNS page, or the first certificate is still being made |
| 502 error | the web app isn't running: `systemctl status rewind-web` |
| Works for you, not for them | the share wasn't accepted, or the address in the `autogroup:shared` rule is wrong |
| Dropped out after a few months | key expiry is on for `storybox` |
| Nothing works after a restart | `systemctl is-enabled tailscaled rewind-web` |
