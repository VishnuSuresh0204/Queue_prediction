import time
from django.core.management.base import BaseCommand
from django.db.models import Count, Q
from django.utils import timezone

from myapp.models import Department, CrowdHistory
from myapp.views import check_queue_notifications


class Command(BaseCommand):
    help = (
        "Windows-compatible background worker: checks queue notification thresholds "
        "and records CrowdHistory snapshots every 30 seconds (or once with --once)."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            '--interval',
            type=int,
            default=30,
            help='Polling interval in seconds (default: 30).',
        )
        parser.add_argument(
            '--once',
            action='store_true',
            help='Run a single cycle and exit (useful for Windows Task Scheduler).',
        )

    def run_cycle(self):
        today = timezone.localdate()
        departments = Department.objects.filter(status='active').annotate(
            waiting_count=Count(
                'tokens',
                filter=Q(tokens__booking_date=today, tokens__status='waiting'),
            ),
            active_counter_count=Count(
                'counters',
                filter=Q(counters__status='active'),
            ),
        )

        snapshots = 0
        for dept in departments:
            check_queue_notifications(dept)

            waiting = dept.waiting_count
            if waiting >= 50:
                level = 'high'
            elif waiting >= 20:
                level = 'medium'
            else:
                level = 'low'

            CrowdHistory.objects.create(
                department=dept,
                total_waiting=waiting,
                active_counters=dept.active_counter_count,
                crowd_level=level,
            )
            snapshots += 1

        now_str = timezone.localtime().strftime('%Y-%m-%d %H:%M:%S')
        self.stdout.write(
            f"[{now_str}] Processed {snapshots} active departments (notifications + crowd snapshots)."
        )

    def handle(self, *args, **options):
        interval = max(5, options['interval'])
        run_once = options['once']

        if run_once:
            self.run_cycle()
            return

        self.stdout.write(
            self.style.SUCCESS(
                f"Starting MediQueue background worker (interval={interval}s). Press Ctrl+C to stop."
            )
        )
        try:
            while True:
                self.run_cycle()
                time.sleep(interval)
        except KeyboardInterrupt:
            self.stdout.write(self.style.WARNING("Background worker stopped."))
