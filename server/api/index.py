"""Vercel entry point.

Vercel keeps no files between cold starts, so without DATABASE_URL each new
instance builds a fresh SQLite demo database in /tmp (about one second).
Set DATABASE_URL to a Postgres database for shared, lasting data.
"""
import fcntl
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "aapda.settings")

import django  # noqa: E402

django.setup()

from django.conf import settings  # noqa: E402
from django.core.management import call_command  # noqa: E402


def _prepare_database():
    if os.environ.get("DATABASE_URL"):
        call_command("migrate", verbosity=0)
        if os.environ.get("SEED_DEMO") == "1":
            from core.models import Post
            if not Post.objects.exists():
                call_command("seed", verbosity=0)
        return
    db = Path(settings.DATABASES["default"]["NAME"])
    ready = db.with_suffix(".ready")
    with open(db.with_suffix(".lock"), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if not (db.exists() and db.stat().st_size > 0 and ready.exists()):
            call_command("migrate", verbosity=0)
            call_command("seed", verbosity=0)
            ready.touch()


_prepare_database()

from django.core.wsgi import get_wsgi_application  # noqa: E402

app = application = get_wsgi_application()
