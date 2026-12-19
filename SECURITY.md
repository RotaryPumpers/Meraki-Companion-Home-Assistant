# Security

## Never share

Your pairing code or its screenshot, pairing file, API token, Home Assistant backup,
raw shot files, serial number, IP address or MAC address. A pairing code lets anyone on
your network read from your machine.

If one of these got out, use **Security → Report a vulnerability** in this repository,
not a public issue.

## How it protects you

- The machine's certificate is checked against your pairing before the token is sent.
- Recording only reads. Settings, setup, updates and removal run only after a button press in
  the dashboard. The integration and its token can't do any of them.
- Pairing and first setup use the machine's own unencrypted setup connection (Telnet) on your
  network, for that step only. Anyone already on your network could watch that step.
- Machine software must carry the project's signature before it is sent, and first setup also
  needs the exact installer it was tested with. The machine checks the signature again.
- During first setup, port 8097 lends those files to the machine at a random address. Nothing
  listens there at other times, and you can switch it off in the App's Configuration.
- During removal, port 8096 accepts only the selected machine and only the encrypted, authenticated
  backup transfer at `/backup`. Nothing listens there outside a removal session. Keep ports 8096
  and 8097 off the public Internet.
- The App asks Home Assistant for its own network address. It uses no other Home Assistant
  access.
- The dashboard is reachable only through Home Assistant's own sign-in.
- The connection used by the integration needs its own token and is not opened to your
  network by default.
- Exported backups leave out the pairing, addresses and the machine's identity.
- Tokens, addresses and text sent by the machine are not written to the log.

Use it on a home network you trust, and never forward its ports to the Internet.
The machine-side setup has its own security notes in the Meraki Companion project.
