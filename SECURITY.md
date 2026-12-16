# Security

## Never share

Your pairing code or its screenshot, pairing file, API token, Home Assistant backup,
raw shot files, serial number, IP address or MAC address. A pairing code lets anyone on
your network read from your machine.

If one of these got out, report it privately through the repository owner's GitHub
contact, not in a public issue.

## How it protects you

- The machine's certificate is checked against your pairing before the token is sent.
- The App has no code for changing machine settings and does not use Telnet.
- The dashboard is reachable only through Home Assistant's own sign-in.
- The connection used by the integration needs its own token and is not opened to your
  network by default.
- Exported backups leave out the pairing, addresses and the machine's identity.
- Tokens, addresses and text sent by the machine are not written to the log.

Use it on a home network you trust, and never forward its ports to the Internet.
The machine-side setup has its own security notes in the Meraki Companion project.
