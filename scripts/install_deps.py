"""
scripts/install_deps.py — Run AFTER 'sam build --skip-pip'.
Installs Lambda dependencies into each .aws-sam/build/FunctionName/ folder,
skipping pywin32 by installing kiteconnect with --no-deps.

Usage:
    cd infra
    sam build --skip-pip
    cd ..
    python scripts/install_deps.py
    cd infra
    sam deploy --guided --no-build
"""
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BUILD_ROOT = ROOT / ".aws-sam" / "build"

FUNCTIONS = [
    "ScannerFunction",
    "TraderFunction",
    "SLTrackerFunction",
    "TelegramBotFunction",
    "DailyReportFunction",
]

# Install kiteconnect without its transitive deps (skips pywin32)
NO_DEPS = ["kiteconnect==5.0.1"]

# Manually list kiteconnect's non-Windows deps + everything else
NORMAL = [
    "six>=1.11.0",
    "requests>=2.31.0",
    "pyOpenSSL>=17.5.0",
    "service-identity>=18.1.0",
    "python-dateutil>=2.6.1",
    "autobahn==19.11.2",
    "Twisted>=12.1.0",
    "pandas>=2.3.2",
    "pandas_ta==0.4.71b0",
    "boto3>=1.34.84",
]


def install_into(target: Path):
    pip = [sys.executable, "-m", "pip", "install",
           "--target", str(target), "--upgrade", "--quiet"]

    for pkg in NO_DEPS:
        subprocess.check_call(pip + ["--no-deps", pkg])

    subprocess.check_call(pip + NORMAL)


def main():
    if not BUILD_ROOT.exists():
        print("ERROR: .aws-sam/build not found.")
        print("Run 'sam build --skip-pip' from the infra/ folder first.")
        sys.exit(1)

    for fn in FUNCTIONS:
        fn_dir = BUILD_ROOT / fn
        if not fn_dir.exists():
            print(f"WARNING: {fn_dir} not found — skipping")
            continue
        print(f"Installing deps into {fn}/ ...")
        install_into(fn_dir)
        print(f"  {fn} done ✓")

    print("\nAll done. Now run:")
    print("  cd infra")
    print("  sam deploy --guided --no-build")


if __name__ == "__main__":
    main()
