import logging
import time
from datetime import timedelta
from functools import wraps

from django.contrib.auth import logout
from django.db import OperationalError, transaction
from django.shortcuts import redirect, render
from django.utils import timezone
from django.utils.cache import add_never_cache_headers
from django.utils.deprecation import MiddlewareMixin

from .models import LoginThrottle

ADMIN_GROUP = "CMS Admin"
IDLE_SECONDS = 1800
MAX_SECONDS = 28800
logger = logging.getLogger(__name__)


class DatabaseErrors(MiddlewareMixin):
    def process_exception(self, request, exception):
        if isinstance(exception, OperationalError):
            logger.error("Database operation failed (%s)", type(exception).__name__)
            response = render(request, "503.html", status=503)
            response["Retry-After"] = "5"
            return response


def is_admin(user):
    return user.is_authenticated and user.is_active and user.groups.filter(name=ADMIN_GROUP).exists()


def private(view):
    @wraps(view)
    def checked(request, *args, **kwargs):
        now = int(time.time())
        started = request.session.get("admin_started", 0)
        last = request.session.get("admin_seen", 0)
        if not is_admin(request.user) or now - started >= MAX_SECONDS or now - last >= IDLE_SECONDS:
            if request.user.is_authenticated:
                logout(request)
            response = redirect("login")
        else:
            if now - last >= 30:
                request.session["admin_seen"] = now
            response = view(request, *args, **kwargs)
        add_never_cache_headers(response)
        return response
    return checked


@transaction.atomic
def reserve_login(username, address):
    now = timezone.now()
    cutoff = now - timedelta(minutes=15)
    LoginThrottle.objects.filter(window_started_at__lte=cutoff).delete()
    buckets = [
        (LoginThrottle.objects.get_or_create(scope="ip", key=address, defaults={"window_started_at": now})[0], 30),
        (LoginThrottle.objects.get_or_create(scope="account", key=username, defaults={"window_started_at": now})[0], 5),
    ]
    waits = [
        max(1, 900 - int((now - bucket.window_started_at).total_seconds()))
        for bucket, limit in buckets if bucket.attempt_count >= limit
    ]
    if waits:
        return max(waits)
    for bucket, _ in buckets:
        bucket.attempt_count += 1
        bucket.save(update_fields=["attempt_count"])
    return 0
