"""Recognize an allow-listed notification source independently of its run title."""
import os
import re

DEPLOY_NAME = "LivingWaterAI 11h Verified V70.3 Site Deploy"
DEPLOY_PATH = ".github/workflows/v703-site-deploy-1100.yml"
ARTIFACTS = {
    "LivingWaterAI 07h IB global market history": "ib-global-history",
    "LivingWaterAI V70.3 09h Preflight 18 Macro": "macro18-09h",
    DEPLOY_NAME: "v70-3-27-qa",
    "LivingWaterAI 14h30 IB Taiwan market history": "ib-taiwan-history",
    "LivingWaterAI Gmail Failure Notification QA": "notification-qa",
}


def select_source(name, path, run_id):
    """Do not use the mutable display name to identify the verified deploy."""
    if not re.fullmatch(r"[0-9]+", run_id):
        raise ValueError("Invalid source run ID")
    workflow_path = path.split("@", 1)[0]
    if workflow_path == DEPLOY_PATH or (not workflow_path and name == "V70.3 verified site deploy"):
        name = DEPLOY_NAME
    elif workflow_path and name == DEPLOY_NAME:
        raise ValueError("Verified V70 workflow name does not match its path")
    if name not in ARTIFACTS:
        raise ValueError("Unrecognized source workflow")
    return name, f"{ARTIFACTS[name]}-{run_id}"


def main():
    name, artifact = select_source(os.environ.get("SOURCE_RUN_NAME", ""),
                                   os.environ.get("SOURCE_RUN_PATH", ""),
                                   os.environ.get("SOURCE_RUN_ID", ""))
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as out:
        out.write(f"workflow_name={name}\nname={artifact}\n")


if __name__ == "__main__":
    main()
