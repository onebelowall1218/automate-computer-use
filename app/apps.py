from urllib.parse import urlparse

from app.primitives import Outcome, launch
from app.windows import match_windows

CHROME = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
ALLOWED_URL_SCHEMES = {"http", "https", "file"}

# name -> (command, text expected in the new window's title)
APPS = {
    "calculator": (["calc.exe"], "Calculator"),
    "notepad": (["notepad.exe"], "Notepad"),
    "chrome": ([CHROME], "Chrome"),
    "explorer": (["explorer.exe"], "File Explorer"),
}


class LaunchRejected(ValueError):
    pass


def launch_request(app=None, url=None, expect_title=None):
    """Turn a planned launch into (command, expected title); only known apps and safe URLs pass."""
    if url:
        if urlparse(url).scheme not in ALLOWED_URL_SCHEMES:
            raise LaunchRejected(f"URL scheme not allowed: {url}")
        command = APPS["chrome"][0] + ["--new-window", url]
        return command, expect_title or "Chrome"
    name = (app or "").lower().strip()
    if name not in APPS:
        raise LaunchRejected(f"unknown app {app!r}; allowed: {', '.join(APPS)}")
    command, title = APPS[name]
    return command, expect_title or title


def open_target(app=None, url=None):
    """Launch an allow-listed app or URL and return an Outcome whose value is its window; an open app is reused."""
    try:
        command, title = launch_request(app, url)
    except LaunchRejected as error:
        return Outcome("failed", str(error))
    if not url and (open_already := match_windows(title)):
        return Outcome("ok", "already open", value=open_already[0])
    return launch(command, title)
