import os
import secrets
import socket
import sys
import threading
import time
import webbrowser
from pathlib import Path
from urllib.error import URLError
from urllib.request import ProxyHandler, build_opener


BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")


def local_secret():
    data = Path(os.environ.get("SITE_DATA_DIR") or BASE / ".runtime").resolve()
    data.mkdir(parents=True, exist_ok=True)
    secret = data / "local-secret"
    try:
        with secret.open("x", encoding="ascii") as handle:
            handle.write(secrets.token_urlsafe(48))
    except FileExistsError:
        pass
    return secret.read_text(encoding="ascii").strip()


def open_when_ready(url):
    opener = build_opener(ProxyHandler({}))
    for _ in range(40):
        try:
            with opener.open(url, timeout=1) as response:
                if response.status == 200:
                    webbrowser.open(url)
                    return
        except (URLError, OSError):
            time.sleep(0.25)


def main():
    port = int(sys.argv[1])
    with socket.socket() as probe:
        try:
            probe.bind(("127.0.0.1", port))
        except OSError as error:
            print(f"Cannot listen on 127.0.0.1:{port}: {error}. Try start-site.bat 8127.", file=sys.stderr)
            return 1

    os.environ["CHEPPALS_LOCAL"] = "1"
    if not os.environ.get("DJANGO_SECRET_KEY"):
        os.environ["DJANGO_SECRET_KEY"] = local_secret()
    import django
    from django.core.management import call_command

    django.setup()
    from django.contrib.auth import get_user_model
    from cms.auth import ADMIN_GROUP

    call_command("migrate", interactive=False, verbosity=0)
    call_command("seed_site")
    if not get_user_model().objects.filter(groups__name=ADMIN_GROUP, is_active=True).exists():
        print("Create the first CMS administrator. The password is hidden as you type.")
        call_command("manage_admin")
    url = f"http://127.0.0.1:{port}/"
    print(f"Website: {url}\nAdmin login: {url}admin/login/\nPress Ctrl+C to stop.", flush=True)
    if not os.environ.get("CHEPPALS_NO_BROWSER"):
        threading.Thread(target=open_when_ready, args=(url,), daemon=True).start()
    call_command("runserver", f"127.0.0.1:{port}", use_reloader=False)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (EOFError, KeyboardInterrupt):
        sys.exit(1)
