# SPDX-License-Identifier: Apache-2.0
from pathlib import Path
from secrets import token_hex


def main() -> None:
    path = Path(".env")
    if path.exists():
        return
    password = token_hex(32)
    lines = []
    for line in Path(".env.example").read_text().splitlines():
        key, _, value = line.partition("=")
        demo = {
            "PAYINBOX_RECONCILE_INTERVAL_SECONDS": "3600",
            "PAYINBOX_RECONCILE_STALE_AFTER_SECONDS": "0",
            "PAYINBOX_RAZORPAY_API_BASE_URL": "http://mock-gateway:9100",
        }
        if key in demo:
            line = f"{key}={demo[key]}"
        if key in {"PAYINBOX_RAZORPAY_KEY_ID", "PAYINBOX_RAZORPAY_KEY_SECRET"}:
            lines.append(f"{key}=rzp_test_{token_hex(32)}")
            continue
        if key == "PAYINBOX_FORWARD_URL":
            line = "PAYINBOX_FORWARD_URL=http://mock-merchant:9000/events"
        if key == "PAYINBOX_ADMIN_API_KEY":
            lines.append(f"{key}={token_hex(32)}")
            continue
        if "CHANGE_ME" in value:
            if key in {"POSTGRES_PASSWORD", "PAYINBOX_DATABASE_URL"}:
                value = value.replace("CHANGE_ME", password)
            else:
                value = token_hex(32)
            line = f"{key}={value}"
        lines.append(line)
    with path.open("x", encoding="utf8") as target:
        target.write("\n".join(lines) + "\n")


if __name__ == "__main__":
    main()
