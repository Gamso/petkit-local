# The server's own Bluetooth

An EverSweet Max (CTW3) keeps its drinks in its own memory and gives them only
over a direct Bluetooth link, never through the device relaying it. If the machine
running petkit-local has Bluetooth and is within range of the fountain, it can read
them by itself, with no phone.

Open the fountain in the panel, **Settings**, **Server Bluetooth**, and turn on
**Read its drinks from this server**. If petkit-local holds no pairing secret for
the fountain, turning it on asks PetKit's account for it, once. The fountain is then
read at its poll interval (30 minutes unless you changed it, 15 at least); **Read
now** does it at once. The line under the switch says how the last reading went.

![A fountain's Settings tab, with the Server Bluetooth switch](../assets/panel-server-bluetooth.png)

- A reading takes some ten seconds, during which neither a phone nor the relaying
  device can connect to the fountain. petkit-local waits for the relaying device to
  let it go, two minutes or so, and stops asking that device to read it for as long
  as the server's readings work. When a phone holds the fountain, petkit-local tries
  again 5 minutes later.
- Each reading sets the fountain's clock from the server's, as PetKit's app does.
- The history stays on the fountain, so PetKit's app can still read it, up to 85
  drinks. Past that the fountain would show nobody the newer ones: petkit-local then
  takes them all, stores them, and lets the fountain empty its memory.

## Sharing the host's Bluetooth with a container

A container cannot open the adapter itself. It goes through the host's Bluetooth
service (BlueZ, the `bluetooth` service), so the host's D-Bus socket has to be
shared with it. In `docker-compose.yml`:

```yaml
    volumes:
      - /run/dbus:/run/dbus:ro
```

D-Bus controls more of a host than its Bluetooth, and a container running as root
is root to it too. Share it only if you use this. On a host with AppArmor (Ubuntu,
Debian), Docker's default profile may refuse it: add
`security_opt: ["apparmor=unconfined"]` to the service if the panel says the
Bluetooth service cannot be reached.

In an unprivileged Proxmox LXC there is one more step, on the Proxmox host. Its
D-Bus refuses a user it does not know, and the container's root is user 100000
there, so give that number a name and mount the socket's folder into the container
(`109` stands for its number):

```sh
useradd --system --uid 100000 --no-create-home --shell /usr/sbin/nologin lxc-root
echo 'lxc.mount.entry: /run/dbus opt/host-dbus none bind,create=dir 0 0' >> /etc/pve/lxc/109.conf
pct reboot 109
```

With Docker inside that LXC, the volume is then `/opt/host-dbus:/run/dbus:ro`.

The Home Assistant app does not ask for access to the host's D-Bus, so this does not
work there yet.
