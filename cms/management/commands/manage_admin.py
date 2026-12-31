import getpass
import re

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from cms.auth import ADMIN_GROUP


class Command(BaseCommand):
    help = "Create an administrator, reset their password, or disable the account."

    def add_arguments(self, parser):
        parser.add_argument("--username")
        action = parser.add_mutually_exclusive_group()
        action.add_argument("--reset", action="store_true")
        action.add_argument("--disable", action="store_true")

    def handle(self, *args, **options):
        while True:
            username = (options["username"] or input("Admin username: ")).strip().lower()
            if re.fullmatch(r"[a-z0-9_.@+-]{1,150}", username):
                break
            if options["username"]:
                raise CommandError("Invalid username.")
            self.stderr.write("Use letters, digits, or . _ @ + -.")

        if options["disable"]:
            self.update_user(username, None, options)
            self.stdout.write("Administrator disabled.")
            return
        while True:
            password = getpass.getpass("Password (15–128 characters): ")
            if not 15 <= len(password) <= 128:
                self.stderr.write("Use 15–128 characters.")
                continue
            if password == getpass.getpass("Password again: "):
                break
            self.stderr.write("Passwords did not match.")
        self.update_user(username, password, options)
        self.stdout.write("Administrator saved.")

    @transaction.atomic
    def update_user(self, username, password, options):
        model = get_user_model()
        user = model.objects.filter(username=username).first()
        if options["disable"] or options["reset"]:
            if not user or not user.groups.filter(name=ADMIN_GROUP).exists():
                raise CommandError("Administrator does not exist.")
            if options["disable"]:
                user.is_active = False
                user.set_unusable_password()
            else:
                user.set_password(password)
                user.is_active = True
            user.save()
        else:
            if user:
                raise CommandError("This username exists. Use --reset to reset its password.")
            group, _ = Group.objects.get_or_create(name=ADMIN_GROUP)
            user = model.objects.create_user(username=username, password=password)
            user.groups.add(group)
