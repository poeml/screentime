from django.conf import settings


def project_links(request):
    return {
        'project_url': settings.PROJECT_URL,
        'imprint_url': settings.IMPRINT_URL,
        'privacy_url': settings.PRIVACY_URL,
    }


def browser_session(request):
    from .csrf import session_marker
    return {"browser_session_marker": session_marker(request)}
