# SPDX-License-Identifier: GPL-3.0-or-later
from django.utils import translation
from .models import ParentPreference


class ParentLanguageMiddleware:
    """Prefer a saved account language to the browser's Accept-Language."""
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request.parent_language = None
        if request.user.is_authenticated and not request.path.startswith("/admin/"):
            language = ParentPreference.objects.filter(user=request.user).values_list("language", flat=True).first()
            if language in ("de", "en"):
                request.parent_language = language
                translation.activate(language)
                request.LANGUAGE_CODE = language
        return self.get_response(request)
