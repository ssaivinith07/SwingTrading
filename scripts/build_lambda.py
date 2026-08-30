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
    "KiteLoginFunction":   "lambda/kite_login/handler.handler",
    "ScannerFunction":     "lambda/scanner/handler.handler",
    "TraderFunction":      "lambda/trader/handler.handler",
    "SLTrackerFunction":   "lambda/sl_tracker/handler.handler",
    "TelegramBotFunction": "lambda/telegram_bot/handler.handler",
    "DailyReportFunction": "lambda/telegram_bot/handler.handler",
    "KiteProxyFunction":   "lambda/kite_proxy/handler.handler",
}

# Packages to install with --no-deps (prevents numba + llvmlite ~200MB bloat)
NO_DEPS_PACKAGES = [
    "kiteconnect==5.0.1",
    "pandas_ta==0.4.71b0",
]

# Essential runtime packages only (keep uncompressed size well under 250MB limit)
NORMAL_PACKAGES = [
    "six>=1.11.0",
    "requests>=2.31.0",
    "pyOpenSSL>=17.5.0",
    "service-identity>=18.1.0",
    "python-dateutil>=2.6.1",
    "pandas>=2.3.2",
    "pyotp>=2.9.0",
    "tqdm>=4.66.0",
]

SOURCE_DIRS = ["lambda", "shared", "config"]


def run(cmd, **kwargs):
    print(f"  > {' '.join(cmd)}")
    result = subprocess.run(cmd, check=True, **kwargs)
    return result


def clean_dir(target_dir: str):
    """Strip unnecessary cache and test files to optimize zip size."""
    for root, dirs, files in os.walk(target_dir, topdown=False):
        for name in dirs:
            if name in ("__pycache__", "tests", "test", "testing"):
                shutil.rmtree(os.path.join(root, name), ignore_errors=True)
        for name in files:
            if name.endswith((".pyc", ".pyo", ".pyd")):
                os.remove(os.path.join(root, name))


def build_shared_deps():
    shared_deps = os.path.join(BUILD_DIR, "_shared_deps")
    print(f"\nInstalling shared Linux dependencies into {shared_deps}...")
    if os.path.exists(shared_deps):
        shutil.rmtree(shared_deps)
    os.makedirs(shared_deps, exist_ok=True)

    pip_flags = [
        "--platform", "manylinux2014_x86_64",
        "--implementation", "cp",
        "--python-version", "3.12",
        "--only-binary=:all:",
        "--timeout", "120",
        "--retries", "5",
    ]
    pip = [sys.executable, "-m", "pip", "install", "--target", shared_deps] + pip_flags + ["--upgrade", "--quiet"]

    for pkg in NO_DEPS_PACKAGES:
        run(pip + ["--no-deps", pkg])

    kc_init = os.path.join(shared_deps, "kiteconnect", "__init__.py")
    if os.path.exists(kc_init):
        with open(kc_init, "r") as f:
            lines = f.readlines()
        new_lines = [l for l in lines if "KiteTicker" not in l]
        with open(kc_init, "w") as f:
            f.writelines(new_lines)

    run(pip + NORMAL_PACKAGES)
    clean_dir(shared_deps)
    return shared_deps


def build_function(name: str, shared_deps: str):
    func_dir = os.path.join(BUILD_DIR, name)
    print(f"[{name}] Packaging into {func_dir}")

    if os.path.exists(func_dir):
        shutil.rmtree(func_dir)

    shutil.copytree(shared_deps, func_dir)

    for src in SOURCE_DIRS:
        src_path = os.path.join(ROOT, src)
        dst_path = os.path.join(func_dir, src)
        if os.path.exists(src_path):
            if os.path.exists(dst_path):
                shutil.rmtree(dst_path)
            shutil.copytree(src_path, dst_path)

    clean_dir(func_dir)
    print(f"  [{name}] Done ✓")


def write_build_toml():
    """Write a minimal build state file so sam deploy knows build is done."""
    template_src = os.path.join(ROOT, "infra", "template.yaml")
    template_dst = os.path.join(BUILD_DIR, "template.yaml")
    
    with open(template_src, "r") as f:
        content = f.read()

    lines = content.splitlines()
    new_lines = []
    current_func = None
    for line in lines:
        if line.strip().endswith("Function:"):
            current_func = line.strip().rstrip(":")
        if "CodeUri: ../" in line and current_func:
            line = line.replace("CodeUri: ../", f"CodeUri: {current_func}")
        new_lines.append(line)

    with open(template_dst, "w") as f:
        f.write("\n".join(new_lines) + "\n")

    print(f"\nCreated built template.yaml at {template_dst}")


def main():
    print("=" * 60)
    print("SwingBot Lambda Builder (Optimized Package Size)")
    print("=" * 60)

    os.makedirs(BUILD_DIR, exist_ok=True)

    shared_deps = build_shared_deps()

    for name in FUNCTIONS:
        build_function(name, shared_deps)

    write_build_toml()

    print("\n" + "=" * 60)
    print("Build complete!")
    print(f"Output: {BUILD_DIR}")
    print("\nNow run:")
    print("  sam deploy --guided --no-build")
    print("=" * 60)


if __name__ == "__main__":
    main()
