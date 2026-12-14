# backend/app/git.py
# Commits uploaded model files to a remote Git repository using git commands.
#
# GIT_REPO_PATH must be an absolute path to an existing local git clone.
# Set it in backend/.env — example:
#   GIT_REPO_PATH=/home/
#
# SSH key authentication is used — configure your SSH key in GitLab once
# and git push works without any passwords or tokens in this code.
#
# If GIT_REPO_PATH is unset, Git push returns an error.
# If the configured path is missing, the repository is cloned there.

import os
import asyncio
#from dotenv import load_dotenv

#load_dotenv()

APP_DIR = os.getenv("APP_DIR", default=None)
GIT_REPO_NAME = os.getenv("GIT_REPO_NAME", default=None)
GIT_REPO_PATH  = os.getenv("GIT_REPO_PATH", default=None)
GIT_REMOTE_URL = os.getenv("GIT_REMOTE_URL", default=None)
GIT_BRANCH     = os.getenv("GIT_BRANCH",  default=None)
GIT_USER_NAME  = os.getenv("GIT_USER_NAME",  default=None)
GIT_USER_EMAIL = os.getenv("GIT_USER_EMAIL", default=None)

# Only one request per pod may use the local clone at a time.
# (Pods each have their own clone; between pods, pull --rebase handles it.)
_git_lock = asyncio.Lock()


async def _run(cmd: list[str],  cwd: str = GIT_REPO_PATH) -> tuple[int, str]:
    """
    Run a git command inside GIT_REPO_PATH.
    Returns (exit_code, stderr).
    """
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        cwd=cwd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout, stderr = await proc.communicate()
    return proc.returncode, stderr.decode().strip()


async def ensure_cloned() -> None:
    """Make sure the local clone of the GitLab repo exists.
    Clones it on first use (e.g. a fresh container). Raises RuntimeError on failure."""
    if not GIT_REPO_PATH:
        raise RuntimeError("GIT_REPO_PATH not set")
    if not GIT_REMOTE_URL:
        raise RuntimeError("GIT_REMOTE_URL not set")

    if os.path.isdir(os.path.join(GIT_REPO_PATH, ".git")):
        return  # already cloned

    print(f"[git] '{GIT_REPO_PATH}' not found, cloning {GIT_REMOTE_URL}")
    rc, err = await _run(["git", "clone", GIT_REMOTE_URL, GIT_REPO_PATH], cwd=APP_DIR)
    if rc != 0:
        raise RuntimeError(f"git clone failed: {err}")


async def push_to_git(relative_path: str, commit_msg: str, author: str) -> dict:
    """Commit and push one manifest. Serialised within this process by _git_lock."""
    async with _git_lock:
        return await _push_to_git(relative_path, commit_msg, author)


async def _push_to_git(relative_path: str, commit_msg: str, author: str) -> dict:
    """Commit and push one file that already exists in the local repo.

    relative_path: path inside the repo, as returned by write_manifest(),
                   e.g. "jobs/<job_id>/job.yaml".
    Returns: { success: bool, commit_id: str | None, error: str | None }
    """
    try:
        await ensure_cloned()
    except RuntimeError as e:
        return {"success": False, "commit_id": None, "error": str(e)}


    if not os.path.isfile(os.path.join(GIT_REPO_PATH, relative_path)):
        return {"success": False, "commit_id": None,
                "error": f"File not found in repo: {relative_path}"}
    

    commands = [
        ["git", "config", "user.name",  GIT_USER_NAME],
        ["git", "config", "user.email", GIT_USER_EMAIL],
        ["git", "add",    relative_path],
    ]

    for cmd in commands:
        rc, err = await _run(cmd)
        if rc != 0:
            return {"success": False, "commit_id": None,
                    "error": f"'{' '.join(cmd[:2])}' failed: {err}"}

    rc, _ = await _run(["git", "diff", "--cached", "--quiet", "--", relative_path])
    if rc != 0:  # 1 = staged changes exist
        rc, err = await _run(["git", "commit", "-m", f"{commit_msg} (by {author})"])
        if rc != 0:
            return {"success": False, "commit_id": None, "error": f"'git commit' failed: {err}"}

    # The other replica may have pushed since our last sync. Fetch GitLab's
    # commits and put ours on top, so the push is a fast-forward.
    rc, err = await _run(["git", "pull", "--rebase", "origin", GIT_BRANCH])
    if rc != 0:
        await _run(["git", "rebase", "--abort"])  # leave the clone usable
        await _run(["git", "reset", "--hard", f"origin/{GIT_BRANCH}"])
        return {"success": False, "commit_id": None,
                     "error": f"'git pull --rebase' failed: {err}"}

    rc, err = await _run(["git", "push", "-u", "origin", GIT_BRANCH])
    if rc != 0:
        await _run(["git", "reset", "--hard", f"origin/{GIT_BRANCH}"])
        return {"success": False, "commit_id": None, "error": f"'git push' failed: {err}"}
 
    # Read the short commit hash
    proc = await asyncio.create_subprocess_exec(
        "git", "rev-parse", "--short", "HEAD",
        cwd=GIT_REPO_PATH,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout, _ = await proc.communicate()
    commit_id  = stdout.decode().strip()

    print(f"[git] Pushed '{relative_path}' — commit {commit_id}")
    return {"success": True, "commit_id": commit_id, "error": None}
