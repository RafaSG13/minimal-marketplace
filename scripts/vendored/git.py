SECRET_ENV = ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY", "BRAVE_API_KEY")
"""Variables a child process never inherits."""


def _git(cwd, *args, timeout=10, optional_locks=True):
    """``git`` output, or ``None`` if it failed, timed out or git is missing.

    ``core.fsmonitor`` is off: a repository's own config must not run a program because we looked at its status. The
    child gets no secret keys, prompts, pager or colour; ``optional_locks=False`` adds ``--no-optional-locks`` for
    callers that poll, so looking never rewrites the index.
    """
    env = {k: v for k, v in os.environ.items() if k not in SECRET_ENV}
    env.update(GIT_TERMINAL_PROMPT="0", PAGER="cat", GIT_PAGER="cat", NO_COLOR="1")
    argv = ["git", "-c", "core.fsmonitor=false", *([] if optional_locks else ["--no-optional-locks"]), *args]
    try:
        result = subprocess.run(
            argv,
            cwd=cwd,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=timeout,
            stdin=subprocess.DEVNULL,
            env=env,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout if result.returncode == 0 else None
