"""
scripts/build_lambda.py — Manual Lambda package builder.
Replaces 'sam build' when SAM cannot resolve Windows-incompatible packages.

Usage (from project root):
    python scripts/build_lambda.py

Output: .aws-sam/build/ directory ready for 'sam deploy'
"""
import os
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BUILD_DIR = os.path.join(ROOT, ".aws-sam", "build")

FUNCTIONS = {
    "ScannerFunction":     "lambda/scanner/handler.handler",
    "TraderFunction":      "lambda/trader/handler.handler",
    "SLTrackerFunction":   "lambda/sl_tracker/handler.handler",
    "TelegramBotFunction": "lambda/telegram_bot/handler.handler",
    "DailyReportFunction": "lambda/telegram_bot/handler.handler",
}

# Packages to install with --no-deps (have Windows-only transitive deps)
NO_DEPS_PACKAGES = [
    "kiteconnect==5.0.1",
]

# All other packages (installed normally)
NORMAL_PACKAGES = [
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

# Source directories to copy into each function package
SOURCE_DIRS = ["lambda", "shared", "config"]


def run(cmd, **kwargs):
    print(f"  > {' '.join(cmd)}")
    result = subprocess.run(cmd, check=True, **kwargs)
    return result


def build_function(name: str):
    func_dir = os.path.join(BUILD_DIR, name)
    print(f"\n[{name}] Building into {func_dir}")

    # Clean and recreate output dir
    if os.path.exists(func_dir):
        shutil.rmtree(func_dir)
    os.makedirs(func_dir, exist_ok=True)

    pip = [sys.executable, "-m", "pip", "install", "--target", func_dir, "--upgrade", "--no-cache-dir", "--quiet"]

    # Install kiteconnect without its Windows-only transitive deps
    for pkg in NO_DEPS_PACKAGES:
        run(pip + ["--no-deps", pkg])

    # Install remaining dependencies normally
    run(pip + NORMAL_PACKAGES)

    # Copy source code
    for src in SOURCE_DIRS:
        src_path = os.path.join(ROOT, src)
        dst_path = os.path.join(func_dir, src)
        if os.path.exists(src_path):
            if os.path.exists(dst_path):
                shutil.rmtree(dst_path)
            shutil.copytree(src_path, dst_path)
            print(f"  Copied {src}/ → {func_dir}/{src}/")

    print(f"  [{name}] Done ✓")


def write_build_toml():
    """Write a minimal build state file so sam deploy knows build is done."""
    import json, hashlib, time

    state = {
        "version": "0.1",
        "build_on_source": False,
        "cached": False,
        "build_graph": {},
    }
    state_dir = os.path.join(ROOT, ".aws-sam", "build")
    state_path = os.path.join(ROOT, ".aws-sam", "build.toml")
    # SAM deploy actually just needs the template.yaml symlinked/copied
    template_src = os.path.join(ROOT, "infra", "template.yaml")
    template_dst = os.path.join(BUILD_DIR, "template.yaml")
    shutil.copy2(template_src, template_dst)
    print(f"\nCopied template.yaml to {template_dst}")


def main():
    print("=" * 60)
    print("SwingBot Lambda Builder")
    print("=" * 60)

    os.makedirs(BUILD_DIR, exist_ok=True)

    for name in FUNCTIONS:
        build_function(name)

    write_build_toml()

    print("\n" + "=" * 60)
    print("Build complete!")
    print(f"Output: {BUILD_DIR}")
    print("\nNow run:")
    print("  sam deploy --guided --no-build")
    print("=" * 60)


if __name__ == "__main__":
    main()
