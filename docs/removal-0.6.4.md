# Private 0.6.4 removal repair

Baseline: 63fe892 (0.6.3). Reference: approved phone Build 145
RemovalMachine and RemovalBackupReceiver. The three bundled machine files
are unchanged. No live Meraki or Home Assistant is used by validation.

## Result parsing and failures

Service-return actions decode the final opening-brace JSON object and allow
trailing tool text, matching the phone backup reader's JSONObject behavior.
Backup accepts the phone's status=verified and action=backup pair; the verified
receiver receipt and matching SHA confirmation marker remain mandatory.
Other changing removal steps retain their type/version/status/restart checks.

RP_SERVICE_RETURN_STOP produces Machine backup stopped plus the bounded tool
reason and display diagnostics. Otherwise the receiver reports whether the
transfer ended early, timed out, failed authentication/decryption, or could not
be verified, with actual encrypted bytes received and expected.

Failed Set up, Update and Remove operations log bounded tool answers and
receiver/error details. Tokens, pins, keys, URLs, IP/MAC addresses and boot
identities are redacted. Full telemetry rows are omitted. No successful task
transcript is logged. These diagnostics appear in the App log; never commit
runtime logs or private data.

## Receiver comparison with the phone

- Selected peer only, POST HTTP/1.1, 1024-byte request line, 40 headers,
  8192-byte header lines, no duplicate headers or Transfer-Encoding.
- 1 through 96 MiB plaintext size; exact canonical encrypted Content-Length.
- HMAC-SHA256 over the same version/wrapped-key/length string; RSA OAEP with
  SHA-256 for both digest and MGF1; a 32-byte AES key.
- 32768-byte plaintext chunks, 16-byte GCM tags, 12-byte nonces consisting
  of four zero bytes and an eight-byte big-endian chunk index. Short reads
  accumulate; EOF and timeout preserve exact byte counts.
- 20-minute accepted backup socket timeout, five-second post-response drain,
  and a 15-second wait for the receiver receipt after the tool answers.
- Literal 512-byte tar header/checksum parsing rather than tarfile's implicit
  format/type/name transformations. Names lose trailing slashes, USTAR prefix
  joins the name, paths and duplicate entries are checked, first manifest is
  schema 1 and at most 2 MiB, files hash/size match, directories and links have
  the exact phone type/size/target checks, and limits are 5000 entries and
  96 MiB of member data. Gzip is consumed to validate its trailer/CRC.
- The partial file is synced, the complete archive verified and renamed, then
  the acknowledgement is sent. A valid receipt is required for success.

The HTTP URL retains HA's existing private session prefix because the file
and receiver server share the App's mapped setup port. That routing difference
does not change the backup payload, authentication or archive protocol.

## Existing files from 0.6.3

An orphan complete backup or partial file is not treated as a removal receipt.
A new attempt uses a fresh unique name and does not delete the older backup.
Valid saved progress re-verifies its backup and resumes the saved phase;
invalid/missing/changed receipts stop before any machine action. Corrupt progress
no longer breaks the dashboard and is reported when Remove is selected.
No saved progress is automatically discarded or used to bypass boot checks.

## Validation

Synthetic tests cover trailing output on all actions, minimal backup status,
every receiver failure message, redaction for all three task types, HTTP bounds,
short reads/multiple encrypted chunks, tar directory/link/trailing-name cases,
manifest/CRC failures and leftover progress. The full removal transport simulator
also emits trailing text and returns its invented machine to stock. Logs are
kept outside the repository and delivered separately.
