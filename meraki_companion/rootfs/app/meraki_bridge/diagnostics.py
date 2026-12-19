"""Bounded failure diagnostics. No raw credential or network identity is logged."""

import json
import logging
import re

LOGGER = logging.getLogger(__name__)


def redact(value, secrets=()):
    text = str(value)
    text = "\n".join(
        "[telemetry omitted]" if __import__("re").search(r'"type"\s*:\s*"sample"', line) else line
        for line in text.split("\n")
    )
    text = re.sub(r'("registers"\s*:\s*)\[[^\]]*\]', r'\1"[redacted]"', text)
    text = re.sub(r"(?i)\b[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\b", "[redacted identity]", text)
    for secret in sorted((str(s) for s in secrets if s), key=len, reverse=True):
        if len(secret) >= 4:
            text = text.replace(secret, "[redacted]")
    text = re.sub(r"-----BEGIN [^-]*KEY-----[\s\S]*?-----END [^-]*KEY-----", "[redacted key]", text)
    text = re.sub(r"https?://[^\s\"\'<>]+", "[redacted URL]", text, flags=re.I)
    text = re.sub(
        r'(--(?:backup-)?(?:token|pin|key)\s+)(?:"[^"]*"|\'[^\']*\'|\S+)', r"\1[redacted]", text, flags=re.I
    )
    names = r"token|pin|key|public_key|publicKey|private_key_pem|certificate_pem|certificate_sha256|serial(?:_number)?|mac(?:_address)?|ip(?:_address)?|device_identity|hardware|host"
    text = re.sub(
        r'(["\']?(?:' + names + r')["\']?\s*[:=]\s*)(?:"[^"\n]*"|\'[^\'\n]*\'|[^\s,;}]+)',
        r"\1[redacted]",
        text,
        flags=re.I,
    )
    text = re.sub(r"(?<![\w.])(?:\d{1,3}\.){3}\d{1,3}(?![\w.])", "[redacted address]", text)
    text = re.sub(r"(?i)(?<![0-9a-f])(?:[0-9a-f]{2}:){5}[0-9a-f]{2}(?![0-9a-f])", "[redacted address]", text)
    text = re.sub(r"(?i)(?<![\w:])(?:[0-9a-f]{0,4}:){2,}[0-9a-f:.]*(?:%[\w.-]+)?", "[redacted address]", text)
    text = re.sub(r"(?i)\b[0-9a-f]{32,}\b", "[redacted]", text)
    text = re.sub(r"(?<![\w/+_-])[A-Za-z0-9/+_-]{40,}={0,2}(?![\w/+_-])", "[redacted]", text)
    text = "".join(c for c in text if c in "\n\t" or ord(c) >= 32)
    return text[:65536]


def tool_json(output):
    """JSONObject-style decoding from the last opening brace; ignore trailing text."""
    at = output.rfind("{")
    if at < 0:
        raise ValueError("No result object")
    result, _ = json.JSONDecoder().raw_decode(output[at:].strip())
    if not isinstance(result, dict):
        raise ValueError("No result object")
    return result


def safe_stop(output):
    diagnostic = ""
    for line in output.splitlines():
        if line.startswith("RP_DISPLAY_DIAG "):
            try:
                diagnostic = (
                    " Display checks: " + json.dumps(json.loads(line[len("RP_DISPLAY_DIAG ") :]))[:6000]
                )
            except ValueError:
                pass
    for line in output.splitlines():
        if line.startswith("RP_SERVICE_RETURN_STOP "):
            return redact(line[len("RP_SERVICE_RETURN_STOP ") :])[:240] + redact(diagnostic)
    return "No verified result from the removal utility"


def log_failure(stage, output="", receiver="", secrets=()):
    LOGGER.error(
        "%s failed; tool output:\n%s\nReceiver: %s",
        redact(stage, secrets),
        redact(output or "(no tool output)", secrets),
        redact(receiver or "(not reached)", secrets),
    )
