from datetime import timedelta
from django.core.management.base import BaseCommand
from django.utils import timezone
from portal.device_pair import RETENTION
from portal.models import PairRequest, PairRate

class Command(BaseCommand):
    help = "Remove expired QR pairing requests and old rate-limit counters"

    def handle(self, *args, **options):
        now = timezone.now()
        requests, _ = PairRequest.objects.filter(expires_at__lte=now - RETENTION).delete()
        counters, _ = PairRate.objects.filter(window__lt=now - timedelta(days=1)).delete()
        self.stdout.write(f"Removed {requests} pairing records and {counters} rate counters")
