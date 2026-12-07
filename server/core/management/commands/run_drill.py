"""Run the scripted flood-day drill in the foreground.

Use this when the server runs several worker processes, where the console's
drill button (which runs inside one worker) is not suitable.

    python manage.py run_drill --seconds-per-minute 3
"""
import time

from django.core.management.base import BaseCommand

from core import drill


class Command(BaseCommand):
    help = "Replay the scripted flood day into the live system"

    def add_arguments(self, parser):
        parser.add_argument("--seconds-per-minute", type=float, default=3.0)

    def handle(self, *args, **opts):
        drill.start(speed=opts["seconds_per_minute"])
        shown = 0
        try:
            while drill.status()["running"]:
                log = drill.status()["log"]
                for line in log[shown:]:
                    self.stdout.write(f"[min {line['minute']:>5}] {line['text']}")
                shown = len(log)
                time.sleep(1)
        except KeyboardInterrupt:
            drill.stop()
        for line in drill.status()["log"][shown:]:
            self.stdout.write(f"[min {line['minute']:>5}] {line['text']}")
