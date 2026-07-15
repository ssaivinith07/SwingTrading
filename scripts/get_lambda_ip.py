"""
scripts/get_lambda_ip.py
Creates a tiny temporary Lambda function, invokes it to fetch its public IP,
prints it, then deletes the function. No changes to existing code needed.
"""
import boto3, json, zipfile, io, time

REGION = "ap-south-1"
FUNC_NAME = "swingbot-ip-probe"

# Tiny Lambda handler code that fetches its own public IP
CODE = b"""
import urllib.request
def handler(event, context):
    ip = urllib.request.urlopen("https://api.ipify.org", timeout=5).read().decode().strip()
    return {"ip": ip}
"""

def _make_zip(code: bytes) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("handler.py", code)
    return buf.getvalue()


def main():
    lm = boto3.client("lambda", region_name=REGION)
    iam = boto3.client("iam", region_name=REGION)

    # Find any existing Lambda execution role to reuse
    roles = iam.list_roles(PathPrefix="/")["Roles"]
    role_arn = next(
        (r["Arn"] for r in roles if "lambda" in r["RoleName"].lower()),
        None
    )
    if not role_arn:
        print("❌ No Lambda execution role found. Run from the account that has swingbot roles.")
        return

    print(f"Using role: {role_arn}")

    # Clean up any previous run
    try:
        lm.delete_function(FunctionName=FUNC_NAME)
        time.sleep(2)
    except lm.exceptions.ResourceNotFoundException:
        pass

    # Create temp function
    print("Creating temporary Lambda function...")
    lm.create_function(
        FunctionName=FUNC_NAME,
        Runtime="python3.12",
        Role=role_arn,
        Handler="handler.handler",
        Code={"ZipFile": _make_zip(CODE)},
        Timeout=10,
    )

    # Wait for it to be active
    for _ in range(15):
        state = lm.get_function_configuration(FunctionName=FUNC_NAME).get("State")
        if state == "Active":
            break
        time.sleep(2)

    # Invoke and get IP
    print("Invoking to get public IP...")
    resp = lm.invoke(FunctionName=FUNC_NAME, Payload=b"{}")
    payload = json.loads(resp["Payload"].read())
    ip = payload.get("ip", "unknown")

    print(f"\n{'='*50}")
    print(f"  Lambda Outbound IP: {ip}")
    print(f"{'='*50}")
    print(f"\nAdd this to Kite IP Whitelist:")
    print(f"  {ip}")
    print(f"\nNote: This IP may change on Lambda cold start.")
    print(f"If you get IP errors again, re-run this script and update the whitelist.")

    # Delete temp function
    lm.delete_function(FunctionName=FUNC_NAME)
    print("\nTemporary Lambda function deleted.")


if __name__ == "__main__":
    main()
