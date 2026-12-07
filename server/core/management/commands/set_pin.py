"""Change a post's PIN. Run for every post before real use: the seeded PINs are public demo values.

    python manage.py set_pin CR-OP1            # prompts for the new PIN
    python manage.py set_pin CR-OP1 --pin 7391
"""
import getpass

from django.core.management.base import BaseCommand, CommandError

from core.models import Post


class Command(BaseCommand):
    help = "Set the PIN of a post"

    def add_arguments(self, parser):
        parser.add_argument("post")
        parser.add_argument("--pin")

    def handle(self, *args, **opts):
        post = Post.objects.filter(code=opts["post"].upper()).first()
        if not post:
            raise CommandError(f"No post {opts['post']}")
        pin = opts["pin"] or getpass.getpass("New PIN (4-8 digits): ")
        if not (pin.isdigit() and 4 <= len(pin) <= 8):
            raise CommandError("PIN must be 4 to 8 digits")
        post.set_pin(pin)
        post.save(update_fields=["pin_hash"])
        self.stdout.write(self.style.SUCCESS(f"PIN changed for {post.code}"))
