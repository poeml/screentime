# SPDX-License-Identifier: GPL-3.0-or-later
from django import template
from django.utils.translation import gettext as _

register = template.Library()


@register.filter
def duration(seconds):
    seconds = abs(int(seconds))
    if not seconds:
        return _("%(n)d min") % {"n": 0}
    hours, remainder = divmod(seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    parts = []
    if hours:
        parts.append(_("%(n)d h") % {"n": hours})
    if minutes:
        parts.append(_("%(n)d min") % {"n": minutes})
    if seconds or not parts:
        parts.append(_("%(n)d s") % {"n": seconds})
    return " ".join(parts)


@register.filter
def booking_reason(reason):
    labels = {
        "demo": _("Initial credit"),
        "daily refill": _("Daily refill"),
        "parent web grant": _("Parent credit"),
        "parent web debit": _("Parent deduction"),
        "parent web reset": _("Balance reset"),
        "usage correction": _("Unused time restored"),
        "pause": _("Usage suspended"),
        "resume": _("Usage resumed"),
        "unlimited": _("Unlimited usage requested"),
        "limited": _("Time limit requested"),
    }
    if reason.startswith("lease "):
        return _("Time used")
    return labels.get(reason, reason)
